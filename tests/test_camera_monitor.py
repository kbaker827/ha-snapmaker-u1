"""Stock firmware camera: wake it, then return the frame it writes (issue #56).

The stock U1 firmware has no /webcam/ stream. After camera.start_monitor the
printer writes a fresh frame to /server/files/camera/monitor.jpg, so the
camera entity waits for a monitor.jpg newer than its request and returns it.
"""
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

pytest.importorskip("homeassistant")

from custom_components.snapmaker_u1 import camera as camera_module
from custom_components.snapmaker_u1.camera import SnapmakerCamera, _CameraFetchError
from custom_components.snapmaker_u1.pysnapmaker.const import CAMERA_MONITOR_PATH

FRAME = b"\xff\xd8fresh frame\xff\xd9"


class FakePrinter:
    """monitor.jpg that only changes once the camera has been woken."""

    def __init__(self, exists_before: bool = True, writes_frames: bool = True):
        self.exists = exists_before
        self.writes_frames = writes_frames
        self.version = 0

    def wake(self) -> None:
        if self.writes_frames:
            self.exists = True
            self.version += 1

    def app(self) -> web.Application:
        async def handler(request: web.Request) -> web.Response:
            if not self.exists:
                return web.Response(status=404)
            headers = {"Last-Modified": f"Wed, 02 Dec 2026 12:00:{self.version:02d} GMT"}
            if request.method == "HEAD":
                return web.Response(headers=headers, content_type="image/jpeg")
            return web.Response(body=FRAME, headers=headers, content_type="image/jpeg")

        app = web.Application()
        app.router.add_route("*", CAMERA_MONITOR_PATH, handler)
        return app


@pytest.fixture(autouse=True)
def fast_poll(monkeypatch):
    monkeypatch.setattr(camera_module, "MONITOR_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(camera_module, "MONITOR_WAIT", 0.3)


async def _run(printer: FakePrinter, start_monitor: AsyncMock) -> bytes:
    server = TestServer(printer.app(), host="127.0.0.1")
    await server.start_server()
    entity = SnapmakerCamera.__new__(SnapmakerCamera)
    entity._client = MagicMock(headers={}, start_camera_monitor=start_monitor)
    url = f"http://127.0.0.1:{server.port}{CAMERA_MONITOR_PATH}"
    try:
        async with aiohttp.ClientSession() as session:
            return await entity._fetch_monitor_frame(session, url)
    finally:
        await server.close()


async def test_returns_frame_written_after_wake():
    printer = FakePrinter()
    start_monitor = AsyncMock(side_effect=printer.wake)

    assert await _run(printer, start_monitor) == FRAME
    start_monitor.assert_awaited_once()


async def test_first_frame_when_monitor_jpg_did_not_exist_yet():
    printer = FakePrinter(exists_before=False)

    assert await _run(printer, AsyncMock(side_effect=printer.wake)) == FRAME


async def test_stale_frame_is_never_returned():
    printer = FakePrinter(writes_frames=False)

    with pytest.raises(_CameraFetchError, match="did not write"):
        await _run(printer, AsyncMock(side_effect=printer.wake))


async def test_websocket_down_is_a_fetch_error():
    printer = FakePrinter()

    with pytest.raises(_CameraFetchError, match="can't wake"):
        await _run(printer, AsyncMock(side_effect=ConnectionError("no ws")))


def test_monitor_is_last_fallback_for_internal_camera():
    entity = SnapmakerCamera.__new__(SnapmakerCamera)
    entity._client = MagicMock(
        base_url="http://192.0.2.10",
        camera_snapshot_url="http://192.0.2.10/webcam/snapshot.jpg",
        camera_stream_url="http://192.0.2.10/webcam/stream.mjpg",
    )
    entity._webcam = MagicMock(primary=True)
    entity._working_source = None

    candidates = entity._snapshot_candidates()

    assert candidates[-1] == ("monitor", f"http://192.0.2.10{CAMERA_MONITOR_PATH}")
