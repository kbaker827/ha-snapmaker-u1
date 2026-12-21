"""BIQU PopStatus / PopKnomi clients and preview thumbnail selection.

The clients are driven against a local WebSocket server that behaves like the
devices: it pushes its settings on connect and takes the same commands as
their web UI.
"""
import asyncio
import json
import time

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from pysnapmaker.popstatus import (
    POPSTATUS_PRINTER_CONNECTED,
    PopKnomiClient,
    PopStatusClient,
)
from pysnapmaker.thumbnails import pick_thumbnail


async def _wait_for(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


class FakePop:
    """A PopStatus-like device at ws://host/ws."""

    def __init__(self, hello, close_after_hello=False):
        self.hello = hello
        self.close_after_hello = close_after_hello
        self.received = []
        self.connections = 0
        self.server = None

    async def ws(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.connections += 1
        await ws.send_str(json.dumps(self.hello))
        if self.close_after_hello and self.connections == 1:
            await ws.close()
            return ws
        async for msg in ws:
            self.received.append(json.loads(msg.data))
        return ws

    @property
    def host(self):
        return f"127.0.0.1:{self.server.port}"

    async def __aenter__(self):
        app = web.Application()
        app.router.add_get("/ws", self.ws)
        self.server = TestServer(app, host="127.0.0.1")
        await self.server.start_server()
        return self

    async def __aexit__(self, *_exc):
        await self.server.close()


POPSTATUS_HELLO = {
    "rgb_mode": {"light_on_off": True, "rgb_light_mode": 0, "simple_mode": {"bg": 40}},
    "printer": {"state": POPSTATUS_PRINTER_CONNECTED, "host": "192.0.2.10"},
}


@pytest.fixture
async def session():
    async with aiohttp.ClientSession() as session:
        yield session


# --- PopStatus -----------------------------------------------------------------------


async def test_popstatus_mirrors_settings_and_sends_commands(session):
    async with FakePop(POPSTATUS_HELLO) as fake:
        client = PopStatusClient(f"http://{fake.host}/", session)
        changes = []
        remove = client.register_callback(lambda: changes.append(True))
        client.start()
        await _wait_for(lambda: client.data.brightness == 40)

        assert client.data.connected
        assert client.data.light_on is True
        assert client.data.light_mode == 0
        assert client.data.printer_linked
        assert client.data.printer_host == "192.0.2.10"
        assert changes

        await client.set_light(False)
        await client.set_brightness(150)  # clamped
        await client.set_light_mode(1)
        await _wait_for(lambda: len(fake.received) == 3)

        assert fake.received == [
            {"rgb_switch": {"total_switch": 0}},
            {"rgb_mode": {"simple_mode": {"bg": 100}}},
            {"rgb_switch": {"current_light_mode": 1}},
        ]
        assert (client.data.light_on, client.data.brightness, client.data.light_mode) == (
            False,
            100,
            1,
        )
        remove()
        count = len(changes)
        await client.set_light(True)
        assert len(changes) == count  # removed callback isn't called
        await client.stop()


async def test_unknown_light_mode_is_refused(session):
    client = PopStatusClient("192.0.2.50", session)

    with pytest.raises(ValueError):
        await client.set_light_mode(7)


async def test_commands_while_disconnected_raise_connection_error(session):
    client = PopStatusClient("192.0.2.50", session)

    with pytest.raises(ConnectionError):
        await client.set_light(True)


def test_urls_accept_a_typed_scheme():
    client = PopStatusClient(" ws://192.0.2.50/ ", None)

    assert client.bare_host == "192.0.2.50"
    assert client.ws_url == "ws://192.0.2.50/ws"
    assert client.web_url == "http://192.0.2.50"


def test_messages_from_the_other_light_switch_section():
    client = PopStatusClient("192.0.2.50", None)

    client._handle({"rgb_switch": {"total_switch": 0, "current_light_mode": 1}})
    client._handle({"unrelated": 1, "rgb_mode": "junk", "printer": {"state": 1}})

    assert client.data.light_on is False
    assert client.data.light_mode == 1
    assert client.data.printer_state == 1
    assert not client.data.printer_linked


async def test_a_drop_reconnects_without_going_unavailable(session):
    async with FakePop(POPSTATUS_HELLO, close_after_hello=True) as fake:
        client = PopStatusClient(fake.host, session, reconnect_delay=0.01)
        offline = []
        client.register_callback(lambda: offline.append(client.data.connected))
        client.start()

        await _wait_for(lambda: fake.connections >= 2)
        await _wait_for(lambda: client._ws is not None)

        # Still "connected" through the grace period, so entities don't flap
        assert client.data.connected
        assert False not in offline
        await client.stop()


async def test_goes_offline_after_the_grace_period(session):
    client = PopStatusClient("192.0.2.50", session)
    client.data.connected = True
    changes = []
    client.register_callback(lambda: changes.append(client.data.connected))

    client._go_offline()

    assert client.data.connected is False
    assert changes == [False]


async def test_test_connection(session):
    async with FakePop(POPSTATUS_HELLO) as fake:
        assert await PopStatusClient.test_connection(fake.host, session)
    assert not await PopStatusClient.test_connection("127.0.0.1:9", session, timeout=2)


# --- PopKnomi ------------------------------------------------------------------------


async def test_popknomi_reads_and_sets_its_display_settings(session):
    hello = {
        "themeSettings": {"theme_print_progress": 1, "theme_error_mode": 2, "screen_off_mode": 0},
        "printer": {"state": POPSTATUS_PRINTER_CONNECTED},
    }
    async with FakePop(hello) as fake:
        client = PopKnomiClient(fake.host, session)
        client.start()
        await _wait_for(lambda: client.data.print_progress == 1)

        assert (client.data.error_display, client.data.screen_off) == (2, 0)
        assert client.data.printer_linked

        await client.set_print_progress(3)
        await client.set_error_display(0)
        await client.set_screen_off(2)
        await _wait_for(lambda: len(fake.received) == 3)

        # Screen-off is reported as screen_off_mode but set as theme_screen_off_mode
        assert fake.received == [
            {"themeSettings": {"theme_print_progress": 3}},
            {"themeSettings": {"theme_error_mode": 0}},
            {"themeSettings": {"theme_screen_off_mode": 2}},
        ]
        with pytest.raises(ValueError):
            await client.set_screen_off(9)
        await client.stop()


# --- thumbnails ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gcode", "thumbnails", "expected"),
    [
        (
            "cube.gcode",
            [
                {"width": 32, "height": 32, "relative_path": ".thumbs/cube-32x32.png"},
                {"width": 300, "height": 300, "relative_path": ".thumbs/cube-300x300.png"},
            ],
            ".thumbs/cube-300x300.png",
        ),
        # Relative to the G-code file's own folder
        (
            "/parts/cube.gcode",
            [{"width": 300, "height": 300, "relative_path": ".thumbs/cube.png"}],
            "parts/.thumbs/cube.png",
        ),
        # Bad sizes count as zero; the usable one still wins
        (
            "cube.gcode",
            [
                {"width": "big", "height": None, "relative_path": "a.png"},
                {"width": 2, "height": 2, "relative_path": "b.png"},
            ],
            "b.png",
        ),
        # Escaping the gcodes root is refused
        ("cube.gcode", [{"width": 1, "height": 1, "relative_path": "../../etc/x.png"}], None),
        ("cube.gcode", [{"width": 1, "height": 1, "relative_path": "."}], None),
        # Nothing usable
        ("cube.gcode", [{"width": 1, "height": 1}], None),
        ("cube.gcode", [{"relative_path": ""}, "junk"], None),
        ("cube.gcode", None, None),
        ("", [{"relative_path": "a.png"}], None),
    ],
)
def test_pick_thumbnail(gcode, thumbnails, expected):
    assert pick_thumbnail(gcode, thumbnails) == expected
