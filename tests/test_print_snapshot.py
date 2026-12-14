"""Print snapshot image and its interval number (ported from ha-bambulab)."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.exceptions import HomeAssistantError

from custom_components.snapmaker_u1 import print_snapshot
from custom_components.snapmaker_u1.print_snapshot import (
    PrintSnapshotImage,
    PrintSnapshotIntervalNumber,
)
from custom_components.snapmaker_u1.pysnapmaker.models import SnapmakerPrinterData

JPEG = b"\xff\xd8 frame \xff\xd9"


def _coordinator(state="printing", interval=60, online=True):
    data = SnapmakerPrinterData()
    data.print_stats.state = state
    coordinator = MagicMock()
    coordinator.entry = MagicMock(entry_id="entry1")
    coordinator.data = data
    coordinator.last_update_success = online
    coordinator.print_snapshot_interval = interval
    return coordinator


def _make_hass():
    """A mock hass whose background tasks are collected, then awaited."""
    hass = MagicMock()
    hass.data = {}
    hass.tasks = []

    def create_task(coro, _name):
        hass.tasks.append(coro)
        # Finished by the next tick (run_tasks is called before it)
        return MagicMock(done=lambda: True)

    async def run_tasks():
        tasks, hass.tasks = hass.tasks, []
        for coro in tasks:
            await coro

    hass.async_create_background_task = create_task
    hass.run_tasks = run_tasks
    return hass


@pytest.fixture
def timer():
    unsub = MagicMock()
    with patch.object(print_snapshot, "async_track_time_interval", return_value=unsub) as track:
        track.unsub = unsub
        yield track


@pytest.fixture
def camera_image():
    registry = MagicMock()
    registry.async_get_entity_id.return_value = "camera.u1_webcam"
    with (
        patch.object(print_snapshot.er, "async_get", return_value=registry),
        patch.object(
            print_snapshot.camera,
            "async_get_image",
            AsyncMock(return_value=SimpleNamespace(content=JPEG)),
        ) as get_image,
    ):
        yield get_image


def _image(coordinator):
    hass = _make_hass()
    entity = PrintSnapshotImage(hass, coordinator)
    entity.hass = hass
    entity.async_write_ha_state = MagicMock()
    return hass, entity


async def test_off_when_the_interval_is_zero(timer):
    _hass, entity = _image(_coordinator(interval=0))

    entity._sync_schedule()

    timer.assert_not_called()
    assert not entity.available


async def test_takes_a_still_when_the_print_starts_and_on_the_timer(timer, camera_image):
    hass, entity = _image(_coordinator())

    entity._sync_schedule()
    await hass.run_tasks()

    assert timer.call_args.args[2] == timedelta(seconds=60)
    camera_image.assert_awaited_once()
    assert camera_image.await_args.args[1] == "camera.u1_webcam"
    assert await entity.async_image() == JPEG
    assert entity.available
    assert entity.image_last_updated is not None
    assert entity.content_type == "image/jpeg"

    # The timer's tick takes another
    entity._capture_tick(None)
    await hass.run_tasks()
    assert camera_image.await_count == 2


async def test_stops_when_the_print_ends_and_keeps_the_last_still(timer, camera_image):
    coordinator = _coordinator()
    hass, entity = _image(coordinator)
    entity._sync_schedule()
    await hass.run_tasks()

    coordinator.data.print_stats.state = "complete"
    entity._sync_schedule()

    timer.unsub.assert_called_once()
    assert await entity.async_image() == JPEG
    assert entity.available


async def test_stops_while_the_printer_is_offline(timer):
    _hass, entity = _image(_coordinator(online=False))

    entity._sync_schedule()

    timer.assert_not_called()


async def test_changing_the_interval_restarts_the_timer(timer, camera_image):
    coordinator = _coordinator()
    hass, entity = _image(coordinator)
    entity._sync_schedule()

    coordinator.print_snapshot_interval = 300
    entity._sync_schedule()
    await hass.run_tasks()

    timer.unsub.assert_called_once()
    assert timer.call_args.args[2] == timedelta(seconds=300)


async def test_a_failed_capture_keeps_the_last_still(timer, camera_image):
    hass, entity = _image(_coordinator())
    entity._sync_schedule()
    await hass.run_tasks()

    camera_image.side_effect = HomeAssistantError("Unable to get image")
    entity._capture_tick(None)
    await hass.run_tasks()

    assert await entity.async_image() == JPEG


async def test_png_frames_get_the_png_content_type(timer, camera_image):
    camera_image.return_value = SimpleNamespace(content=b"\x89PNG data")
    hass, entity = _image(_coordinator())

    entity._sync_schedule()
    await hass.run_tasks()

    assert entity.content_type == "image/png"


def _number(coordinator):
    entity = PrintSnapshotIntervalNumber(coordinator)
    entity.async_write_ha_state = MagicMock()
    return entity


async def test_setting_the_interval_updates_the_image():
    coordinator = _coordinator(interval=0)
    number = _number(coordinator)

    await number.async_set_native_value(119.6)

    assert coordinator.print_snapshot_interval == 120
    assert number.native_value == 120
    coordinator.async_update_listeners.assert_called_once()


async def test_interval_is_restored_after_a_restart():
    coordinator = _coordinator(interval=0)
    number = _number(coordinator)
    number.async_get_last_number_data = AsyncMock(
        return_value=SimpleNamespace(native_value=45.0)
    )

    with patch.object(print_snapshot.RestoreNumber, "async_added_to_hass", AsyncMock()):
        await number.async_added_to_hass()

    assert coordinator.print_snapshot_interval == 45


def test_interval_setting_is_available_with_the_printer_off():
    coordinator = _coordinator(online=False)

    assert _number(coordinator).available


async def test_removal_cancels_a_running_capture(timer):
    _hass, entity = _image(_coordinator())
    task = MagicMock(done=lambda: False)
    entity._capture_task = task

    entity._stop()

    task.cancel.assert_called_once()
