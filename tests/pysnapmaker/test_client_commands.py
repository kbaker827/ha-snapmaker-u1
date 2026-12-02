"""Printer commands: what the client sends, and how long it waits."""
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from pysnapmaker import SnapmakerClient
from pysnapmaker.client import COMMAND_TIMEOUT, REQUEST_TIMEOUT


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
