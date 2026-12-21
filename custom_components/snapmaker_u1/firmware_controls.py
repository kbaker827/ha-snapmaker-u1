"""Switches and selects for Snapmaker's print preferences and AI checks.

- Print preferences (SET_PRINT_PREFERENCES): what the printer does around a
  print it starts, e.g. bed levelling, flow calibration, timelapse, refilling
  from a matching spool and tangle detection. The touchscreen and the
  Snapmaker app show the same options; a print started from the app sends
  its own choices.
- AI defect detection (DEFECT_DETECTION_CONFIG): the camera checks.

State comes from the printer; a change shows once the printer reports it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Coroutine

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .const import unique_id_prefix
from .helpers import error_reason, translated_error
from .coordinator import SnapmakerDataUpdateCoordinator
from .pysnapmaker import snapmaker_status as sm
from .pysnapmaker.client import SnapmakerClient
from .pysnapmaker.models import SnapmakerPrinterData
from .sensor import SnapmakerBaseEntity


@dataclass(frozen=True, kw_only=True)
class FirmwareSwitchDescription(SwitchEntityDescription):
    value_fn: Callable[[SnapmakerPrinterData], bool | None]
    set_fn: Callable[[SnapmakerClient, bool], Coroutine[Any, Any, None]]
    available_fn: Callable[[SnapmakerPrinterData], bool] = field(
        default=lambda data: True
    )


@dataclass(frozen=True, kw_only=True)
class FirmwareSelectDescription(SelectEntityDescription):
    value_fn: Callable[[SnapmakerPrinterData], str | None]
    set_fn: Callable[[SnapmakerClient, str], Coroutine[Any, Any, None]]


def _idle(data: SnapmakerPrinterData) -> bool:
    return not (data.is_printing or data.is_paused)


def _preference(name: str, label: str, icon: str) -> FirmwareSwitchDescription:
    locked = name in sm.PREFERENCES_LOCKED_WHILE_PRINTING
    return FirmwareSwitchDescription(
        key=f"print_pref_{name}",
        name=label,
        icon=icon,
        entity_category=EntityCategory.CONFIG,
        value_fn=lambda data: getattr(data.print_preferences, name, None),
        set_fn=lambda client, on: client.set_print_preference(name, on),
        # The firmware refuses these while a print runs or is paused
        available_fn=_idle if locked else (lambda data: True),
    )


PREFERENCE_SWITCHES = [
    _preference("auto_bed_leveling", "Auto Bed Leveling", "mdi:grid"),
    _preference("flow_calibrate", "Flow Calibration", "mdi:water-check"),
    _preference("shaper_calibrate", "Vibration Compensation", "mdi:sine-wave"),
    _preference("time_lapse_camera", "Record Timelapse", "mdi:camera-timer"),
    _preference("auto_replenish_filament", "Auto Refill Filament", "mdi:sync"),
    _preference(
        "replenish_ignore_color", "Refill Ignores Color", "mdi:palette-swatch-outline"
    ),
    _preference("filament_entangle_detect", "Tangle Detection", "mdi:knot"),
    _preference("end_led_turn_off", "Light Off After Print", "mdi:lightbulb-off-outline"),
]


def _defect(name: str, label: str, icon: str) -> FirmwareSwitchDescription:
    return FirmwareSwitchDescription(
        key=f"defect_detection_{name}",
        name=label,
        icon=icon,
        entity_category=EntityCategory.CONFIG,
        value_fn=lambda data: getattr(data.defect_detection, name, None),
        set_fn=lambda client, on: client.set_defect_detection(name, on),
    )


DEFECT_SWITCHES = [
    _defect("enabled", "AI Detection", "mdi:eye-check-outline"),
    _defect("noodle", "AI Spaghetti Detection", "mdi:noodles"),
    _defect("clean_bed", "AI Plate Check", "mdi:layers-search-outline"),
    _defect("residue", "AI Residue Check", "mdi:delete-sweep-outline"),
]

TANGLE_SENSITIVITY_SELECT = FirmwareSelectDescription(
    key="print_pref_tangle_sensitivity",
    name="Tangle Sensitivity",
    icon="mdi:knot",
    entity_category=EntityCategory.CONFIG,
    options=list(sm.ENTANGLE_SENSITIVITIES),
    value_fn=lambda data: getattr(data.print_preferences, "filament_entangle_sen", None),
    set_fn=lambda client, option: client.set_print_preference(
        "filament_entangle_sen", option
    ),
)

DEFECT_SENSITIVITY_SELECT = FirmwareSelectDescription(
    key="defect_detection_sensitivity",
    name="AI Detection Sensitivity",
    icon="mdi:tune-variant",
    entity_category=EntityCategory.CONFIG,
    options=list(sm.DEFECT_SENSITIVITIES),
    value_fn=lambda data: getattr(data.defect_detection, "sensitivity", None),
    set_fn=lambda client, option: client.set_defect_detection("sensitivity", option),
)


def firmware_switch_descriptions(coordinator) -> list[FirmwareSwitchDescription]:
    """Switches for what this printer reported at setup."""
    data = coordinator.data
    if data is None:
        return []
    descriptions = []
    if data.print_preferences is not None:
        descriptions.extend(PREFERENCE_SWITCHES)
    if data.defect_detection is not None:
        descriptions.extend(DEFECT_SWITCHES)
    return descriptions


def firmware_select_descriptions(coordinator) -> list[FirmwareSelectDescription]:
    data = coordinator.data
    if data is None:
        return []
    descriptions = []
    if data.print_preferences is not None:
        descriptions.append(TANGLE_SENSITIVITY_SELECT)
    if data.defect_detection is not None:
        descriptions.append(DEFECT_SENSITIVITY_SELECT)
    return descriptions


class _FirmwareEntity(SnapmakerBaseEntity):
    def __init__(self, coordinator: SnapmakerDataUpdateCoordinator, description) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{unique_id_prefix(coordinator.entry)}{description.key}"

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        return bool(
            super().available
            and data
            and data.is_ready
            and getattr(self.entity_description, "available_fn", lambda d: True)(data)
        )

    async def _send(self, set_fn, value) -> None:
        client = self.coordinator.client
        if client is None:
            raise translated_error(HomeAssistantError, "not_connected")
        try:
            await set_fn(client, value)
        except ValueError as exc:
            raise translated_error(
                ServiceValidationError, "invalid_argument", error=str(exc)
            ) from exc
        except Exception as exc:
            raise translated_error(
                HomeAssistantError,
                "change_failed",
                entity=self.name or self.entity_description.key,
                error=error_reason(exc),
            ) from exc


class FirmwareSwitch(_FirmwareEntity, SwitchEntity):
    """A print preference or AI check, on or off."""

    entity_description: FirmwareSwitchDescription

    @property
    def is_on(self) -> bool | None:
        data = self.coordinator.data
        return self.entity_description.value_fn(data) if data else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._send(self.entity_description.set_fn, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._send(self.entity_description.set_fn, False)


class FirmwareSelect(_FirmwareEntity, SelectEntity):
    """A sensitivity setting."""

    entity_description: FirmwareSelectDescription

    @property
    def current_option(self) -> str | None:
        data = self.coordinator.data
        value = self.entity_description.value_fn(data) if data else None
        return value if value in (self.entity_description.options or []) else None

    async def async_select_option(self, option: str) -> None:
        await self._send(self.entity_description.set_fn, option)
