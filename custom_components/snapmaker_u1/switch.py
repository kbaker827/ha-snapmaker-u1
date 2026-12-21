"""Switch platform for the Snapmaker U1 integration.

Provides:
  - WorkLightSwitch – toggle the printer's work/chamber light (SET_LED)
  - ChamberFilterSwitch – Panda Breath / DragonBreath filtration blower
"""
from __future__ import annotations

import logging

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, unique_id_prefix
from .helpers import error_reason, translated_error
from .coordinator import SnapmakerDataUpdateCoordinator
from .definitions import chamber_label, chamber_object_name
from .firmware_controls import FirmwareSwitch, firmware_switch_descriptions
from .sensor import SnapmakerBaseEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Snapmaker U1 switch entities from a config entry."""
    coordinator: SnapmakerDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[SwitchEntity] = [WorkLightSwitch(coordinator)]
    filter_keys = coordinator.client.chamber_filter_keys if coordinator.client else []
    entities.extend(ChamberFilterSwitch(coordinator, key) for key in filter_keys)
    # Only the full timelapse plugin can be switched (not the firmware stub)
    if coordinator.client and coordinator.client.has_timelapse_control:
        entities.append(TimelapseSwitch(coordinator))
    # Snapmaker print preferences and AI defect detection
    entities.extend(
        FirmwareSwitch(coordinator, d) for d in firmware_switch_descriptions(coordinator)
    )
    async_add_entities(entities)


class WorkLightSwitch(SnapmakerBaseEntity, SwitchEntity):
    """Switch to toggle the printer's work/chamber light."""

    _attr_has_entity_name = True
    _attr_translation_key = "work_light"
    _attr_icon = "mdi:lightbulb"

    def __init__(self, coordinator: SnapmakerDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        id_prefix = unique_id_prefix(coordinator.entry)
        self._attr_unique_id = f"{id_prefix}work_light"
        self._optimistic_state: bool | None = None

    @property
    def is_on(self) -> bool:
        """Return the current (or optimistic) light state."""
        if self._optimistic_state is not None:
            return self._optimistic_state
        if self.coordinator.data:
            return self.coordinator.data.work_light_on
        return False

    @property
    def available(self) -> bool:
        return bool(
            super().available and self.coordinator.data and self.coordinator.data.is_ready
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        # Drop the optimistic guess once the printer reports for itself, so
        # the switch can correct after the lamp is used outside of HA (e.g.
        # at the machine or via Fluidd/Mainsail) instead of being stuck.
        self._optimistic_state = None
        super()._handle_coordinator_update()

    async def async_turn_on(self, **kwargs) -> None:
        """Turn the work light on."""
        await self._set_light(True)

    async def async_turn_off(self, **kwargs) -> None:
        """Turn the work light off."""
        await self._set_light(False)

    async def _set_light(self, on: bool) -> None:
        client = self.coordinator.client
        if client is None:
            raise translated_error(HomeAssistantError, "not_connected")
        try:
            await client.set_work_light(on)
        except Exception as exc:
            raise translated_error(
                HomeAssistantError,
                "switch_failed",
                entity="work light",
                error=error_reason(exc),
            ) from exc
        # Optimistic update – Moonraker doesn't report M355 state back
        self._optimistic_state = on
        if self.coordinator.data:
            self.coordinator.data.work_light_on = on
        self.async_write_ha_state()


class ChamberFilterSwitch(SnapmakerBaseEntity, SwitchEntity):
    """Chamber filtration blower exposed as a Klipper output_pin.

    The U1 Extended Firmware adds e.g. ``output_pin dragonbreath_filter`` for
    the DragonBreath / Panda Breath filter. The device may refuse to turn the
    filter on while it is heating; Klipper's reported value is the truth.
    """

    _attr_icon = "mdi:air-filter"

    def __init__(self, coordinator: SnapmakerDataUpdateCoordinator, pin_key: str) -> None:
        super().__init__(coordinator)
        self._pin_key = pin_key
        id_prefix = unique_id_prefix(coordinator.entry)
        self._attr_unique_id = f"{id_prefix}pin_{chamber_object_name(pin_key)}"
        self._attr_name = chamber_label(pin_key)

    @property
    def is_on(self) -> bool:
        if self.coordinator.data:
            return self.coordinator.data.chamber_filters.get(self._pin_key, False)
        return False

    @property
    def available(self) -> bool:
        return bool(
            super().available and self.coordinator.data and self.coordinator.data.is_ready
        )

    async def async_turn_on(self, **kwargs) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._set(False)

    async def _set(self, on: bool) -> None:
        client = self.coordinator.client
        if client is None:
            raise translated_error(HomeAssistantError, "not_connected")
        try:
            await client.set_chamber_filter(self._pin_key, on)
        except Exception as exc:
            raise translated_error(
                HomeAssistantError,
                "switch_failed",
                entity=self._pin_key,
                error=error_reason(exc),
            ) from exc


class TimelapseSwitch(SnapmakerBaseEntity, SwitchEntity):
    """Moonraker timelapse plugin on/off (records frames during prints)."""

    _attr_has_entity_name = True
    _attr_translation_key = "timelapse"
    _attr_icon = "mdi:timelapse"

    def __init__(self, coordinator: SnapmakerDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        id_prefix = unique_id_prefix(coordinator.entry)
        self._attr_unique_id = f"{id_prefix}timelapse"

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.data.timelapse_enabled if self.coordinator.data else None

    async def async_turn_on(self, **kwargs) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._set(False)

    async def _set(self, on: bool) -> None:
        client = self.coordinator.client
        if client is None:
            raise translated_error(HomeAssistantError, "not_connected")
        try:
            await client.set_timelapse_enabled(on)
        except Exception as exc:
            raise translated_error(
                HomeAssistantError,
                "switch_failed",
                entity="timelapse",
                error=error_reason(exc),
            ) from exc
