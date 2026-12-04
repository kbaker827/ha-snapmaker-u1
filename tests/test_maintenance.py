"""Usage counters for maintenance reminders, counted by Home Assistant."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("homeassistant")

from custom_components.snapmaker_u1 import maintenance as maintenance_module
from custom_components.snapmaker_u1.maintenance import (
    FILAMENT_MM,
    HEATER_SECONDS,
    PART_FAN,
    RUN_SECONDS,
    MaintenanceTracker,
    extruder_key,
)
from custom_components.snapmaker_u1.pysnapmaker.models import (
    ExtruderData,
    SnapmakerPrinterData,
)


@pytest.fixture
def store():
    store = MagicMock()
    store.async_load = AsyncMock(return_value=None)
    store.async_save = AsyncMock()
    with patch.object(maintenance_module, "Store", return_value=store):
        yield store


@pytest.fixture
def tracker(store):
    return MaintenanceTracker(MagicMock(), "entry1")


def _data(targets=(0.0,), fan=0.0, state="standby", filament=0.0, tool="extruder", filename="a.gcode"):
    data = SnapmakerPrinterData()
    for index, target in enumerate(targets):
        data.extruders[extruder_key(index)] = ExtruderData(target=target)
    data.fan.speed = fan
    data.print_stats.state = state
    data.print_stats.filament_used = filament
    data.print_stats.filename = filename
    data.toolhead.active_extruder = tool
    return data


def test_extruder_key():
    assert [extruder_key(i) for i in range(3)] == ["extruder", "extruder1", "extruder2"]


def test_heater_time_counts_only_heated_nozzles(tracker):
    tracker.update(_data(targets=(210, 0)), now=100)
    tracker.update(_data(targets=(210, 0)), now=110)
    tracker.update(_data(targets=(210, 180)), now=130)  # T1 heats from here
    tracker.update(_data(targets=(0, 180)), now=150)  # T0 was on until here

    assert tracker.value("extruder", HEATER_SECONDS) == 50
    assert tracker.value("extruder1", HEATER_SECONDS) == 20


def test_time_is_counted_against_the_state_before_the_update(tracker):
    tracker.update(_data(targets=(0,)), now=0)
    tracker.update(_data(targets=(210,)), now=30)  # heater just switched on

    assert tracker.value("extruder", HEATER_SECONDS) == 0


def test_steady_state_ticks_keep_counting(tracker):
    # The coordinator ticks every 30 s while nothing is pushed.
    for now in range(0, 301, 30):
        tracker.update(_data(targets=(210,), fan=100), now=now)

    assert tracker.value("extruder", HEATER_SECONDS) == 300
    assert tracker.value(PART_FAN, RUN_SECONDS) == 300


def test_long_gap_is_not_counted(tracker):
    tracker.update(_data(targets=(210,)), now=0)
    tracker.update(_data(targets=(210,)), now=3600)  # printer was off, HA asleep...
    tracker.update(_data(targets=(210,)), now=3610)

    assert tracker.value("extruder", HEATER_SECONDS) == 10


def test_part_fan_time_goes_to_the_active_tool(tracker):
    tracker.update(_data(targets=(0, 0), fan=80, tool="extruder"), now=0)
    tracker.update(_data(targets=(0, 0), fan=80, tool="extruder1"), now=10)  # T0's fan ran
    tracker.update(_data(targets=(0, 0), fan=80, tool="extruder1"), now=25)  # T1's fan ran

    assert tracker.value("extruder", maintenance_module.FAN_SECONDS) == 10
    assert tracker.value("extruder1", maintenance_module.FAN_SECONDS) == 15
    assert tracker.value(PART_FAN, RUN_SECONDS) == 25


def test_part_fan_run_time(tracker):
    tracker.update(_data(fan=0), now=0)
    tracker.update(_data(fan=50), now=5)
    tracker.update(_data(fan=50), now=15)
    tracker.update(_data(fan=0), now=20)

    assert tracker.value(PART_FAN, RUN_SECONDS) == 15


def test_filament_goes_to_the_active_tool(tracker):
    tracker.update(_data(state="printing", filament=0), now=0)
    tracker.update(_data(state="printing", filament=100, tool="extruder"), now=1)
    tracker.update(_data(state="printing", filament=250, tool="extruder2"), now=2)

    assert tracker.value("extruder", FILAMENT_MM) == 100
    assert tracker.value("extruder2", FILAMENT_MM) == 150


def test_print_already_running_at_start_counts_from_there(tracker):
    tracker.update(_data(state="printing", filament=5000), now=0)
    tracker.update(_data(state="printing", filament=5100), now=1)

    assert tracker.value("extruder", FILAMENT_MM) == 100


def test_new_print_starts_a_new_baseline(tracker):
    tracker.update(_data(state="printing", filament=0, filename="a.gcode"), now=0)
    tracker.update(_data(state="printing", filament=300, filename="a.gcode"), now=1)
    tracker.update(_data(state="complete", filament=300), now=2)
    tracker.update(_data(state="printing", filament=50, filename="b.gcode"), now=3)
    tracker.update(_data(state="printing", filament=80, filename="b.gcode"), now=4)

    assert tracker.value("extruder", FILAMENT_MM) == 330


def test_reset_clears_one_part(tracker, store):
    tracker.update(_data(targets=(210,), fan=50), now=0)
    tracker.update(_data(targets=(210,), fan=50), now=10)

    tracker.reset("extruder")

    assert tracker.value("extruder", HEATER_SECONDS) == 0
    assert tracker.value(PART_FAN, RUN_SECONDS) == 10
    store.async_delay_save.assert_called()


async def test_counters_survive_restart(store):
    store.async_load.return_value = {
        "counters": {"extruder": {"heater_seconds": 7200, "bogus": "x"}, "junk": 3}
    }
    tracker = MaintenanceTracker(MagicMock(), "entry1")

    await tracker.async_load()

    assert tracker.value("extruder", HEATER_SECONDS) == 7200
    assert tracker.value("junk", RUN_SECONDS) == 0


async def test_changes_are_saved(tracker, store):
    tracker.update(_data(targets=(210,)), now=0)
    tracker.update(_data(targets=(210,)), now=10)

    store.async_delay_save.assert_called()
    await tracker.async_save_now()
    saved = store.async_save.await_args.args[0]
    assert saved["counters"]["extruder"][HEATER_SECONDS] == 10


async def test_removed_printer_counters_are_deleted():
    store = MagicMock(async_remove=AsyncMock())
    with patch.object(maintenance_module, "Store", return_value=store) as store_cls:
        await maintenance_module.async_remove_counters(MagicMock(), "entry1")

    assert store_cls.call_args.args[2] == "snapmaker_u1.maintenance.entry1"
    store.async_remove.assert_awaited_once()
