"""History totals, product info and the firmware update check."""
import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from pysnapmaker import SnapmakerClient
from pysnapmaker.firmware import FirmwareUpdateInfo, parse_upgrade_check
from pysnapmaker.models import HistoryTotals


@pytest.fixture
def client():
    client = SnapmakerClient("192.0.2.10", 80)
    client._components = {"history"}
    client._get = AsyncMock()
    return client


# --- history totals ------------------------------------------------------------


async def test_history_totals_are_read(client):
    client._get.return_value = {
        "result": {
            "job_totals": {
                "total_jobs": 42,
                "total_time": 360000.5,
                "total_print_time": 300000.0,
                "total_filament_used": 123456.7,
                "longest_job": 90000.0,
                "longest_print": 86000.0,
            },
            "auxiliary_totals": [],
        }
    }

    assert await client.fetch_history_totals() is True
    assert client.data.history_totals == HistoryTotals(42, 360000.5, 300000.0, 123456.7, 90000.0, 86000.0)
    client._get.assert_awaited_once_with("/server/history/totals")
    # Unchanged totals aren't reported as a change.
    assert await client.fetch_history_totals() is False


async def test_history_totals_skipped_without_history_component(client):
    client._components = set()

    assert await client.fetch_history_totals() is False
    client._get.assert_not_awaited()
    assert client.data.history_totals is None


async def test_history_totals_failure_keeps_previous(client):
    client.data.history_totals = HistoryTotals(total_jobs=3)
    client._get.side_effect = OSError("down")

    assert await client.fetch_history_totals() is False
    assert client.data.history_totals.total_jobs == 3


# --- product info --------------------------------------------------------------


async def test_system_info_gives_firmware_version_and_serial(client):
    client._get.return_value = {
        "result": {
            "system_info": {
                "product_info": {
                    "machine_type": "Snapmaker U1",
                    "firmware_version": "1.0.0",
                    "serial_number": "U1ABC123",
                }
            }
        }
    }

    await client._fetch_system_info()

    assert client.data.product_firmware_version == "1.0.0"
    assert client.data.serial_number == "U1ABC123"


async def test_serial_number_is_kept_upper_case(client):
    client._get.return_value = {
        "result": {"system_info": {"product_info": {"serial_number": " u1abc123 "}}}
    }

    await client._fetch_system_info()

    assert client.data.serial_number == "U1ABC123"


async def test_reply_with_non_dict_status_is_not_processed(client):
    client._process_status = AsyncMock()
    future = asyncio.get_running_loop().create_future()
    client._pending_requests["7"] = future

    await client._handle_ws_message({"id": "7", "result": {"status": "failed"}})

    client._process_status.assert_not_awaited()
    assert future.result() == {"status": "failed"}


async def test_system_info_placeholder_version_is_ignored(client):
    client._get.return_value = {
        "result": {"system_info": {"product_info": {"firmware_version": "0.0.0"}}}
    }

    await client._fetch_system_info()

    assert client.data.product_firmware_version is None


async def test_system_info_without_product_info(client):
    client._get.return_value = {"result": {"system_info": {"cpu_info": {}}}}

    await client._fetch_system_info()

    assert client.data.serial_number is None


# --- WebSocket request / firmware check -------------------------------------


async def _answer(client, ws, result):
    """Reply to the request the client just sent over the mock socket."""
    while not ws.send_str.await_args_list:
        await asyncio.sleep(0)
    sent = json.loads(ws.send_str.await_args.args[0])
    await client._handle_ws_message({"jsonrpc": "2.0", "id": sent["id"], "result": result})
    return sent


async def test_firmware_check_sends_req_id_and_reads_reply(client):
    ws = MagicMock(closed=False)
    ws.send_str = AsyncMock()
    client._ws = ws
    reply = {"code": 200, "msg": "success", "data": {"version": "1.2.0", "name": "U1 1.2.0", "note": "https://example.com/notes"}}

    task = asyncio.create_task(client.check_firmware_update())
    sent = await _answer(client, ws, reply)
    info = await task

    assert sent["method"] == "system.upgrade_check_remote"
    assert sent["params"] == {"req_id": sent["id"]}
    assert info == FirmwareUpdateInfo("1.2.0", "U1 1.2.0", "https://example.com/notes")
    assert client._pending_requests == {}


async def test_firmware_check_error_reply_raises(client):
    ws = MagicMock(closed=False)
    ws.send_str = AsyncMock()
    client._ws = ws

    task = asyncio.create_task(client.check_firmware_update())
    while not ws.send_str.await_args_list:
        await asyncio.sleep(0)
    sent = json.loads(ws.send_str.await_args.args[0])
    await client._handle_ws_message({"id": sent["id"], "error": {"code": 500, "message": "not bound"}})

    with pytest.raises(RuntimeError):
        await task


async def test_firmware_check_needs_websocket(client):
    client._ws = None

    with pytest.raises(ConnectionError):
        await client.check_firmware_update()


async def test_ws_request_times_out_and_cleans_up(client):
    ws = MagicMock(closed=False)
    ws.send_str = AsyncMock()
    client._ws = ws

    with pytest.raises(asyncio.TimeoutError):
        await client._ws_request("system.get_device_info", timeout=0.01)
    assert client._pending_requests == {}


# --- parsing the reply ---------------------------------------------------------


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        # Snapmaker API shape, update available
        (
            {"code": 200, "data": {"version": "v1.2.0", "name": "Release", "note": "https://n"}},
            FirmwareUpdateInfo("1.2.0", "Release", "https://n"),
        ),
        # Snapmaker API shape, no update
        ({"code": 200, "msg": "success", "data": None}, FirmwareUpdateInfo(None)),
        # Descriptor on its own
        ({"version": "1.3.0"}, FirmwareUpdateInfo("1.3.0")),
        # Not signed in / check failed (Moonraker repeater's error shape)
        ({"state": "failed", "message": "timeout"}, None),
        # API error
        ({"code": 401, "msg": "unauthorized", "data": None}, None),
        # Unknown shapes
        ({"state": "success"}, None),
        ("1.2.0", None),
        (None, None),
        ({"data": "1.2.0"}, None),
        ({"version": ""}, None),
    ],
)
def test_parse_upgrade_check(result, expected):
    assert parse_upgrade_check(result) == expected


def test_parse_ignores_non_url_note():
    info = parse_upgrade_check({"version": "1.2.0", "note": "Bug fixes"})
    assert info.release_url is None
