"""Data coordinator for the Snapmaker U1 integration."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_API_KEY,
    CONF_HOST,
    CONF_PORT,
    CONF_REFRESH_INTERVAL,
    CONF_SCAN_INTERVAL,
    DEFAULT_PORT,
    DEFAULT_REFRESH_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MANUFACTURER,
    MODEL,
    pause_failed_issue_id,
    printer_device_identifier,
)
from .helpers import schedule_entry_reload
from .pysnapmaker.client import SnapmakerAuthError, SnapmakerClient
from .maintenance import MaintenanceTracker
from .pysnapmaker.const import (
    EVENT_FIRST_LAYER_COMPLETE,
    EVENT_FIRST_LAYER_STARTED,
    EVENT_PAUSE_AT_LAYER_FAILED,
    PRINT_STATE_EVENTS,
    STATE_CANCELLED,
    STATE_COMPLETE,
    STATE_ERROR,
    STATE_PRINTING,
)
from .pysnapmaker.models import SnapmakerPrinterData

_LOGGER = logging.getLogger(__name__)

# A print has ended in these states
PRINT_END_STATES = frozenset({STATE_COMPLETE, STATE_CANCELLED, STATE_ERROR})

# How often the usage counters are brought up to date while connected
MAINTENANCE_TICK = timedelta(seconds=30)


def _whole(value: Any) -> int | None:
    """A number for event data, to the whole unit (None if missing)."""
    return round(value) if isinstance(value, (int, float)) else None


def _rounded(value: Any) -> float | None:
    """A number for event data, to one decimal (None if missing)."""
    return round(value, 1) if isinstance(value, (int, float)) else None


class SnapmakerDataUpdateCoordinator(DataUpdateCoordinator[SnapmakerPrinterData]):
    """Manages fetching Snapmaker U1 state, preferring WebSocket push updates."""

    # Seconds between print snapshots (0 = off), set by its number entity
    print_snapshot_interval: int = 0
    # Layer at which to pause the print (0 = off), set by its number entity
    pause_at_layer: int = 0

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        scan_interval = timedelta(
            seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=scan_interval,
        )
        self.entry = entry
        self._client: SnapmakerClient | None = None
        self._last_print_state: str | None = None
        # Layer seen on the previous update (None until setup)
        self._last_layer: int | None = None
        self.maintenance = MaintenanceTracker(hass, entry.entry_id)
        self._unsub_maintenance_tick: Any = None
        self.print_snapshot_interval = 0
        self.pause_at_layer = 0

    # ------------------------------------------------------------------
    # Setup / teardown
    # ------------------------------------------------------------------

    async def async_setup(self) -> bool:
        """Create the client, test the connection, and start the WebSocket."""
        host = self.entry.data[CONF_HOST]
        port = self.entry.data.get(CONF_PORT, DEFAULT_PORT)
        api_key = self.entry.data.get(CONF_API_KEY) or None
        await self.maintenance.async_load()
        refresh_interval = self.entry.options.get(
            CONF_REFRESH_INTERVAL,
            self.entry.data.get(CONF_REFRESH_INTERVAL, DEFAULT_REFRESH_INTERVAL),
        )

        self._client = SnapmakerClient(
            host=host,
            port=port,
            api_key=api_key,
            # Home Assistant's shared session: no session of our own per
            # printer (or per retry) to open and remember to close.
            session=async_get_clientsession(self.hass),
            refresh_interval=refresh_interval,
        )

        # Register push-update callback
        self._client.register_callback(self._async_push_update)
        self._client.register_objects_changed_callback(self._schedule_reload)
        self._client.register_disconnect_callback(self._on_ws_disconnected)

        # Fetch initial data; returns False if unreachable
        if not await self._client.async_init():
            _LOGGER.warning(
                "Cannot connect to Snapmaker U1 at %s:%d; will retry", host, port
            )
            return False

        # Remember the state the printer is already in, so the first push
        # after (re)loading doesn't fire print_complete/print_started for a
        # print that finished or started before Home Assistant was watching.
        self._last_print_state = self._client.data.print_stats.state
        self._last_layer = self._client.data.print_stats.current_layer
        self.maintenance.update(self._client.data)

        # Seed coordinator with initial data so entities get values immediately
        self.async_set_updated_data(self._client.data)

        # Start WebSocket (reconnects automatically in the background)
        await self._client.async_start()
        # Moonraker only pushes fields that change: a steady heater or fan
        # can go quiet for minutes, so keep the usage counters ticking.
        self._unsub_maintenance_tick = async_track_time_interval(
            self.hass, self._maintenance_tick, MAINTENANCE_TICK
        )
        return True

    @callback
    def _maintenance_tick(self, _now: Any = None) -> None:
        if self._client is not None and self._client.connected:
            self._update_maintenance(self._client.data)

    def _update_maintenance(self, data: SnapmakerPrinterData) -> None:
        """Count usage; a bug here mustn't stop events or entity updates."""
        try:
            self.maintenance.update(data)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Could not update the maintenance counters")

    def _schedule_reload(self) -> None:
        """Reload the entry so entities match the printer's objects."""
        schedule_entry_reload(self.hass, self.entry.entry_id)

    @callback
    def _on_ws_disconnected(self) -> None:
        """Poll right away so entities go unavailable if the printer is gone."""
        self.hass.async_create_task(self.async_request_refresh())

    async def async_shutdown(self) -> None:
        """Clean up client resources."""
        if self._client:
            self._client.remove_callback(self._async_push_update)
            await self._client.async_stop()
        if self._unsub_maintenance_tick is not None:
            self._unsub_maintenance_tick()
            self._unsub_maintenance_tick = None
        await self.maintenance.async_save_now()
        parent_shutdown = getattr(super(), "async_shutdown", None)
        if parent_shutdown is not None:  # Home Assistant 2024.2+
            await parent_shutdown()

    # ------------------------------------------------------------------
    # Push / poll updates
    # ------------------------------------------------------------------

    async def _async_push_update(self, data: SnapmakerPrinterData) -> None:
        """Called by the WebSocket client when new data arrives."""
        self._update_maintenance(data)
        await self._fire_print_state_events(data)
        self._fire_layer_events(data)
        self.async_set_updated_data(data)

    async def _async_update_data(self) -> SnapmakerPrinterData:
        """Fallback: poll via HTTP when WebSocket is not connected."""
        if self._client is None:
            raise UpdateFailed("Client not initialised")
        if not self._client.connected:
            try:
                await self._client.fetch_state()
            except SnapmakerAuthError as exc:
                # The key was changed on the printer; ask the user for the new one.
                raise ConfigEntryAuthFailed(str(exc)) from exc
            except Exception as exc:
                raise UpdateFailed(f"HTTP poll failed: {exc}") from exc
            # While the WebSocket is down, polls are the only updates: keep
            # counting and keep the print/layer events in step.
            data = self._client.data
            self._update_maintenance(data)
            await self._fire_print_state_events(data)
            self._fire_layer_events(data)
        return self._client.data

    # ------------------------------------------------------------------
    # HA event bus
    # ------------------------------------------------------------------

    async def _fire_print_state_events(self, data: SnapmakerPrinterData) -> None:
        """Fire HA bus events when the print state changes."""
        new_state = data.print_stats.state
        if new_state == self._last_print_state:
            return
        self._last_print_state = new_state

        if new_state in PRINT_END_STATES and self.pause_at_layer:
            # A pause target this print never reached must not carry over to
            # the next print. One set after the print ended is kept.
            self.pause_at_layer = 0
            self.async_update_listeners()

        event_name = PRINT_STATE_EVENTS.get(new_state)
        if event_name is None:
            return

        self._fire_event(event_name, data)

    def _fire_layer_events(self, data: SnapmakerPrinterData) -> None:
        """Fire events when the first layer starts and when it's done.

        The first layer starting marks the end of heating and probing; the
        second one starting means the first layer is down. Needs a slicer that
        reports layers (SET_PRINT_STATS_INFO, as the U1 profiles do).
        """
        layer = data.print_stats.current_layer or 0
        previous = self._last_layer
        self._last_layer = layer
        if previous is None or data.print_stats.state != STATE_PRINTING:
            return
        target = self.pause_at_layer
        if target and previous < target <= layer:
            self.hass.async_create_task(self._async_pause_at_layer(target))
        if previous < 1 <= layer:
            self._fire_event(EVENT_FIRST_LAYER_STARTED, data)
        if previous < 2 <= layer:
            self._fire_event(EVENT_FIRST_LAYER_COMPLETE, data)

    async def _async_pause_at_layer(self, layer: int) -> None:
        """Pause the print that just reached the chosen layer, then turn it off.

        One pause per setting: once the printer accepts the pause, the number
        goes back to 0 so the next print, or resuming this one, doesn't pause
        again. A pause the printer refused (or never received) is reported:
        the print carries on past the colour-swap layer, so a log line alone
        is easily missed. The setting is kept so the number still shows which
        layer was meant to pause.
        """
        if self._client is None:
            self._report_pause_failure(layer, "the printer isn't connected")
            return
        try:
            await self._client.pause_print()
        except Exception as exc:  # noqa: BLE001 - reported below
            self._report_pause_failure(layer, str(exc) or type(exc).__name__)
            return
        if self.pause_at_layer == layer:
            self.pause_at_layer = 0
        self.async_update_listeners()
        ir.async_delete_issue(self.hass, DOMAIN, pause_failed_issue_id(self.entry))
        _LOGGER.info("Paused the print at layer %s, as asked", layer)

    def _report_pause_failure(self, layer: int, reason: str) -> None:
        """Tell the user the print did not pause: log, repair issue and event."""
        _LOGGER.error(
            "Could not pause the print on %s at layer %s: %s. The print is "
            "carrying on; pause it by hand",
            self.printer_name,
            layer,
            reason,
        )
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            pause_failed_issue_id(self.entry),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="pause_at_layer_failed",
            translation_placeholders={
                "printer": self.printer_name,
                "layer": str(layer),
                "error": reason,
            },
        )
        event_data: dict[str, Any] = {
            "entry_id": self.entry.entry_id,
            "layer": layer,
            "error": reason,
        }
        device = dr.async_get(self.hass).async_get_device(
            identifiers={printer_device_identifier(self.entry)}
        )
        if device:
            event_data["device_id"] = device.id
        self.hass.bus.async_fire(EVENT_PAUSE_AT_LAYER_FAILED, event_data)

    def _fire_event(self, event_name: str, data: SnapmakerPrinterData) -> None:
        """Fire one of the integration's events for this printer."""
        stats = data.print_stats
        event_data: dict[str, Any] = {
            "entry_id": self.entry.entry_id,
            "state": stats.state,
            "filename": stats.filename,
            # For notifications: how long it took and how much it used
            "print_duration": _whole(stats.print_duration),
            "total_duration": _whole(stats.total_duration),
            "filament_used": _rounded(stats.filament_used),
            "filament_weight": _rounded(stats.filament_weight),
            "progress": _rounded(data.print_progress_pct),
        }
        if stats.state == STATE_ERROR and stats.message:
            event_data["message"] = stats.message

        # Attach device_id so automations can filter by device
        device = dr.async_get(self.hass).async_get_device(
            identifiers={printer_device_identifier(self.entry)}
        )
        if device:
            event_data["device_id"] = device.id

        self.hass.bus.async_fire(event_name, event_data)
        _LOGGER.debug("Fired event %s (state=%s)", event_name, event_data["state"])

    # ------------------------------------------------------------------
    # Convenience accessors for entities
    # ------------------------------------------------------------------

    @property
    def client(self) -> SnapmakerClient | None:
        return self._client

    @property
    def device_info(self) -> DeviceInfo:
        """The printer's device, shared by all of its entities."""
        info = DeviceInfo(
            identifiers={printer_device_identifier(self.entry)},
            name=self.printer_name,
            manufacturer=MANUFACTURER,
            model=MODEL,
        )
        if self.data is not None and self.data.firmware_version:
            info["sw_version"] = self.data.firmware_version
        if self._client is not None:
            # base_url keeps a non-default port, unlike http://<host>
            info["configuration_url"] = self._client.base_url
        return info

    @property
    def printer_name(self) -> str:
        if self._client:
            return self._client.data.printer_name
        return "Snapmaker U1"
