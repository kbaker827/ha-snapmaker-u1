"""Entity descriptions for Snapmaker's own firmware features.

Print errors, what the machine is doing, toolhead data, filament feeders,
power-loss recovery and the printer's computer (CPU temperature, storage,
last job). Kept apart from definitions.py, which covers the generic
Moonraker/Klipper entities.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    EntityCategory,
    UnitOfInformation,
    UnitOfLength,
    UnitOfTemperature,
)

from .definitions import (
    SnapmakerBinarySensorEntityDescription,
    SnapmakerSensorEntityDescription,
)
from .maintenance import extruder_key
from .pysnapmaker import snapmaker_status as sm
from .pysnapmaker.const import STATE_ERROR

# Home Assistant states are limited to 255 characters
_MAX_STATE_LENGTH = 255
NO_ERROR = "none"
ACTIVITY_STATES = list(sm.MAIN_STATES.values())


def _data(self):
    return self.coordinator.data


def _print_error(self) -> str:
    """Snapmaker's coded error, else Klipper's error text, else "none"."""
    stats = _data(self).print_stats
    text = stats.error.message if stats.error.active else ""
    if not text and stats.state == STATE_ERROR:
        text = stats.message
    if not text and stats.error.active:
        text = f"Error {stats.error.code}"
    return (text or NO_ERROR)[:_MAX_STATE_LENGTH]


def _print_error_attrs(self) -> dict[str, Any]:
    error = _data(self).print_stats.error
    if not error.active:
        return {}
    return {"code": error.code, "id": error.id, "index": error.index, "level": error.level}


def _activity(self) -> str | None:
    state = _data(self).machine_state
    name = sm.main_state_name(state.main_state) if state else None
    return name if name in ACTIVITY_STATES else None


def _activity_attrs(self) -> dict[str, Any]:
    state = _data(self).machine_state
    if state is None:
        return {}
    return {"action": sm.action_name(state.action_code)}


def _last_job_attrs(self) -> dict[str, Any]:
    host = _data(self).host
    end = (
        datetime.fromtimestamp(host.last_job_end, tz=timezone.utc).isoformat()
        if host.last_job_end
        else None
    )
    return {"status": host.last_job_status, "end_time": end}


PRINT_ERROR_SENSOR = SnapmakerSensorEntityDescription(
    key="print_error",
    name="Print Error",
    icon="mdi:alert-octagon-outline",
    value_fn=_print_error,
    extra_attributes_fn=_print_error_attrs,
)

ACTIVITY_SENSOR = SnapmakerSensorEntityDescription(
    key="activity",
    name="Activity",
    icon="mdi:state-machine",
    device_class=SensorDeviceClass.ENUM,
    options=ACTIVITY_STATES,
    value_fn=_activity,
    extra_attributes_fn=_activity_attrs,
    exists_fn=lambda coordinator: bool(
        coordinator.client and coordinator.client.has_object(sm.MACHINE_STATE_OBJECT)
    ),
)

HOST_SENSORS: list[SnapmakerSensorEntityDescription] = [
    SnapmakerSensorEntityDescription(
        key="host_cpu_temperature",
        name="CPU Temperature",
        icon="mdi:cpu-64-bit",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda self: _data(self).host.cpu_temperature,
        available_fn=lambda self: _data(self).host.cpu_temperature is not None,
        # Moonraker reports it every second
        min_update_interval=60,
    ),
    SnapmakerSensorEntityDescription(
        key="host_storage_free",
        name="Free Storage",
        icon="mdi:harddisk",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda self: _data(self).host.storage_free,
        available_fn=lambda self: _data(self).host.storage_free is not None,
        extra_attributes_fn=lambda self: {"total": _data(self).host.storage_total},
    ),
    SnapmakerSensorEntityDescription(
        key="last_job",
        name="Last Job",
        icon="mdi:history",
        value_fn=lambda self: (_data(self).host.last_job or "")[:_MAX_STATE_LENGTH] or None,
        available_fn=lambda self: _data(self).host.last_job is not None,
        extra_attributes_fn=_last_job_attrs,
        exists_fn=lambda coordinator: bool(
            coordinator.client and coordinator.client.has_history
        ),
    ),
]


def _extruder(self, key: str):
    return _data(self).extruders.get(key)


def toolhead_sensors(index: int, coordinator) -> list[SnapmakerSensorEntityDescription]:
    """Nozzle size, tool changes and feeder state of toolhead T<index>.

    Only those the printer reported at setup.
    """
    key = extruder_key(index)
    data = coordinator.data
    extruder = data.extruders.get(key) if data else None
    descriptions = []
    if extruder is not None and extruder.nozzle_diameter is not None:
        descriptions.append(
            SnapmakerSensorEntityDescription(
                key=f"{key}_nozzle_diameter",
                name=f"T{index} Nozzle Diameter",
                icon="mdi:printer-3d-nozzle",
                device_class=SensorDeviceClass.DISTANCE,
                native_unit_of_measurement=UnitOfLength.MILLIMETERS,
                suggested_display_precision=1,
                entity_category=EntityCategory.DIAGNOSTIC,
                value_fn=lambda self: getattr(_extruder(self, key), "nozzle_diameter", None),
            )
        )
    if extruder is not None and extruder.switch_count is not None:
        descriptions.append(
            SnapmakerSensorEntityDescription(
                key=f"{key}_tool_changes",
                name=f"T{index} Tool Changes",
                icon="mdi:swap-horizontal",
                state_class=SensorStateClass.TOTAL_INCREASING,
                entity_category=EntityCategory.DIAGNOSTIC,
                value_fn=lambda self: getattr(_extruder(self, key), "switch_count", None),
                extra_attributes_fn=lambda self: {
                    "retries": getattr(_extruder(self, key), "retry_count", None),
                    "errors": getattr(_extruder(self, key), "error_count", None),
                },
            )
        )
    if data is not None and index in data.feeders:
        descriptions.append(
            SnapmakerSensorEntityDescription(
                key=f"{key}_feeder",
                name=f"T{index} Feeder",
                icon="mdi:tray-arrow-down",
                value_fn=lambda self: _feeder_state(self, index),
                extra_attributes_fn=lambda self: _feeder_attrs(self, index),
            )
        )
    return descriptions


def _feeder_state(self, index: int) -> str | None:
    feeder = _data(self).feeders.get(index)
    return feeder.state if feeder else None


def _feeder_attrs(self, index: int) -> dict[str, Any]:
    feeder = _data(self).feeders.get(index)
    if feeder is None:
        return {}
    return {
        "action": feeder.action,
        "error": feeder.error,
        "filament_detected": feeder.filament_detected,
        "auto_feed": feeder.auto,
        "module_present": feeder.module_present,
    }


def feeder_problem_sensor(index: int) -> SnapmakerBinarySensorEntityDescription:
    def value_fn(self) -> bool | None:
        feeder = _data(self).feeders.get(index)
        return feeder.has_error if feeder and feeder.error is not None else None

    return SnapmakerBinarySensorEntityDescription(
        key=f"{extruder_key(index)}_feeder_problem",
        name=f"T{index} Feeder Problem",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=value_fn,
        extra_attributes_fn=lambda self: {
            "error": getattr(_data(self).feeders.get(index), "error", None)
        },
    )


RECOVERABLE_PRINT_SENSOR = SnapmakerBinarySensorEntityDescription(
    key="recoverable_print",
    name="Interrupted Print",
    icon="mdi:power-plug-battery-outline",
    value_fn=lambda self: _data(self).virtual_sdcard.recoverable,
    exists_fn=lambda coordinator: bool(
        coordinator.data and coordinator.data.virtual_sdcard.recoverable is not None
    ),
)


def spool_tag_attributes(tag) -> dict[str, Any]:
    """RFID details for a filament sensor's attributes (None-free)."""
    if tag is None:
        return {}
    values = {
        "manufacturer": tag.manufacturer,
        "diameter": tag.diameter,
        "spool_weight": tag.weight,
        "spool_length": tag.length,
        "drying_temperature": tag.drying_temperature,
        "drying_time": tag.drying_time,
        "nozzle_temperature_min": tag.nozzle_temperature_min,
        "nozzle_temperature_max": tag.nozzle_temperature_max,
        "bed_temperature": tag.bed_temperature,
        "manufactured": tag.manufactured,
        "sku": tag.sku,
    }
    return {name: value for name, value in values.items() if value is not None}
