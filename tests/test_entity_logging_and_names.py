"""Entity state errors are logged, and runout sensors are named by translation.

A value or availability function that raises used to be swallowed without a
trace: the entity showed unknown and nobody could tell why. Entities stay
resilient, but the first failure of each property is now a warning with the
traceback (repeats go to debug, since state is read on every update).

Filament runout sensors had hard-coded English names, has_entity_name False,
and a unique ID with a space taken from the Klipper object name.
"""
import json
import logging
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("homeassistant")

from custom_components.snapmaker_u1 import binary_sensor as binary_sensor_platform
from custom_components.snapmaker_u1.binary_sensor import (
    SnapmakerBinarySensor,
    filament_sensor_label,
)
from custom_components.snapmaker_u1.button import (
    SnapmakerButton,
    SnapmakerButtonEntityDescription,
)
from custom_components.snapmaker_u1.const import DOMAIN
from custom_components.snapmaker_u1.definitions import (
    SnapmakerBinarySensorEntityDescription,
    SnapmakerSensorEntityDescription,
)
from custom_components.snapmaker_u1.number import (
    SnapmakerNumberEntity,
    SnapmakerNumberEntityDescription,
)
from custom_components.snapmaker_u1.sensor import SnapmakerSensor

STRINGS = Path(__file__).parents[1] / "custom_components" / "snapmaker_u1" / "strings.json"


def _boom(*_args):
    raise KeyError("extruder3")


def _coordinator():
    coordinator = MagicMock()
    coordinator.entry = MagicMock(entry_id="entry1")
    coordinator.last_update_success = True
    return coordinator


def _warnings(caplog):
    return [r for r in caplog.records if r.levelno == logging.WARNING]


# --- logging -------------------------------------------------------------------


def test_sensor_value_error_is_logged_once_with_traceback(caplog):
    caplog.set_level(logging.DEBUG)
    sensor = SnapmakerSensor(
        _coordinator(), SnapmakerSensorEntityDescription(key="x", value_fn=_boom)
    )

    assert sensor.native_value is None
    assert sensor.native_value is None  # read again on the next update

    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert "Error reading value of entry1_x" in warnings[0].getMessage()
    assert warnings[0].exc_info[0] is KeyError
    # The repeat is still there for debug logging
    assert any(
        r.levelno == logging.DEBUG and "Error reading value" in r.getMessage()
        for r in caplog.records
    )


def test_sensor_availability_and_attribute_errors_are_logged(caplog):
    sensor = SnapmakerSensor(
        _coordinator(),
        SnapmakerSensorEntityDescription(
            key="x", available_fn=_boom, extra_attributes_fn=_boom
        ),
    )

    assert sensor.available is True  # stays available, as before
    assert sensor.extra_state_attributes == {}

    messages = [r.getMessage() for r in _warnings(caplog)]
    assert any("availability of entry1_x" in m and "as available" in m for m in messages)
    assert any("attributes of entry1_x" in m for m in messages)


def test_binary_sensor_errors_are_logged(caplog):
    sensor = SnapmakerBinarySensor(
        _coordinator(),
        SnapmakerBinarySensorEntityDescription(
            key="y", value_fn=_boom, available_fn=_boom, extra_attributes_fn=_boom
        ),
    )

    assert sensor.is_on is None
    assert sensor.available is True
    assert sensor.extra_state_attributes == {}
    assert len(_warnings(caplog)) == 3


def test_number_errors_are_logged(caplog):
    number = SnapmakerNumberEntity(
        _coordinator(),
        SnapmakerNumberEntityDescription(key="z", value_fn=_boom, available_fn=_boom),
    )

    assert number.native_value is None
    assert number.available is True
    assert len(_warnings(caplog)) == 2


def test_button_availability_error_is_logged(caplog):
    button = SnapmakerButton(
        _coordinator(),
        SnapmakerButtonEntityDescription(key="b", press_fn=AsyncMock(), available_fn=_boom),
    )

    assert button.available is True
    assert len(_warnings(caplog)) == 1


def test_working_entities_log_nothing(caplog):
    sensor = SnapmakerSensor(
        _coordinator(), SnapmakerSensorEntityDescription(key="x", value_fn=lambda _s: 5)
    )

    assert sensor.native_value == 5
    assert not caplog.records


# --- runout sensor names and IDs ---------------------------------------------------


@pytest.mark.parametrize(
    ("key", "label"),
    [
        ("filament_motion_sensor e0_filament", "E0"),
        ("filament_motion_sensor e3_filament", "E3"),
        ("filament_switch_sensor runout", "Runout"),
        ("filament_switch_sensor spool_holder", "Spool Holder"),
        ("filament_switch_sensor filament", "Switch Sensor"),
    ],
)
def test_runout_sensor_label(key, label):
    assert filament_sensor_label(key) == label


async def test_runout_sensors_use_translation_and_ids_without_spaces():
    coordinator = _coordinator()
    coordinator.data = MagicMock(feeders={})
    coordinator.client.filament_sensor_keys = [
        "filament_motion_sensor e0_filament",
        "filament_switch_sensor runout",
    ]
    coordinator.client.chamber_device_keys = []
    hass = MagicMock()
    hass.data = {DOMAIN: {"entry1": coordinator}}
    entry = MagicMock(entry_id="entry1", data={})
    added = []

    await binary_sensor_platform.async_setup_entry(hass, entry, added.extend)

    runout = [e for e in added if e.translation_key == "filament_runout"]
    assert [e.unique_id for e in runout] == [
        "entry1_filament_filament_motion_sensor_e0_filament",
        "entry1_filament_filament_switch_sensor_runout",
    ]
    assert all(" " not in e.unique_id for e in runout)
    assert all(e.has_entity_name for e in runout)
    assert [e.translation_placeholders for e in runout] == [
        {"sensor": "E0"},
        {"sensor": "Runout"},
    ]


def test_runout_translation_takes_the_sensor_placeholder():
    strings = json.loads(STRINGS.read_text())
    name = strings["entity"]["binary_sensor"]["filament_runout"]["name"]
    assert name == "{sensor} Filament"
