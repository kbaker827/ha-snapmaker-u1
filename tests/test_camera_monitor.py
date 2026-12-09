"""Stock firmware camera: wake it, then return the frames it writes (issue #56).

The stock U1 firmware has no /webcam/ stream. After camera.start_monitor the
printer rewrites /server/files/camera/monitor.jpg about 5 times a second for a
few minutes. While it does, the camera entity serves the current frame at once
and only wakes it now and then; otherwise it wakes it and waits for a frame
newer than its request.
"""
import asyncio
from email.utils import formatdate
import logging
import math
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

pytest.importorskip("homeassistant")

from custom_components.snapmaker_u1 import camera as camera_module
from custom_components.snapmaker_u1.camera import (
    MONITOR_STREAM_INTERVAL,
    SnapmakerCamera,
    _CameraFetchError,
)
from custom_components.snapmaker_u1.pysnapmaker.const import CAMERA_MONITOR_PATH

OLD = "Wed, 02 Dec 2026 12:00:00 GMT"


def frame(n: int) -> bytes:
    return b"\xff\xd8frame %d\xff\xd9" % n


class FakePrinter:
    """monitor.jpg: written just now while awake, old and unchanged while asleep."""

    def __init__(
        self, exists_before: bool = True, writes_frames: bool = True, awake: bool = False
    ):
        self.exists = exists_before
        self.writes_frames = writes_frames
        self.awake = awake
        self.version = 0
        # Reads that catch the file half written: "short" (cut off before
        # Content-Length) or "no_eoi" (no JPEG end marker), one per request
        self.torn: list[str] = []

    def wake(self) -> None:
        if self.writes_frames:
            self.exists = True
            self.awake = True

    def app(self) -> web.Application:
        async def handler(request: web.Request) -> web.Response:
            if not self.exists:
                return web.Response(status=404)
            if self.awake:
                self.version += 1  # a new frame every time it is read
                modified = formatdate(usegmt=True)
            else:
                modified = OLD
            if self.torn:
                return await self._torn(request, self.torn.pop(0), modified)
            return web.Response(
                body=frame(self.version),
                headers={"Last-Modified": modified},
                content_type="image/jpeg",
            )

        app = web.Application()
        app.router.add_get(CAMERA_MONITOR_PATH, handler)
        return app

    async def _torn(self, request: web.Request, how: str, modified: str):
        body = frame(self.version)[:-4]  # a frame without its last bytes
        if how == "no_eoi":
            return web.Response(
                body=body, headers={"Last-Modified": modified}, content_type="image/jpeg"
            )
        resp = web.StreamResponse(headers={"Last-Modified": modified})
        resp.content_type = "image/jpeg"
        resp.content_length = len(body) + 89
        await resp.prepare(request)
        await resp.write(body)
        request.transport.close()
        return resp


@pytest.fixture(autouse=True)
def fast_poll(monkeypatch):
    monkeypatch.setattr(camera_module, "MONITOR_POLL_INTERVAL", 0.01)
    monkeypatch.setattr(camera_module, "MONITOR_WAIT", 0.3)


def _entity(start_monitor: AsyncMock) -> SnapmakerCamera:
    entity = SnapmakerCamera.__new__(SnapmakerCamera)
    entity._client = MagicMock(headers={}, start_camera_monitor=start_monitor)
    entity._monitor_woken = -math.inf
    return entity


async def _run(printer: FakePrinter, start_monitor: AsyncMock, times: int = 1) -> list[bytes]:
    server = TestServer(printer.app(), host="127.0.0.1")
    await server.start_server()
    entity = _entity(start_monitor)
    url = f"http://127.0.0.1:{server.port}{CAMERA_MONITOR_PATH}"
    try:
        async with aiohttp.ClientSession() as session:
            return [await entity._fetch_monitor_frame(session, url) for _ in range(times)]
    finally:
        await server.close()


async def test_returns_frame_written_after_wake():
    printer = FakePrinter()
    start_monitor = AsyncMock(side_effect=printer.wake)

    assert await _run(printer, start_monitor) == [frame(1)]
    start_monitor.assert_awaited_once()


async def test_first_frame_when_monitor_jpg_did_not_exist_yet():
    printer = FakePrinter(exists_before=False)

    assert await _run(printer, AsyncMock(side_effect=printer.wake)) == [frame(1)]


async def test_stale_frame_is_never_returned():
    printer = FakePrinter(writes_frames=False)

    with pytest.raises(_CameraFetchError, match="did not write"):
        await _run(printer, AsyncMock(side_effect=printer.wake))


async def test_websocket_down_is_a_fetch_error():
    printer = FakePrinter()

    with pytest.raises(_CameraFetchError, match="can't wake"):
        await _run(printer, AsyncMock(side_effect=ConnectionError("no ws")))


async def test_awake_camera_frames_are_served_at_once():
    """No wait for a new frame; woken once to keep it awake, not per frame."""
    printer = FakePrinter(awake=True)
    start_monitor = AsyncMock(side_effect=printer.wake)

    assert await _run(printer, start_monitor, times=3) == [frame(1), frame(2), frame(3)]
    start_monitor.assert_awaited_once()


async def test_awake_camera_is_woken_again_after_keepalive(monkeypatch):
    monkeypatch.setattr(camera_module, "MONITOR_KEEPALIVE", 0)
    printer = FakePrinter(awake=True)
    start_monitor = AsyncMock(side_effect=printer.wake)

    await _run(printer, start_monitor, times=3)

    assert start_monitor.await_count == 3


async def test_failed_keepalive_still_returns_the_frame():
    printer = FakePrinter(awake=True)

    frames = await _run(printer, AsyncMock(side_effect=ConnectionError("no ws")))

    assert frames == [frame(1)]


def test_frame_age_without_headers_is_not_fresh():
    assert camera_module._frame_age({}) == math.inf
    assert camera_module._frame_age({"Date": "nonsense", "Last-Modified": OLD}) == math.inf


@pytest.mark.parametrize(
    ("source", "interval"),
    [
        (("monitor", "http://192.0.2.10/server/files/camera/monitor.jpg"), MONITOR_STREAM_INTERVAL),
        (("snapshot", "http://192.0.2.10/webcam/snapshot.jpg"), 2.0),
    ],
)
async def test_live_view_from_stills_runs_as_fast_as_monitor_jpg(
    source, interval, monkeypatch
):
    still_stream = AsyncMock(return_value="stream")
    monkeypatch.setattr(camera_module, "async_get_still_stream", still_stream)
    entity = SnapmakerCamera.__new__(SnapmakerCamera)
    entity.content_type = "image/jpeg"
    entity._working_source = source

    assert await entity._stills_stream(MagicMock()) == "stream"
    assert still_stream.await_args.args[3] == interval


async def test_live_view_finds_the_source_first(monkeypatch):
    entity = SnapmakerCamera.__new__(SnapmakerCamera)
    entity.content_type = "image/jpeg"
    entity._working_source = None
    source = ("monitor", "http://192.0.2.10/server/files/camera/monitor.jpg")

    async def first_image():
        entity._working_source = source
        return frame(1)

    entity.async_camera_image = AsyncMock(side_effect=first_image)
    still_stream = AsyncMock(return_value="stream")
    monkeypatch.setattr(camera_module, "async_get_still_stream", still_stream)

    await entity._stills_stream(MagicMock())

    entity.async_camera_image.assert_awaited_once()
    assert still_stream.await_args.args[3] == MONITOR_STREAM_INTERVAL


# Issue #66: the printer rewrites monitor.jpg in place, so a read can catch it
# half written. That must not count as the camera failing.


@pytest.mark.parametrize("how", ["short", "no_eoi"])
async def test_half_written_frame_is_read_again(how):
    printer = FakePrinter(awake=True)
    printer.torn = [how, how]

    frames = await _run(printer, AsyncMock(side_effect=printer.wake))

    assert frames == [frame(3)]


async def test_frame_cut_short_every_time_is_an_error():
    printer = FakePrinter(awake=True)
    printer.torn = ["short"] * 10

    with pytest.raises(_CameraFetchError):
        await _run(printer, AsyncMock(side_effect=printer.wake))


async def test_jpeg_without_end_marker_every_time_is_still_served():
    """Don't lose a camera whose JPEGs just end differently."""
    printer = FakePrinter(awake=True)
    printer.torn = ["no_eoi"] * 10

    frames = await _run(printer, AsyncMock(side_effect=printer.wake))

    assert frames == [frame(4)[:-4]]


def _stream_entity(monkeypatch, image, available=True) -> SnapmakerCamera:
    monkeypatch.setattr(SnapmakerCamera, "available", property(lambda self: available))
    entity = SnapmakerCamera.__new__(SnapmakerCamera)
    entity._client = MagicMock()
    entity._last_image = frame(1)
    entity.async_camera_image = AsyncMock(return_value=image)
    return entity


async def test_live_view_repeats_last_frame_when_one_fails(monkeypatch):
    """HA ends a stills live view at the first missing frame (a frozen picture)."""
    assert await _stream_entity(monkeypatch, None)._stream_image() == frame(1)
    assert await _stream_entity(monkeypatch, frame(2))._stream_image() == frame(2)


async def test_live_view_ends_when_printer_goes_offline(monkeypatch):
    entity = _stream_entity(monkeypatch, None, available=False)
    assert await entity._stream_image() is None


async def test_camera_image_remembers_last_frame():
    entity = SnapmakerCamera.__new__(SnapmakerCamera)
    entity._client = MagicMock()
    entity._image_lock = asyncio.Lock()
    entity._retry_after = 0.0
    entity._last_image = None
    entity._camera_image = AsyncMock(return_value=frame(5))
    entity.coordinator = MagicMock(last_update_success=True)

    assert await entity.async_camera_image() == frame(5)
    assert entity._last_image == frame(5)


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


async def test_half_written_frame_log_gives_the_size_not_the_bytes(caplog):
    """The debug line for a frame without its end marker used to print the
    whole partial frame, ~100 KB per line on a real printer (issue #66)."""
    printer = FakePrinter(awake=True)
    printer.torn = ["no_eoi"]
    caplog.set_level(logging.DEBUG, logger=camera_module.__name__)

    await _run(printer, AsyncMock(side_effect=printer.wake))

    lines = [r.getMessage() for r in caplog.records if "Half-written" in r.getMessage()]
    assert lines
    for line in lines:
        assert "frame" not in line
        assert "bytes" in line
