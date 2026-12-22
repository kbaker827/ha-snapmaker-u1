"""Number platform for the Snapmaker U1 integration.

Provides interactive setpoint controls for bed temperature, nozzle temperatures,
part-cooling fan speed, print speed factor, and extrusion flow rate.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Coroutine

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
    RestoreNumber,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, unique_id_prefix
from .helpers import error_reason, log_entity_error, translated_error
from .coordinator import SnapmakerDataUpdateCoordinator
from .definitions import chamber_label, chamber_object_name
from .pause_at_layer import PauseAtLayerNumber
from .print_snapshot import PrintSnapshotIntervalNumber
from .pysnapmaker.client import SnapmakerClient
from .pysnapmaker.const import (
    PANDA_BREATH_DRY_HOURS_MAX,
    PANDA_BREATH_DRY_HOURS_MIN,
    PANDA_BREATH_DRY_TEMP_MAX,
    PANDA_BREATH_OBJECT,
)
from .maintenance import extruder_key
from .pysnapmaker import extras_status as ex
from .pysnapmaker.snapmaker_status import CAVITY_FAN_OBJECT
from .sensor import SnapmakerBaseEntity

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class SnapmakerNumberEntityDescription(NumberEntityDescription):
    """Number entity description with value/set callbacks."""

    value_fn: Callable | None = None
    set_fn: Callable[[SnapmakerClient, float], Coroutine[Any, Any, None]] | None = None
    available_fn: Callable = field(default=lambda coordinator: True)


# The U1's cavity (chamber) fan, a Klipper fan_generic
CAVITY_FAN_NUMBER = SnapmakerNumberEntityDescription(
    key="cavity_fan",
    name="Cavity Fan",
    native_unit_of_measurement=PERCENTAGE,
    native_min_value=0,
    native_max_value=100,
    native_step=1,
    mode=NumberMode.SLIDER,
    icon="mdi:fan",
    value_fn=lambda coordinator: (
        coordinator.data.cavity_fan.speed if coordinator.data.cavity_fan else None
    ),
    set_fn=lambda client, v: client.set_cavity_fan(v),
    available_fn=lambda coordinator: coordinator.data.is_ready,
)

def tangle_factor_number(index: int) -> SnapmakerNumberEntityDescription:
    """Tangle detection factor of nozzle T<index>: higher waits for more
    filament slip before stopping (fewer false alarms, later detection)."""
    return SnapmakerNumberEntityDescription(
        key=f"{extruder_key(index)}_tangle_factor",
        name=f"T{index} Tangle Detection Factor",
        icon="mdi:knot",
        entity_category=EntityCategory.CONFIG,
        native_min_value=ex.TANGLE_FACTOR_MIN,
        native_max_value=ex.TANGLE_FACTOR_MAX,
        native_step=0.1,
        mode=NumberMode.BOX,
        value_fn=lambda coordinator: coordinator.data.tangle_factors.get(index),
        set_fn=lambda client, v: client.set_tangle_factor(index, v),
        available_fn=lambda coordinator: coordinator.data.is_ready,
    )


# ---------------------------------------------------------------------------
# Static number entities (not per-extruder)
# ---------------------------------------------------------------------------

STATIC_NUMBER_DESCRIPTIONS: list[SnapmakerNumberEntityDescription] = [
    SnapmakerNumberEntityDescription(
        key="bed_target",
        translation_key="bed_target",
        device_class=NumberDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        native_min_value=0,
        native_max_value=120,
        native_step=1,
        mode=NumberMode.BOX,
        icon="mdi:radiator",
        value_fn=lambda coordinator: coordinator.data.heater_bed.target,
        set_fn=lambda client, v: client.set_bed_temperature(v),
        available_fn=lambda coordinator: coordinator.data.is_ready,
    ),
    SnapmakerNumberEntityDescription(
        key="fan_speed",
        translation_key="fan_speed_setpoint",
        native_unit_of_measurement=PERCENTAGE,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.SLIDER,
        icon="mdi:fan",
        value_fn=lambda coordinator: coordinator.data.fan.speed,
        set_fn=lambda client, v: client.set_fan_speed(int(v)),
        available_fn=lambda coordinator: coordinator.data.is_ready,
    ),
    SnapmakerNumberEntityDescription(
        key="speed_factor",
        translation_key="speed_factor_setpoint",
        native_unit_of_measurement=PERCENTAGE,
        native_min_value=10,
        native_max_value=200,
        native_step=1,
        mode=NumberMode.SLIDER,
        icon="mdi:speedometer",
        value_fn=lambda coordinator: coordinator.data.speed_factor_pct,
        set_fn=lambda client, v: client.set_speed_factor(int(v)),
        available_fn=lambda coordinator: coordinator.data.is_ready,
    ),
    SnapmakerNumberEntityDescription(
        key="flow_rate",
        translation_key="flow_rate_setpoint",
        native_unit_of_measurement=PERCENTAGE,
        native_min_value=50,
        native_max_value=150,
        native_step=1,
        mode=NumberMode.SLIDER,
        icon="mdi:water-percent",
        value_fn=lambda coordinator: coordinator.data.flow_rate_pct,
        set_fn=lambda client, v: client.set_flow_rate(int(v)),
        available_fn=lambda coordinator: coordinator.data.is_ready,
    ),
]


def _top_cover_ready(coordinator: SnapmakerDataUpdateCoordinator) -> bool:
    data = coordinator.data
    return bool(data.is_ready and data.top_cover and data.top_cover.detected)


TOP_COVER_NUMBERS: list[SnapmakerNumberEntityDescription] = [
    SnapmakerNumberEntityDescription(
        key="top_cover_exhaust_fan",
        translation_key="top_cover_exhaust_fan",
        native_unit_of_measurement=PERCENTAGE,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.SLIDER,
        icon="mdi:fan-chevron-up",
        value_fn=lambda coordinator: round(coordinator.data.top_cover.exhaust_speed * 100),
        set_fn=lambda client, v: client.set_top_cover_fan("exhaust", v),
        available_fn=_top_cover_ready,
    ),
    SnapmakerNumberEntityDescription(
        key="top_cover_circulation_fan",
        translation_key="top_cover_circulation_fan",
        native_unit_of_measurement=PERCENTAGE,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        mode=NumberMode.SLIDER,
        icon="mdi:fan-auto",
        value_fn=lambda coordinator: round(coordinator.data.top_cover.circulation_speed * 100),
        set_fn=lambda client, v: client.set_top_cover_fan("inner", v),
        available_fn=_top_cover_ready,
    ),
]


# Spoolman spool ID; 0 clears the active spool
ACTIVE_SPOOL_NUMBER = SnapmakerNumberEntityDescription(
    key="active_spool",
    translation_key="active_spool",
    native_min_value=0,
    native_max_value=999999,
    native_step=1,
    mode=NumberMode.BOX,
    icon="mdi:printer-3d-nozzle-heat",
    value_fn=lambda coordinator: coordinator.data.active_spool_id or 0,
    set_fn=lambda client, v: client.set_active_spool(int(v)),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Snapmaker U1 number entities from a config entry."""
    coordinator: SnapmakerDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]

    entities: list[NumberEntity] = []

    # Static entities (bed temp, fan speed, speed factor, flow rate)
    for desc in STATIC_NUMBER_DESCRIPTIONS:
        entities.append(SnapmakerNumberEntity(coordinator, desc))
    if coordinator.client and coordinator.client.has_object(CAVITY_FAN_OBJECT):
        entities.append(SnapmakerNumberEntity(coordinator, CAVITY_FAN_NUMBER))
    entities.append(PrintSnapshotIntervalNumber(coordinator))
    entities.append(PauseAtLayerNumber(coordinator))

    # Per-extruder nozzle temperature setpoints
    extruder_count = max(
        coordinator.data.extruder_count if coordinator.data else 0, 1
    )
    for i in range(extruder_count):
        extruder_key = "extruder" if i == 0 else f"extruder{i}"
        label = f"T{i}"
        desc = SnapmakerNumberEntityDescription(
            key=f"{extruder_key}_target",
            translation_key="nozzle_target_setpoint",
            device_class=NumberDeviceClass.TEMPERATURE,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
            native_min_value=0,
            native_max_value=300,
            native_step=1,
            mode=NumberMode.BOX,
            icon="mdi:thermometer-lines",
            value_fn=_make_nozzle_value_fn(extruder_key),
            set_fn=_make_nozzle_set_fn(i),
        )
        entities.append(
            SnapmakerExtruderNumberEntity(coordinator, desc, extruder_key, label)
        )
        # Tangle detection factor (Snapmaker filament_entangle_detect)
        if coordinator.client and coordinator.client.has_tangle_sensor(i):
            entities.append(SnapmakerNumberEntity(coordinator, tangle_factor_number(i)))

    # Chamber heater targets (Panda Breath / DragonBreath); 0 turns it off
    heater_keys = coordinator.client.chamber_heater_keys if coordinator.client else []
    for heater_key in heater_keys:
        heater = coordinator.data.chamber_heaters.get(heater_key) if coordinator.data else None
        desc = SnapmakerNumberEntityDescription(
            key=f"heater_{chamber_object_name(heater_key)}_target",
            name=f"{chamber_label(heater_key)} Target",
            device_class=NumberDeviceClass.TEMPERATURE,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
            native_min_value=0,
            native_max_value=heater.max_temp if heater else 80,
            native_step=1,
            mode=NumberMode.BOX,
            icon="mdi:heat-wave",
            value_fn=_make_chamber_heater_value_fn(heater_key),
            set_fn=_make_chamber_heater_set_fn(heater_key),
            available_fn=lambda coordinator: coordinator.data.is_ready,
        )
        entities.append(SnapmakerNumberEntity(coordinator, desc))

    # Panda Breath filament drying settings, used by its Start Drying button
    if coordinator.client and PANDA_BREATH_OBJECT in coordinator.client.chamber_device_keys:
        entities.extend(
            SnapmakerSettingNumber(coordinator, d) for d in panda_breath_drying_numbers()
        )

    # Moonraker Spoolman: the spool loaded on the printer
    if coordinator.client and coordinator.client.has_spoolman:
        entities.append(SnapmakerNumberEntity(coordinator, ACTIVE_SPOOL_NUMBER))

    # Official Top Cover fans
    if coordinator.client and coordinator.client.has_top_cover:
        entities.extend(SnapmakerNumberEntity(coordinator, d) for d in TOP_COVER_NUMBERS)

    async_add_entities(entities)


def panda_breath_drying_numbers() -> list[SnapmakerNumberEntityDescription]:
    key = PANDA_BREATH_OBJECT

    async def set_temperature(client: SnapmakerClient, value: float) -> None:
        client.drying_temperature = value

    async def set_hours(client: SnapmakerClient, value: float) -> None:
        client.drying_hours = value

    return [
        SnapmakerNumberEntityDescription(
            key=f"heater_{key}_drying_temperature",
            name=f"{chamber_label(key)} Drying Temperature",
            device_class=NumberDeviceClass.TEMPERATURE,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
            native_min_value=20,
            native_max_value=PANDA_BREATH_DRY_TEMP_MAX,
            native_step=1,
            mode=NumberMode.BOX,
            icon="mdi:thermometer",
            value_fn=lambda coordinator: coordinator.client.drying_temperature,
            set_fn=set_temperature,
        ),
        SnapmakerNumberEntityDescription(
            key=f"heater_{key}_drying_hours",
            name=f"{chamber_label(key)} Drying Time",
            device_class=NumberDeviceClass.DURATION,
            native_unit_of_measurement=UnitOfTime.HOURS,
            native_min_value=PANDA_BREATH_DRY_HOURS_MIN,
            native_max_value=PANDA_BREATH_DRY_HOURS_MAX,
            native_step=1,
            mode=NumberMode.BOX,
            icon="mdi:timer-outline",
            value_fn=lambda coordinator: coordinator.client.drying_hours,
            set_fn=set_hours,
        ),
    ]


def _make_chamber_heater_value_fn(heater_key: str) -> Callable:
    def fn(coordinator: SnapmakerDataUpdateCoordinator) -> float | None:
        heater = coordinator.data.chamber_heaters.get(heater_key)
        return heater.target if heater is not None else None

    return fn


def _make_chamber_heater_set_fn(heater_key: str) -> Callable:
    async def fn(client: SnapmakerClient, value: float) -> None:
        await client.set_chamber_heater_temperature(heater_key, value)

    return fn


def _make_nozzle_value_fn(extruder_key: str) -> Callable:
    def fn(coordinator: SnapmakerDataUpdateCoordinator) -> float | None:
        ed = coordinator.data.extruders.get(extruder_key)
        return ed.target if ed is not None else None

    return fn


def _make_nozzle_set_fn(index: int) -> Callable:
    async def fn(client: SnapmakerClient, value: float) -> None:
        await client.set_nozzle_temperature(value, index)

    return fn


# ---------------------------------------------------------------------------
# Entity classes
# ---------------------------------------------------------------------------


class SnapmakerNumberEntity(SnapmakerBaseEntity, NumberEntity):
    """A number entity for controlling a Snapmaker U1 setpoint."""

    entity_description: SnapmakerNumberEntityDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SnapmakerDataUpdateCoordinator,
        description: SnapmakerNumberEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        id_prefix = unique_id_prefix(coordinator.entry)
        self._attr_unique_id = f"{id_prefix}{description.key}"

    @property
    def native_value(self) -> float | None:
        if self.entity_description.value_fn is None:
            return None
        try:
            return self.entity_description.value_fn(self.coordinator)
        except Exception:  # noqa: BLE001 - logged; the number shows unknown
            log_entity_error(_LOGGER, self, "value")
            return None

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        try:
            return self.entity_description.available_fn(self.coordinator)
        except Exception:  # noqa: BLE001 - logged; stays available
            log_entity_error(_LOGGER, self, "availability")
            return True

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.key != CAVITY_FAN_NUMBER.key:
            return None
        fan = self.coordinator.data.cavity_fan if self.coordinator.data else None
        return {"rpm": fan.rpm if fan else None}

    async def async_set_native_value(self, value: float) -> None:
        """Handle the user changing the value in HA."""
        if self.entity_description.set_fn is None:
            return
        client = self.coordinator.client
        if client is None:
            raise translated_error(HomeAssistantError, "not_connected")
        try:
            await self.entity_description.set_fn(client, value)
        except ValueError as exc:
            # e.g. a chamber heater target below Klipper's min_temp
            raise translated_error(
                ServiceValidationError, "invalid_argument", error=str(exc)
            ) from exc
        except Exception as exc:
            raise translated_error(
                HomeAssistantError,
                "set_value_failed",
                entity=self.entity_description.key,
                value=value,
                error=error_reason(exc),
            ) from exc


class SnapmakerSettingNumber(SnapmakerNumberEntity, RestoreNumber):
    """A setting kept in Home Assistant (not on the printer); survives restarts."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_number_data()
        client = self.coordinator.client
        if last is not None and last.native_value is not None and client is not None:
            await self.entity_description.set_fn(client, last.native_value)

    async def async_set_native_value(self, value: float) -> None:
        await super().async_set_native_value(value)
        self.async_write_ha_state()


class SnapmakerExtruderNumberEntity(SnapmakerNumberEntity):
    """Number entity for a specific extruder nozzle temperature setpoint."""

    def __init__(
        self,
        coordinator: SnapmakerDataUpdateCoordinator,
        description: SnapmakerNumberEntityDescription,
        extruder_key: str,
        label: str,
    ) -> None:
        super().__init__(coordinator, description)
        id_prefix = unique_id_prefix(coordinator.entry)
        self._attr_unique_id = f"{id_prefix}{extruder_key}_target_setpoint"
        self._attr_name = f"{label} Target Temperature"
