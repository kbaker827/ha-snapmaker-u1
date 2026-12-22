"""The Moonraker WebSocket loop and file-list change handling.

The loop is driven against a real local WebSocket server: it must deliver
pushed status, survive junk messages, reconnect after a drop (counting it for
diagnostics) and back off while the printer stays unreachable.

File-list notifications are applied from their payload. Only a bulk change
triggers a full re-fetch, and never in response to the echo of our own
request: on Extended Firmware that echo turned into a busy loop (issue #28).
"""
import asyncio
import json
import logging
import time

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

import pysnapmaker.client as client_module
from pysnapmaker import SnapmakerClient
from pysnapmaker.client import FILE_LIST_ECHO_WINDOW, FILE_LIST_MIN_REFRESH_INTERVAL


async def _wait_for(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


class FakeMoonraker:
    """A WebSocket endpoint that answers the subscription and pushes messages.

    ``scripts`` holds one list of messages per connection; a connection whose
    script ends with None is closed by the "printer" after sending it.
    """

    def __init__(self, scripts):
        self.scripts = list(scripts)
        self.connections = 0
        self.server: TestServer | None = None

    async def websocket(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        script = self.scripts[min(self.connections, len(self.scripts) - 1)]
        self.connections += 1
        subscribe = json.loads((await ws.receive()).data)
        assert subscribe["method"] == "printer.objects.subscribe"
        await ws.send_str(
            json.dumps({"jsonrpc": "2.0", "id": subscribe["id"], "result": {"status": {}}})
        )
        for message in script:
            if message is None:
                await ws.close()
                return ws
            await ws.send_str(message if isinstance(message, str) else json.dumps(message))
        async for _msg in ws:  # stay open until the client leaves
            pass
        return ws

    async def http(self, _request):
        return web.json_response({"result": {}})

    async def __aenter__(self):
        app = web.Application()
        app.router.add_get("/websocket", self.websocket)
        app.router.add_route("*", "/{tail:.*}", self.http)
        self.server = TestServer(app, host="127.0.0.1")
        await self.server.start_server()
        return self

    async def __aexit__(self, *_exc):
        await self.server.close()


def _status(**objects):
    return {"jsonrpc": "2.0", "method": "notify_status_update", "params": [objects, 0.0]}


@pytest.fixture
async def session():
    async with aiohttp.ClientSession() as session:
        yield session


def _client(server, session):
    client = SnapmakerClient("127.0.0.1", server.server.port, session=session)
    client._reconnect_delay = 0.01
    client._max_reconnect_delay = 0.02
    return client


# --- WebSocket loop -----------------------------------------------------------------


async def test_pushed_status_reaches_the_callbacks(session):
    async with FakeMoonraker([[_status(heater_bed={"temperature": 60.5, "target": 60})]]) as fake:
        client = _client(fake, session)
        seen = []
        client.register_callback(lambda data: seen.append(data.heater_bed.temperature))

        await client.async_start()
        await _wait_for(lambda: 60.5 in seen)

        assert client.connected
        stats = client.connection_stats
        assert stats["websocket_connected"] is True
        assert stats["reconnect_count"] == 0
        assert stats["last_connected_at"] is not None
        await client.async_stop()

    assert not client.connected


async def test_junk_messages_do_not_break_the_connection(session):
    script = ["not json", {"jsonrpc": "2.0", "method": "notify_unknown"}, _status(heater_bed={"temperature": 42.0})]
    async with FakeMoonraker([script]) as fake:
        client = _client(fake, session)
        seen = []
        client.register_callback(lambda data: seen.append(data.heater_bed.temperature))

        await client.async_start()
        await _wait_for(lambda: 42.0 in seen)

        assert fake.connections == 1
        await client.async_stop()


async def test_a_message_that_fails_to_parse_is_logged_once(session, caplog):
    """A message the client can't handle used to be logged at debug only."""
    script = ["not json", "not json", _status(heater_bed={"temperature": 43.0})]
    async with FakeMoonraker([script]) as fake:
        client = _client(fake, session)
        seen = []
        client.register_callback(lambda data: seen.append(data.heater_bed.temperature))

        with caplog.at_level(logging.DEBUG, logger="pysnapmaker.client"):
            await client.async_start()
            await _wait_for(lambda: 43.0 in seen)
        await client.async_stop()

    records = [
        r for r in caplog.records if "handling a WebSocket message" in r.getMessage()
    ]
    assert [r.levelno for r in records] == [logging.WARNING, logging.DEBUG]
    assert records[0].exc_info is not None


async def test_a_dropped_connection_is_retried_and_counted(session):
    # First connection: the printer closes it; the second one stays up.
    async with FakeMoonraker([[None], [_status(heater_bed={"temperature": 70.0})]]) as fake:
        client = _client(fake, session)
        drops = []
        client.register_disconnect_callback(lambda: drops.append(True))
        seen = []
        client.register_callback(lambda data: seen.append(data.heater_bed.temperature))

        await client.async_start()
        await _wait_for(lambda: 70.0 in seen)

        assert fake.connections == 2
        assert drops == [True]  # entities are told once per drop
        stats = client.connection_stats
        assert stats["reconnect_count"] == 1
        assert stats["last_error"] == "closed by the printer"
        assert stats["connected_once"] is True
        await client.async_stop()


async def test_unreachable_printer_backs_off(monkeypatch, session):
    client = SnapmakerClient("127.0.0.1", 9, session=session)  # nothing listens
    delays = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay):
        delays.append(delay)
        if len(delays) >= 5:
            client._should_reconnect = False
        await real_sleep(0)

    monkeypatch.setattr(client_module.asyncio, "sleep", fake_sleep)
    client._should_reconnect = True

    await client._ws_loop()

    assert delays == [5, 10, 20, 40, 60]  # doubles up to the maximum
    stats = client.connection_stats
    assert stats["reconnect_count"] == 5
    assert stats["last_error"]
    assert stats["connected_once"] is False


async def test_stop_ends_the_loop(session):
    async with FakeMoonraker([[]]) as fake:
        client = _client(fake, session)
        await client.async_start()
        await _wait_for(lambda: client.connected)

        await client.async_stop()

        assert client._ws_task.done()
        assert not client.connected


# --- file-list changes (issue #28) ----------------------------------------------------


def _filelist(action, path="", root="gcodes", source=None):
    info = {"action": action, "item": {"path": path, "root": root}}
    if source:
        info["source_item"] = {"path": source, "root": "gcodes"}
    return {"jsonrpc": "2.0", "method": "notify_filelist_changed", "params": [info]}


@pytest.fixture
def offline_client():
    client = SnapmakerClient("192.0.2.10", 80)
    client._data.available_files = ["b.gcode", "a.gcode"]
    client.fetches = 0

    async def fetch():
        client.fetches += 1
        client._file_list_fetched_at = time.monotonic()

    client.fetch_file_list = fetch
    return client


async def test_new_file_goes_to_the_top(offline_client):
    seen = []
    offline_client.register_callback(lambda data: seen.append(list(data.available_files)))

    await offline_client._handle_ws_message(_filelist("create_file", "c.gcode"))

    assert offline_client.data.available_files == ["c.gcode", "b.gcode", "a.gcode"]
    assert seen == [["c.gcode", "b.gcode", "a.gcode"]]
    assert offline_client.fetches == 0  # applied from the payload


async def test_deleted_and_moved_files_are_applied(offline_client):
    await offline_client._handle_ws_message(_filelist("delete_file", "a.gcode"))
    await offline_client._handle_ws_message(
        _filelist("move_file", "done/b.gcode", source="b.gcode")
    )

    assert offline_client.data.available_files == ["done/b.gcode"]
    assert offline_client.fetches == 0


async def test_thumbnails_and_other_roots_are_ignored(offline_client):
    seen = []
    offline_client.register_callback(lambda data: seen.append(True))

    await offline_client._handle_ws_message(_filelist("create_file", ".thumbs/c.png"))
    await offline_client._handle_ws_message(_filelist("create_file", "x.gcode", root="config"))

    assert offline_client.data.available_files == ["b.gcode", "a.gcode"]
    assert seen == []


async def test_echo_of_our_own_fetch_does_not_refetch(offline_client):
    offline_client._file_list_fetched_at = time.monotonic()  # we just fetched

    for _ in range(20):  # a firmware that answers every request with this
        await offline_client._handle_ws_message(_filelist("root_update"))
    await asyncio.sleep(0)

    assert offline_client._file_list_refresh_task is None
    assert offline_client.fetches == 0


async def test_bulk_change_refetches_once_and_no_sooner_than_the_minimum(offline_client):
    # Outside the echo window, but well inside the minimum interval
    offline_client._file_list_fetched_at = time.monotonic() - (FILE_LIST_ECHO_WINDOW + 1)

    for _ in range(5):
        await offline_client._handle_ws_message(_filelist("root_update"))
    await asyncio.sleep(0)

    task = offline_client._file_list_refresh_task
    assert task is not None and not task.done()
    assert offline_client.fetches == 0  # waits out the rest of the interval
    assert FILE_LIST_MIN_REFRESH_INTERVAL > FILE_LIST_ECHO_WINDOW + 1
    await offline_client.async_stop()


async def test_bulk_change_echoed_after_the_refetch_is_not_a_loop(offline_client):
    # The fetch itself triggers another root_update, as on Extended Firmware
    async def fetch_and_echo():
        offline_client.fetches += 1
        offline_client._file_list_fetched_at = time.monotonic()
        await offline_client._handle_ws_message(_filelist("root_update"))

    offline_client.fetch_file_list = fetch_and_echo

    await offline_client._handle_ws_message(_filelist("root_update"))
    await offline_client._file_list_refresh_task
    await asyncio.sleep(0)

    assert offline_client.fetches == 1


# --- free storage follows file changes ------------------------------------------------


@pytest.fixture
def storage_client(offline_client, monkeypatch):
    monkeypatch.setattr(client_module, "STORAGE_REFRESH_DELAY", 0)
    offline_client.storage_reads = 0

    async def read_storage():
        offline_client.storage_reads += 1
        offline_client._data.host.storage_free = 1000 - offline_client.storage_reads

    offline_client._fetch_storage_space = read_storage
    return offline_client


async def test_upload_refreshes_free_storage_once_per_burst(storage_client):
    """Free Storage was only read at setup, on reconnect and after a print."""
    seen = []
    storage_client.register_callback(lambda data: seen.append(data.host.storage_free))

    # One upload: the G-code, its thumbnails and a deleted older copy
    for message in (
        _filelist("create_file", "c.gcode"),
        _filelist("create_file", ".thumbs/c-300x300.png"),
        _filelist("delete_file", "a.gcode"),
    ):
        await storage_client._handle_ws_message(message)
    await storage_client._storage_refresh_task

    assert storage_client.storage_reads == 1
    assert seen[-1] == 999


async def test_listing_echo_does_not_refresh_free_storage(storage_client):
    """root_update answers our own listing on Extended Firmware (issue #28)."""
    storage_client._file_list_fetched_at = time.monotonic()
    await storage_client._handle_ws_message(_filelist("root_update"))
    await storage_client._handle_ws_message(_filelist("create_dir", "new"))
    await asyncio.sleep(0)

    assert storage_client._storage_refresh_task is None
    assert storage_client.storage_reads == 0


async def test_unchanged_free_storage_does_not_notify(storage_client):
    async def same_storage():
        storage_client.storage_reads += 1

    storage_client._fetch_storage_space = same_storage
    seen = []
    storage_client.register_callback(lambda data: seen.append(True))

    await storage_client._handle_ws_message(_filelist("create_file", "x.png", root="timelapse"))
    await storage_client._storage_refresh_task

    assert storage_client.storage_reads == 1
    assert seen == []


async def test_stop_cancels_a_pending_storage_refresh(offline_client):
    await offline_client._handle_ws_message(_filelist("delete_file", "a.gcode"))
    task = offline_client._storage_refresh_task
    assert task is not None and not task.done()

    await offline_client.async_stop()

    assert task.cancelled()
