"""G-code file metadata, the update rate limit and printer URLs."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from pysnapmaker import SnapmakerClient
from pysnapmaker.models import SnapmakerPrinterData

METADATA = {
    "result": {
        "filament_total": 1500.0,
        "estimated_time": 3600,
        "filament_weight_total": 4.5,
    }
}


@pytest.fixture
def client():
    client = SnapmakerClient("192.0.2.10", 80)
    client._get = AsyncMock(return_value=METADATA)
    return client


async def _settle(client):
    """Let the background metadata fetch finish."""
    while client._background_tasks:
        await asyncio.gather(*client._background_tasks)


# --- file metadata ---------------------------------------------------------------


async def test_new_file_fetches_its_metadata(client):
    await client._process_status({"print_stats": {"filename": "cube.gcode"}})
    await _settle(client)

    ps = client.data.print_stats
    assert (ps.filament_total, ps.estimated_time, ps.filament_weight) == (1500.0, 3600.0, 4.5)
    client._get.assert_awaited_once()


async def test_full_status_for_the_same_file_keeps_the_metadata(client):
    # The HTTP fallback poll and a WebSocket reconnect send every field,
    # filename included: that mustn't clear the metadata and fetch it again.
    await client._process_status({"print_stats": {"filename": "cube.gcode"}})
    await _settle(client)
    seen = []
    client.register_callback(lambda data: seen.append(data.print_stats.estimated_time))

    await client._process_status(
        {"print_stats": {"filename": "cube.gcode", "state": "standby"}}
    )

    assert seen == [3600.0]
    assert client.data.print_stats.filament_total == 1500.0
    client._get.assert_awaited_once()


async def test_another_file_clears_the_old_metadata(client):
    await client._process_status({"print_stats": {"filename": "cube.gcode"}})
    await _settle(client)
    client._get.return_value = {"result": {}}

    await client._process_status({"print_stats": {"filename": "other.gcode"}})
    await _settle(client)

    ps = client.data.print_stats
    assert (ps.filament_total, ps.estimated_time, ps.filament_weight) == (None, None, None)


async def test_cleared_filename_clears_the_metadata(client):
    await client._process_status({"print_stats": {"filename": "cube.gcode"}})
    await _settle(client)

    await client._process_status({"print_stats": {"filename": ""}})

    assert client.data.print_stats.estimated_time is None
    client._get.assert_awaited_once()


async def test_reprint_of_the_same_file_refreshes_the_metadata(client):
    # The file may have been sliced again and uploaded under the same name
    await client._process_status(
        {"print_stats": {"filename": "cube.gcode", "state": "complete"}}
    )
    await _settle(client)
    client._get.return_value = {"result": {"filament_total": 900.0, "estimated_time": 60}}

    await client._process_status({"print_stats": {"state": "printing"}})
    await _settle(client)

    assert client.data.print_stats.estimated_time == 60.0
    assert client.data.print_stats.filament_weight is None
    assert client._get.await_count == 2


async def test_resume_does_not_refetch_the_metadata(client):
    await client._process_status(
        {"print_stats": {"filename": "cube.gcode", "state": "paused"}}
    )
    await _settle(client)

    await client._process_status({"print_stats": {"state": "printing"}})
    await _settle(client)

    client._get.assert_awaited_once()


async def test_stale_metadata_answer_is_ignored(client):
    gate = asyncio.Event()

    async def slow_get(*_args, **_kwargs):
        await gate.wait()
        return METADATA

    client._get = slow_get
    await client._process_status({"print_stats": {"filename": "cube.gcode"}})
    client._get = AsyncMock(return_value={"result": {"estimated_time": 10}})
    await client._process_status({"print_stats": {"filename": "other.gcode"}})
    gate.set()
    await _settle(client)

    assert client.data.print_stats.estimated_time == 10.0


async def test_stop_cancels_a_pending_metadata_fetch(client):
    client._get = AsyncMock(side_effect=lambda *a, **k: asyncio.sleep(60))
    await client._process_status({"print_stats": {"filename": "cube.gcode"}})

    await client.async_stop()

    assert not client._background_tasks


# --- time remaining ----------------------------------------------------------------


def _printing(**stats):
    data = SnapmakerPrinterData()
    data.print_stats.state = "printing"
    for name, value in stats.items():
        setattr(data.print_stats, name, value)
    return data


def test_time_remaining_from_slicer_estimate():
    data = _printing(estimated_time=3600.0, filament_total=1000.0, filament_used=250.0)

    assert data.time_remaining == 2700


def test_time_remaining_falls_back_to_progress_without_metadata():
    data = _printing(print_duration=600.0)
    data.virtual_sdcard.progress = 0.5

    assert data.time_remaining == 600


def test_filament_remaining():
    data = _printing(filament_total=1000.0, filament_used=250.0)
    assert data.filament_remaining == 750.0

    data.print_stats.filament_used = 1200.0
    assert data.filament_remaining == 0.0

    data.print_stats.filament_total = None
    assert data.filament_remaining is None


# --- update rate limit ---------------------------------------------------------------


@pytest.fixture
def limited():
    client = SnapmakerClient("192.0.2.10", 80, refresh_interval=1)
    client._get = AsyncMock(return_value={"result": {}})
    calls = []
    client.register_callback(lambda data: calls.append(data.heater_bed.temperature))
    return client, calls


async def test_withheld_update_is_sent_when_the_interval_ends(limited):
    client, calls = limited
    await client._process_status({"heater_bed": {"temperature": 60.0}})
    await client._process_status({"heater_bed": {"temperature": 61.0}})
    assert calls == [60.0]

    # Nothing else arrives: the last value must still reach Home Assistant
    await asyncio.sleep(1.2)

    assert calls == [60.0, 61.0]


async def test_print_state_change_is_sent_at_once(limited):
    client, calls = limited
    await client._process_status({"heater_bed": {"temperature": 60.0}})

    await client._process_status({"print_stats": {"state": "complete"}})

    assert len(calls) == 2


async def test_stop_cancels_a_withheld_update(limited):
    client, calls = limited
    await client._process_status({"heater_bed": {"temperature": 60.0}})
    await client._process_status({"heater_bed": {"temperature": 61.0}})

    await client.async_stop()
    await asyncio.sleep(1.2)

    assert calls == [60.0]


# --- URLs ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "port", "base", "ws"),
    [
        ("192.0.2.10", 80, "http://192.0.2.10", "ws://192.0.2.10/websocket"),
        ("u1.local", 443, "https://u1.local", "wss://u1.local/websocket"),
        ("u1.local", 7125, "http://u1.local:7125", "ws://u1.local:7125/websocket"),
        ("fd00::10", 80, "http://[fd00::10]", "ws://[fd00::10]/websocket"),
        ("fd00::10", 7125, "http://[fd00::10]:7125", "ws://[fd00::10]:7125/websocket"),
    ],
)
def test_printer_urls(host, port, base, ws):
    client = SnapmakerClient(host, port)

    assert client.base_url == base
    assert client.ws_url == ws


async def test_serial_is_read_over_https_on_port_443(monkeypatch):
    urls = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        def get(self, url, **_kwargs):
            urls.append(url)
            response = MagicMock(status=404)
            context = MagicMock()
            context.__aenter__ = AsyncMock(return_value=response)
            context.__aexit__ = AsyncMock(return_value=False)
            return context

    monkeypatch.setattr("pysnapmaker.client.aiohttp.ClientSession", Session)

    await SnapmakerClient.async_read_serial("u1.local", 443)

    assert urls[0].startswith("https://u1.local/")
