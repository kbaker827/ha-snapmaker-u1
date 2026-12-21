"""Button platform for the Snapmaker U1 integration."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable, Coroutine, Any

from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, unique_id_prefix
from .helpers import error_reason, log_entity_error, translated_error
from .coordinator import SnapmakerDataUpdateCoordinator
from .definitions import chamber_label
from .maintenance import PART_FAN, extruder_key
from .pysnapmaker.const import DRAGONBREATH_OBJECT, PANDA_BREATH_OBJECT
from .pysnapmaker.snapmaker_status import FILAMENT_DETECT_OBJECT
from .pysnapmaker.client import SnapmakerClient
from .sensor import SnapmakerBaseEntity

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class SnapmakerButtonEntityDescription(ButtonEntityDescription):
    """Button description with an async press handler."""

    press_fn: Callable[[SnapmakerClient], Coroutine[Any, Any, None]] | None = None
    # Return False from available_fn to grey the button out
    available_fn: Callable | None = None


def _print_running(coordinator) -> bool:
    data = coordinator.data
    return bool(data.is_printing or data.is_paused)


def _idle(coordinator) -> bool:
    """Klipper ready and no print running or paused (homing would ruin it)."""
    return bool(coordinator.data.is_ready and not _print_running(coordinator))


BUTTON_DESCRIPTIONS: list[SnapmakerButtonEntityDescription] = [
    SnapmakerButtonEntityDescription(
        key="pause_print",
        translation_key="pause_print",
        icon="mdi:pause-circle",
        press_fn=lambda client: client.pause_print(),
        available_fn=lambda coordinator: coordinator.data.is_printing,
    ),
    SnapmakerButtonEntityDescription(
        key="resume_print",
        translation_key="resume_print",
        icon="mdi:play-circle",
        press_fn=lambda client: client.resume_print(),
        available_fn=lambda coordinator: coordinator.data.is_paused,
    ),
    SnapmakerButtonEntityDescription(
        key="cancel_print",
        translation_key="cancel_print",
        icon="mdi:cancel",
        press_fn=lambda client: client.cancel_print(),
        available_fn=lambda coordinator: coordinator.data.is_printing
        or coordinator.data.is_paused,
    ),
    SnapmakerButtonEntityDescription(
        key="emergency_stop",
        translation_key="emergency_stop",
        icon="mdi:stop-circle",
        press_fn=lambda client: client.emergency_stop(),
    ),
    SnapmakerButtonEntityDescription(
        key="home_all",
        translation_key="home_all",
        icon="mdi:home",
        press_fn=lambda client: client.home_axes(),
        available_fn=lambda coordinator: _idle(coordinator),
    ),
    SnapmakerButtonEntityDescription(
        key="home_x",
        translation_key="home_x",
        icon="mdi:axis-x-arrow",
        press_fn=lambda client: client.home_axes("X"),
        available_fn=lambda coordinator: _idle(coordinator),
    ),
    SnapmakerButtonEntityDescription(
        key="home_y",
        translation_key="home_y",
        icon="mdi:axis-y-arrow",
        press_fn=lambda client: client.home_axes("Y"),
        available_fn=lambda coordinator: _idle(coordinator),
    ),
    SnapmakerButtonEntityDescription(
        key="home_z",
        translation_key="home_z",
        icon="mdi:axis-z-arrow",
        press_fn=lambda client: client.home_axes("Z"),
        available_fn=lambda coordinator: _idle(coordinator),
    ),
    SnapmakerButtonEntityDescription(
        key="restart_klipper",
        translation_key="restart_klipper",
        icon="mdi:restart",
        press_fn=lambda client: client.restart_klipper(),
        # Restarting Klipper ends a print. It stays usable whenever Klipper
        # isn't ready: after a shutdown mid-print (e.g. thermal runaway) the
        # print state can still read "printing", and restarting is the way out.
        available_fn=lambda coordinator: not coordinator.data.is_ready
        or not _print_running(coordinator),
    ),
    SnapmakerButtonEntityDescription(
        key="restart_moonraker",
        translation_key="restart_moonraker",
        icon="mdi:server-network",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda client: client.restart_moonraker(),
        # Klipper keeps printing, but the print loses its history entry and
        # Home Assistant its connection for a while: not mid-print. Always
        # available once Klipper is down, as the print state can still read
        # "printing" after a shutdown mid-print.
        available_fn=lambda coordinator: not coordinator.data.is_ready
        or not _print_running(coordinator),
    ),
    SnapmakerButtonEntityDescription(
        key="preheat",
        translation_key="preheat",
        icon="mdi:fire",
        press_fn=lambda client: client.preheat(),
        available_fn=_idle,
    ),
]


# Official Top Cover: press after fitting a new filter
TOP_COVER_FILTER_RESET = SnapmakerButtonEntityDescription(
    key="top_cover_reset_filter",
    translation_key="top_cover_reset_filter",
    icon="mdi:air-filter",
    press_fn=lambda client: client.reset_top_cover_filter(),
    available_fn=lambda coordinator: bool(
        coordinator.data.is_ready
        and coordinator.data.top_cover
        and coordinator.data.top_cover.detected
    ),
)


# Snapmaker power-loss recovery: resume a print a power cut interrupted
RESUME_INTERRUPTED_PRINT = SnapmakerButtonEntityDescription(
    key="resume_interrupted_print",
    name="Resume Interrupted Print",
    icon="mdi:power-plug-battery",
    press_fn=lambda client: client.resume_interrupted_print(),
    available_fn=lambda coordinator: _idle(coordinator)
    and bool(coordinator.data.virtual_sdcard.recoverable),
)

# machine_state_manager states: idle, or stuck in an error
SAFE_TO_REBOOT_STATES = (0, 7)

# Reboots the printer's computer (Moonraker /machine/reboot)
REBOOT_PRINTER = SnapmakerButtonEntityDescription(
    key="reboot_host",
    name="Reboot Printer",
    device_class=ButtonDeviceClass.RESTART,
    entity_category=EntityCategory.CONFIG,
    press_fn=lambda client: client.reboot_host(),
    available_fn=lambda coordinator: _safe_to_reboot(coordinator.data),
)


def _safe_to_reboot(data) -> bool:
    """Not during a print, firmware upgrade, calibration or filament load."""
    if data.is_printing or data.is_paused:
        return False
    state = data.machine_state
    return state is None or state.main_state in SAFE_TO_REBOOT_STATES


def rescan_spool_button(index: int) -> SnapmakerButtonEntityDescription:
    """Read the RFID tag of the spool on nozzle T<index> again."""
    return SnapmakerButtonEntityDescription(
        key=f"{extruder_key(index)}_rescan_spool",
        name=f"Rescan T{index} Spool",
        icon="mdi:nfc-search-variant",
        press_fn=lambda client: client.rescan_spool(index),
        available_fn=_idle,
    )


def firmware_buttons(coordinator) -> list[SnapmakerButtonEntityDescription]:
    """Buttons for Snapmaker firmware features this printer has."""
    descriptions = [REBOOT_PRINTER]
    data = coordinator.data
    if data and data.virtual_sdcard.recoverable is not None:
        descriptions.append(RESUME_INTERRUPTED_PRINT)
    if coordinator.client and coordinator.client.has_object(FILAMENT_DETECT_OBJECT):
        count = max(data.extruder_count if data else 0, 1)
        descriptions.extend(rescan_spool_button(i) for i in range(count))
    return descriptions


def _chamber_device_ready(coordinator, key: str) -> bool:
    device = coordinator.data.chamber_devices.get(key)
    return bool(coordinator.data.is_ready and device and device.connected)


def chamber_device_buttons(key: str) -> list[SnapmakerButtonEntityDescription]:
    """Panda Breath drying start/stop; DragonBreath fault reset."""
    label = chamber_label(key)
    if key == PANDA_BREATH_OBJECT:
        return [
            SnapmakerButtonEntityDescription(
                key=f"heater_{key}_start_drying",
                name=f"{label} Start Drying",
                icon="mdi:tumble-dryer",
                # Uses the Drying Temperature / Drying Time numbers
                press_fn=lambda client: client.start_filament_drying(
                    client.drying_temperature, client.drying_hours
                ),
                available_fn=lambda coordinator: _chamber_device_ready(coordinator, key)
                and not coordinator.data.chamber_devices[key].drying,
            ),
            SnapmakerButtonEntityDescription(
                key=f"heater_{key}_stop_drying",
                name=f"{label} Stop Drying",
                icon="mdi:tumble-dryer-off",
                press_fn=lambda client: client.stop_filament_drying(),
                available_fn=lambda coordinator: _chamber_device_ready(coordinator, key)
                and bool(coordinator.data.chamber_devices[key].drying),
            ),
        ]
    if key == DRAGONBREATH_OBJECT:
        return [
            SnapmakerButtonEntityDescription(
                key=f"heater_{key}_reset_fault",
                name=f"{label} Reset Fault",
                icon="mdi:alert-octagon-outline",
                press_fn=lambda client: client.reset_dragonbreath_fault(),
                available_fn=lambda coordinator: _chamber_device_ready(coordinator, key),
            )
        ]
    return []


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Snapmaker U1 buttons from a config entry."""
    coordinator: SnapmakerDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]

    descriptions = list(BUTTON_DESCRIPTIONS)
    if coordinator.client and coordinator.client.has_top_cover:
        descriptions.append(TOP_COVER_FILTER_RESET)
    for key in coordinator.client.chamber_device_keys if coordinator.client else []:
        descriptions.extend(chamber_device_buttons(key))
    descriptions.extend(firmware_buttons(coordinator))
    entities: list[ButtonEntity] = [
        SnapmakerButton(coordinator, description) for description in descriptions
    ]
    extruder_count = max(coordinator.data.extruder_count if coordinator.data else 0, 1)
    for index in range(extruder_count):
        entities.append(
            MaintenanceResetButton(
                coordinator,
                extruder_key(index),
                f"{extruder_key(index)}_reset_counters",
                f"Reset T{index} Counters",
            )
        )
    entities.append(
        MaintenanceResetButton(
            coordinator, PART_FAN, "part_fan_reset_counter", "Reset Part Fan Counter"
        )
    )
    async_add_entities(entities)


class MaintenanceResetButton(SnapmakerBaseEntity, ButtonEntity):
    """Starts a part's usage counters again, e.g. after fitting a new nozzle."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:counter"

    def __init__(
        self,
        coordinator: SnapmakerDataUpdateCoordinator,
        part: str,
        key: str,
        name: str,
    ) -> None:
        super().__init__(coordinator)
        self._part = part
        self._attr_name = name
        self._attr_unique_id = f"{unique_id_prefix(coordinator.entry)}{key}"

    @property
    def available(self) -> bool:
        # Counters live in Home Assistant, so this works with the printer off.
        return True

    async def async_press(self) -> None:
        self.coordinator.maintenance.reset(self._part)
        self.coordinator.async_update_listeners()


class SnapmakerButton(SnapmakerBaseEntity, ButtonEntity):
    """A button that sends a command to the Snapmaker U1."""

    entity_description: SnapmakerButtonEntityDescription

    def __init__(
        self,
        coordinator: SnapmakerDataUpdateCoordinator,
        description: SnapmakerButtonEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        id_prefix = unique_id_prefix(coordinator.entry)
        self._attr_unique_id = f"{id_prefix}{description.key}"

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        fn = self.entity_description.available_fn
        if fn is None:
            return True
        try:
            return bool(fn(self.coordinator))
        except Exception:  # noqa: BLE001 - logged; stays available
            log_entity_error(_LOGGER, self, "availability")
            return True

    async def async_press(self) -> None:
        """Handle button press."""
        if self.entity_description.press_fn is None:
            return
        client = self.coordinator.client
        if client is None:
            raise translated_error(HomeAssistantError, "not_connected")
        try:
            await self.entity_description.press_fn(client)
        except ValueError as exc:
            raise translated_error(
                ServiceValidationError, "invalid_argument", error=str(exc)
            ) from exc
        except Exception as exc:
            raise translated_error(
                HomeAssistantError,
                "press_failed",
                button=self.entity_description.key,
                error=error_reason(exc),
            ) from exc
