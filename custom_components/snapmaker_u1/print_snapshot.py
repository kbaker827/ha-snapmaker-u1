"""Print snapshot: a camera still retaken on a timer while a print runs.

Ported from ha-bambulab. The Print Snapshot image is off until the Print
Snapshot Interval number is set above 0. While a print is running or paused and
the printer is online, it takes a still from the Webcam entity when the print
starts and then at every interval. The last good still stays when a capture
fails or the print ends, and the image's last-updated time says when it was
taken, so a dashboard or a notification can show how the print looked.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from homeassistant.components import camera
from homeassistant.components.image import ImageEntity
from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import DOMAIN, unique_id_prefix
from .coordinator import SnapmakerDataUpdateCoordinator
from .pysnapmaker.const import STATE_PAUSED, STATE_PRINTING
from .sensor import SnapmakerBaseEntity

_LOGGER = logging.getLogger(__name__)

# Print states in which the snapshot is retaken
SNAPSHOT_ACTIVE_STATES = frozenset({STATE_PRINTING, STATE_PAUSED})
SNAPSHOT_TIMEOUT = 15  # seconds to wait for the camera
MAX_SNAPSHOT_INTERVAL = 3600  # seconds


def snapshot_interval(coordinator: SnapmakerDataUpdateCoordinator) -> int:
    """Seconds between snapshots, 0 when off."""
    interval = getattr(coordinator, "print_snapshot_interval", 0)
    return interval if isinstance(interval, int) else 0


class PrintSnapshotIntervalNumber(SnapmakerBaseEntity, RestoreNumber):
    """Seconds between print snapshots, 0 = off.

    Kept by Home Assistant's restore state, not the entry options: changing
    the options reloads the whole entry, which would drop the camera stream.
    """

    _attr_translation_key = "print_snapshot_interval"
    _attr_icon = "mdi:camera-timer"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = MAX_SNAPSHOT_INTERVAL
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS

    def __init__(self, coordinator: SnapmakerDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = (
            f"{unique_id_prefix(coordinator.entry)}print_snapshot_interval"
        )

    @property
    def available(self) -> bool:
        """A setting: it can be changed while the printer is off."""
        return True

    @property
    def native_value(self) -> int:
        return snapshot_interval(self.coordinator)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        if last is not None and last.native_value is not None:
            self._apply(last.native_value)

    async def async_set_native_value(self, value: float) -> None:
        self._apply(value)
        self.async_write_ha_state()

    @callback
    def _apply(self, value: float) -> None:
        seconds = max(0, min(MAX_SNAPSHOT_INTERVAL, round(value)))
        self.coordinator.print_snapshot_interval = seconds
        # The image entity listens to the coordinator; let it re-plan now.
        self.coordinator.async_update_listeners()


class PrintSnapshotImage(SnapmakerBaseEntity, ImageEntity):
    """A still from the printer camera, retaken on a timer while printing."""

    _attr_translation_key = "print_snapshot"
    _attr_icon = "mdi:camera-timer"
    _attr_content_type = "image/jpeg"

    def __init__(
        self, hass: HomeAssistant, coordinator: SnapmakerDataUpdateCoordinator
    ) -> None:
        SnapmakerBaseEntity.__init__(self, coordinator)
        ImageEntity.__init__(self, hass)
        self._attr_unique_id = f"{unique_id_prefix(coordinator.entry)}print_snapshot"
        self._image: bytes | None = None
        self._timer_interval = 0
        self._unsub_timer: Callable[[], None] | None = None
        self._capture_task: asyncio.Task | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._stop)
        self._sync_schedule()

    @callback
    def _stop(self) -> None:
        """On removal: no more stills, and none written after it."""
        self._cancel_timer()
        if self._capture_task is not None and not self._capture_task.done():
            self._capture_task.cancel()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._sync_schedule()
        super()._handle_coordinator_update()

    async def async_image(self) -> bytes | None:
        return self._image

    @property
    def available(self) -> bool:
        """Available once a still was taken; the last one stays after the print."""
        return self._image is not None

    def _wanted_interval(self) -> int:
        """The capture interval to run now, 0 when no stills should be taken."""
        interval = snapshot_interval(self.coordinator)
        data = self.coordinator.data
        if (
            interval <= 0
            or not self.coordinator.last_update_success
            or data is None
            or data.print_stats.state not in SNAPSHOT_ACTIVE_STATES
        ):
            return 0
        return interval

    @callback
    def _sync_schedule(self) -> None:
        """Start, stop or change the timer to match the print and the setting."""
        interval = self._wanted_interval()
        if interval == self._timer_interval:
            return
        self._cancel_timer()
        if not interval:
            return
        self._timer_interval = interval
        self._unsub_timer = async_track_time_interval(
            self.hass, self._capture_tick, timedelta(seconds=interval)
        )
        # A still straight away when a print starts, or the printer comes back
        # during one.
        self._start_capture()

    @callback
    def _cancel_timer(self) -> None:
        if self._unsub_timer is not None:
            self._unsub_timer()
            self._unsub_timer = None
        self._timer_interval = 0

    @callback
    def _capture_tick(self, _now: datetime) -> None:
        self._start_capture()

    @callback
    def _start_capture(self) -> None:
        if self._capture_task is not None and not self._capture_task.done():
            return  # The previous capture is still waiting on the camera.
        self._capture_task = self.hass.async_create_background_task(
            self._async_capture(), f"{DOMAIN} print snapshot"
        )

    async def _async_capture(self) -> None:
        try:
            frame = await self._async_get_frame()
        except HomeAssistantError as err:
            # Keep the last good still; the next tick tries again.
            _LOGGER.debug("Print snapshot: no still from the camera: %s", err)
            return
        if not frame:
            return
        self._image = bytes(frame)
        self._attr_content_type = (
            "image/png" if self._image.startswith(b"\x89PNG") else "image/jpeg"
        )
        self._attr_image_last_updated = dt_util.utcnow()
        self.async_write_ha_state()

    async def _async_get_frame(self) -> bytes | None:
        entity_id = er.async_get(self.hass).async_get_entity_id(
            "camera", DOMAIN, f"{unique_id_prefix(self.coordinator.entry)}webcam"
        )
        if entity_id is None:
            raise HomeAssistantError("the printer has no Webcam entity")
        image = await camera.async_get_image(
            self.hass, entity_id, timeout=SNAPSHOT_TIMEOUT
        )
        return image.content
