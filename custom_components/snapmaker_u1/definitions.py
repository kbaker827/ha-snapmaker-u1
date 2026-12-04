"""Declarative entity descriptions for the Snapmaker U1 integration."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntityDescription,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    UnitOfLength,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.util import dt as dt_util

from .coordinator import SnapmakerDataUpdateCoordinator

# ---------------------------------------------------------------------------
# Sensor descriptions
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class SnapmakerSensorEntityDescription(SensorEntityDescription):
    """Extends SensorEntityDescription with lambdas used by the entity classes."""

    value_fn: Callable | None = None
    available_fn: Callable = field(default=lambda self: True)
    # Called with the coordinator; return False to skip creating this entity
    exists_fn: Callable = field(default=lambda coordinator: True)
    extra_attributes_fn: Callable = field(default=lambda self: {})


# ---------------------------------------------------------------------------
# Binary sensor descriptions
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class SnapmakerBinarySensorEntityDescription(BinarySensorEntityDescription):
    """Extends BinarySensorEntityDescription with lambdas."""

    value_fn: Callable | None = None
    available_fn: Callable = field(default=lambda self: True)
    exists_fn: Callable = field(default=lambda coordinator: True)
    extra_attributes_fn: Callable = field(default=lambda self: {})


# ---------------------------------------------------------------------------
# Printer sensors
# ---------------------------------------------------------------------------

def print_eta_calc(self):
    time_remaining = self.coordinator.data.time_remaining
    if time_remaining is None:
        return None
    new_eta = dt_util.utcnow() + timedelta(seconds=time_remaining)
    new_eta = new_eta.replace(microsecond=0)

    if time_remaining > 3600:
        adjust_at = 300
    elif time_remaining > 600:
        adjust_at = 60
    else:
        adjust_at = 30

    # See what the current eta is, and only if it's changed by more than 60 seconds, update it
    current_eta = getattr(self, "_current_eta", None)
    if current_eta is None or abs((new_eta - current_eta).total_seconds()) > adjust_at:
        self._current_eta = new_eta
        return new_eta
    return current_eta


PRINTER_SENSORS: list[SnapmakerSensorEntityDescription] = [
    SnapmakerSensorEntityDescription(
        key="print_state",
        translation_key="print_state",
        icon="mdi:printer-3d",
        value_fn=lambda self: self.coordinator.data.print_stats.state,
    ),
    SnapmakerSensorEntityDescription(
        key="print_progress",
        translation_key="print_progress",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:progress-check",
        value_fn=lambda self: self.coordinator.data.print_progress_pct,
        available_fn=lambda self: self.coordinator.data.is_printing
        or self.coordinator.data.is_paused,
    ),
    SnapmakerSensorEntityDescription(
        key="current_layer",
        translation_key="current_layer",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:layers",
        value_fn=lambda self: self.coordinator.data.print_stats.current_layer,
        available_fn=lambda self: self.coordinator.data.is_printing
        or self.coordinator.data.is_paused,
    ),
    SnapmakerSensorEntityDescription(
        key="total_layers",
        translation_key="total_layers",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:layers-triple",
        value_fn=lambda self: self.coordinator.data.print_stats.total_layer,
        available_fn=lambda self: self.coordinator.data.is_printing
        or self.coordinator.data.is_paused,
    ),
    SnapmakerSensorEntityDescription(
        key="print_duration",
        translation_key="print_duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:timer",
        value_fn=lambda self: int(
            self.coordinator.data.print_stats.print_duration
        ),
        available_fn=lambda self: self.coordinator.data.is_printing
        or self.coordinator.data.is_paused,
    ),
    SnapmakerSensorEntityDescription(
        key="total_duration",
        translation_key="total_duration",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:timer-outline",
        value_fn=lambda self: int(
            self.coordinator.data.print_stats.total_duration
        ),
        available_fn=lambda self: self.coordinator.data.is_printing
        or self.coordinator.data.is_paused,
    ),
    SnapmakerSensorEntityDescription(
        key="time_remaining",
        translation_key="time_remaining",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:timer-sand",
        value_fn=lambda self: self.coordinator.data.time_remaining,
        available_fn=lambda self: self.coordinator.data.is_printing,
    ),
    SnapmakerSensorEntityDescription(
        key="print_eta",
        translation_key="print_eta",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-end",
        value_fn=print_eta_calc,
        available_fn=lambda self: self.coordinator.data.is_printing
        and self.coordinator.data.time_remaining is not None,
    ),
    SnapmakerSensorEntityDescription(
        key="filament_used",
        translation_key="filament_used",
        native_unit_of_measurement=UnitOfLength.MILLIMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:tape-measure",
        value_fn=lambda self: round(
            self.coordinator.data.print_stats.filament_used, 1
        ),
        available_fn=lambda self: self.coordinator.data.is_printing
        or self.coordinator.data.is_paused,
    ),
    SnapmakerSensorEntityDescription(
        key="filament_total",
        translation_key="filament_total",
        native_unit_of_measurement=UnitOfLength.MILLIMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:tape-measure",
        value_fn=lambda self: (
            round(self.coordinator.data.print_stats.filament_total, 1)
            if self.coordinator.data.print_stats.filament_total is not None
            else None
        ),
        available_fn=lambda self: self.coordinator.data.print_stats.filament_total
        is not None,
    ),
    SnapmakerSensorEntityDescription(
        key="estimated_time",
        translation_key="estimated_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:timer-sand-complete",
        value_fn=lambda self: (
            int(self.coordinator.data.print_stats.estimated_time)
            if self.coordinator.data.print_stats.estimated_time is not None
            else None
        ),
        available_fn=lambda self: self.coordinator.data.print_stats.estimated_time
        is not None,
    ),
    SnapmakerSensorEntityDescription(
        key="filename",
        translation_key="filename",
        icon="mdi:file-code",
        value_fn=lambda self: self.coordinator.data.print_stats.filename or None,
        available_fn=lambda self: bool(
            self.coordinator.data.print_stats.filename
        ),
    ),
    SnapmakerSensorEntityDescription(
        key="bed_temperature",
        translation_key="bed_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:radiator",
        value_fn=lambda self: self.coordinator.data.heater_bed.temperature,
        extra_attributes_fn=lambda self: {
            "target": self.coordinator.data.heater_bed.target,
            "power": round(self.coordinator.data.heater_bed.power, 2),
        },
    ),
    SnapmakerSensorEntityDescription(
        key="bed_target",
        translation_key="bed_target",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:radiator",
        value_fn=lambda self: self.coordinator.data.heater_bed.target,
    ),
    SnapmakerSensorEntityDescription(
        key="fan_speed",
        translation_key="fan_speed",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:fan",
        value_fn=lambda self: self.coordinator.data.fan.speed,
    ),
    SnapmakerSensorEntityDescription(
        key="klipper_state",
        translation_key="klipper_state",
        icon="mdi:chip",
        value_fn=lambda self: self.coordinator.data.klipper_state,
        extra_attributes_fn=lambda self: {
            "message": self.coordinator.data.klipper_message
        },
    ),
    SnapmakerSensorEntityDescription(
        key="toolhead_position",
        translation_key="toolhead_position",
        icon="mdi:crosshairs-gps",
        value_fn=lambda self: (
            f"X{self.coordinator.data.toolhead.position[0]:.2f} "
            f"Y{self.coordinator.data.toolhead.position[1]:.2f} "
            f"Z{self.coordinator.data.toolhead.position[2]:.2f}"
        ),
        extra_attributes_fn=lambda self: {
            "x": round(self.coordinator.data.toolhead.position[0], 2),
            "y": round(self.coordinator.data.toolhead.position[1], 2),
            "z": round(self.coordinator.data.toolhead.position[2], 2),
            "homed_axes": self.coordinator.data.toolhead.homed_axes,
        },
    ),
    SnapmakerSensorEntityDescription(
        key="speed_factor",
        translation_key="speed_factor",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:speedometer",
        value_fn=lambda self: self.coordinator.data.speed_factor_pct,
    ),
    SnapmakerSensorEntityDescription(
        key="flow_rate",
        translation_key="flow_rate",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:water-percent",
        value_fn=lambda self: self.coordinator.data.flow_rate_pct,
    ),
]


# ---------------------------------------------------------------------------
# Chamber / extra temperature sensor template (instantiated per discovered sensor)
# ---------------------------------------------------------------------------

CHAMBER_SENSOR_TEMPLATE = SnapmakerSensorEntityDescription(
    key="chamber_temperature",
    translation_key="chamber_temperature",
    device_class=SensorDeviceClass.TEMPERATURE,
    native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    state_class=SensorStateClass.MEASUREMENT,
    icon="mdi:thermometer",
)


# ---------------------------------------------------------------------------
# Chamber heaters (Panda Breath / DragonBreath via U1 Extended Firmware)
# ---------------------------------------------------------------------------

_CHAMBER_LABELS = {"dragonbreath": "DragonBreath", "panda_breath": "Panda Breath"}


def chamber_object_name(object_key: str) -> str:
    """'heater_generic panda_breath' -> 'panda_breath'."""
    return object_key.split(" ", 1)[-1]


def chamber_label(object_key: str) -> str:
    """Friendly label for a chamber heater or filter object.

    'heater_generic panda_breath' -> 'Panda Breath',
    'output_pin dragonbreath_filter' -> 'DragonBreath Filter'.
    """
    name = chamber_object_name(object_key).lower()
    for raw, label in _CHAMBER_LABELS.items():
        if name.startswith(raw):
            rest = name[len(raw):].strip("_").replace("_", " ").title()
            return f"{label} {rest}".strip()
    return name.replace("_", " ").title()


# ---------------------------------------------------------------------------
# Extruder sensors (instantiated per detected extruder in sensor.py)
# ---------------------------------------------------------------------------

EXTRUDER_SENSORS: list[SnapmakerSensorEntityDescription] = [
    SnapmakerSensorEntityDescription(
        key="temperature",
        translation_key="nozzle_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:thermometer",
        # value_fn and extra_attributes_fn are set dynamically in sensor.py
    ),
    SnapmakerSensorEntityDescription(
        key="target",
        translation_key="nozzle_target",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:thermometer-lines",
    ),
]


# ---------------------------------------------------------------------------
# Binary sensors
# ---------------------------------------------------------------------------

PRINTER_BINARY_SENSORS: list[SnapmakerBinarySensorEntityDescription] = [
    SnapmakerBinarySensorEntityDescription(
        key="printer_ready",
        translation_key="printer_ready",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        icon="mdi:printer-3d-nozzle",
        value_fn=lambda self: self.coordinator.data.is_ready,
    ),
    SnapmakerBinarySensorEntityDescription(
        key="is_printing",
        translation_key="is_printing",
        icon="mdi:printer-3d-nozzle-alert",
        value_fn=lambda self: self.coordinator.data.is_printing,
    ),
    SnapmakerBinarySensorEntityDescription(
        key="is_paused",
        translation_key="is_paused",
        icon="mdi:pause-circle",
        value_fn=lambda self: self.coordinator.data.is_paused,
    ),
    SnapmakerBinarySensorEntityDescription(
        key="has_error",
        translation_key="has_error",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda self: self.coordinator.data.has_error,
        extra_attributes_fn=lambda self: {
            "klipper_message": self.coordinator.data.klipper_message
        },
    ),
]
