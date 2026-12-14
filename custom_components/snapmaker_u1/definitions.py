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
    EntityCategory,
    UnitOfLength,
    UnitOfMass,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.util import dt as dt_util

from .coordinator import SnapmakerDataUpdateCoordinator
from .maintenance import (
    FAN_SECONDS,
    FILAMENT_MM,
    HEATER_SECONDS,
    PART_FAN,
    RUN_SECONDS,
    extruder_key,
)
from .pysnapmaker.const import (
    DRAGONBREATH_OBJECT,
    PANDA_BREATH_OBJECT,
    STATE_CANCELLED,
    STATE_COMPLETE,
    STATE_ERROR,
    STATE_PAUSED,
    STATE_PRINTING,
    STATE_STANDBY,
    TOP_COVER_FILTER_LIFE_HOURS,
)

# Klipper print_stats states, listed so automations can pick them
PRINT_STATES = [
    STATE_STANDBY,
    STATE_PRINTING,
    STATE_PAUSED,
    STATE_COMPLETE,
    STATE_ERROR,
    STATE_CANCELLED,
]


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
    # Write the state at most this often (seconds; 0 = on every update). For
    # values that change with every push, so they don't flood the recorder.
    min_update_interval: float = 0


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
    """Estimated finish time, to the second.

    It's recalculated on every update, so keep the previous value until the
    estimate moves by more than a step that shrinks as the print nears its end.
    """
    time_remaining = self.coordinator.data.time_remaining
    if time_remaining is None:
        # Forget it, or the next print's ETA would be held to this one
        self._current_eta = None
        return None
    new_eta = dt_util.utcnow() + timedelta(seconds=time_remaining)
    new_eta = new_eta.replace(microsecond=0)

    if time_remaining > 3600:
        adjust_at = 300
    elif time_remaining > 600:
        adjust_at = 60
    else:
        adjust_at = 30

    current_eta = getattr(self, "_current_eta", None)
    if current_eta is None or abs((new_eta - current_eta).total_seconds()) > adjust_at:
        self._current_eta = new_eta
        return new_eta
    return current_eta


def print_start_time(self):
    """When the current print started (now minus its total duration).

    Held steady: recalculating it on every update would drift by the time
    between updates.
    """
    duration = self.coordinator.data.print_stats.total_duration
    start = dt_util.utcnow() - timedelta(seconds=duration or 0)
    current = getattr(self, "_print_start", None)
    if current is None or abs(start - current) > timedelta(minutes=1):
        self._print_start = start
        return start
    return current


def _print_active(self) -> bool:
    data = self.coordinator.data
    return data.is_printing or data.is_paused


PRINTER_SENSORS: list[SnapmakerSensorEntityDescription] = [
    SnapmakerSensorEntityDescription(
        key="print_state",
        translation_key="print_state",
        icon="mdi:printer-3d",
        device_class=SensorDeviceClass.ENUM,
        options=PRINT_STATES,
        # An enum sensor must report one of its options
        value_fn=lambda self: (
            self.coordinator.data.print_stats.state
            if self.coordinator.data.print_stats.state in PRINT_STATES
            else None
        ),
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
        min_update_interval=10,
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
        min_update_interval=10,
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
        min_update_interval=10,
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
        available_fn=lambda self: (
            self.coordinator.data.print_stats.filament_total is not None
        ),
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
        available_fn=lambda self: (
            self.coordinator.data.print_stats.estimated_time is not None
        ),
    ),
    SnapmakerSensorEntityDescription(
        key="filament_weight",
        translation_key="filament_weight",
        device_class=SensorDeviceClass.WEIGHT,
        native_unit_of_measurement=UnitOfMass.GRAMS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:weight-gram",
        value_fn=lambda self: round(
            self.coordinator.data.print_stats.filament_weight, 1
        ),
        available_fn=lambda self: (
            self.coordinator.data.print_stats.filament_weight is not None
        ),
    ),
    SnapmakerSensorEntityDescription(
        key="filament_remaining",
        translation_key="filament_remaining",
        native_unit_of_measurement=UnitOfLength.MILLIMETERS,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:printer-3d-nozzle-outline",
        value_fn=lambda self: self.coordinator.data.filament_remaining,
        available_fn=lambda self: _print_active(self)
        and self.coordinator.data.filament_remaining is not None,
        min_update_interval=10,
    ),
    SnapmakerSensorEntityDescription(
        key="print_start_time",
        translation_key="print_start_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-start",
        value_fn=print_start_time,
        available_fn=_print_active,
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
        # Changes with every move while printing; off unless you need it.
        entity_registry_enabled_default=False,
        min_update_interval=10,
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
# Official Top Cover (air purifier); created only while the cover is plugged in
# ---------------------------------------------------------------------------

# Purifier mode number -> select option
TOP_COVER_MODES: dict[int, str] = {0: "off", 1: "cooling", 2: "preheat", 3: "keep_warm"}


def _top_cover_ready(self) -> bool:
    data = self.coordinator.data
    return bool(data.is_ready and data.top_cover and data.top_cover.detected)


def _filter_hours(self) -> float:
    return round(self.coordinator.data.top_cover.filter_seconds / 3600, 1)


TOP_COVER_SENSORS: list[SnapmakerSensorEntityDescription] = [
    SnapmakerSensorEntityDescription(
        key="top_cover_filter_used",
        translation_key="top_cover_filter_used",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        icon="mdi:air-filter",
        value_fn=_filter_hours,
        available_fn=_top_cover_ready,
    ),
    SnapmakerSensorEntityDescription(
        key="top_cover_filter_life",
        translation_key="top_cover_filter_life",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:air-filter",
        value_fn=lambda self: max(
            0.0, round(100 - _filter_hours(self) / TOP_COVER_FILTER_LIFE_HOURS * 100, 1)
        ),
        available_fn=_top_cover_ready,
        extra_attributes_fn=lambda self: {"filter_life_hours": TOP_COVER_FILTER_LIFE_HOURS},
    ),
    SnapmakerSensorEntityDescription(
        key="top_cover_circulation_rpm",
        translation_key="top_cover_circulation_rpm",
        native_unit_of_measurement="rpm",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:fan",
        value_fn=lambda self: (
            None
            if self.coordinator.data.top_cover.circulation_rpm is None
            else round(self.coordinator.data.top_cover.circulation_rpm)
        ),
        available_fn=_top_cover_ready,
    ),
]


# ---------------------------------------------------------------------------
# Extended Firmware / optional Moonraker components
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Print history totals (Moonraker [history], on stock U1 firmware)
# ---------------------------------------------------------------------------


def _history_value(field_name: str, scale: float = 1.0, digits: int | None = None):
    def fn(self):
        totals = self.coordinator.data.history_totals
        if totals is None:
            return None
        value = getattr(totals, field_name) * scale
        return round(value, digits) if digits is not None else value

    return fn


def _has_history(coordinator) -> bool:
    return bool(coordinator.client and coordinator.client.has_history)


def _history_available(self) -> bool:
    return self.coordinator.data.history_totals is not None


HISTORY_SENSORS: list[SnapmakerSensorEntityDescription] = [
    SnapmakerSensorEntityDescription(
        key="total_prints",
        translation_key="total_prints",
        icon="mdi:counter",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda self: (
            None
            if self.coordinator.data.history_totals is None
            else self.coordinator.data.history_totals.total_jobs
        ),
        available_fn=_history_available,
        exists_fn=_has_history,
    ),
    SnapmakerSensorEntityDescription(
        key="total_print_time",
        translation_key="total_print_time",
        icon="mdi:printer-3d-nozzle",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=_history_value("total_print_time", digits=0),
        available_fn=_history_available,
        exists_fn=_has_history,
    ),
    SnapmakerSensorEntityDescription(
        key="total_job_time",
        translation_key="total_job_time",
        icon="mdi:timer-outline",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_registry_enabled_default=False,
        value_fn=_history_value("total_time", digits=0),
        available_fn=_history_available,
        exists_fn=_has_history,
    ),
    SnapmakerSensorEntityDescription(
        key="total_filament_used",
        translation_key="total_filament_used",
        icon="mdi:tape-measure",
        device_class=SensorDeviceClass.DISTANCE,
        native_unit_of_measurement=UnitOfLength.MILLIMETERS,
        suggested_unit_of_measurement=UnitOfLength.METERS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=_history_value("total_filament_used", digits=0),
        available_fn=_history_available,
        exists_fn=_has_history,
    ),
    SnapmakerSensorEntityDescription(
        key="longest_print",
        translation_key="longest_print",
        icon="mdi:timer-star-outline",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_history_value("longest_print", digits=0),
        available_fn=_history_available,
        exists_fn=_has_history,
    ),
]


# ---------------------------------------------------------------------------
# Maintenance counters (counted by Home Assistant, see maintenance.py)
# ---------------------------------------------------------------------------

# Write these at most once a minute: they change on every update while the
# printer is heating.
_MAINTENANCE_WRITE_INTERVAL = 60


def _maintenance_value(part: str, name: str, digits: int = 0):
    def fn(self):
        return round(self.coordinator.maintenance.value(part, name), digits)

    return fn


def nozzle_maintenance_sensors(index: int) -> list[SnapmakerSensorEntityDescription]:
    """Heater time, filament used and part fan time for nozzle T<index>."""
    key = extruder_key(index)
    return [
        SnapmakerSensorEntityDescription(
            key=f"{key}_heater_time",
            name=f"T{index} Heater Time",
            icon="mdi:fire-circle",
            device_class=SensorDeviceClass.DURATION,
            native_unit_of_measurement=UnitOfTime.SECONDS,
            suggested_unit_of_measurement=UnitOfTime.HOURS,
            state_class=SensorStateClass.TOTAL_INCREASING,
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=_maintenance_value(key, HEATER_SECONDS),
            min_update_interval=_MAINTENANCE_WRITE_INTERVAL,
        ),
        SnapmakerSensorEntityDescription(
            key=f"{key}_filament_total",
            name=f"T{index} Filament Total",
            icon="mdi:printer-3d-nozzle-outline",
            device_class=SensorDeviceClass.DISTANCE,
            native_unit_of_measurement=UnitOfLength.MILLIMETERS,
            suggested_unit_of_measurement=UnitOfLength.METERS,
            state_class=SensorStateClass.TOTAL_INCREASING,
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=_maintenance_value(key, FILAMENT_MM),
            min_update_interval=_MAINTENANCE_WRITE_INTERVAL,
        ),
        SnapmakerSensorEntityDescription(
            key=f"{key}_fan_run_time",
            name=f"T{index} Part Fan Run Time",
            icon="mdi:fan-clock",
            device_class=SensorDeviceClass.DURATION,
            native_unit_of_measurement=UnitOfTime.SECONDS,
            suggested_unit_of_measurement=UnitOfTime.HOURS,
            state_class=SensorStateClass.TOTAL_INCREASING,
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=_maintenance_value(key, FAN_SECONDS),
            min_update_interval=_MAINTENANCE_WRITE_INTERVAL,
        ),
    ]


PART_FAN_RUN_TIME_SENSOR = SnapmakerSensorEntityDescription(
    key="part_fan_run_time",
    translation_key="part_fan_run_time",
    icon="mdi:fan-clock",
    device_class=SensorDeviceClass.DURATION,
    native_unit_of_measurement=UnitOfTime.SECONDS,
    suggested_unit_of_measurement=UnitOfTime.HOURS,
    state_class=SensorStateClass.TOTAL_INCREASING,
    entity_category=EntityCategory.DIAGNOSTIC,
    value_fn=_maintenance_value(PART_FAN, RUN_SECONDS),
    min_update_interval=_MAINTENANCE_WRITE_INTERVAL,
)


EXCLUDE_OBJECT_SENSOR = SnapmakerSensorEntityDescription(
    key="current_object",
    translation_key="current_object",
    icon="mdi:cube-outline",
    value_fn=lambda self: self.coordinator.data.exclude_object.current,
    extra_attributes_fn=lambda self: {
        "objects": self.coordinator.data.exclude_object.objects,
        "excluded_objects": self.coordinator.data.exclude_object.excluded,
    },
)

TIMELAPSE_SENSOR = SnapmakerSensorEntityDescription(
    key="last_timelapse",
    translation_key="last_timelapse",
    icon="mdi:filmstrip",
    value_fn=lambda self: self.coordinator.data.last_timelapse,
    extra_attributes_fn=lambda self: (
        {"url": self.coordinator.client.timelapse_url(self.coordinator.data.last_timelapse)}
        if self.coordinator.data.last_timelapse
        else {}
    ),
)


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
        key="all_homed",
        translation_key="all_homed",
        icon="mdi:home-import-outline",
        value_fn=lambda self: all(
            axis in self.coordinator.data.toolhead.homed_axes.lower() for axis in "xyz"
        ),
        available_fn=lambda self: self.coordinator.data.is_ready,
        extra_attributes_fn=lambda self: {
            "homed_axes": self.coordinator.data.toolhead.homed_axes
        },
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


# ---------------------------------------------------------------------------
# Chamber heater devices: the state the panda_breath / dragonbreath Klipper
# modules report about the heater itself. Keys start with "heater_<object>_"
# like the heater's own entities, so the card finds them by role.
# ---------------------------------------------------------------------------


def _chamber_device(self, key: str):
    return self.coordinator.data.chamber_devices.get(key)


def chamber_device_binary_sensors(key: str) -> list[SnapmakerBinarySensorEntityDescription]:
    """Binary sensors for a "panda_breath" or "dragonbreath" Klipper module."""
    label = chamber_label(key)
    descriptions = [
        SnapmakerBinarySensorEntityDescription(
            key=f"heater_{key}_connected",
            name=f"{label} Connected",
            device_class=BinarySensorDeviceClass.CONNECTIVITY,
            entity_category=EntityCategory.DIAGNOSTIC,
            value_fn=lambda self: _chamber_device(self, key).connected,
        )
    ]
    if key == DRAGONBREATH_OBJECT:
        descriptions.append(
            SnapmakerBinarySensorEntityDescription(
                key=f"heater_{key}_fault",
                name=f"{label} Fault",
                device_class=BinarySensorDeviceClass.PROBLEM,
                icon="mdi:alert-octagon",
                # Inhibited: the device's safety model is holding the heater off
                value_fn=lambda self: bool(
                    _chamber_device(self, key).fault or _chamber_device(self, key).inhibited
                ),
                extra_attributes_fn=lambda self: {
                    "reason": _chamber_device(self, key).fault_reason,
                    "inhibited": _chamber_device(self, key).inhibited,
                    "chamber_sensor": _chamber_device(self, key).chamber_status,
                    "heater_element": _chamber_device(self, key).element_status,
                },
            )
        )
    if key == PANDA_BREATH_OBJECT:
        descriptions.append(
            SnapmakerBinarySensorEntityDescription(
                key=f"heater_{key}_drying",
                name=f"{label} Drying",
                device_class=BinarySensorDeviceClass.RUNNING,
                icon="mdi:tumble-dryer",
                value_fn=lambda self: _chamber_device(self, key).drying,
                extra_attributes_fn=lambda self: {
                    "temperature": _chamber_device(self, key).drying_temperature,
                    "hours": _chamber_device(self, key).drying_hours,
                    "remaining_seconds": _chamber_device(self, key).drying_remaining
                    if _chamber_device(self, key).drying
                    else 0,
                },
            )
        )
    return descriptions


def _drying_minutes_left(self, key: str) -> int | None:
    device = _chamber_device(self, key)
    if not device.drying:
        return 0
    if device.drying_remaining is None:
        return None
    # Round up so "1 min" shows until the cycle really ends
    return -(-device.drying_remaining // 60)


def chamber_device_sensors(key: str) -> list[SnapmakerSensorEntityDescription]:
    """Sensors for a "panda_breath" or "dragonbreath" Klipper module."""
    label = chamber_label(key)
    if key == PANDA_BREATH_OBJECT:
        return [
            SnapmakerSensorEntityDescription(
                key=f"heater_{key}_drying_time_left",
                name=f"{label} Drying Time Left",
                device_class=SensorDeviceClass.DURATION,
                native_unit_of_measurement=UnitOfTime.MINUTES,
                icon="mdi:timer-sand",
                value_fn=lambda self: _drying_minutes_left(self, key),
            )
        ]
    if key == DRAGONBREATH_OBJECT:
        return [
            SnapmakerSensorEntityDescription(
                key=f"heater_{key}_element_temp",
                name=f"{label} Heater Element",
                device_class=SensorDeviceClass.TEMPERATURE,
                native_unit_of_measurement=UnitOfTemperature.CELSIUS,
                state_class=SensorStateClass.MEASUREMENT,
                icon="mdi:heating-coil",
                entity_registry_enabled_default=False,
                value_fn=lambda self: _chamber_device(self, key).element_temperature,
                min_update_interval=10,
            ),
            SnapmakerSensorEntityDescription(
                key=f"heater_{key}_blower",
                name=f"{label} Blower",
                native_unit_of_measurement=PERCENTAGE,
                state_class=SensorStateClass.MEASUREMENT,
                icon="mdi:fan",
                entity_registry_enabled_default=False,
                value_fn=lambda self: _chamber_device(self, key).blower_percent,
                extra_attributes_fn=lambda self: {
                    "reason": _chamber_device(self, key).blower_reason,
                },
            ),
            SnapmakerSensorEntityDescription(
                key=f"heater_{key}_firmware",
                name=f"{label} Firmware",
                icon="mdi:chip",
                entity_category=EntityCategory.DIAGNOSTIC,
                entity_registry_enabled_default=False,
                value_fn=lambda self: _chamber_device(self, key).firmware_version,
            ),
        ]
    return []
