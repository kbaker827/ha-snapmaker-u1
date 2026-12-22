"""Firmware update entity for the Snapmaker U1.

Shows the firmware the printer runs and, when the printer is signed in to
Snapmaker Cloud, whether Snapmaker offers a newer one. The printer's own
system service does the check (see pysnapmaker.firmware). Installing stays
on the touchscreen or the Snapmaker app: flashing firmware from Home
Assistant isn't offered.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Callable

from homeassistant.components.update import UpdateDeviceClass, UpdateEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_time_interval

from .const import DOMAIN, unique_id_prefix
from .coordinator import SnapmakerDataUpdateCoordinator
from .pysnapmaker.firmware import FirmwareUpdateInfo
from .sensor import SnapmakerBaseEntity

_LOGGER = logging.getLogger(__name__)

# Snapmaker releases firmware every few weeks; the printer checks on its own
# schedule too, so asking a few times a day is plenty.
CHECK_INTERVAL = timedelta(hours=6)
# Wait for the WebSocket to come up before the first check (seconds).
FIRST_CHECK_DELAY = 60
# Until a check has been answered, try again this often (seconds), so a
# printer that was still booting isn't left unknown for hours.
RETRY_DELAY = 300
MAX_RETRIES = 6


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add the firmware entity when the printer reports its version."""
    coordinator: SnapmakerDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    if coordinator.data is None or not coordinator.data.product_firmware_version:
        _LOGGER.debug("Printer reports no firmware version; no update entity")
        return
    async_add_entities([SnapmakerFirmwareUpdate(coordinator)])


class SnapmakerFirmwareUpdate(SnapmakerBaseEntity, UpdateEntity):
    """The U1's firmware, and the newest one Snapmaker offers."""

    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_translation_key = "firmware"

    def __init__(self, coordinator: SnapmakerDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{unique_id_prefix(coordinator.entry)}firmware"
        self._update: FirmwareUpdateInfo | None = None
        self._retries = 0
        self._cancel_retry: Callable[[], None] | None = None
        self._check_task: asyncio.Task | None = None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_call_later(self.hass, FIRST_CHECK_DELAY, self._scheduled_check)
        )
        self.async_on_remove(
            async_track_time_interval(self.hass, self._scheduled_check, CHECK_INTERVAL)
        )

    async def async_will_remove_from_hass(self) -> None:
        if self._cancel_retry is not None:
            self._cancel_retry()
            self._cancel_retry = None
        if self._check_task is not None and not self._check_task.done():
            self._check_task.cancel()
        await super().async_will_remove_from_hass()

    @callback
    def _scheduled_check(self, _now=None) -> None:
        """The first check and the regular one (a pending retry stays booked)."""
        self._start_check()

    @callback
    def _retry_check(self, _now=None) -> None:
        self._cancel_retry = None
        self._start_check()

    @callback
    def _start_check(self) -> None:
        """Ask the printer, unless a check is already waiting for its answer.

        The task is kept so removing the entity (a reload) cancels it: an
        answer arriving afterwards mustn't write the state of a removed entity
        or book retries against the old, stopped client.
        """
        if self._check_task is not None and not self._check_task.done():
            return
        self._check_task = self.coordinator.entry.async_create_background_task(
            self.hass, self.async_check(), f"{DOMAIN} firmware update check"
        )

    def _retry_if_never_answered(self) -> None:
        if self._update is not None or self._retries >= MAX_RETRIES:
            return
        if self._cancel_retry is not None:
            return  # already waiting
        self._retries += 1
        self._cancel_retry = async_call_later(
            self.hass, RETRY_DELAY, self._retry_check
        )

    async def async_check(self) -> None:
        """Ask the printer for the latest firmware; keep the old answer on failure."""
        client = self.coordinator.client
        if client is None:
            return
        try:
            info = await client.check_firmware_update()
        except (ConnectionError, RuntimeError, asyncio.TimeoutError) as exc:
            _LOGGER.debug("Firmware update check failed: %s", exc)
            self._retry_if_never_answered()
            return
        if info is None:
            self._retry_if_never_answered()
            return
        self._update = info
        self.async_write_ha_state()

    @property
    def installed_version(self) -> str | None:
        return self.coordinator.data.product_firmware_version

    @property
    def latest_version(self) -> str | None:
        if self._update is None:
            return None  # not checked yet, or the check can't be read
        if self._update.latest_version is None:
            return self.installed_version  # up to date
        return self._update.latest_version

    @property
    def release_url(self) -> str | None:
        return self._update.release_url if self._update else None

    @property
    def title(self) -> str | None:
        return self._update.title if self._update else None
