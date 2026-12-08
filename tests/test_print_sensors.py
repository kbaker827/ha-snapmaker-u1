"""Print ETA, start time and the slicer metadata sensors."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("homeassistant")

from custom_components.snapmaker_u1.definitions import PRINTER_SENSORS
from custom_components.snapmaker_u1.pysnapmaker.models import SnapmakerPrinterData

SENSORS = {d.key: d for d in PRINTER_SENSORS}
NOW = datetime(2026, 12, 8, 12, 0, 30, tzinfo=timezone.utc)


def _entity(**stats):
    data = SnapmakerPrinterData()
    data.print_stats.state = "printing"
    for name, value in stats.items():
        setattr(data.print_stats, name, value)
    return SimpleNamespace(coordinator=SimpleNamespace(data=data))


def _value(key, entity, now=NOW):
    with patch("homeassistant.util.dt.utcnow", return_value=now):
        return SENSORS[key].value_fn(entity)


def test_filament_weight():
    entity = _entity(filament_weight=12.345)

    assert _value("filament_weight", entity) == 12.3
    assert SENSORS["filament_weight"].available_fn(entity)

    entity.coordinator.data.print_stats.filament_weight = None
    assert not SENSORS["filament_weight"].available_fn(entity)


def test_filament_remaining():
    entity = _entity(filament_total=1000.0, filament_used=400.0)

    assert _value("filament_remaining", entity) == 600.0
    assert SENSORS["filament_remaining"].available_fn(entity)

    entity.coordinator.data.print_stats.state = "complete"
    assert not SENSORS["filament_remaining"].available_fn(entity)


def test_print_start_time_holds_steady():
    entity = _entity(total_duration=600.0)

    start = _value("print_start_time", entity)
    assert start == NOW - timedelta(seconds=600)
    assert start.second == 30  # not rounded: it is a fixed moment

    # Seconds later the same start; small drift doesn't move it
    entity.coordinator.data.print_stats.total_duration = 605.5
    assert _value("print_start_time", entity, NOW + timedelta(seconds=5)) == start


def test_print_start_time_follows_a_new_print():
    entity = _entity(total_duration=600.0)
    first = _value("print_start_time", entity)

    entity.coordinator.data.print_stats.total_duration = 10.0
    later = NOW + timedelta(hours=2)

    assert _value("print_start_time", entity, later) == later - timedelta(seconds=10)
    assert _value("print_start_time", entity, later) != first


def test_print_start_time_needs_a_print():
    entity = _entity(total_duration=600.0)
    entity.coordinator.data.print_stats.state = "standby"

    assert not SENSORS["print_start_time"].available_fn(entity)


def test_print_eta_forgets_the_last_print():
    entity = _entity(estimated_time=3600.0, filament_total=1000.0, filament_used=0.0)
    first = _value("print_eta", entity)
    assert first == (NOW + timedelta(hours=1)).replace(microsecond=0)

    # Print over: no ETA, and the next print's ETA isn't held to the old one
    entity.coordinator.data.print_stats.state = "complete"
    assert _value("print_eta", entity) is None

    entity.coordinator.data.print_stats.state = "printing"
    entity.coordinator.data.print_stats.estimated_time = 3700.0
    assert _value("print_eta", entity) == first + timedelta(seconds=100)
