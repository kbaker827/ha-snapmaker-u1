"""Async Moonraker API client for the Snapmaker U1."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import inspect
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from typing import Any, Callable, Optional
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

import aiohttp

from .const import (
    CAMERA_SNAPSHOT_PATH,
    CAMERA_STREAM_PATH,
    ENDPOINT_EMERGENCY_STOP,
    ENDPOINT_FILES_GCODES,
    ENDPOINT_FILES_LIST,
    ENDPOINT_FILES_METADATA,
    ENDPOINT_GCODE_SCRIPT,
    ENDPOINT_PRINT_CANCEL,
    ENDPOINT_PRINT_PAUSE,
    ENDPOINT_PRINT_RESUME,
    ENDPOINT_PRINT_START,
    ENDPOINT_PRINTER_INFO,
    ENDPOINT_PRINTER_OBJECTS_LIST,
    ENDPOINT_PRINTER_OBJECTS_QUERY,
    ENDPOINT_PRINTER_RESTART,
    ENDPOINT_SERVER_INFO,
    ENDPOINT_SPOOLMAN_SPOOL_ID,
    ENDPOINT_SPOOLMAN_STATUS,
    ENDPOINT_TIMELAPSE_SETTINGS,
    ENDPOINT_WEBCAMS_LIST,
    EXCLUDE_OBJECT,
    KLIPPER_READY,
    KLIPPER_SHUTDOWN,
    PRINTER_OBJECTS,
    CHAMBER_DEVICE_OBJECTS,
    DRAGONBREATH_OBJECT,
    PANDA_BREATH_DRY_HOURS_MAX,
    PANDA_BREATH_DRY_HOURS_MIN,
    PANDA_BREATH_DRY_TEMP_MAX,
    PANDA_BREATH_OBJECT,
    PURIFIER_OBJECT,
    RTSP_PORT_INTERNAL,
    RTSP_PORT_USB,
    WS_ENDPOINT,
    WS_METHOD_CAMERA_START_MONITOR,
    WS_METHOD_SUBSCRIBE,
    WS_NOTIFY_ACTIVE_SPOOL_SET,
    WS_NOTIFY_FILELIST_CHANGED,
    WS_NOTIFY_HISTORY_CHANGED,
    WS_NOTIFY_KLIPPY_DISCONNECTED,
    WS_NOTIFY_KLIPPY_READY,
    WS_NOTIFY_KLIPPY_SHUTDOWN,
    WS_NOTIFY_SPOOLMAN_STATUS,
    WS_NOTIFY_STATUS_UPDATE,
    WS_NOTIFY_TIMELAPSE_EVENT,
    ENDPOINT_HISTORY_TOTALS,
    ENDPOINT_MACHINE_SYSTEM_INFO,
    STATE_PAUSED,
    STATE_PRINTING,
    WS_METHOD_UPGRADE_CHECK,
)
from .const import (
    ENDPOINT_FILES_DIRECTORY,
    ENDPOINT_HISTORY_LIST,
    ENDPOINT_FILES_MOVE,
    ENDPOINT_MACHINE_REBOOT,
    ENDPOINT_SERVER_RESTART,
    WS_NOTIFY_PROC_STAT_UPDATE,
    WS_NOTIFY_FILE_PULL_PROGRESS,
    ENDPOINT_USERDATA_SPACE,
)
from .firmware import FirmwareUpdateInfo, parse_upgrade_check
from . import snapmaker_status as sm
from . import extras_status as ex
from .preheat import plan_preheat
from .redact import redact_url, redact_urls
from .thumbnails import pick_thumbnail
from .models import (
    ChamberDeviceData,
    ChamberHeaterData,
    FilamentSlot,
    ExtruderData,
    FanData,
    FilamentSensor,
    GcodeMove,
    HeaterBedData,
    HistoryTotals,
    IdleTimeout,
    PrintStats,
    SnapmakerPrinterData,
    Toolhead,
    ExcludeObjectData,
    TopCoverData,
    Webcam,
    VirtualSdCard,
)

_LOGGER = logging.getLogger(__name__)

# Moonraker answers 401 for a missing or wrong API key. It also uses 403, but
# for reasons a new key can't fix (a path outside a file root, a blocked
# origin), so only 401 asks the user for a new key.
_AUTH_FAILURE_STATUSES = (401,)

# Results of SnapmakerClient.async_check_connection
CONNECTION_OK = "ok"
CONNECTION_INVALID_AUTH = "invalid_auth"
CONNECTION_CANNOT_CONNECT = "cannot_connect"


class SnapmakerAuthError(Exception):
    """The printer rejected the API key (HTTP 401)."""


def _printer_file_path(filename: str) -> str:
    """A file path inside a Moonraker root, refusing anything that leaves it."""
    path = filename.replace("\\", "/").strip().lstrip("/")
    parts = path.split("/")
    if not path or any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"Not a valid file name: {filename!r}")
    return path


def _raise_for_status(resp: aiohttp.ClientResponse) -> None:
    if resp.status in _AUTH_FAILURE_STATUSES:
        raise SnapmakerAuthError(
            f"Moonraker rejected the API key (HTTP {resp.status})"
        )
    resp.raise_for_status()


# Regex patterns to identify dynamic Moonraker printer objects
# The U1 uses filament_motion_sensor e0_filament … e3_filament; plain Klipper
# setups use filament_switch_sensor. Both report enabled/filament_detected.
_RE_FILAMENT_SENSOR = re.compile(r"^filament_(switch|motion)_sensor\s+\S+")
_RE_TEMP_SENSOR = re.compile(r"^temperature_sensor\s+\S+")
_RE_EXTRUDER = re.compile(r"^extruder\d*$")
# Chamber heaters such as the BIQU Panda Breath or DragonBreath, which the U1
# Extended Firmware exposes to Klipper as a heater_generic.
_RE_CHAMBER_HEATER = re.compile(r"^heater_generic\s+\S+")
# Their filtration blower, exposed as an output_pin (e.g. dragonbreath_filter).
_RE_CHAMBER_FILTER = re.compile(r"^output_pin\s+\S*(filter|breath)\S*$", re.IGNORECASE)

# Webcam name/location substrings that identify a touchscreen mirror rather
# than the printer's actual camera (see the remote-screen add-on's
# "[webcam gui]" Moonraker config entry).
_SCREEN_MIRROR_WEBCAM_TOKENS = ("gui", "screen")
_VIDEO_EXTENSIONS = (".mp4", ".mkv", ".webm", ".avi")
# Seconds after a file was added, removed or moved before the free storage
# is read again; an upload creates several files (G-code, thumbnails, metadata)
STORAGE_REFRESH_DELAY = 10.0
# notify_filelist_changed actions that change how much storage is used. Not
# root_update: on Extended Firmware it answers our own listing requests (#28).
_STORAGE_CHANGING_ACTIONS = frozenset(
    {"create_file", "modify_file", "delete_file", "move_file", "delete_dir", "move_dir"}
)
# Distinct internal errors logged as warnings before the rest go to debug
_MAX_LOGGED_ERRORS = 20


def _is_video(name: str) -> bool:
    return name.lower().endswith(_VIDEO_EXTENSIONS)

# Hostnames that only make sense from the printer itself. Moonraker webcam
# entries sometimes use these, which would point Home Assistant at itself.
# Snapmaker's per-nozzle filament info (vendor/type/colour from RFID or the
# touchscreen). Only these fields are requested; the object is large.
FILAMENT_CONFIG_OBJECT = "print_task_config"
FILAMENT_CONFIG_FIELDS = (
    "filament_vendor",
    "filament_type",
    "filament_sub_type",
    "filament_color_rgba",
    "filament_exist",
    "filament_official",
)

# File-list handling. Moonraker reports each change with its details, so the
# cached list is updated from those; a full re-fetch is only done for bulk
# changes, at most this often. Some firmware (e.g. Extended Firmware) emits
# notify_filelist_changed in response to a list request, which turned an
# unconditional re-fetch into a busy loop (issue #28).
FILE_LIST_MIN_REFRESH_INTERVAL = 60  # seconds
# Bulk notifications arriving this soon after our own fetch are its echo.
FILE_LIST_ECHO_WINDOW = 5  # seconds
GCODE_EXTENSIONS = (".gcode", ".g", ".gco", ".ufp")

_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0")

# Seconds to wait for an ordinary HTTP request.
REQUEST_TIMEOUT = 10
# Moonraker answers G-code and print commands only once Klipper has run them,
# so homing, PAUSE/CANCEL macros or a bed mesh easily outlast REQUEST_TIMEOUT.
# With the short limit those commands were reported as failed while the
# printer carried them out.
COMMAND_TIMEOUT = 600

# Jog speeds (mm/min) for move_axis: X/Y at 100 mm/s, Z at 10 mm/s
JOG_FEED_RATES = {"X": 6000, "Y": 6000, "Z": 600}
# Filament feed speed (mm/s) for extrude
DEFAULT_EXTRUDE_SPEED = 5


def _gcode_number(value: float) -> str:
    """A G-code argument without exponent notation (1e-05 breaks parsing)."""
    return f"{value:.3f}".rstrip("0").rstrip(".") or "0"


def _product_info(data: Any) -> dict[str, Any] | None:
    """Snapmaker's product_info from a /machine/system_info reply."""
    if not isinstance(data, dict):
        return None
    result = data.get("result")
    info = result.get("system_info") if isinstance(result, dict) else None
    product = info.get("product_info") if isinstance(info, dict) else None
    return product if isinstance(product, dict) else None


def _serial_number(product: dict[str, Any]) -> str | None:
    """Serial numbers are compared case-insensitively: keep them upper-case."""
    serial = product.get("serial_number")
    if not isinstance(serial, str):
        return None
    return serial.strip().upper() or None


# Snapmaker's own Klipper objects (and the bed mesh) read when the printer
# has them; the per-nozzle tangle detectors are matched by name
SNAPMAKER_OBJECTS = (
    sm.MACHINE_STATE_OBJECT,
    sm.DEFECT_DETECTION_OBJECT,
    sm.FILAMENT_DETECT_OBJECT,
    sm.CAVITY_FAN_OBJECT,
    *sm.FEEDER_OBJECTS,
    ex.BED_MESH_OBJECT,
    ex.TIMELAPSE_OBJECT,
)

# At most this often for CPU and memory use (Moonraker reports every second)
HOST_LOAD_NOTIFY_INTERVAL = 30.0


def _positive_float(value: Any) -> float | None:
    """A metadata number above zero, else None (missing, zero or not a number)."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _url_host(host: str) -> str:
    """Host as written in a URL: an IPv6 address goes in brackets."""
    if ":" in host and not host.startswith("["):
        return f"[{host}]"
    return host


def printer_url(host: str, port: int, websocket: bool = False) -> str:
    """Base URL of a printer: https on port 443, no port shown on 80 and 443."""
    secure = port == 443
    if websocket:
        scheme = "wss" if secure else "ws"
    else:
        scheme = "https" if secure else "http"
    netloc = _url_host(host) if port in (80, 443) else f"{_url_host(host)}:{port}"
    return f"{scheme}://{netloc}"


def _is_snapmaker_object(name: str) -> bool:
    return name in SNAPMAKER_OBJECTS or ex.tangle_sensor_index(name) is not None


class SnapmakerClient:
    """Async client for the Snapmaker U1 Moonraker API.

    Connects via WebSocket for push updates and falls back to HTTP polling
    when the WebSocket is unavailable.
    """

    def __init__(
        self,
        host: str,
        port: int = 80,
        api_key: Optional[str] = None,
        session: Optional[aiohttp.ClientSession] = None,
        refresh_interval: int = 0,
    ) -> None:
        self.host = host
        self.port = port
        self.api_key = api_key
        self.refresh_interval = refresh_interval

        self._session = session
        self._own_session = session is None

        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._ws_task: Optional[asyncio.Task] = None
        # Metadata fetches and withheld-update flushes, cancelled on stop
        self._background_tasks: set[asyncio.Task[None]] = set()
        # Sends an update withheld by refresh_interval once it ends
        self._flush_handle: Optional[asyncio.TimerHandle] = None
        self._request_id = 0
        self._pending_requests: dict[int, asyncio.Future] = {}
        # WebSocket error messages already logged as warnings
        self._ws_errors_seen: set[str] = set()
        # Failures of our own code (message parsing, data callbacks) already
        # logged with a traceback; repeats go to debug
        self._internal_errors_seen: set[str] = set()

        self._data = SnapmakerPrinterData()
        self._connected = False
        self._callbacks: list[Callable] = []

        # Dynamically discovered object keys
        self._filament_sensor_keys: list[str] = []
        self._temp_sensor_keys: list[str] = []
        self._chamber_heater_keys: list[str] = []
        self._chamber_filter_keys: list[str] = []
        self._chamber_device_keys: list[str] = []
        # Panda Breath drying settings for the next start_filament_drying (set
        # from Home Assistant; the device only learns them when drying starts)
        self.drying_temperature: float = 55
        self.drying_hours: float = 6
        self._has_filament_config = False
        self._has_purifier = False
        # Whether the Top Cover was plugged in at setup (None until known).
        self._top_cover_at_setup: bool | None = None
        # Snapmaker's own Klipper objects found on this printer
        self._snapmaker_objects: set[str] = set()
        # None until tried: Snapmaker's cheaper storage call, else the file list
        self._userdata_space_supported: bool | None = None
        # When CPU / memory use was last passed on, and the values passed on
        self._host_load_notified = -HOST_LOAD_NOTIFY_INTERVAL
        self._host_load_sent: tuple[float | None, float | None] = (None, None)
        # Klipper objects that decide which entities exist, as seen at setup.
        self._entity_objects: frozenset[str] = frozenset()
        self._objects_changed_callbacks: list[Callable] = []
        self._disconnect_callbacks: list[Callable] = []
        self._ws_connected_once = False
        # For diagnostics: WebSocket connections that dropped and were retried,
        # the last reason, and when (time.time()); every Klipper object seen.
        self._ws_reconnects = 0
        self._last_ws_error: str | None = None
        self._last_ws_error_at: float | None = None
        self._last_ws_connected_at: float | None = None
        self._klipper_objects: list[str] = []
        # Set once a WebSocket connection is up and subscribed.
        self._ws_session_established = False
        self._file_list_fetched_at: float | None = None
        self._file_list_refresh_task: asyncio.Task | None = None
        self._storage_refresh_task: asyncio.Task | None = None

        # Camera URLs – populated by webcam discovery; fall back to defaults.
        # Initialised to None here; set properly after base_url is available.
        self._camera_stream_url: str | None = None
        self._camera_snapshot_url: str | None = None
        self._webcam_info: dict[str, Any] | None = None
        self._webcams: list[Webcam] = []
        # Remote screen page (Extended Firmware), if the printer offers one
        self._screen_url: str | None = None
        # Optional Moonraker components (e.g. "spoolman", "timelapse")
        self._components: set[str] = set()
        self._has_exclude_object = False
        # The full moonraker-timelapse plugin (not the Extended Firmware stub)
        self._timelapse_controllable = False
        self._timelapse_refresh_task: asyncio.Task | None = None

        # Reconnection backoff
        self._reconnect_delay = 5
        self._max_reconnect_delay = 60
        self._should_reconnect = True

        # Timestamp of the last refresh update (monotonic time)
        self._last_refresh: float = 0

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def base_url(self) -> str:
        return printer_url(self.host, self.port)

    @property
    def ws_url(self) -> str:
        return f"{printer_url(self.host, self.port, websocket=True)}{WS_ENDPOINT}"

    @property
    def camera_stream_url(self) -> str:
        return self._camera_stream_url or f"{self.base_url}{CAMERA_STREAM_PATH}"

    @property
    def camera_snapshot_url(self) -> str:
        return self._camera_snapshot_url or f"{self.base_url}{CAMERA_SNAPSHOT_PATH}"

    @property
    def webcams(self) -> list[Webcam]:
        """Every camera the printer lists; the first is the internal one."""
        if self._webcams:
            return list(self._webcams)
        return [
            Webcam(
                name="Webcam",
                snapshot_url=self.camera_snapshot_url,
                stream_url=self.camera_stream_url,
                primary=True,
            )
        ]

    @property
    def screen_url(self) -> str | None:
        """Remote screen page (Extended Firmware), if enabled on the printer."""
        return self._screen_url

    @property
    def has_spoolman(self) -> bool:
        return "spoolman" in self._components

    @property
    def has_timelapse(self) -> bool:
        return "timelapse" in self._components

    @property
    def has_timelapse_control(self) -> bool:
        """True when timelapse recording can be switched on and off.

        The Extended Firmware only ships a stub of the timelapse plugin (so
        Fluidd/Mainsail list the printer's own recordings): its settings are
        always "off" and ignore changes. The full plugin reports its mode,
        camera and so on as well.
        """
        return self._timelapse_controllable

    @property
    def has_exclude_object(self) -> bool:
        return self._has_exclude_object

    @property
    def webcam_info(self) -> dict[str, Any] | None:
        """Raw Moonraker entry of the discovered webcam, if any."""
        return self._webcam_info

    @property
    def connection_stats(self) -> dict[str, Any]:
        """WebSocket health for diagnostics (times are Unix timestamps)."""
        return {
            "websocket_connected": self._connected,
            "connected_once": self._ws_connected_once,
            "reconnect_count": self._ws_reconnects,
            "last_error": self._last_ws_error,
            "last_error_at": self._last_ws_error_at,
            "last_connected_at": self._last_ws_connected_at,
        }

    @property
    def moonraker_components(self) -> list[str]:
        """Moonraker components loaded on the printer (from /server/info)."""
        return sorted(self._components)

    @property
    def klipper_objects(self) -> dict[str, Any]:
        """The printer's Klipper objects, and the ones the integration uses."""
        return {
            "all": list(self._klipper_objects),
            "filament_sensors": list(self._filament_sensor_keys),
            "temperature_sensors": list(self._temp_sensor_keys),
            "chamber_heaters": list(self._chamber_heater_keys),
            "chamber_filters": list(self._chamber_filter_keys),
            "chamber_devices": list(self._chamber_device_keys),
            "snapmaker": sorted(self._snapmaker_objects),
            "exclude_object": self._has_exclude_object,
            "purifier": self._has_purifier,
        }

    def resolve_url(self, url: str) -> str:
        """Turn a Moonraker-provided URL into one reachable from Home Assistant.

        Handles relative paths (``/webcam/?action=snapshot``, ``webcam/...``),
        protocol-relative URLs, and absolute URLs pointing at a loopback
        address, which only resolve on the printer itself.
        """
        resolved = urljoin(f"{self.base_url}/", url)
        parts = urlsplit(resolved)
        if parts.hostname in _LOOPBACK_HOSTS:
            netloc = self.host if parts.port is None else f"{self.host}:{parts.port}"
            resolved = urlunsplit(parts._replace(netloc=netloc))
        return resolved

    @property
    def headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.api_key:
            headers["X-Api-Key"] = self.api_key
        return headers

    @property
    def data(self) -> SnapmakerPrinterData:
        return self._data

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def filament_sensor_keys(self) -> list[str]:
        """Names of discovered filament switch sensor objects."""
        return list(self._filament_sensor_keys)

    @property
    def temp_sensor_keys(self) -> list[str]:
        """Names of discovered extra temperature sensor objects."""
        return list(self._temp_sensor_keys)

    @property
    def has_filament_config(self) -> bool:
        """True when the printer reports per-nozzle filament info."""
        return self._has_filament_config

    @property
    def chamber_heater_keys(self) -> list[str]:
        """Discovered ``heater_generic`` objects (chamber heaters)."""
        return list(self._chamber_heater_keys)

    @property
    def chamber_device_keys(self) -> list[str]:
        """Discovered chamber heater modules ("panda_breath", "dragonbreath")."""
        return list(self._chamber_device_keys)

    @property
    def chamber_filter_keys(self) -> list[str]:
        """Discovered chamber filter ``output_pin`` objects."""
        return list(self._chamber_filter_keys)

    def has_object(self, name: str) -> bool:
        """Whether one of Snapmaker's own Klipper objects is on this printer."""
        return name in self._snapmaker_objects

    @property
    def has_top_cover(self) -> bool:
        """True when the official Top Cover is plugged in (seen at setup)."""
        return bool(self._top_cover_at_setup)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def register_callback(self, callback: Callable) -> None:
        self._callbacks.append(callback)

    def remove_callback(self, callback: Callable) -> None:
        if callback in self._callbacks:
            self._callbacks.remove(callback)

    async def async_init(self) -> bool:
        """Initialize session, test connection, and fetch initial state."""
        if self._own_session:
            self._session = aiohttp.ClientSession()
        try:
            await self._fetch_printer_info()
            await self._fetch_components()
            await self._fetch_system_info()
            await self._discover_dynamic_objects()
            await self._discover_webcams()
            await self._fetch_printer_state()
            await self.fetch_file_list()
            await self._fetch_component_state()
            self._top_cover_at_setup = bool(
                self._data.top_cover and self._data.top_cover.detected
            )
            self._connected = True
            return True
        except SnapmakerAuthError:
            # Retrying won't help; the caller asks the user for a new key.
            await self._close_own_session()
            raise
        except Exception as exc:
            _LOGGER.warning("Failed to initialise Snapmaker U1 client: %s", exc)
            # Don't leak the session; Home Assistant will retry setup later.
            await self._close_own_session()
            return False

    async def _close_own_session(self) -> None:
        if self._own_session and self._session and not self._session.closed:
            await self._session.close()

    async def async_start(self) -> None:
        """Start the WebSocket connection loop."""
        self._should_reconnect = True
        self._ws_task = asyncio.create_task(self._ws_loop())

    async def async_stop(self) -> None:
        """Stop all connections and clean up."""
        self._should_reconnect = False
        for task in (self._file_list_refresh_task, self._timelapse_refresh_task):
            if task and not task.done():
                task.cancel()
        if self._ws and not self._ws.closed:
            await self._ws.close()
        if self._ws_task and not self._ws_task.done():
            self._ws_task.cancel()
            try:
                await self._ws_task
            except asyncio.CancelledError:
                pass
        if self._flush_handle is not None:
            self._flush_handle.cancel()
            self._flush_handle = None
        tasks = list(self._background_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._background_tasks.clear()
        await self._close_own_session()

    def _run_in_background(self, coro: Any) -> asyncio.Task[None]:
        """Run a coroutine without waiting for it; async_stop cancels it."""
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    # ------------------------------------------------------------------
    # Dynamic object discovery
    # ------------------------------------------------------------------

    async def _discover_dynamic_objects(self) -> None:
        """Query /printer/objects/list and find filament/temp sensor objects."""
        try:
            data = await self._get(ENDPOINT_PRINTER_OBJECTS_LIST)
            objects: list[str] = data.get("result", {}).get("objects", [])
            self._klipper_objects = sorted(o for o in objects if isinstance(o, str))
            self._filament_sensor_keys = [
                o for o in objects if _RE_FILAMENT_SENSOR.match(o)
            ]
            self._temp_sensor_keys = [
                o for o in objects if _RE_TEMP_SENSOR.match(o)
            ]
            self._chamber_heater_keys = [
                o for o in objects if _RE_CHAMBER_HEATER.match(o)
            ]
            self._chamber_filter_keys = [
                o for o in objects if _RE_CHAMBER_FILTER.match(o)
            ]
            self._chamber_device_keys = [
                o for o in objects if o in CHAMBER_DEVICE_OBJECTS
            ]
            for key in self._chamber_device_keys:
                self._data.chamber_devices.setdefault(key, ChamberDeviceData())
            self._has_filament_config = FILAMENT_CONFIG_OBJECT in objects
            self._has_purifier = PURIFIER_OBJECT in objects
            self._has_exclude_object = EXCLUDE_OBJECT in objects
            self._snapmaker_objects = {o for o in objects if _is_snapmaker_object(o)}
            if self._has_exclude_object and self._data.exclude_object is None:
                self._data.exclude_object = ExcludeObjectData()
            if self._has_purifier and self._data.top_cover is None:
                self._data.top_cover = TopCoverData()
            self._entity_objects = self._entity_objects_from(objects)
            _LOGGER.debug(
                "Discovered filament sensors: %s; extra temp sensors: %s; "
                "chamber heaters: %s; chamber filters: %s",
                self._filament_sensor_keys,
                self._temp_sensor_keys,
                self._chamber_heater_keys,
                self._chamber_filter_keys,
            )
        except Exception as exc:
            _LOGGER.debug("Could not discover dynamic printer objects: %s", exc)
        await self._fetch_chamber_heater_limits()

    @staticmethod
    def _entity_objects_from(objects: list[str]) -> frozenset[str]:
        """The subset of Klipper objects that decides which entities exist."""
        return frozenset(
            o
            for o in objects
            if _RE_EXTRUDER.match(o)
            or _RE_FILAMENT_SENSOR.match(o)
            or _RE_TEMP_SENSOR.match(o)
            or _RE_CHAMBER_HEATER.match(o)
            or _RE_CHAMBER_FILTER.match(o)
            or o in CHAMBER_DEVICE_OBJECTS
            or o == FILAMENT_CONFIG_OBJECT
            or o == PURIFIER_OBJECT
            or o == EXCLUDE_OBJECT
            or _is_snapmaker_object(o)
        )

    def register_disconnect_callback(self, callback: Callable) -> None:
        """Call `callback` (no arguments) when the WebSocket connection drops."""
        self._disconnect_callbacks.append(callback)

    def _on_disconnected(self) -> None:
        """Mark the WebSocket down, fail pending requests and tell listeners."""
        was_connected = self._connected
        self._ws = None
        self._connected = False
        for future in self._pending_requests.values():
            if not future.done():
                future.set_exception(ConnectionError("WebSocket connection lost"))
        self._pending_requests.clear()
        if not was_connected or not self._should_reconnect:  # not on shutdown
            return
        for cb in list(self._disconnect_callbacks):
            try:
                cb()
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("Error in disconnect callback: %s", exc)

    def register_objects_changed_callback(self, callback: Callable) -> None:
        """Call `callback` when the printer's Klipper objects differ from setup.

        Happens when Home Assistant set up while Klipper was still starting
        (so some heaters/sensors weren't listed yet), or after the printer's
        configuration changed. The integration reloads to pick them up.
        """
        self._objects_changed_callbacks.append(callback)

    async def _check_objects_changed(self) -> None:
        try:
            data = await self._get(ENDPOINT_PRINTER_OBJECTS_LIST)
            objects: list[str] = data.get("result", {}).get("objects", [])
        except Exception as exc:
            _LOGGER.debug("Could not re-check printer objects: %s", exc)
            return
        current = self._entity_objects_from(objects)
        # An empty list means Klipper isn't ready yet; wait for the next check.
        if not current or current == self._entity_objects:
            return
        _LOGGER.info(
            "Snapmaker U1 printer objects changed (added %s, removed %s); reloading",
            sorted(current - self._entity_objects),
            sorted(self._entity_objects - current),
        )
        self._entity_objects = current
        self._fire_objects_changed()

    def _webcam_signature(self) -> tuple:
        return tuple((w.name, w.snapshot_url, w.stream_url) for w in self._webcams)

    async def _check_webcams_changed(self) -> None:
        """Reload when the printer's camera list changed or RTSP was turned on.

        The camera entities are built from these at setup, so e.g. turning on
        RTSP or plugging in a USB camera needs a reload to show up. An RTSP
        stream that doesn't answer is kept: after a printer reboot Moonraker
        is often back before the RTSP server, and reloading then would drop
        the stream until the next reconnect.
        """
        before = self._webcam_signature()
        old_rtsp = {w.name: w.rtsp_url for w in self._webcams}
        await self._discover_webcams()
        rtsp_added = False
        for index, webcam in enumerate(self._webcams):
            previous = old_rtsp.get(webcam.name)
            if webcam.rtsp_url is None and previous:
                self._webcams[index] = dataclasses.replace(webcam, rtsp_url=previous)
            elif webcam.rtsp_url and not previous:
                rtsp_added = True
        if self._webcam_signature() != before or rtsp_added:
            _LOGGER.info("Snapmaker U1 cameras changed; reloading")
            self._fire_objects_changed()

    def _fire_objects_changed(self) -> None:
        for cb in list(self._objects_changed_callbacks):
            try:
                cb()
            except Exception as exc:
                _LOGGER.debug("Error in objects-changed callback: %s", exc)

    async def _fetch_chamber_heater_limits(self) -> None:
        """Read each chamber heater's min_temp / max_temp from the Klipper config."""
        for key in self._chamber_heater_keys:
            self._data.chamber_heaters.setdefault(key, ChamberHeaterData())
        if not self._chamber_heater_keys:
            return
        try:
            data = await self._get(
                ENDPOINT_PRINTER_OBJECTS_QUERY, params={"configfile": "settings"}
            )
            settings = (
                data.get("result", {})
                .get("status", {})
                .get("configfile", {})
                .get("settings", {})
            )
            for key in self._chamber_heater_keys:
                section = settings.get(key.lower(), {})
                heater = self._data.chamber_heaters[key]
                if section.get("max_temp"):
                    heater.max_temp = float(section["max_temp"])
                if section.get("min_temp") is not None:
                    heater.min_temp = max(float(section["min_temp"]), 0.0)
        except Exception as exc:
            _LOGGER.debug("Could not read chamber heater limits: %s", exc)

    async def _discover_webcams(self) -> None:
        """Query /server/webcams/list for the printer's cameras.

        Every real camera becomes a camera entity; the first is the internal
        one. Extended U1 firmware with the remote-screen add-on registers its
        own touchscreen mirror as a webcam (``[webcam gui]`` in Moonraker
        config, typically named "gui"). That's not a camera: it's offered as
        the remote screen page instead.
        """
        try:
            data = await self._get(ENDPOINT_WEBCAMS_LIST)
            webcams: list[dict] = data.get("result", {}).get("webcams", [])
            enabled = [w for w in webcams if w.get("enabled", True)]
            if not enabled:
                _LOGGER.debug("No enabled webcams found via /server/webcams/list")
                # Cameras removed since the last look: back to the default
                # /webcam/ paths, not the removed camera's URLs
                self._webcams = []
                self._camera_stream_url = None
                self._camera_snapshot_url = None
                self._webcam_info = None
                self._screen_url = None
                return
            real_cameras = []
            for w in enabled:
                label = f"{w.get('name', '')} {w.get('location', '')}".lower()
                if any(token in label for token in _SCREEN_MIRROR_WEBCAM_TOKENS):
                    self._screen_url = f"{self.base_url}/screen/"
                else:
                    real_cameras.append(w)
            cameras = real_cameras or enabled
            cam = cameras[0]
            self._webcam_info = cam
            stream_url: str = cam.get("stream_url", "")
            snapshot_url: str = cam.get("snapshot_url", "")
            # Moonraker may return relative paths (e.g. "/webcam/?action=stream")
            # or full URLs, sometimes pointing at localhost on the printer.
            if stream_url:
                self._camera_stream_url = self.resolve_url(stream_url)
            if snapshot_url:
                self._camera_snapshot_url = self.resolve_url(snapshot_url)
            self._webcams = [
                Webcam(
                    name=str(w.get("name") or f"Camera {i + 1}"),
                    # Only the camera's own URLs: falling back to the default
                    # /webcam/ paths would show the internal camera instead.
                    snapshot_url=(
                        self.resolve_url(w["snapshot_url"]) if w.get("snapshot_url") else ""
                    ),
                    stream_url=(
                        self.resolve_url(w["stream_url"]) if w.get("stream_url") else ""
                    ),
                    primary=i == 0,
                )
                for i, w in enumerate(cameras)
            ]
            await self._discover_rtsp()
            _LOGGER.debug(
                "Discovered webcams: %s (remote screen: %s)",
                [
                    (
                        w.name,
                        redact_url(w.snapshot_url),
                        redact_url(w.stream_url),
                        redact_url(w.rtsp_url),
                    )
                    for w in self._webcams
                ],
                redact_url(self._screen_url),
            )
        except Exception as exc:
            _LOGGER.debug("Could not discover webcams: %s", redact_urls(str(exc)))

    async def _discover_rtsp(self) -> None:
        """Find the Extended Firmware's RTSP streams (off by default).

        Its camera service serves the internal camera on port 8554 and a USB
        camera (``/webcam2/``) on 8555 when RTSP is enabled in Firmware Config.
        """
        for cam in self._webcams:
            usb = "/webcam2" in f"{cam.snapshot_url} {cam.stream_url}"
            if not usb and not cam.primary:
                continue
            port = RTSP_PORT_USB if usb else RTSP_PORT_INTERNAL
            if await self._port_open(port):
                cam.rtsp_url = f"rtsp://{self.host}:{port}/stream"

    async def _port_open(self, port: int, timeout: float = 2) -> bool:
        try:
            _reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, port), timeout
            )
        except (OSError, asyncio.TimeoutError):
            return False
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
        return True

    async def _fetch_components(self) -> None:
        """Note which optional Moonraker components are loaded."""
        try:
            data = await self._get(ENDPOINT_SERVER_INFO)
            self._components = set(data.get("result", {}).get("components", []))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("Could not read Moonraker components: %s", exc)

    async def _fetch_system_info(self) -> None:
        """Firmware version and serial number from Snapmaker's product info."""
        try:
            data = await self._get(ENDPOINT_MACHINE_SYSTEM_INFO)
        except SnapmakerAuthError:
            raise
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("Could not read the system info: %s", exc)
            return
        product = _product_info(data)
        if product is None:
            return
        version = product.get("firmware_version")
        if isinstance(version, str) and version and version != "0.0.0":
            self._data.product_firmware_version = version
        self._data.serial_number = _serial_number(product)

    @property
    def has_history(self) -> bool:
        return "history" in self._components

    async def fetch_history_totals(self) -> bool:
        """Refresh Moonraker's job totals. True if they changed."""
        if not self.has_history:
            return False
        try:
            data = await self._get(ENDPOINT_HISTORY_TOTALS)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("Could not read the history totals: %s", exc)
            return False
        totals = data.get("result", {}).get("job_totals")
        if not isinstance(totals, dict):
            return False

        def number(key: str) -> float:
            value = totals.get(key)
            return float(value) if isinstance(value, (int, float)) else 0.0

        new = HistoryTotals(
            total_jobs=int(number("total_jobs")),
            total_time=number("total_time"),
            total_print_time=number("total_print_time"),
            total_filament_used=number("total_filament_used"),
            longest_job=number("longest_job"),
            longest_print=number("longest_print"),
        )
        if new == self._data.history_totals:
            return False
        self._data.history_totals = new
        return True

    async def _ws_request(
        self,
        method: str,
        params: dict | None = None,
        timeout: float = 15,
        *,
        with_req_id: bool = False,
    ) -> Any:
        """Send a JSON-RPC request over the WebSocket and wait for its result.

        For methods Moonraker only accepts over the WebSocket. Raises
        ConnectionError when it isn't connected, RuntimeError when the printer
        answers with an error, and asyncio.TimeoutError.
        """
        ws = self._ws
        if ws is None or ws.closed:
            raise ConnectionError("WebSocket not connected")
        req_id = self._next_id()
        params = dict(params or {})
        if with_req_id:
            # Snapmaker's repeater forwards these to its system service and
            # wants the request ID repeated in the parameters.
            params["req_id"] = req_id
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending_requests[req_id] = future
        try:
            await ws.send_str(
                json.dumps(
                    {"jsonrpc": "2.0", "method": method, "params": params, "id": req_id}
                )
            )
            return await asyncio.wait_for(future, timeout)
        finally:
            self._pending_requests.pop(req_id, None)

    async def check_firmware_update(self) -> FirmwareUpdateInfo | None:
        """Ask the printer whether Snapmaker has newer firmware.

        Only works while the printer is signed in to Snapmaker Cloud; the
        printer's own system service does the check. None when the answer
        can't be read.
        """
        result = await self._ws_request(
            WS_METHOD_UPGRADE_CHECK, timeout=20, with_req_id=True
        )
        info = parse_upgrade_check(result)
        if info is None:
            _LOGGER.debug("Unreadable firmware update check result: %r", result)
        return info

    async def fetch_host_stats(self) -> None:
        """Free storage and the last job (Moonraker file manager / history)."""
        await self._fetch_storage_space()
        if not self.has_history:
            return
        try:
            data = await self._get(ENDPOINT_HISTORY_LIST, params={"limit": 1, "order": "desc"})
            sm.update_last_job(self._data.host, data.get("result"))
        except SnapmakerAuthError:
            raise
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("Could not read the last job: %s", exc)

    async def _fetch_storage_space(self) -> None:
        """Snapmaker's storage call, else the free space from the file list.

        Listing the gcodes folder works on any Moonraker but reads every
        file's details, so it's only used when the printer lacks the call.
        """
        if self._userdata_space_supported is not False:
            try:
                data = await self._post(ENDPOINT_USERDATA_SPACE)
                result = data.get("result", data) if isinstance(data, dict) else None
                self._userdata_space_supported = ex.update_userdata_space(
                    self._data.host, result
                )
            except SnapmakerAuthError:
                raise
            except aiohttp.ClientResponseError as exc:
                # 404/405: not Snapmaker's Moonraker. Anything else (busy,
                # 5xx) is tried again next time.
                if exc.status in (404, 405):
                    self._userdata_space_supported = False
                _LOGGER.debug("get_userdata_space failed (%s); using the file list", exc)
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("get_userdata_space failed (%s); using the file list", exc)
            if self._userdata_space_supported:
                return
        try:
            data = await self._get(ENDPOINT_FILES_DIRECTORY, params={"path": "gcodes"})
            sm.update_disk_usage(self._data.host, data.get("result"))
        except SnapmakerAuthError:
            raise
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("Could not read the storage space: %s", exc)

    async def _fetch_component_state(self) -> None:
        """Spoolman active spool and timelapse settings, if available."""
        await self.fetch_history_totals()
        await self.fetch_host_stats()
        if self.has_spoolman:
            try:
                data = await self._get(ENDPOINT_SPOOLMAN_SPOOL_ID)
                self._data.active_spool_id = data.get("result", {}).get("spool_id") or None
                status = await self._get(ENDPOINT_SPOOLMAN_STATUS)
                connected = status.get("result", {}).get("spoolman_connected")
                if connected is not None:
                    self._data.spoolman_connected = bool(connected)
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("Could not read the Spoolman state: %s", exc)
        if self.has_timelapse:
            try:
                data = await self._get(ENDPOINT_TIMELAPSE_SETTINGS)
                settings = data.get("result", {})
                self._timelapse_controllable = isinstance(settings, dict) and "mode" in settings
                if self._timelapse_controllable and settings.get("enabled") is not None:
                    self._data.timelapse_enabled = bool(settings["enabled"])
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("Could not read the timelapse settings: %s", exc)
            await self._fetch_last_timelapse()

    async def _fetch_last_timelapse(self) -> bool:
        """Newest video in Moonraker's "timelapse" root. True if it changed."""
        try:
            files = await self._get(ENDPOINT_FILES_LIST, params={"root": "timelapse"})
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("Could not list timelapses: %s", exc)
            return False
        videos = [
            f for f in files.get("result", [])
            if isinstance(f, dict) and _is_video(str(f.get("path") or f.get("filename") or ""))
        ]
        if not videos:
            return False
        newest = max(videos, key=lambda f: f.get("modified") or 0)
        name = newest.get("path") or newest.get("filename")
        if name == self._data.last_timelapse:
            return False
        self._data.last_timelapse = name
        return True

    def _schedule_timelapse_refresh(self) -> None:
        """Look for a new video after a print; it can take a while to render."""
        if not self.has_timelapse or (
            self._timelapse_refresh_task and not self._timelapse_refresh_task.done()
        ):
            return

        async def refresh() -> None:
            for delay in (15, 60, 180, 600):
                await asyncio.sleep(delay)
                if await self._fetch_last_timelapse():
                    await self._notify_callbacks()

        self._timelapse_refresh_task = asyncio.create_task(refresh())

    async def stream_timelapse(
        self, filename: str, chunk_size: int = 1 << 16
    ) -> AsyncIterator[bytes]:
        """Yield a timelapse video from the printer in chunks."""
        path = _printer_file_path(filename)
        async with self._session.get(
            f"{self.base_url}/server/files/timelapse/{quote(path)}",
            headers=self.headers,
            # Large videos over Wi-Fi: no total limit, but don't hang on a stall
            timeout=aiohttp.ClientTimeout(total=None, sock_read=REQUEST_TIMEOUT * 3),
        ) as resp:
            _raise_for_status(resp)
            async for chunk in resp.content.iter_chunked(chunk_size):
                yield chunk

    def timelapse_url(self, filename: str) -> str:
        """Download URL of a file in Moonraker's "timelapse" root."""
        return f"{self.base_url}/server/files/timelapse/{quote(filename)}"

    def _object_fields(self) -> dict[str, list[str] | None]:
        """Objects to subscribe/query, with the fields wanted (None = all)."""
        fields: dict[str, list[str] | None] = dict.fromkeys(self._all_objects())
        if self._has_filament_config:
            fields[FILAMENT_CONFIG_OBJECT] = [
                *FILAMENT_CONFIG_FIELDS,
                *sm.PRINT_PREFERENCE_FIELDS,
            ]
        if sm.FILAMENT_DETECT_OBJECT in self._snapmaker_objects:
            fields[sm.FILAMENT_DETECT_OBJECT] = list(sm.FILAMENT_DETECT_FIELDS)
        if ex.BED_MESH_OBJECT in self._snapmaker_objects:
            # Not probed_matrix, profiles or progress: only what's shown
            fields[ex.BED_MESH_OBJECT] = list(ex.BED_MESH_FIELDS)
        return fields

    def _all_objects(self) -> list[str]:
        """Return the full list of objects to subscribe/query."""
        return (
            PRINTER_OBJECTS
            + self._filament_sensor_keys
            + self._temp_sensor_keys
            + self._chamber_heater_keys
            + self._chamber_filter_keys
            + self._chamber_device_keys
            + ([PURIFIER_OBJECT] if self._has_purifier else [])
            + ([EXCLUDE_OBJECT] if self._has_exclude_object else [])
            + sorted(self._snapmaker_objects)
        )

    # ------------------------------------------------------------------
    # WebSocket connection management
    # ------------------------------------------------------------------

    async def _ws_loop(self) -> None:
        """Main WebSocket reconnection loop."""
        delay = self._reconnect_delay
        while self._should_reconnect:
            self._ws_session_established = False
            try:
                await self._ws_connect()
                reason = "closed by the printer"
            except asyncio.CancelledError:
                self._on_disconnected()
                break
            except Exception as exc:  # noqa: BLE001
                reason = str(exc) or type(exc).__name__
            self._on_disconnected()
            if not self._should_reconnect:
                break
            self._ws_reconnects += 1
            self._last_ws_error = reason
            self._last_ws_error_at = time.time()
            # Back off only while connecting keeps failing; a connection that
            # was up starts again from the shortest delay. Always wait, so a
            # printer that accepts and immediately closes the socket can't
            # cause a tight reconnect loop.
            if self._ws_session_established:
                delay = self._reconnect_delay
            _LOGGER.warning(
                "WebSocket connection lost (%s). Reconnecting in %ds.", reason, delay
            )
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                break
            delay = min(delay * 2, self._max_reconnect_delay)

    async def _ws_connect(self) -> None:
        """Open and maintain a single WebSocket connection."""
        _LOGGER.debug("Connecting to Snapmaker U1 WebSocket: %s", self.ws_url)
        async with self._session.ws_connect(
            self.ws_url,
            headers=self.headers,
            heartbeat=20,
            timeout=aiohttp.ClientWSTimeout(ws_close=10),
        ) as ws:
            self._ws = ws
            self._connected = True
            self._last_ws_connected_at = time.time()
            _LOGGER.info("Snapmaker U1 WebSocket connected (%s)", self.host)

            await self._subscribe_objects()
            self._ws_session_established = True
            if self._ws_connected_once:
                # Reconnected (e.g. the printer was switched off and on):
                # refresh state and pick up objects that weren't there before.
                await self._check_objects_changed()
                await self._check_webcams_changed()
                await self.fetch_file_list()
                await self._fetch_component_state()
            self._ws_connected_once = True

            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    try:
                        await self._handle_ws_message(json.loads(msg.data))
                    except Exception as exc:  # noqa: BLE001 - keep reading
                        self._log_internal_error("handling a WebSocket message", exc)
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    _LOGGER.warning("WebSocket error: %s", ws.exception())
                    break
                elif msg.type in (
                    aiohttp.WSMsgType.CLOSE,
                    aiohttp.WSMsgType.CLOSING,
                    aiohttp.WSMsgType.CLOSED,
                ):
                    break

    def _next_id(self) -> int:
        self._request_id += 1
        return self._request_id

    async def _subscribe_objects(self) -> None:
        """Send printer.objects.subscribe via WebSocket."""
        objects_param = self._object_fields()
        payload = {
            "jsonrpc": "2.0",
            "method": WS_METHOD_SUBSCRIBE,
            "params": {"objects": objects_param},
            "id": self._next_id(),
        }
        await self._ws.send_str(json.dumps(payload))

    # ------------------------------------------------------------------
    # Message handling
    # ------------------------------------------------------------------

    async def _handle_ws_message(self, msg: dict[str, Any]) -> None:
        """Dispatch an incoming WebSocket message."""
        if "error" in msg and "id" in msg:
            self._log_ws_error(msg)
            req_id = msg.get("id")
            if req_id and req_id in self._pending_requests:
                self._pending_requests.pop(req_id).set_exception(
                    RuntimeError(str(msg["error"]))
                )
            return

        if "result" in msg:
            # Response to a previous request (e.g., subscription ack)
            result = msg["result"]
            if isinstance(result, dict) and isinstance(result.get("status"), dict):
                await self._process_status(result["status"])
            req_id = msg.get("id")
            if req_id and req_id in self._pending_requests:
                self._pending_requests.pop(req_id).set_result(result)
            return

        method = msg.get("method", "")
        params = msg.get("params", [])

        if method == WS_NOTIFY_STATUS_UPDATE and params:
            await self._process_status(params[0])

        elif method == WS_NOTIFY_KLIPPY_READY:
            self._data.klipper_state = KLIPPER_READY
            self._data.klipper_message = "Klipper ready"
            await self._notify_callbacks()
            # Klipper restarted: resubscribe (Moonraker drops subscriptions) and
            # check whether new heaters/sensors appeared.
            await self._subscribe_objects()
            await self._check_objects_changed()

        elif method in (WS_NOTIFY_KLIPPY_SHUTDOWN, WS_NOTIFY_KLIPPY_DISCONNECTED):
            self._data.klipper_state = KLIPPER_SHUTDOWN
            self._data.klipper_message = "Klipper disconnected"
            await self._notify_callbacks()

        elif method == WS_NOTIFY_FILELIST_CHANGED:
            # A file was uploaded, deleted or moved on the printer
            changed = await self._apply_file_list_change(params)
            if self._apply_timelapse_file_change(params):
                changed = True
            if changed:
                await self._notify_callbacks()
            info = params[0] if params and isinstance(params[0], dict) else {}
            if info.get("action") in _STORAGE_CHANGING_ACTIONS:
                self._schedule_storage_refresh()

        elif method == WS_NOTIFY_ACTIVE_SPOOL_SET:
            info = params[0] if params and isinstance(params[0], dict) else {}
            self._data.active_spool_id = info.get("spool_id") or None
            await self._notify_callbacks()

        elif method == WS_NOTIFY_SPOOLMAN_STATUS:
            info = params[0] if params and isinstance(params[0], dict) else {}
            if "spoolman_connected" in info:
                self._data.spoolman_connected = bool(info["spoolman_connected"])
                await self._notify_callbacks()

        elif method == WS_NOTIFY_TIMELAPSE_EVENT:
            info = params[0] if params and isinstance(params[0], dict) else {}
            if (
                info.get("action") == "render"
                and info.get("status") == "success"
                and info.get("filename")
            ):
                self._data.last_timelapse = str(info["filename"])
                await self._notify_callbacks()

        elif method == WS_NOTIFY_PROC_STAT_UPDATE:
            # About once a second: pass on a changed (whole-degree) temperature,
            # and CPU and memory use at most every HOST_LOAD_NOTIFY_INTERVAL
            host = self._data.host
            notify = False
            temp = sm.cpu_temperature(params)
            if temp is not None and temp != host.cpu_temperature:
                host.cpu_temperature = temp
                notify = True
            ex.update_host_load(host, params)
            load = (host.cpu_usage, host.memory_usage)
            now = time.monotonic()
            if (
                load != self._host_load_sent
                and now - self._host_load_notified >= HOST_LOAD_NOTIFY_INTERVAL
            ):
                notify = True
            if notify:
                if load != self._host_load_sent:
                    self._host_load_notified = now
                    self._host_load_sent = load
                await self._notify_callbacks()

        elif method == WS_NOTIFY_FILE_PULL_PROGRESS:
            ex.update_cloud_download(self._data, params)
            await self._notify_callbacks()

        elif method == WS_NOTIFY_HISTORY_CHANGED:
            # A print just finished; refresh state, totals and file list
            await self._fetch_printer_state()
            await self.fetch_host_stats()
            if await self.fetch_history_totals():
                await self._notify_callbacks()
            await self.fetch_file_list()
            self._schedule_timelapse_refresh()

    def _log_internal_error(self, what: str, exc: Exception) -> None:
        """Log a failure in the integration's own code, keeping the traceback.

        The WebSocket loop and the data callbacks must carry on after one
        (a single bad message mustn't stop the updates), but a parsing bug or
        a failing entity update used to be logged at debug only, so values
        silently stopped updating. The first time each error is seen it is a
        warning with the traceback; repeats (one per message) go to debug.
        """
        key = f"{what}: {type(exc).__name__}: {exc}"
        if (
            key in self._internal_errors_seen
            or len(self._internal_errors_seen) >= _MAX_LOGGED_ERRORS
        ):
            _LOGGER.debug("Error %s: %s", what, exc, exc_info=True)
            return
        self._internal_errors_seen.add(key)
        _LOGGER.warning("Error %s: %s", what, exc, exc_info=True)

    def _log_ws_error(self, msg: dict[str, Any]) -> None:
        """Log a request the printer rejected over the WebSocket.

        A warning the first time each error is seen, then debug: the camera
        asks for a frame on every snapshot, and the same rejection would
        otherwise flood the log.
        """
        error = msg.get("error")
        if isinstance(error, dict):
            text = f"{error.get('message', '')} (code {error.get('code')})"
        else:
            text = str(error)
        level = logging.DEBUG if text in self._ws_errors_seen else logging.WARNING
        self._ws_errors_seen.add(text)
        _LOGGER.log(
            level, "Printer rejected WebSocket request %s: %s", msg.get("id"), text
        )

    async def _process_status(self, status: dict[str, Any]) -> None:
        """Parse a Moonraker status dict and update the data model."""
        changed = False
        instant_change = False

        if "webhooks" in status:
            wh = status["webhooks"]
            if "state" in wh:
                self._data.klipper_state = wh["state"]
            if "state_message" in wh:
                self._data.klipper_message = wh["state_message"]
            instant_change = True

        if "print_stats" in status:
            ps = status["print_stats"]
            if self._update_print_stats_state(ps):
                # Print events and the print state shouldn't wait out the
                # refresh interval
                instant_change = True

            if "total_duration" in ps:
                self._data.print_stats.total_duration = ps["total_duration"]
            if "print_duration" in ps:
                self._data.print_stats.print_duration = ps["print_duration"]
            if "filament_used" in ps:
                self._data.print_stats.filament_used = ps["filament_used"]
            if "info" in ps:
                info = ps["info"] or {}
                self._data.print_stats.current_layer = info.get("current_layer") or 0
                self._data.print_stats.total_layer = info.get("total_layer") or 0
            sm.update_print_error(self._data, ps)
            changed = True

        if "virtual_sdcard" in status:
            vsd = status["virtual_sdcard"]
            if "progress" in vsd:
                self._data.virtual_sdcard.progress = vsd["progress"]
            if "is_active" in vsd:
                self._data.virtual_sdcard.is_active = vsd["is_active"]
            if "file_position" in vsd:
                self._data.virtual_sdcard.file_position = vsd["file_position"]
            if "file_size" in vsd:
                self._data.virtual_sdcard.file_size = vsd["file_size"]
            if "pl_env_valid" in vsd:
                self._data.virtual_sdcard.recoverable = bool(vsd["pl_env_valid"])
            changed = True

        # Handle up to 4 extruders (extruder, extruder1, extruder2, extruder3)
        for i in range(4):
            key = "extruder" if i == 0 else f"extruder{i}"
            if key in status:
                ext = status[key]
                if key not in self._data.extruders:
                    self._data.extruders[key] = ExtruderData()
                    if i + 1 > self._data.extruder_count:
                        self._data.extruder_count = i + 1
                ed = self._data.extruders[key]
                if "temperature" in ext:
                    ed.temperature = round(ext["temperature"], 1)
                if "target" in ext:
                    ed.target = round(ext["target"], 1)
                if "power" in ext:
                    ed.power = ext["power"]
                if "can_extrude" in ext:
                    ed.can_extrude = ext["can_extrude"]
                sm.update_extruder_extras(ed, ext)
                changed = True

        if "heater_bed" in status:
            bed = status["heater_bed"]
            if "temperature" in bed:
                self._data.heater_bed.temperature = round(bed["temperature"], 1)
            if "target" in bed:
                self._data.heater_bed.target = round(bed["target"], 1)
            if "power" in bed:
                self._data.heater_bed.power = bed["power"]
            changed = True

        if "toolhead" in status:
            th = status["toolhead"]
            if "position" in th:
                self._data.toolhead.position = th["position"]
            if "homed_axes" in th:
                self._data.toolhead.homed_axes = th["homed_axes"]
            if "max_velocity" in th:
                self._data.toolhead.max_velocity = th["max_velocity"]
            if "max_accel" in th:
                self._data.toolhead.max_accel = th["max_accel"]
            if "extruder" in th:
                self._data.toolhead.active_extruder = th["extruder"]
            changed = True

        if "gcode_move" in status:
            gm = status["gcode_move"]
            if "speed_factor" in gm:
                self._data.gcode_move.speed_factor = gm["speed_factor"]
            if "extrude_factor" in gm:
                self._data.gcode_move.extrude_factor = gm["extrude_factor"]
            changed = True

        if "fan" in status:
            fan = status["fan"]
            if "speed" in fan:
                self._data.fan.speed = round(fan["speed"] * 100, 1)
            changed = True

        if "display_status" in status:
            ds = status["display_status"]
            if "message" in ds:
                self._data.display_message = ds.get("message") or ""
            changed = True

        if "idle_timeout" in status:
            it = status["idle_timeout"]
            if "state" in it:
                self._data.idle_timeout.state = it["state"]
            if "printing_time" in it:
                self._data.idle_timeout.printing_time = it["printing_time"]
            changed = True

        if "led cavity_led" in status:
            # Klipper reports color_data as [[R, G, B, W]]. The U1 drives the
            # cavity lamp on the WHITE channel alone, so a lit chamber reads
            # [0.0, 0.0, 0.0, 1.0] – any channel above zero counts as on.
            color_data = status["led cavity_led"].get("color_data")
            if color_data:
                self._data.work_light_on = any(
                    (value or 0) > 0 for channel in color_data for value in channel
                )
                instant_change = True

        # Dynamic filament switch sensors
        for key in self._filament_sensor_keys:
            if key in status:
                fs = status[key]
                if key not in self._data.filament_sensors:
                    self._data.filament_sensors[key] = FilamentSensor()
                sensor = self._data.filament_sensors[key]
                if "enabled" in fs:
                    sensor.enabled = fs["enabled"]
                if "filament_detected" in fs:
                    sensor.filament_detected = fs["filament_detected"]
                instant_change = True

        # Dynamic temperature sensors (chamber, MCU, etc.)
        for key in self._temp_sensor_keys:
            if key in status:
                ts = status[key]
                if "temperature" in ts:
                    self._data.chamber_sensors[key] = round(ts["temperature"], 1)
                changed = True

        if FILAMENT_CONFIG_OBJECT in status:
            self._update_filament_slots(status[FILAMENT_CONFIG_OBJECT])
            sm.update_print_preferences(self._data, status[FILAMENT_CONFIG_OBJECT])
            changed = True

        if self._process_snapmaker_objects(status):
            changed = True

        # Chamber heaters (Panda Breath / DragonBreath via heater_generic)
        for key in self._chamber_heater_keys:
            if key in status:
                hs = status[key]
                heater = self._data.chamber_heaters.setdefault(key, ChamberHeaterData())
                if "temperature" in hs:
                    heater.temperature = round(hs["temperature"], 1)
                if "target" in hs:
                    heater.target = round(hs["target"], 1)
                if "power" in hs:
                    heater.power = hs["power"]
                changed = True

        for key in self._chamber_filter_keys:
            if key in status and "value" in status[key]:
                self._data.chamber_filters[key] = (status[key]["value"] or 0) > 0
                changed = True

        for key in self._chamber_device_keys:
            if isinstance(status.get(key), dict):
                device = self._data.chamber_devices.setdefault(key, ChamberDeviceData())
                self._update_chamber_device(device, status[key])
                changed = True

        if EXCLUDE_OBJECT in status and self._data.exclude_object is not None:
            eo = status[EXCLUDE_OBJECT]
            target = self._data.exclude_object
            if isinstance(eo.get("objects"), list):
                target.objects = [
                    str(o.get("name")) for o in eo["objects"] if isinstance(o, dict) and o.get("name")
                ]
            if isinstance(eo.get("excluded_objects"), list):
                target.excluded = [str(o) for o in eo["excluded_objects"]]
            if "current_object" in eo:
                target.current = eo["current_object"] or None
            changed = True

        if PURIFIER_OBJECT in status and self._data.top_cover is not None:
            self._update_top_cover(status[PURIFIER_OBJECT])
            changed = True

        if changed and not instant_change:
            wait = self.refresh_interval - (time.monotonic() - self._last_refresh)
            if self.refresh_interval <= 0 or wait <= 0:
                instant_change = True
            elif self._flush_handle is None:
                # Send it when the interval ends, even if nothing else comes
                self._flush_handle = asyncio.get_running_loop().call_later(
                    wait, self._flush_withheld_update
                )
        if instant_change:
            await self._send_update()

    async def _send_update(self) -> None:
        """Pass the data on now; this covers any withheld update."""
        if self._flush_handle is not None:
            self._flush_handle.cancel()
            self._flush_handle = None
        self._last_refresh = time.monotonic()
        await self._notify_callbacks()

    def _flush_withheld_update(self) -> None:
        self._flush_handle = None
        self._run_in_background(self._send_update())

    def _update_print_stats_state(self, ps: dict[str, Any]) -> bool:
        """Apply print_stats' state and file name; True when the state changed.

        Fetches the file's metadata for a new file, and again when a print of
        the same file starts (it may have been sliced again). Full status
        updates (HTTP polls, WebSocket reconnects) repeat the file name, and
        don't fetch it again.
        """
        stats = self._data.print_stats
        previous_state = stats.state
        if "state" in ps:
            stats.state = ps["state"]
        fetch = False
        if "filename" in ps:
            filename = ps.get("filename") or ""
            if filename != stats.filename:
                stats.filename = filename
                stats.filament_total = None
                stats.estimated_time = None
                stats.filament_weight = None
                fetch = bool(filename)
        state_changed = stats.state != previous_state
        if (
            state_changed
            and stats.state == STATE_PRINTING
            and previous_state != STATE_PAUSED
            and stats.filename
        ):
            fetch = True
        if fetch:
            self._run_in_background(self._fetch_file_metadata(stats.filename))
        return state_changed

    def _process_snapmaker_objects(self, status: dict[str, Any]) -> bool:
        """Snapmaker's own objects (machine state, AI checks, feeders...)."""
        changed = False
        for name, update in (
            (sm.MACHINE_STATE_OBJECT, sm.update_machine_state),
            (sm.DEFECT_DETECTION_OBJECT, sm.update_defect_detection),
            (sm.FILAMENT_DETECT_OBJECT, sm.update_spool_tags),
            *((feeder, sm.update_feeder) for feeder in sm.FEEDER_OBJECTS),
        ):
            if isinstance(status.get(name), dict):
                update(self._data, status[name])
                changed = True
        if isinstance(status.get(sm.CAVITY_FAN_OBJECT), dict):
            self._data.cavity_fan = sm.update_generic_fan(
                self._data.cavity_fan, status[sm.CAVITY_FAN_OBJECT]
            )
            changed = True
        if isinstance(status.get(ex.BED_MESH_OBJECT), dict):
            ex.update_bed_mesh(self._data, status[ex.BED_MESH_OBJECT])
            changed = True
        if isinstance(status.get(ex.TIMELAPSE_OBJECT), dict):
            ex.update_timelapse(self._data, status[ex.TIMELAPSE_OBJECT])
            changed = True
        for name, value in status.items():
            index = ex.tangle_sensor_index(name)
            if index is not None and isinstance(value, dict):
                ex.update_tangle_factor(self._data, index, value)
                changed = True
        return changed

    def has_tangle_sensor(self, index: int) -> bool:
        """Whether nozzle T<index> has a tangle detector."""
        return any(ex.tangle_sensor_index(o) == index for o in self._snapmaker_objects)

    def _update_top_cover(self, ps: dict[str, Any]) -> None:
        """Merge a (possibly partial) purifier status update."""
        cover = self._data.top_cover
        if "power_detected" in ps:
            cover.detected = bool(ps["power_detected"])
            if (
                self._top_cover_at_setup is not None
                and cover.detected != self._top_cover_at_setup
            ):
                # Cover plugged in or removed: reload to add/remove its entities.
                _LOGGER.info(
                    "Snapmaker U1 Top Cover %s; reloading",
                    "connected" if cover.detected else "disconnected",
                )
                self._top_cover_at_setup = cover.detected
                self._fire_objects_changed()
        if "mode" in ps:
            cover.mode = int(ps["mode"] or 0)
        if "desired_chamber_temp" in ps:
            cover.desired_temp = ps["desired_chamber_temp"] or 0.0
        if "inner_fan_work_time" in ps:
            cover.filter_seconds = ps["inner_fan_work_time"] or 0.0
        if "inner_fan_rpm" in ps:
            cover.circulation_rpm = ps["inner_fan_rpm"]
        for field_name, speed_attr, delay_attr in (
            ("exhaust_fan", "exhaust_speed", "exhaust_delay"),
            ("inner_fan", "circulation_speed", "circulation_delay"),
        ):
            fan = ps.get(field_name)
            if isinstance(fan, dict):
                if "speed" in fan:
                    setattr(cover, speed_attr, fan["speed"] or 0.0)
                if "delay" in fan:
                    setattr(cover, delay_attr, int(fan["delay"] or 0))

    def _update_filament_slots(self, config: dict[str, Any]) -> None:
        """Merge a (possibly partial) print_task_config update into the slots."""

        def known(value: Any) -> str | None:
            # Snapmaker writes the literal "NONE" for unknown values.
            if not isinstance(value, str) or not value.strip() or value.upper() == "NONE":
                return None
            return value.strip()

        for i in range(4):
            slot = self._data.filament_slots.setdefault(i, FilamentSlot())

            def item(field_name: str):
                values = config.get(field_name)
                return values[i] if isinstance(values, list) and i < len(values) else ...

            if (v := item("filament_vendor")) is not ...:
                slot.vendor = known(v)
            if (v := item("filament_type")) is not ...:
                slot.material = known(v)
            if (v := item("filament_sub_type")) is not ...:
                slot.sub_type = known(v)
            if (v := item("filament_color_rgba")) is not ...:
                rgba = str(v or "").strip().lstrip("#")
                if re.fullmatch(r"[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?", rgba):
                    slot.color = f"#{rgba[:6].upper()}"
                    slot.alpha = int(rgba[6:8], 16) if len(rgba) == 8 else 255
                else:
                    slot.color = None
            if (v := item("filament_exist")) is not ...:
                slot.loaded = bool(v)
            if (v := item("filament_official")) is not ...:
                slot.official = bool(v)

    async def _notify_callbacks(self) -> None:
        for cb in list(self._callbacks):
            try:
                if inspect.iscoroutinefunction(cb):
                    await cb(self._data)
                else:
                    cb(self._data)
            except Exception as exc:  # noqa: BLE001 - other callbacks still run
                self._log_internal_error("passing on printer data", exc)

    # ------------------------------------------------------------------
    # HTTP helpers
    # ------------------------------------------------------------------

    async def _get(self, endpoint: str, params: dict | None = None) -> dict:
        url = f"{self.base_url}{endpoint}"
        async with self._session.get(
            url,
            headers=self.headers,
            params=params,
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
        ) as resp:
            _raise_for_status(resp)
            return await resp.json()

    async def _post(
        self,
        endpoint: str,
        data: dict | None = None,
        timeout: float = REQUEST_TIMEOUT,
    ) -> dict:
        url = f"{self.base_url}{endpoint}"
        async with self._session.post(
            url,
            headers=self.headers,
            json=data or {},
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp:
            _raise_for_status(resp)
            if resp.content_length == 0 or resp.status == 204:
                return {}
            return await resp.json()

    # ------------------------------------------------------------------
    # Data fetching
    # ------------------------------------------------------------------

    async def _fetch_printer_info(self) -> None:
        """Fetch static printer identity from /printer/info."""
        try:
            data = await self._get(ENDPOINT_PRINTER_INFO)
            result = data.get("result", {})
            self._data.firmware_version = result.get("software_version", "")
            hostname = result.get("hostname", "")
            if hostname:
                self._data.printer_name = hostname
        except SnapmakerAuthError:
            raise
        except Exception as exc:
            _LOGGER.debug("Could not fetch printer info: %s", exc)

    async def _fetch_file_metadata(self, filename: str) -> None:
        """Fetch a file's metadata without blocking status processing."""
        try:
            _LOGGER.debug("Fetching metadata for file: %s", filename)
            data = await self._get(
                ENDPOINT_FILES_METADATA, params={"filename": filename}
            )
            stats = self._data.print_stats
            if filename != stats.filename:
                return  # another file started meanwhile
            result = data.get("result")
            if not isinstance(result, dict):
                result = {}
            stats.filament_total = _positive_float(result.get("filament_total"))
            stats.estimated_time = _positive_float(result.get("estimated_time"))
            stats.filament_weight = _positive_float(result.get("filament_weight_total"))
            await self._send_update()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _LOGGER.debug(
                "Could not fetch metadata for G-code file %s: %s", filename, exc
            )

    async def _fetch_printer_state(self) -> None:
        """Fetch current printer state via HTTP (used for init and fallback)."""
        params = {
            obj: ",".join(fields) if fields else ""
            for obj, fields in self._object_fields().items()
        }
        data = await self._get(ENDPOINT_PRINTER_OBJECTS_QUERY, params=params)
        status = data.get("result", {}).get("status", {})
        await self._process_status(status)

    async def fetch_state(self) -> None:
        """Public wrapper – refresh printer state via HTTP."""
        await self._fetch_printer_state()

    def _apply_timelapse_file_change(self, params: Any) -> bool:
        """A new video in the "timelapse" root becomes the last timelapse."""
        if not self.has_timelapse:
            return False
        info = params[0] if isinstance(params, list) and params and isinstance(params[0], dict) else {}
        item = info.get("item") if isinstance(info.get("item"), dict) else {}
        path = item.get("path") if isinstance(item.get("path"), str) else ""
        if (
            info.get("action") in ("create_file", "move_file")
            and item.get("root") == "timelapse"
            and _is_video(path)
            and path != self._data.last_timelapse
        ):
            self._data.last_timelapse = path
            return True
        return False

    async def _apply_file_list_change(self, params: Any) -> bool:
        """Update the cached file list from a notify_filelist_changed payload.

        Returns True when the list changed. File and directory events are
        applied from the payload; only root_update (or an unknown action)
        schedules a rate-limited full refresh.
        """
        info = params[0] if isinstance(params, list) and params and isinstance(params[0], dict) else {}
        action = info.get("action", "")
        item = info.get("item") if isinstance(info.get("item"), dict) else {}
        source = info.get("source_item") if isinstance(info.get("source_item"), dict) else {}
        item_in_gcodes = item.get("root", "gcodes") == "gcodes"
        source_in_gcodes = bool(source) and source.get("root", "gcodes") == "gcodes"
        path = item.get("path") if isinstance(item.get("path"), str) else ""
        src = source.get("path") if isinstance(source.get("path"), str) else ""

        def is_gcode(name: str) -> bool:
            return bool(name) and name.lower().endswith(GCODE_EXTENSIONS)

        files = list(self._data.available_files)
        if action in ("move_file", "move_dir"):
            # Moves can cross roots: drop the source if it was in gcodes, add
            # the destination if it lands in gcodes.
            if not item_in_gcodes and not source_in_gcodes:
                return False
            if action == "move_file":
                if source_in_gcodes and src in files:
                    files.remove(src)
                if item_in_gcodes and is_gcode(path):
                    if path in files:
                        files.remove(path)
                    files.insert(0, path)
            else:
                if item_in_gcodes and not source_in_gcodes:
                    # A folder arrived from another root; the notice doesn't
                    # list its files, so fetch the list (rate-limited).
                    self._schedule_file_list_refresh()
                    return False
                old_prefix = src.rstrip("/") + "/"
                new_prefix = path.rstrip("/") + "/"
                moved = []
                for f in files:
                    if source_in_gcodes and f.startswith(old_prefix):
                        if item_in_gcodes:
                            moved.append(new_prefix + f[len(old_prefix):])
                        continue  # moved out of gcodes, or renamed below
                    moved.append(f)
                files = moved
        elif not item_in_gcodes:
            return False  # config files, logs, timelapses, ...
        elif action in ("create_file", "modify_file"):
            if not is_gcode(path):
                return False  # thumbnails, metadata, ...
            if path in files:
                files.remove(path)
            files.insert(0, path)  # newest first, like Moonraker's list
        elif action == "delete_file":
            if path not in files:
                return False
            files.remove(path)
        elif action == "create_dir":
            return False
        elif action == "delete_dir":
            prefix = path.rstrip("/") + "/"
            files = [f for f in files if not f.startswith(prefix)]
        else:
            # root_update or something new: refresh the full list, unless
            # this is just the echo of our own request.
            if (
                self._file_list_fetched_at is not None
                and time.monotonic() - self._file_list_fetched_at < FILE_LIST_ECHO_WINDOW
            ):
                return False
            self._schedule_file_list_refresh()
            return False

        if files == self._data.available_files:
            return False
        self._data.available_files = files
        return True

    def _schedule_storage_refresh(self) -> None:
        """Read the free storage again once a burst of file changes is over.

        It used to be read only at setup, on reconnecting and after a print,
        so Free Storage stayed wrong for hours after an upload or a delete.
        One read per burst: changes while it waits are covered by it.
        """
        if self._storage_refresh_task and not self._storage_refresh_task.done():
            return

        async def refresh() -> None:
            await asyncio.sleep(STORAGE_REFRESH_DELAY)
            before = (self._data.host.storage_free, self._data.host.storage_total)
            try:
                await self._fetch_storage_space()
            except SnapmakerAuthError as exc:
                _LOGGER.debug("Could not read the storage space: %s", exc)
                return
            if (self._data.host.storage_free, self._data.host.storage_total) != before:
                await self._notify_callbacks()

        self._storage_refresh_task = self._run_in_background(refresh())

    def _schedule_file_list_refresh(self) -> None:
        """Re-fetch the file list once, no sooner than the minimum interval."""
        if self._file_list_refresh_task and not self._file_list_refresh_task.done():
            return
        delay = 0.0
        if self._file_list_fetched_at is not None:
            delay = max(
                0.0,
                self._file_list_fetched_at + FILE_LIST_MIN_REFRESH_INTERVAL - time.monotonic(),
            )

        async def refresh() -> None:
            await asyncio.sleep(delay)
            await self.fetch_file_list()
            await self._notify_callbacks()

        self._file_list_refresh_task = asyncio.create_task(refresh())

    async def fetch_file_list(self) -> None:
        """Fetch available G-code files and update the data model."""
        self._file_list_fetched_at = time.monotonic()
        try:
            data = await self._get(ENDPOINT_FILES_LIST)
            files = data.get("result", [])
            # Moonraker reports each file's name as "path" (older releases
            # used "filename") and already sorts newest first; keep that order.
            # Don't drop dot-paths: the U1 lists USB-drive files under
            # ".udisk/", and Moonraker already filters reserved directories.
            names = []
            for f in files:
                if not isinstance(f, dict):
                    continue
                name = f.get("path") or f.get("filename")
                if isinstance(name, str) and name:
                    names.append(name)
            self._data.available_files = names
            # Count the echo window from when the list arrived, not when asked.
            self._file_list_fetched_at = time.monotonic()
            _LOGGER.debug("Fetched %d G-code files", len(self._data.available_files))
        except Exception as exc:
            _LOGGER.debug("Could not fetch file list: %s", exc)

    # ------------------------------------------------------------------
    # Printer control commands
    # ------------------------------------------------------------------

    async def delete_file(self, filename: str) -> None:
        """Delete a G-code file from the printer.

        Refuses the file of the print that is running or paused.
        """
        path = _printer_file_path(filename)
        self._refuse_printing_file(path)
        async with self._session.delete(
            f"{self.base_url}{ENDPOINT_FILES_GCODES}{quote(path)}",
            headers=self.headers,
            timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
        ) as resp:
            _raise_for_status(resp)

    async def pause_print(self) -> None:
        """Pause the active print."""
        await self._post(ENDPOINT_PRINT_PAUSE, timeout=COMMAND_TIMEOUT)

    async def resume_print(self) -> None:
        """Resume a paused print."""
        await self._post(ENDPOINT_PRINT_RESUME, timeout=COMMAND_TIMEOUT)

    async def cancel_print(self) -> None:
        """Cancel the active print."""
        await self._post(ENDPOINT_PRINT_CANCEL, timeout=COMMAND_TIMEOUT)

    async def emergency_stop(self) -> None:
        """Trigger an emergency stop (halts all motion immediately)."""
        await self._post(ENDPOINT_EMERGENCY_STOP)

    async def restart_klipper(self) -> None:
        """Restart the Klipper firmware process."""
        await self._post(ENDPOINT_PRINTER_RESTART)

    async def execute_gcode(self, script: str) -> None:
        """Send a G-code command or macro."""
        await self._post(
            ENDPOINT_GCODE_SCRIPT, {"script": script}, timeout=COMMAND_TIMEOUT
        )

    async def home_axes(self, axes: str = "") -> None:
        """Home one or more axes. Pass 'X', 'Y', 'Z' or leave empty for all."""
        gcode = f"G28 {axes}".strip()
        await self.execute_gcode(gcode)

    async def set_bed_temperature(self, temp: float) -> None:
        """Set the heated bed target temperature."""
        await self.execute_gcode(f"M140 S{temp}")

    async def set_nozzle_temperature(self, temp: float, index: int = 0) -> None:
        """Set the nozzle target temperature (index 0–3 for T0–T3).

        Addresses the heater directly. Selecting the tool first (``T1`` then
        ``M104``) made the U1 physically change tools just to set a
        temperature, even in the middle of a print.
        """
        if not (0 <= index <= 3):
            raise ValueError(f"Extruder index must be 0–3, got {index}")
        heater = "extruder" if index == 0 else f"extruder{index}"
        await self.execute_gcode(
            f"SET_HEATER_TEMPERATURE HEATER={heater} TARGET={temp}"
        )

    async def set_fan_speed(self, speed_pct: int) -> None:
        """Set part-cooling fan speed (0–100 %)."""
        # M106 sets the active toolhead's part fan. Round, so the value set
        # reads back the same (29 % was S73, which reads as 28.6 %).
        pwm = round(speed_pct / 100 * 255)
        await self.execute_gcode(f"M106 S{pwm}")

    async def set_speed_factor(self, speed_pct: int) -> None:
        """Set print speed override via M220 (10–200 %)."""
        await self.execute_gcode(f"M220 S{speed_pct}")

    async def set_flow_rate(self, flow_pct: int) -> None:
        """Set extrusion flow-rate override via M221 (50–150 %)."""
        await self.execute_gcode(f"M221 S{flow_pct}")

    async def set_work_light(self, on: bool) -> None:
        """Toggle the cavity/work light.

        M355 is a Marlin case-light command and is a no-op on the U1's
        Klipper firmware; the light is actually the cavity_led RGBW LED,
        controlled via SET_LED.
        """
        level = "1" if on else "0"
        await self.execute_gcode(
            f"SET_LED LED=cavity_led RED={level} GREEN={level} BLUE={level} WHITE={level}"
        )

    async def set_chamber_heater_temperature(self, heater_key: str, temp: float) -> None:
        """Set a chamber heater target; 0 turns it off.

        ``heater_key`` is the Klipper object name, e.g. "heater_generic panda_breath".
        Klipper rejects non-zero targets outside min_temp..max_temp, so those
        raise ValueError here instead of being sent.
        """
        heater = self._data.chamber_heaters.get(heater_key)
        if heater is not None and temp and not heater.min_temp <= temp <= heater.max_temp:
            raise ValueError(
                f"Target must be 0 (off) or between {heater.min_temp:g} and "
                f"{heater.max_temp:g} °C"
            )
        name = heater_key.split(" ", 1)[-1]
        await self.execute_gcode(f"SET_HEATER_TEMPERATURE HEATER={name} TARGET={temp:g}")

    @staticmethod
    def _update_chamber_device(device: ChamberDeviceData, st: dict[str, Any]) -> None:
        """Apply a panda_breath / dragonbreath status update (fields as published)."""
        if "connected" in st:
            device.connected = bool(st["connected"])
        # DragonBreath
        for src, attr in (("fault", "fault"), ("inhibited", "inhibited"), ("heating", "heating")):
            if src in st:
                setattr(device, attr, bool(st[src]))
        for src, attr in (
            ("fault_reason", "fault_reason"),
            ("fan_reason", "blower_reason"),
            ("chamber_status", "chamber_status"),
            ("ptc_status", "element_status"),
            ("firmware_version", "firmware_version"),
        ):
            if src in st:
                setattr(device, attr, str(st[src]) if st[src] not in (None, "") else None)
        if isinstance(st.get("ptc_temp"), (int, float)):
            device.element_temperature = round(st["ptc_temp"], 1)
        if isinstance(st.get("fan_percent"), (int, float)):
            device.blower_percent = int(st["fan_percent"])
        # Panda Breath filament drying
        if "filament_drying_active" in st:
            device.drying = bool(st["filament_drying_active"])
        for src, attr in (
            ("filament_temp", "drying_temperature"),
            ("filament_timer", "drying_hours"),
            ("remaining_seconds", "drying_remaining"),
        ):
            if isinstance(st.get(src), (int, float)):
                setattr(device, attr, int(st[src]))

    async def start_filament_drying(self, temperature: float, hours: float) -> None:
        """Start a Panda Breath filament drying cycle (stock Panda firmware only)."""
        if PANDA_BREATH_OBJECT not in self._chamber_device_keys:
            raise ValueError("No Panda Breath is set up on this printer")
        if not 0 < temperature <= PANDA_BREATH_DRY_TEMP_MAX:
            raise ValueError(f"Drying temperature must be 1–{PANDA_BREATH_DRY_TEMP_MAX} °C")
        if not PANDA_BREATH_DRY_HOURS_MIN <= hours <= PANDA_BREATH_DRY_HOURS_MAX:
            raise ValueError(
                f"Drying time must be {PANDA_BREATH_DRY_HOURS_MIN}–"
                f"{PANDA_BREATH_DRY_HOURS_MAX} hours"
            )
        await self.execute_gcode(
            f"PANDA_BREATH_DRY_START TEMP={int(temperature)} HOURS={int(hours)}"
        )

    async def stop_filament_drying(self) -> None:
        """Stop a Panda Breath filament drying cycle."""
        await self.execute_gcode("PANDA_BREATH_DRY_STOP")

    async def reset_dragonbreath_fault(self) -> None:
        """Clear a latched DragonBreath fault."""
        if DRAGONBREATH_OBJECT not in self._chamber_device_keys:
            raise ValueError("No DragonBreath is set up on this printer")
        await self.execute_gcode("DRAGONBREATH_RESET")

    async def set_chamber_filter(self, pin_key: str, on: bool) -> None:
        """Turn a chamber filter output_pin on or off (e.g. DragonBreath filter)."""
        name = pin_key.split(" ", 1)[-1]
        await self.execute_gcode(f"SET_PIN PIN={name} VALUE={1 if on else 0}")

    async def set_top_cover_mode(self, mode: int) -> None:
        """Switch the Top Cover purifier mode (same settings as Snapmaker's slicer)."""
        commands = {
            0: "SET_PURIFIER_MODE MODE=0",
            # Cooling: exhaust fan, speeds up above 42 °C (PLA/PETG/TPU)
            1: "SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=42 ALARM_TEMP=48 FAN_SPEED=0.6",
            # Preheat / keep warm: circulate through the filter, no exhaust
            2: "SET_PURIFIER_MODE MODE=2 FAN_SPEED=0.6",
            3: "SET_PURIFIER_MODE MODE=3 DESIRE_TEMP=45 FAN_SPEED=0.6",
        }
        if mode not in commands:
            raise ValueError(f"Unknown Top Cover mode {mode}")
        await self.execute_gcode(commands[mode])

    async def set_top_cover_fan(self, fan: str, percent: float) -> None:
        """Set the Top Cover exhaust or circulation fan (0–100 %).

        ``fan`` is "exhaust" or "inner". The firmware normally keeps a fan
        running for its delay-off time after it is set to 0; switching it off
        from Home Assistant should be immediate, so the delay is cleared for
        that command and restored afterwards.
        """
        if fan not in ("exhaust", "inner"):
            raise ValueError(f"Unknown Top Cover fan {fan}")
        percent = max(0.0, min(100.0, percent))
        if percent > 0:
            await self.execute_gcode(
                f"SET_PURIFIER FAN={fan} SPEED={percent / 100:.2f}"
            )
            return
        cover = self._data.top_cover
        delay = 0
        if cover is not None:
            delay = cover.exhaust_delay if fan == "exhaust" else cover.circulation_delay
        script = f"SET_PURIFIER FAN={fan} SPEED=0 DELAY_OFF=0"
        if delay:
            script += f"\nSET_PURIFIER FAN={fan} DELAY_OFF={delay}"
        await self.execute_gcode(script)

    async def reset_top_cover_filter(self) -> None:
        """Reset the filter usage counter after fitting a new filter."""
        await self.execute_gcode("SET_PURIFIER FAN=inner WORK=0")

    async def exclude_object(self, name: str) -> None:
        """Stop printing one labelled object of the current print."""
        objects = self._data.exclude_object
        if objects is None or name not in objects.objects:
            raise ValueError(f"No object named {name!r} in the current print")
        if any(ch.isspace() for ch in name):
            raise ValueError(f"Object name {name!r} contains spaces")
        await self.execute_gcode(f"EXCLUDE_OBJECT NAME={name}")

    async def set_active_spool(self, spool_id: int | None) -> None:
        """Set (or with None/0 clear) Moonraker's active Spoolman spool."""
        body = {"spool_id": int(spool_id)} if spool_id else {}
        await self._post(ENDPOINT_SPOOLMAN_SPOOL_ID, body)
        self._data.active_spool_id = int(spool_id) if spool_id else None
        await self._notify_callbacks()

    async def set_timelapse_enabled(self, enabled: bool) -> None:
        """Turn the Moonraker timelapse plugin on or off."""
        data = await self._post(ENDPOINT_TIMELAPSE_SETTINGS, {"enabled": enabled})
        result = data.get("result") if isinstance(data, dict) else None
        self._data.timelapse_enabled = (
            bool(result["enabled"]) if isinstance(result, dict) and "enabled" in result else enabled
        )
        await self._notify_callbacks()

    async def set_print_preference(self, name: str, value: bool | str) -> None:
        """Change one of the per-print options (SET_PRINT_PREFERENCES)."""
        param = sm.PRINT_PREFERENCE_PARAMS.get(name)
        if param is None:
            raise ValueError(f"Unknown print preference {name}")
        if name == "filament_entangle_sen":
            if value not in sm.ENTANGLE_SENSITIVITIES:
                raise ValueError(f"Tangle sensitivity must be one of {sm.ENTANGLE_SENSITIVITIES}")
            arg = value
        else:
            arg = 1 if value else 0
        await self.execute_gcode(f"SET_PRINT_PREFERENCES {param}={arg}")

    async def set_defect_detection(self, name: str, value: bool | str) -> None:
        """Change an AI camera check (DEFECT_DETECTION_CONFIG)."""
        if name == "sensitivity":
            if value not in sm.DEFECT_SENSITIVITIES:
                raise ValueError(f"Sensitivity must be one of {sm.DEFECT_SENSITIVITIES}")
            await self.execute_gcode(f"DEFECT_DETECTION_CONFIG SENSITIVITY={value}")
            return
        param = sm.DEFECT_DETECTION_PARAMS.get(name)
        if param is None:
            raise ValueError(f"Unknown defect detection setting {name}")
        await self.execute_gcode(f"DEFECT_DETECTION_CONFIG {param}={1 if value else 0}")

    async def rescan_spool(self, index: int) -> None:
        """Read the RFID tag of the spool on nozzle T<index> again."""
        if not 0 <= index <= 3:
            raise ValueError(f"Nozzle index must be 0–3, got {index}")
        await self.execute_gcode(f"FILAMENT_DT_UPDATE CHANNEL={index}")

    async def resume_interrupted_print(self) -> None:
        """Resume the print a power loss interrupted (power-loss recovery)."""
        await self.execute_gcode("SDCARD_PRINT_PL_RESTORE")

    async def set_cavity_fan(self, percent: float) -> None:
        """Set the cavity fan (0–100 %)."""
        if not 0 <= percent <= 100:
            raise ValueError(f"Fan speed must be 0–100 %, got {percent}")
        speed = round(percent / 100, 2)
        await self.execute_gcode(
            f"SET_FAN_SPEED FAN={sm.CAVITY_FAN_NAME} SPEED={speed}"
        )

    async def set_tangle_factor(self, index: int, factor: float) -> None:
        """Tangle detection factor of nozzle T<index> (higher: less sensitive)."""
        if not self.has_tangle_sensor(index):
            raise ValueError(f"T{index} has no tangle detection")
        if not ex.TANGLE_FACTOR_MIN <= factor <= ex.TANGLE_FACTOR_MAX:
            raise ValueError(
                f"Tangle factor must be {ex.TANGLE_FACTOR_MIN}–{ex.TANGLE_FACTOR_MAX}, got {factor}"
            )
        await self.execute_gcode(
            "SET_FILAMENT_ENTANGLE_DETECT_FACTOR "
            f"SENSOR={ex.tangle_sensor_name(index)} DETECT_FACTOR={factor:.2f}"
        )

    async def reboot_host(self) -> None:
        """Reboot the printer's computer (Moonraker /machine/reboot)."""
        try:
            await self._post(ENDPOINT_MACHINE_REBOOT)
        except (aiohttp.ServerDisconnectedError, aiohttp.ClientConnectionError) as exc:
            # Moonraker may go down before it answers: the reboot is under way
            _LOGGER.debug("Connection closed while rebooting the printer: %s", exc)

    async def restart_moonraker(self) -> None:
        """Restart Moonraker, the printer's API server; the client reconnects."""
        try:
            await self._post(ENDPOINT_SERVER_RESTART)
        except (aiohttp.ServerDisconnectedError, aiohttp.ClientConnectionError) as exc:
            # Moonraker may go down before it answers: the restart is under way
            _LOGGER.debug("Connection closed while restarting Moonraker: %s", exc)

    async def move_file(self, source: str, destination: str) -> None:
        """Move or rename a G-code file on the printer.

        Both paths are inside the gcodes folder; a missing folder in the
        destination is created by Moonraker. Refuses the file being printed.
        """
        src = _printer_file_path(source)
        dest = _printer_file_path(destination)
        if src == dest:
            raise ValueError("The new name is the same as the old one")
        self._refuse_printing_file(src)
        await self._post(
            ENDPOINT_FILES_MOVE, {"source": f"gcodes/{src}", "dest": f"gcodes/{dest}"}
        )

    async def load_bed_mesh(self, profile: str) -> None:
        """Load a saved bed mesh profile (BED_MESH_PROFILE LOAD=...)."""
        mesh = self._data.bed_mesh
        known = mesh.profiles if mesh else []
        if profile not in known:
            raise ValueError(
                f"No saved bed mesh called {profile!r}; saved: {', '.join(known) or 'none'}"
            )
        if any(ch.isspace() or ch in "\"'=;#" for ch in profile):
            raise ValueError(f"Can't load a bed mesh named {profile!r} from Home Assistant")
        await self.execute_gcode(f"BED_MESH_PROFILE LOAD={profile}")

    async def preheat(self, nozzle: int | None = None, bed: int | None = None) -> None:
        """Heat the bed and every nozzle with filament in it.

        Temperatures come from each spool (its RFID tag, or its material);
        ``nozzle`` and ``bed`` override them. Addresses each heater directly,
        so no tool change happens.
        """
        plan = plan_preheat(self._data, nozzle, bed)
        lines = [f"M140 S{plan.bed}"] + [
            f"SET_HEATER_TEMPERATURE HEATER={'extruder' if i == 0 else f'extruder{i}'} "
            f"TARGET={temp}"
            for i, temp in plan.nozzles.items()
        ]
        await self.execute_gcode("\n".join(lines))

    def _refuse_printing_file(self, path: str) -> None:
        stats = self._data.print_stats
        printing = (stats.filename or "").replace("\\", "/").lstrip("/")
        if stats.state in (STATE_PRINTING, STATE_PAUSED) and printing == path:
            raise ValueError(f"{path} is being printed: cancel the print first")

    async def set_active_tool(self, tool_index: int) -> None:
        """Switch the active extruder tool (T0–T3)."""
        if not (0 <= tool_index <= 3):
            raise ValueError(f"Tool index must be 0–3, got {tool_index}")
        await self.execute_gcode(f"T{tool_index}")

    async def move_axis(self, axis: str, distance: float) -> None:
        """Jog one axis by ``distance`` mm, relative to where it is now.

        The G-code state (absolute/relative mode, feed rate) is saved and
        restored around the move, so a later command isn't left in relative
        mode. Klipper itself refuses moves outside the axis limits.
        """
        axis = axis.upper()
        if axis not in JOG_FEED_RATES:
            raise ValueError(f"Axis must be X, Y or Z, got {axis}")
        if not distance:
            raise ValueError("Distance must not be 0")
        if axis.lower() not in self._data.toolhead.homed_axes.lower():
            raise ValueError(f"Home the {axis} axis before moving it")
        await self._run_with_saved_state(
            "ha_move_axis",
            f"G91\nG1 {axis}{_gcode_number(distance)} F{JOG_FEED_RATES[axis]}",
        )

    async def extrude(self, length: float, speed: float = DEFAULT_EXTRUDE_SPEED) -> None:
        """Push (positive) or pull back (negative) filament on the active tool.

        Only the active tool: selecting another one would make the U1
        physically change tools. ``speed`` is in mm/s.
        """
        if not length:
            raise ValueError("Length must not be 0")
        extruder_key = self._data.toolhead.active_extruder or "extruder"
        extruder = self._data.extruders.get(extruder_key)
        if extruder is not None and not extruder.can_extrude:
            tool = "T0" if extruder_key == "extruder" else f"T{extruder_key[8:]}"
            raise ValueError(
                f"{tool} is too cold to extrude: heat the nozzle first"
            )
        await self._run_with_saved_state(
            "ha_extrude",
            f"M83\nG1 E{_gcode_number(length)} F{round(speed * 60)}",
        )

    async def _run_with_saved_state(self, name: str, script: str) -> None:
        """Run ``script`` between SAVE_GCODE_STATE and RESTORE_GCODE_STATE.

        Klipper stops a script at the first failing line ("Move out of
        range", a cold nozzle), so the restore is sent on its own afterwards:
        otherwise a failed jog would leave the printer in relative mode.
        """
        try:
            await self.execute_gcode(f"SAVE_GCODE_STATE NAME={name}\n{script}")
        finally:
            try:
                await self.execute_gcode(f"RESTORE_GCODE_STATE NAME={name}")
            except Exception as exc:  # noqa: BLE001 - keep the original error
                _LOGGER.warning("Could not restore the G-code state: %s", exc)

    async def start_camera_monitor(self) -> None:
        """Ask the stock firmware to write camera frames to monitor.jpg.

        This is what the Snapmaker app does. Moonraker only accepts
        camera.start_monitor over the WebSocket; over HTTP it answers "Method
        not found for transport HTTP". Raises ConnectionError when the
        WebSocket is not connected.
        """
        ws = self._ws
        if ws is None or ws.closed:
            raise ConnectionError("WebSocket not connected")
        # Snapmaker's repeater forwards the request to the camera service
        # and wants its own req_id (it logs an error without one). No need to
        # wait for the answer: the frames show up in monitor.jpg.
        request_id = self._next_id()
        await ws.send_str(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "method": WS_METHOD_CAMERA_START_MONITOR,
                    "params": {"domain": "lan", "interval": 0, "req_id": request_id},
                    "id": request_id,
                }
            )
        )

    async def start_print(self, filename: str) -> None:
        """Start printing the given G-code file from the virtual SD card."""
        await self._post(
            ENDPOINT_PRINT_START, {"filename": filename}, timeout=COMMAND_TIMEOUT
        )

    async def list_files(self) -> list[dict]:
        """Return a list of G-code file metadata dicts from the printer."""
        data = await self._get(ENDPOINT_FILES_LIST)
        return data.get("result", [])

    async def list_history(self, limit: int = 10) -> list[dict]:
        """The newest ``limit`` print jobs from Moonraker's history, newest first.

        Raises ValueError when the printer's Moonraker has no history
        component, and aiohttp errors when it can't be reached.
        """
        if not self.has_history:
            raise ValueError("The printer keeps no print history")
        data = await self._get(
            ENDPOINT_HISTORY_LIST, params={"limit": int(limit), "order": "desc"}
        )
        result = data.get("result") if isinstance(data, dict) else None
        jobs = result.get("jobs") if isinstance(result, dict) else None
        if not isinstance(jobs, list):
            return []
        return [job for job in jobs if isinstance(job, dict)]

    async def fetch_thumbnail(self, filename: str) -> tuple[bytes, str] | None:
        """Largest preview image of a G-code file as (bytes, content type).

        None when the file has no thumbnails. Raises aiohttp errors when the
        printer can't be reached or the file is unknown.
        """
        data = await self._get(ENDPOINT_FILES_METADATA, params={"filename": filename})
        result = data.get("result")
        thumbnails = result.get("thumbnails") if isinstance(result, dict) else None
        path = pick_thumbnail(filename, thumbnails)
        if path is None:
            return None
        async with self._session.get(
            f"{self.base_url}{ENDPOINT_FILES_GCODES}{quote(path)}",
            headers=self.headers,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            resp.raise_for_status()
            return await resp.read(), resp.content_type or "image/png"

    # ------------------------------------------------------------------
    # Class-level helpers
    # ------------------------------------------------------------------

    @classmethod
    async def test_connection(
        cls,
        host: str,
        port: int = 80,
        api_key: str | None = None,
        session: aiohttp.ClientSession | None = None,
    ) -> bool:
        """Return True if the Moonraker API is reachable and accepts the key."""
        result = await cls.async_check_connection(host, port, api_key, session=session)
        return result == CONNECTION_OK

    @staticmethod
    @contextlib.asynccontextmanager
    async def _session_for(
        session: aiohttp.ClientSession | None,
    ) -> AsyncIterator[aiohttp.ClientSession]:
        """The caller's session (Home Assistant's shared one), else a short-lived one.

        Home Assistant passes its shared session, which must not be closed here;
        the throwaway session is only for use outside Home Assistant.
        """
        if session is not None:
            yield session
            return
        async with aiohttp.ClientSession() as own:
            yield own

    @classmethod
    async def async_read_serial(
        cls,
        host: str,
        port: int = 80,
        session: aiohttp.ClientSession | None = None,
        api_key: str | None = None,
    ) -> str | None:
        """The serial number a printer reports. None when it can't be read.

        Without an API key (the default) nothing secret is sent: that is how
        a printer announced at a new address is checked before following it.
        The config flow passes the key it just verified, to identify the
        printer it is adding.
        """
        base = printer_url(host, port)
        headers = {"X-Api-Key": api_key} if api_key else {}
        try:
            async with cls._session_for(session) as http:
                async with http.get(
                    f"{base}{ENDPOINT_MACHINE_SYSTEM_INFO}",
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=8),
                ) as resp:
                    if resp.status != 200:
                        return None
                    data = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
            return None
        product = _product_info(data)
        return _serial_number(product) if product else None

    @classmethod
    async def async_check_connection(
        cls,
        host: str,
        port: int = 80,
        api_key: str | None = None,
        session: aiohttp.ClientSession | None = None,
    ) -> str:
        """Return CONNECTION_OK, CONNECTION_INVALID_AUTH or CONNECTION_CANNOT_CONNECT."""
        base = printer_url(host, port)
        headers: dict[str, str] = {}
        if api_key:
            headers["X-Api-Key"] = api_key
        try:
            async with cls._session_for(session) as http:
                async with http.get(
                    f"{base}{ENDPOINT_SERVER_INFO}",
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=8),
                ) as resp:
                    if resp.status == 200:
                        return CONNECTION_OK
                    if resp.status in _AUTH_FAILURE_STATUSES:
                        return CONNECTION_INVALID_AUTH
                    return CONNECTION_CANNOT_CONNECT
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError):
            # ValueError: a malformed host/URL
            return CONNECTION_CANNOT_CONNECT
