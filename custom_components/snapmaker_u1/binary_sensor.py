"""Binary sensor platform for the Snapmaker U1 integration."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, is_accessory_entry, unique_id_prefix
from .coordinator import SnapmakerDataUpdateCoordinator
from .helpers import log_entity_error
from .definitions import (
    PRINTER_BINARY_SENSORS,
    SnapmakerBinarySensorEntityDescription,
    chamber_device_binary_sensors,
)
from .definitions_firmware import (
    RECOVERABLE_PRINT_SENSOR,
    TIMELAPSE_RECORDING_SENSOR,
    feeder_problem_sensor,
)
from .popstatus_entity import PopStatusEntity, get_popstatus
from .pysnapmaker.popstatus import PopStatusClient
from .sensor import SnapmakerBaseEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Snapmaker U1 binary sensors from a config entry."""
    if is_accessory_entry(entry):
        async_add_entities([PopStatusPrinterLink(hass, entry, get_popstatus(hass, entry))])
        return

    coordinator: SnapmakerDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]

    entities: list[BinarySensorEntity] = [SnapmakerOnlineSensor(coordinator)]
    entities += [
        SnapmakerBinarySensor(coordinator, description)
        for description in [
            *PRINTER_BINARY_SENSORS,
            RECOVERABLE_PRINT_SENSOR,
            TIMELAPSE_RECORDING_SENSOR,
        ]
        if description.exists_fn(coordinator)
    ]
    # Filament feeder faults (Snapmaker feeder modules)
    for index in sorted(coordinator.data.feeders) if coordinator.data else []:
        entities.append(SnapmakerBinarySensor(coordinator, feeder_problem_sensor(index)))

    # Add dynamic filament runout sensors for each discovered sensor
    if coordinator.client:
        for key in coordinator.client.filament_sensor_keys:
            desc = SnapmakerBinarySensorEntityDescription(
                key=f"filament_{key}",
                translation_key="filament_runout",
                device_class=BinarySensorDeviceClass.PROBLEM,
                icon="mdi:alert-circle",
                value_fn=_make_filament_value_fn(key),
                extra_attributes_fn=_make_filament_attrs_fn(key),
            )
            entities.append(SnapmakerFilamentBinarySensor(coordinator, desc, key))

        # Chamber heater devices: link, DragonBreath fault, Panda Breath drying
        for device_key in coordinator.client.chamber_device_keys:
            entities.extend(
                SnapmakerBinarySensor(coordinator, d)
                for d in chamber_device_binary_sensors(device_key)
            )

    async_add_entities(entities)


def _make_filament_value_fn(sensor_key: str):
    """Return a value_fn that is True (problem) when filament is NOT detected."""
    def fn(self: SnapmakerBinarySensor) -> bool | None:
        sensor = self.coordinator.data.filament_sensors.get(sensor_key)
        if sensor is None:
            return None
        # A disabled sensor's last reading is stale; don't report a runout.
        if not sensor.enabled:
            return False
        # Problem = True means filament runout (no filament detected)
        return not sensor.filament_detected

    return fn


def _make_filament_attrs_fn(sensor_key: str):
    """Return extra_attributes_fn for a filament sensor."""
    def fn(self: SnapmakerBinarySensor) -> dict[str, Any]:
        sensor = self.coordinator.data.filament_sensors.get(sensor_key)
        if sensor is None:
            return {}
        return {
            "enabled": sensor.enabled,
            "filament_detected": sensor.filament_detected,
        }

    return fn


class SnapmakerBinarySensor(SnapmakerBaseEntity, BinarySensorEntity):
    """Binary sensor entity for a Snapmaker U1 printer state."""

    entity_description: SnapmakerBinarySensorEntityDescription

    def __init__(
        self,
        coordinator: SnapmakerDataUpdateCoordinator,
        description: SnapmakerBinarySensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        id_prefix = unique_id_prefix(coordinator.entry)
        self._attr_unique_id = f"{id_prefix}{description.key}"

    @property
    def is_on(self) -> bool | None:
        if self.entity_description.value_fn is None:
            return None
        try:
            value = self.entity_description.value_fn(self)
        except Exception:  # noqa: BLE001 - logged; the sensor shows unknown
            log_entity_error(_LOGGER, self, "value")
            return None
        return None if value is None else bool(value)

    @property
    def available(self) -> bool:
        # The coordinator turns unavailable when the printer can't be reached;
        # without this check the last readings kept showing as live.
        if not super().available:
            return False
        try:
            return self.entity_description.available_fn(self)
        except Exception:  # noqa: BLE001 - logged; stays available
            log_entity_error(_LOGGER, self, "availability")
            return True

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        fn = getattr(self.entity_description, "extra_attributes_fn", None)
        if fn is None:
            return {}
        try:
            return fn(self)
        except Exception:  # noqa: BLE001 - logged; no attributes
            log_entity_error(_LOGGER, self, "attributes")
            return {}


def filament_sensor_label(sensor_key: str) -> str:
    """The sensor part of a runout sensor's name, from its Klipper object.

    "filament_motion_sensor e0_filament" -> "E0", "filament_switch_sensor
    runout" -> "Runout". The translated name adds "Filament".
    """
    kind, _, name = sensor_key.partition(" ")
    label = name.replace("_", " ").strip()
    if label.lower().endswith("filament"):
        label = label[: -len("filament")].strip()
    if not label:  # a sensor called just "filament": name it by its type
        label = kind.removeprefix("filament_").replace("_", " ")
    return label.title()


def filament_sensor_unique_id(entry: ConfigEntry, sensor_key: str) -> str:
    """Unique ID of a runout sensor. Klipper object names contain a space."""
    return f"{unique_id_prefix(entry)}filament_{sensor_key.replace(' ', '_')}"


class SnapmakerFilamentBinarySensor(SnapmakerBinarySensor):
    """Binary sensor for a dynamically discovered filament runout sensor."""

    def __init__(
        self,
        coordinator: SnapmakerDataUpdateCoordinator,
        description: SnapmakerBinarySensorEntityDescription,
        sensor_key: str,
    ) -> None:
        super().__init__(coordinator, description)
        self._attr_unique_id = filament_sensor_unique_id(coordinator.entry, sensor_key)
        self._attr_translation_placeholders = {
            "sensor": filament_sensor_label(sensor_key)
        }


class SnapmakerOnlineSensor(SnapmakerBaseEntity, BinarySensorEntity):
    """On while Home Assistant can reach the printer.

    Unlike every other entity it stays available when the printer is off, so
    automations can trigger on the printer going offline or coming back.
    """

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "online"

    def __init__(self, coordinator: SnapmakerDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{unique_id_prefix(coordinator.entry)}online"

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.last_update_success)


class PopStatusPrinterLink(PopStatusEntity, BinarySensorEntity):
    """On while the PopStatus is connected to (reading status from) the printer."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: PopStatusClient
    ) -> None:
        super().__init__(hass, entry, client, "printer_link")

    @property
    def is_on(self) -> bool | None:
        if self.popstatus.data.printer_state is None:
            return None
        return self.popstatus.data.printer_linked
