"""Firmware update entity, history/maintenance entities and new triggers."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("homeassistant")

from custom_components.snapmaker_u1 import device_trigger
from custom_components.snapmaker_u1 import update as update_module
from custom_components.snapmaker_u1.definitions import (
    HISTORY_SENSORS,
    PART_FAN_RUN_TIME_SENSOR,
    nozzle_maintenance_sensors,
)
from custom_components.snapmaker_u1.pysnapmaker.firmware import FirmwareUpdateInfo
from custom_components.snapmaker_u1.pysnapmaker.models import HistoryTotals
from custom_components.snapmaker_u1.update import SnapmakerFirmwareUpdate


@pytest.fixture
def coordinator():
    coordinator = MagicMock()
    coordinator.entry.entry_id = "entry1"
    coordinator.data.product_firmware_version = "1.0.0"
    coordinator.client.check_firmware_update = AsyncMock()
    coordinator.entry.async_create_background_task = (
        lambda hass, coro, name: coro.close()
    )
    return coordinator


@pytest.fixture
def update(coordinator):
    entity = SnapmakerFirmwareUpdate(coordinator)
    entity.async_write_ha_state = MagicMock()
    entity.hass = MagicMock()
    entity.hass.async_create_task = lambda coro: coro.close()
    return entity


# --- firmware update entity ----------------------------------------------------


def test_unknown_until_checked(update):
    assert update.unique_id == "entry1_firmware"
    assert update.installed_version == "1.0.0"
    assert update.latest_version is None


async def test_newer_firmware_is_offered(update, coordinator):
    coordinator.client.check_firmware_update.return_value = FirmwareUpdateInfo(
        "1.2.0", "U1 1.2.0", "https://example.com/notes"
    )

    await update.async_check()

    assert update.latest_version == "1.2.0"
    assert update.release_url == "https://example.com/notes"
    assert update.title == "U1 1.2.0"
    update.async_write_ha_state.assert_called_once()


async def test_no_update_means_latest_is_installed(update, coordinator):
    coordinator.client.check_firmware_update.return_value = FirmwareUpdateInfo(None)

    await update.async_check()

    assert update.latest_version == "1.0.0"


@pytest.mark.parametrize(
    "outcome",
    [ConnectionError("down"), RuntimeError("not signed in"), asyncio.TimeoutError(), None],
)
async def test_failed_check_keeps_previous_answer(update, coordinator, outcome):
    coordinator.client.check_firmware_update.return_value = FirmwareUpdateInfo("1.2.0")
    await update.async_check()

    if isinstance(outcome, Exception):
        coordinator.client.check_firmware_update.side_effect = outcome
    else:
        coordinator.client.check_firmware_update.return_value = outcome
    await update.async_check()

    assert update.latest_version == "1.2.0"


async def test_unanswered_first_check_is_retried(update, coordinator):
    coordinator.client.check_firmware_update.side_effect = ConnectionError("booting")
    with patch.object(update_module, "async_call_later") as call_later:
        await update.async_check()
        await update.async_check()  # a retry is already waiting

    call_later.assert_called_once()
    assert call_later.call_args.args[1] == update_module.RETRY_DELAY


async def test_retries_stop_after_the_limit(update, coordinator):
    coordinator.client.check_firmware_update.side_effect = ConnectionError("down")
    with patch.object(update_module, "async_call_later") as call_later:
        for _ in range(update_module.MAX_RETRIES + 3):
            await update.async_check()
            update._retry_check()  # the retry fires

    assert call_later.call_count == update_module.MAX_RETRIES


async def test_no_retry_once_answered(update, coordinator):
    coordinator.client.check_firmware_update.return_value = FirmwareUpdateInfo(None)
    await update.async_check()
    coordinator.client.check_firmware_update.side_effect = ConnectionError("down")
    with patch.object(update_module, "async_call_later") as call_later:
        await update.async_check()

    call_later.assert_not_called()


async def test_regular_check_keeps_a_pending_retry_cancellable(update, coordinator):
    """The 6-hourly check used to drop the retry's handle, so removing the
    entity (a reload) left the retry running against the old client."""
    coordinator.client.check_firmware_update.side_effect = ConnectionError("booting")
    cancel = MagicMock()
    with patch.object(update_module, "async_call_later", return_value=cancel):
        await update.async_check()  # books a retry
    update._scheduled_check()  # the regular interval fires meanwhile
    await update.async_will_remove_from_hass()

    cancel.assert_called_once()


async def test_removal_cancels_a_check_in_flight(coordinator):
    entity = SnapmakerFirmwareUpdate(coordinator)
    entity.hass = MagicMock()
    entity.async_write_ha_state = MagicMock()
    answered = asyncio.Event()

    async def slow_check():
        await answered.wait()
        return FirmwareUpdateInfo("1.2.0")

    coordinator.client.check_firmware_update = slow_check
    tasks = []

    def background(hass, coro, name):
        task = asyncio.ensure_future(coro)
        tasks.append(task)
        return task

    coordinator.entry.async_create_background_task = background
    entity._scheduled_check()
    entity._scheduled_check()  # already asking: no second request
    assert len(tasks) == 1
    await asyncio.sleep(0)
    await entity.async_will_remove_from_hass()
    answered.set()
    await asyncio.gather(*tasks, return_exceptions=True)

    assert tasks[0].cancelled()
    entity.async_write_ha_state.assert_not_called()


# --- history sensors -------------------------------------------------------------


def _sensor_self(totals):
    entity = MagicMock()
    entity.coordinator.data.history_totals = totals
    return entity


def test_history_sensors_read_totals():
    totals = HistoryTotals(
        total_jobs=12,
        total_time=7300.4,
        total_print_time=7000.6,
        total_filament_used=12345.67,
        longest_print=3600.2,
    )
    values = {d.key: d.value_fn(_sensor_self(totals)) for d in HISTORY_SENSORS}

    assert values == {
        "total_prints": 12,
        "total_print_time": 7001,
        "total_job_time": 7300,
        "total_filament_used": 12346,
        "longest_print": 3600,
    }


def test_history_sensors_unavailable_without_totals():
    entity = _sensor_self(None)
    for description in HISTORY_SENSORS:
        assert description.value_fn(entity) is None
        assert description.available_fn(entity) is False


@pytest.mark.parametrize(("has_history", "expected"), [(True, True), (False, False)])
def test_history_sensors_need_the_history_component(has_history, expected):
    coordinator = MagicMock()
    coordinator.client.has_history = has_history
    assert all(d.exists_fn(coordinator) is expected for d in HISTORY_SENSORS)


# --- maintenance sensors -------------------------------------------------------


def test_nozzle_maintenance_sensors_read_the_tracker():
    entity = MagicMock()
    entity.coordinator.maintenance.value.side_effect = lambda part, name: {
        ("extruder2", "heater_seconds"): 7200.4,
        ("extruder2", "filament_mm"): 5000.6,
        ("extruder2", "fan_seconds"): 60.0,
    }[(part, name)]

    heater, filament, fan = nozzle_maintenance_sensors(2)

    assert heater.key == "extruder2_heater_time"
    assert heater.name == "T2 Heater Time"
    assert heater.value_fn(entity) == 7200
    assert filament.key == "extruder2_filament_total"
    assert filament.value_fn(entity) == 5001
    assert fan.key == "extruder2_fan_run_time"
    assert fan.name == "T2 Part Fan Run Time"


def test_part_fan_sensor_reads_the_tracker():
    entity = MagicMock()
    entity.coordinator.maintenance.value.return_value = 99.9
    assert PART_FAN_RUN_TIME_SENSOR.value_fn(entity) == 100
    entity.coordinator.maintenance.value.assert_called_with("part_fan", "run_seconds")


# --- device triggers -------------------------------------------------------------


async def test_device_offers_first_layer_triggers():
    device = MagicMock(identifiers={("snapmaker_u1", "entry1")})
    with patch.object(device_trigger.dr, "async_get") as get_registry:
        get_registry.return_value.async_get.return_value = device
        triggers = await device_trigger.async_get_triggers(MagicMock(), "dev1")

    types = {t["type"] for t in triggers}
    assert {"first_layer_started", "first_layer_complete", "print_complete"} <= types
