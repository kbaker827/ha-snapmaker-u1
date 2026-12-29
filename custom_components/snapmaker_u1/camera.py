"""Camera platform for the Snapmaker U1 integration (MJPEG / RTSP webcams)."""
from __future__ import annotations

import asyncio
from email.utils import parsedate_to_datetime
import logging
import math
import re
import time
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web
from homeassistant.components.camera import (
    Camera,
    CameraEntityFeature,
    async_get_still_stream,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import (
    async_aiohttp_proxy_stream,
    async_get_clientsession,
)
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, unique_id_prefix
from .pysnapmaker.const import (
    CAMERA_MONITOR_PATH,
    CAMERA_SNAPSHOT_PATH,
    CAMERA_STREAM_PATH,
)
from .pysnapmaker.models import Webcam
from .pysnapmaker.redact import redact_url, redact_urls
from .coordinator import SnapmakerDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

CAMERA_CONNECT_TIMEOUT = 5
CAMERA_READ_TIMEOUT = 10
# Refresh the still image every 2 seconds when the camera card is open
CAMERA_FRAME_INTERVAL = 2.0
# Upper bound on bytes read from an MJPEG stream while looking for one frame
MJPEG_MAX_FRAME_SEARCH = 5 * 1024 * 1024

JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"

# Stock firmware camera (monitor.jpg). Once woken, a U1 rewrites monitor.jpg
# about 5 times a second (whatever start_monitor's "interval" is) for a few
# minutes.
# Give up if no new frame this long after a wake, and look for it this often
MONITOR_WAIT = 5.0
MONITOR_POLL_INTERVAL = 0.1
# A frame the printer wrote this many seconds ago or less (by its own clock)
# means the camera is awake: serve it without waking and waiting
MONITOR_FRESH = 2
# While frames are being read, wake the camera again this often to keep it awake
MONITOR_KEEPALIVE = 60.0
# Live view: look for a new frame this often, so all ~5 a second get through
MONITOR_STREAM_INTERVAL = 0.1
# The printer rewrites monitor.jpg in place, so a read can catch it half
# written (cut short, or ending before the JPEG end marker). Read it again
# this many times, MONITOR_POLL_INTERVAL apart, before giving up (issue #66).
MONITOR_PARTIAL_RETRIES = 3
# After every source failed, don't try again for this long (seconds): the
# card asks for a frame every 2 s, and each attempt walks all the sources.
FAILURE_BACKOFF = 30.0


class _CameraFetchError(Exception):
    """Raised when a webcam URL does not return a usable image."""


class _PartialFrameError(_CameraFetchError):
    """monitor.jpg was read while the printer was still writing it.

    ``frame`` is the read, if it was whole apart from the end marker. It is
    kept out of the exception's args so logging the error doesn't print the
    image (issue #66).
    """

    def __init__(
        self, message: str, frame: tuple[bytes | None, bool] | None = None
    ) -> None:
        super().__init__(message)
        self.frame = frame


def _is_complete_jpeg(body: bytes) -> bool:
    """Whether a JPEG ends with its end-of-image marker (padding allowed)."""
    return body.rstrip(b"\x00\r\n").endswith(JPEG_EOI)


def _looks_like_image(content_type: str, body: bytes) -> bool:
    return content_type.startswith("image/") or body.startswith(JPEG_SOI)


def _frame_age(headers) -> float:
    """Seconds since the printer wrote the file, by the printer's own clock."""
    try:
        date = parsedate_to_datetime(headers[aiohttp.hdrs.DATE])
        modified = parsedate_to_datetime(headers[aiohttp.hdrs.LAST_MODIFIED])
    except (KeyError, TypeError, ValueError):
        return math.inf
    return (date - modified).total_seconds()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up a camera entity for each of the printer's cameras."""
    coordinator: SnapmakerDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    webcams = coordinator.client.webcams if coordinator.client else []
    if not webcams:
        webcams = [Webcam("Webcam", "", "", primary=True)]
    async_add_entities(SnapmakerCamera(hass, coordinator, cam) for cam in webcams)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "camera"


class SnapmakerCamera(CoordinatorEntity[SnapmakerDataUpdateCoordinator], Camera):
    """Snapshot-based camera entity for the Snapmaker U1 webcam.

    Uses ``async_camera_image`` to fetch JPEG stills from the webcam
    discovered through Moonraker, falling back to common U1 camera paths and
    to grabbing a frame from the MJPEG stream.  The live view proxies the
    MJPEG stream directly.

    When the Extended Firmware's RTSP server is on, ``stream_source`` returns
    the RTSP URL, so Home Assistant can play (and record) the H.264 stream
    instead. Without it there is no ``stream_source``, so Home Assistant
    doesn't try HLS transcoding of the MJPEG stream.
    """

    _attr_has_entity_name = True
    _attr_frame_interval = CAMERA_FRAME_INTERVAL

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: SnapmakerDataUpdateCoordinator,
        webcam: Webcam,
    ) -> None:
        # Follow the coordinator's availability (offline printer -> unavailable)
        CoordinatorEntity.__init__(self, coordinator)
        Camera.__init__(self)
        self._coordinator = coordinator
        self._hass = hass
        id_prefix = unique_id_prefix(coordinator.entry)
        self._webcam = webcam
        if webcam.primary:
            # Unchanged ID/name for the internal camera
            self._attr_unique_id = f"{id_prefix}webcam"
            self._attr_name = "Webcam"
        else:
            self._attr_unique_id = f"{id_prefix}webcam_{_slug(webcam.name)}"
            self._attr_name = f"Webcam {webcam.name}"
        self._attr_supported_features = (
            CameraEntityFeature.STREAM if webcam.rtsp_url else CameraEntityFeature(0)
        )
        self._client = coordinator.client
        # (kind, url) of the source that last returned an image
        self._working_source: tuple[str, str] | None = None
        self._warned_unavailable = False
        # time.monotonic() of the last camera.start_monitor (stock firmware)
        self._monitor_woken = -math.inf
        # One image request at a time; skip tries until this time after all
        # sources failed
        self._image_lock = asyncio.Lock()
        self._retry_after = 0.0
        # Last image returned, kept so a live view outlasts a failed frame
        self._last_image: bytes | None = None

    @property
    def device_info(self) -> DeviceInfo:
        return self._coordinator.device_info

    @property
    def is_streaming(self) -> bool:
        return bool(self.available and self._coordinator.data and self._coordinator.data.is_ready)

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        if self._client is None:
            return {}
        # Every user can read state attributes and the recorder stores them:
        # strip the credentials some webcam URLs carry
        attrs = {
            "snapshot_url": redact_url(self._snapshot_url),
            "stream_url": redact_url(self._stream_url),
        }
        if self._webcam.rtsp_url:
            attrs["rtsp_url"] = redact_url(self._webcam.rtsp_url)
        return attrs

    @property
    def _snapshot_url(self) -> str:
        """Snapshot URL; for a second camera only its own ("" if none)."""
        if self._webcam.primary:
            return self._client.camera_snapshot_url
        return self._webcam.snapshot_url

    @property
    def _stream_url(self) -> str:
        """MJPEG stream URL; for a second camera only its own ("" if none,
        e.g. mjpegstreamer-adaptive mode, which only has a snapshot URL)."""
        if self._webcam.primary:
            return self._client.camera_stream_url
        return self._webcam.stream_url

    async def stream_source(self) -> str | None:
        """RTSP stream (Extended Firmware), so HA can play/record H.264."""
        if not self.available:
            return None
        return self._webcam.rtsp_url

    def _snapshot_candidates(self) -> list[tuple[str, str]]:
        """Ordered (kind, url) pairs to try when fetching a still image."""
        client = self._client
        base = client.base_url
        if self._webcam.primary:
            candidates = [
                ("snapshot", self._snapshot_url),
                ("snapshot", f"{base}{CAMERA_SNAPSHOT_PATH}"),
                ("snapshot", f"{base}/webcam/?action=snapshot"),
                ("stream", self._stream_url),
                ("stream", f"{base}{CAMERA_STREAM_PATH}"),
                ("stream", f"{base}/webcam/?action=stream"),
                # Stock firmware without /webcam/, see _fetch_monitor_frame
                ("monitor", f"{base}{CAMERA_MONITOR_PATH}"),
            ]
        else:  # e.g. a USB camera at /webcam2/: only its own URLs
            candidates = [
                (kind, url)
                for kind, url in (("snapshot", self._snapshot_url), ("stream", self._stream_url))
                if url
            ]
        # Try whatever worked last time first, then the rest in order.
        if self._working_source in candidates:
            candidates.insert(0, self._working_source)
        seen: set[tuple[str, str]] = set()
        return [c for c in candidates if not (c in seen or seen.add(c))]

    def _headers_for(self, url: str) -> dict[str, str]:
        """The API key goes only to the printer, not to another host a
        webcam entry might point at."""
        try:
            host = urlsplit(url).hostname
        except ValueError:
            return {}
        printer = (self._client.host or "").strip("[]").lower()
        return self._client.headers if host and host == printer else {}

    async def _fetch_snapshot(self, session: aiohttp.ClientSession, url: str) -> bytes:
        async with session.get(
            url,
            headers=self._headers_for(url),
            timeout=aiohttp.ClientTimeout(
                connect=CAMERA_CONNECT_TIMEOUT, total=CAMERA_READ_TIMEOUT
            ),
        ) as resp:
            if resp.status != 200:
                raise _CameraFetchError(f"HTTP {resp.status}")
            body = await resp.read()
            if not _looks_like_image(resp.content_type, body):
                raise _CameraFetchError(
                    f"not an image (content-type {resp.content_type!r})"
                )
            return body

    async def _fetch_stream_frame(
        self, session: aiohttp.ClientSession, url: str
    ) -> bytes:
        """Grab the first complete JPEG frame from an MJPEG stream.

        Reading the live stream also wakes cameras whose snapshot endpoint
        stops updating (or errors) while nothing is watching the stream.
        """
        async with session.get(
            url,
            headers=self._headers_for(url),
            timeout=aiohttp.ClientTimeout(
                connect=CAMERA_CONNECT_TIMEOUT, total=CAMERA_READ_TIMEOUT
            ),
        ) as resp:
            if resp.status != 200:
                raise _CameraFetchError(f"HTTP {resp.status}")
            buffer = b""
            async for chunk in resp.content.iter_chunked(65536):
                buffer += chunk
                start = buffer.find(JPEG_SOI)
                if start != -1:
                    end = buffer.find(JPEG_EOI, start + 2)
                    if end != -1:
                        return buffer[start : end + 2]
                    buffer = buffer[start:]
                if len(buffer) > MJPEG_MAX_FRAME_SEARCH:
                    break
            raise _CameraFetchError("no JPEG frame found in stream")

    async def _get_monitor(
        self, session: aiohttp.ClientSession, url: str
    ) -> tuple[bytes | None, bool]:
        """monitor.jpg and whether the camera is writing it right now.

        (None, False) if there is no monitor.jpg yet. A frame caught half
        written is read again, see MONITOR_PARTIAL_RETRIES.
        """
        for attempt in range(MONITOR_PARTIAL_RETRIES + 1):
            if attempt:
                await asyncio.sleep(MONITOR_POLL_INTERVAL)
            try:
                return await self._read_monitor(session, url)
            except _PartialFrameError as exc:
                partial = exc
                _LOGGER.debug("Half-written monitor.jpg, reading it again: %s", exc)
        if partial.frame is not None:
            # Every read lacked the end marker but was otherwise whole: this
            # camera's JPEGs may just end differently, so use the last one
            return partial.frame
        raise partial

    async def _read_monitor(
        self, session: aiohttp.ClientSession, url: str
    ) -> tuple[bytes | None, bool]:
        async with session.get(
            url,
            headers=self._headers_for(url),
            timeout=aiohttp.ClientTimeout(
                connect=CAMERA_CONNECT_TIMEOUT, total=CAMERA_READ_TIMEOUT
            ),
        ) as resp:
            if resp.status != 200:
                return None, False
            try:
                body = await resp.read()
            except aiohttp.ClientPayloadError as exc:
                # Shorter than Content-Length: the file shrank mid-read
                raise _PartialFrameError(str(exc)) from exc
            if not _looks_like_image(resp.content_type, body):
                raise _CameraFetchError(
                    f"not an image (content-type {resp.content_type!r})"
                )
            result = (body, _frame_age(resp.headers) <= MONITOR_FRESH)
            if not _is_complete_jpeg(body):
                raise _PartialFrameError(
                    f"no JPEG end marker ({len(body)} bytes)", result
                )
            return result

    async def _wake_monitor(self) -> None:
        try:
            await self._client.start_camera_monitor()
        except (ConnectionError, aiohttp.ClientError) as exc:
            raise _CameraFetchError(f"can't wake the camera: {exc}") from exc
        self._monitor_woken = time.monotonic()

    async def _fetch_monitor_frame(
        self, session: aiohttp.ClientSession, url: str
    ) -> bytes:
        """Return a current frame of the stock firmware camera.

        The stock U1 firmware has no /webcam/ stream. Like the Snapmaker app,
        send camera.start_monitor over the WebSocket; the printer then rewrites
        monitor.jpg about 5 times a second for a few minutes. While it does,
        the frame is returned at once and the camera is woken again only every
        MONITOR_KEEPALIVE seconds. Otherwise wake it and return the first frame
        written after that, so a stale one is never shown.
        """
        before, fresh = await self._get_monitor(session, url)
        if fresh:
            if time.monotonic() - self._monitor_woken >= MONITOR_KEEPALIVE:
                try:
                    await self._wake_monitor()
                except _CameraFetchError as exc:
                    _LOGGER.debug("Could not keep the camera awake: %s", exc)
            return before
        await self._wake_monitor()
        deadline = time.monotonic() + MONITOR_WAIT
        while time.monotonic() < deadline:
            await asyncio.sleep(MONITOR_POLL_INTERVAL)
            frame, _ = await self._get_monitor(session, url)
            if frame is not None and frame != before:
                return frame
        raise _CameraFetchError("the camera did not write a new monitor.jpg")

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        """Return a single JPEG image from the webcam."""
        if not self.available or self._client is None:
            return None
        if time.monotonic() < self._retry_after:
            return None
        async with self._image_lock:
            if time.monotonic() < self._retry_after:
                return None  # a request that just waited for the lock failed
            image = await self._camera_image()
        if image is None:
            self._retry_after = time.monotonic() + FAILURE_BACKOFF
        else:
            self._last_image = image
        return image

    async def _stream_image(self) -> bytes | None:
        """A frame for the live view built from stills.

        Home Assistant ends that view at the first frame it can't get, which
        leaves the browser showing a frozen picture until the page is
        reloaded (issue #66). So while the printer is online, repeat the last
        frame instead; the view picks up new frames as soon as the camera
        returns them again.
        """
        image = await self.async_camera_image()
        if image is not None:
            return image
        if not self.available or self._client is None:
            return None
        return self._last_image

    async def _camera_image(self) -> bytes | None:
        """Try each source in turn; the first image wins."""
        session = async_get_clientsession(self._hass)
        errors: list[str] = []
        for source in self._snapshot_candidates():
            kind, url = source
            try:
                if kind == "snapshot":
                    image = await self._fetch_snapshot(session, url)
                elif kind == "monitor":
                    image = await self._fetch_monitor_frame(session, url)
                else:
                    image = await self._fetch_stream_frame(session, url)
            except (_CameraFetchError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
                errors.append(
                    redact_urls(f"{url}: {str(exc) or type(exc).__name__}")
                )
                continue
            if source != self._working_source:
                _LOGGER.info("Snapmaker U1 webcam image source: %s", redact_url(url))
                self._working_source = source
            self._warned_unavailable = False
            return image

        if not self._warned_unavailable:
            _LOGGER.warning(
                "Could not get an image from the Snapmaker U1 webcam. Make sure "
                "the printer exposes its camera over HTTP (open "
                "http://%s/webcam/ in a browser) or, on stock firmware, that "
                "Home Assistant is connected to the printer. Tried: %s",
                self._client.host,
                "; ".join(errors),
            )
            self._warned_unavailable = True
        else:
            _LOGGER.debug("Webcam image unavailable. Tried: %s", "; ".join(errors))
        self._working_source = None
        return None

    async def handle_async_mjpeg_stream(
        self, request: web.Request
    ) -> web.StreamResponse | None:
        """Proxy the printer's MJPEG stream for a smooth live view.

        Falls back to Home Assistant's default behaviour (a stream built from
        repeated snapshots) when no multipart MJPEG stream is available.
        """
        if not self.available or self._client is None:
            raise web.HTTPServiceUnavailable(reason="Printer is offline")
        session = async_get_clientsession(self._hass)
        stream_url = self._stream_url
        if not stream_url:
            # No MJPEG stream for this camera: stream its snapshots instead
            return await self._stills_stream(request)
        try:
            resp = await session.get(
                stream_url,
                headers=self._headers_for(stream_url),
                timeout=aiohttp.ClientTimeout(
                    total=None, sock_connect=CAMERA_CONNECT_TIMEOUT
                ),
            )
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            _LOGGER.debug(
                "MJPEG stream %s unavailable: %s",
                redact_url(stream_url),
                redact_urls(str(exc)),
            )
            return await self._stills_stream(request)
        try:
            content_type = resp.headers.get(aiohttp.hdrs.CONTENT_TYPE, "")
            if resp.status != 200 or not content_type.startswith("multipart/"):
                _LOGGER.debug(
                    "MJPEG stream %s returned HTTP %d (%s); using snapshots",
                    redact_url(stream_url),
                    resp.status,
                    content_type,
                )
                return await self._stills_stream(request)
            return await async_aiohttp_proxy_stream(
                self._hass, request, resp.content, content_type
            )
        finally:
            resp.release()

    async def _stills_stream(self, request: web.Request) -> web.StreamResponse:
        """Live view built from still images, when there is no MJPEG stream.

        On stock firmware (monitor.jpg) look for a new frame every
        MONITOR_STREAM_INTERVAL, so the view runs at the ~5 frames a second
        the printer writes; other sources keep the usual frame interval.
        """
        if self._working_source is None:
            await self.async_camera_image()  # find out which source works
        source = self._working_source
        monitor = source is not None and source[0] == "monitor"
        return await async_get_still_stream(
            request,
            self._stream_image,
            self.content_type,
            MONITOR_STREAM_INTERVAL if monitor else self.frame_interval,
        )
