"""Printer commands: what the client sends, and how long it waits."""
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from pysnapmaker import SnapmakerClient
import pysnapmaker.client as client_module
from pysnapmaker.client import COMMAND_TIMEOUT, REQUEST_TIMEOUT
from pysnapmaker.models import ExtruderData


@pytest.fixture
def client():
    client = SnapmakerClient("192.0.2.10", 80)
    client._post = AsyncMock(return_value={})
    return client


@pytest.mark.parametrize(
    ("index", "heater"), [(0, "extruder"), (1, "extruder1"), (3, "extruder3")]
)
async def test_nozzle_temperature_sets_heater_without_tool_change(client, index, heater):
    await client.set_nozzle_temperature(215, index)

    script = client._post.await_args.args[1]["script"]
    assert script == f"SET_HEATER_TEMPERATURE HEATER={heater} TARGET=215"
    # "T1" would make the U1 physically switch tools.
    assert not script.startswith("T")


async def test_nozzle_temperature_rejects_unknown_index(client):
    with pytest.raises(ValueError):
        await client.set_nozzle_temperature(215, 4)
    client._post.assert_not_awaited()


@pytest.mark.parametrize(
    "command",
    [
        lambda c: c.execute_gcode("G28"),
        lambda c: c.home_axes(),
        lambda c: c.pause_print(),
        lambda c: c.resume_print(),
        lambda c: c.cancel_print(),
        lambda c: c.start_print("benchy.gcode"),
    ],
)
async def test_long_running_commands_wait_for_klipper(client, command):
    await command(client)

    assert client._post.await_args.kwargs["timeout"] == COMMAND_TIMEOUT
    assert COMMAND_TIMEOUT > REQUEST_TIMEOUT


async def test_emergency_stop_keeps_short_timeout(client):
    await client.emergency_stop()

    assert client._post.await_args.kwargs.get("timeout", REQUEST_TIMEOUT) == REQUEST_TIMEOUT


async def test_post_passes_timeout_to_aiohttp():
    client = SnapmakerClient("192.0.2.10", 80)
    response = MagicMock(status=204, content_length=0)
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=response)
    context.__aexit__ = AsyncMock(return_value=False)
    client._session = MagicMock()
    client._session.post.return_value = context

    await client._post("/printer/gcode/script", {"script": "G28"}, timeout=123)

    assert client._session.post.call_args.kwargs["timeout"].total == 123


async def test_websocket_error_is_logged_once_as_warning(caplog):
    client = SnapmakerClient("192.0.2.10", 80)
    error = {"jsonrpc": "2.0", "id": 7, "error": {"code": -32601, "message": "Method not found"}}

    with caplog.at_level(logging.DEBUG, logger="pysnapmaker.client"):
        await client._handle_ws_message(error)
        await client._handle_ws_message({**error, "id": 8})

    records = [r for r in caplog.records if "rejected WebSocket request" in r.getMessage()]
    assert [r.levelno for r in records] == [logging.WARNING, logging.DEBUG]
    assert "Method not found (code -32601)" in records[0].getMessage()


async def test_websocket_error_fails_the_waiting_request():
    client = SnapmakerClient("192.0.2.10", 80)
    future = MagicMock()
    client._pending_requests[7] = future

    await client._handle_ws_message({"id": 7, "error": {"code": 400, "message": "bad"}})

    future.set_exception.assert_called_once()
    assert 7 not in client._pending_requests


# --- jog and extrude (ported from ha-bambulab's move_axis / extrude_retract) ------


def _scripts(client):
    """Every G-code line sent, across all requests."""
    return [
        line
        for call in client._post.await_args_list
        for line in call.args[1]["script"].split("\n")
    ]


async def test_move_axis_moves_relative_and_restores_gcode_state(client):
    client._data.toolhead.homed_axes = "xyz"

    await client.move_axis("x", -10)

    assert _scripts(client) == [
        "SAVE_GCODE_STATE NAME=ha_move_axis",
        "G91",
        "G1 X-10 F6000",
        "RESTORE_GCODE_STATE NAME=ha_move_axis",
    ]
    assert client._post.await_args.kwargs["timeout"] == COMMAND_TIMEOUT


async def test_move_axis_moves_z_slowly(client):
    client._data.toolhead.homed_axes = "xyz"

    await client.move_axis("Z", 0.5)

    assert "G1 Z0.5 F600" in _scripts(client)


async def test_move_axis_refuses_an_unhomed_axis(client):
    client._data.toolhead.homed_axes = "xy"

    with pytest.raises(ValueError, match="Home the Z axis"):
        await client.move_axis("Z", 5)
    client._post.assert_not_awaited()


@pytest.mark.parametrize(("axis", "distance"), [("E", 5), ("X", 0)])
async def test_move_axis_rejects_bad_arguments(client, axis, distance):
    client._data.toolhead.homed_axes = "xyz"

    with pytest.raises(ValueError):
        await client.move_axis(axis, distance)
    client._post.assert_not_awaited()


async def test_extrude_uses_relative_e_on_the_active_tool(client):
    client._data.toolhead.active_extruder = "extruder2"
    client._data.extruders["extruder2"] = ExtruderData(can_extrude=True)

    await client.extrude(-5, speed=4)

    assert _scripts(client) == [
        "SAVE_GCODE_STATE NAME=ha_extrude",
        "M83",
        "G1 E-5 F240",
        "RESTORE_GCODE_STATE NAME=ha_extrude",
    ]
    # Never a T command: that would make the U1 change tools.
    assert not any(line.startswith("T") for line in _scripts(client))


async def test_extrude_refuses_a_cold_nozzle(client):
    client._data.toolhead.active_extruder = "extruder"
    client._data.extruders["extruder"] = ExtruderData(can_extrude=False)

    with pytest.raises(ValueError, match="T0 is too cold"):
        await client.extrude(10)
    client._post.assert_not_awaited()


async def test_extrude_rejects_zero_length(client):
    client._data.extruders["extruder"] = ExtruderData(can_extrude=True)

    with pytest.raises(ValueError):
        await client.extrude(0)
    client._post.assert_not_awaited()


async def test_failed_jog_still_restores_the_gcode_state(client):
    client._data.toolhead.homed_axes = "xyz"
    client._post.side_effect = [RuntimeError("Move out of range"), {}]

    with pytest.raises(RuntimeError, match="out of range"):
        await client.move_axis("X", 300)

    assert _scripts(client)[-1] == "RESTORE_GCODE_STATE NAME=ha_move_axis"


async def test_tiny_distances_are_not_written_in_exponent_notation(client):
    client._data.toolhead.homed_axes = "xyz"

    await client.move_axis("Z", 0.0004)

    assert "e" not in _scripts(client)[2].lower().split("f")[0][1:]


# --- file management -----------------------------------------------------------


class _Response:
    def __init__(self, status=200, chunks=()):
        self.status = status
        self.content = MagicMock()

        async def iter_chunked(_size):
            for chunk in chunks:
                yield chunk

        self.content.iter_chunked = iter_chunked

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _session(response):
    session = MagicMock()
    session.delete = MagicMock(return_value=response)
    session.get = MagicMock(return_value=response)
    return session


async def test_delete_file_deletes_from_the_gcodes_root(client):
    client._session = _session(_Response())

    await client.delete_file("/old prints/cube.gcode")

    url = client._session.delete.call_args.args[0]
    assert url.endswith("/server/files/gcodes/old%20prints/cube.gcode")


@pytest.mark.parametrize("name", ["", "../moonraker.conf", "a/../../b.gcode", "a//b.gcode"])
async def test_delete_file_refuses_paths_outside_the_root(client, name):
    client._session = _session(_Response())

    with pytest.raises(ValueError):
        await client.delete_file(name)
    client._session.delete.assert_not_called()


@pytest.mark.parametrize("state", ["printing", "paused"])
async def test_delete_file_refuses_the_file_being_printed(client, state):
    client._session = _session(_Response())
    client._data.print_stats.state = state
    client._data.print_stats.filename = "cube.gcode"

    with pytest.raises(ValueError, match="being printed"):
        await client.delete_file("cube.gcode")
    client._session.delete.assert_not_called()


async def test_delete_file_reports_a_missing_file(client):
    client._session = _session(_Response(status=404))

    with pytest.raises(RuntimeError, match="404"):
        await client.delete_file("gone.gcode")


async def test_stream_timelapse_yields_the_video(client):
    client._session = _session(_Response(chunks=[b"abc", b"def"]))

    chunks = [c async for c in client.stream_timelapse("cube_2026.mp4")]

    assert b"".join(chunks) == b"abcdef"
    assert client._session.get.call_args.args[0].endswith(
        "/server/files/timelapse/cube_2026.mp4"
    )


async def test_stream_timelapse_refuses_paths_outside_the_root(client):
    client._session = _session(_Response())

    with pytest.raises(ValueError):
        [c async for c in client.stream_timelapse("../../etc/passwd")]


async def test_odd_name_of_the_running_print_does_not_block_other_deletes(client):
    client._session = _session(_Response())
    client._data.print_stats.state = "printing"
    client._data.print_stats.filename = "a//odd.gcode"

    await client.delete_file("old.gcode")

    client._session.delete.assert_called_once()


# --- failures in our own code are logged where they can be seen ----------------


async def test_failing_data_callback_is_logged_once_with_traceback(caplog):
    """A data callback that raised (an entity update, an event) was logged at
    debug only, so entities silently stopped updating."""
    client = SnapmakerClient("192.0.2.10", 80)
    calls = []

    def broken(_data):
        raise KeyError("extruder9")

    client.register_callback(broken)
    client.register_callback(lambda data: calls.append(data))

    with caplog.at_level(logging.DEBUG, logger="pysnapmaker.client"):
        await client._notify_callbacks()
        await client._notify_callbacks()

    records = [r for r in caplog.records if "passing on printer data" in r.getMessage()]
    assert [r.levelno for r in records] == [logging.WARNING, logging.DEBUG]
    assert records[0].exc_info is not None
    assert len(calls) == 2  # the other callbacks still ran


async def test_distinct_internal_errors_stop_warning_after_the_cap(caplog):
    client = SnapmakerClient("192.0.2.10", 80)

    with caplog.at_level(logging.DEBUG, logger="pysnapmaker.client"):
        for i in range(client_module._MAX_LOGGED_ERRORS + 5):
            client._log_internal_error("handling a WebSocket message", ValueError(i))

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == client_module._MAX_LOGGED_ERRORS
