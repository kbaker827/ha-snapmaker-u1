"""delete_file and save_timelapse services, and Pause at Layer."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

import custom_components.snapmaker_u1 as integration
from custom_components.snapmaker_u1.const import DOMAIN
from custom_components.snapmaker_u1.coordinator import SnapmakerDataUpdateCoordinator
from custom_components.snapmaker_u1.pause_at_layer import PauseAtLayerNumber
from custom_components.snapmaker_u1.pysnapmaker.models import SnapmakerPrinterData
from custom_components.snapmaker_u1 import timelapse_backup
from custom_components.snapmaker_u1.timelapse_backup import async_save_timelapse


def _hass(tmp_path):
    hass = MagicMock()
    hass.config.media_dirs = {"local": str(tmp_path)}

    async def executor(func, *args):
        return func(*args)

    hass.async_add_executor_job = executor
    return hass


def _client(chunks=(b"vid", b"eo"), fail_after=None, last="cube.mp4"):
    client = MagicMock()
    client.data = SnapmakerPrinterData()
    client.data.last_timelapse = last

    async def stream(_filename):
        for i, chunk in enumerate(chunks):
            if fail_after is not None and i == fail_after:
                raise ConnectionError("printer went away")
            yield chunk

    client.stream_timelapse = MagicMock(side_effect=stream)
    client.delete_file = AsyncMock()
    return client


def _services(hass, client):
    hass.data = {DOMAIN: {"entry1": MagicMock(client=client)}}
    integration._register_services(hass)
    return {c.args[1]: c.args[2] for c in hass.services.async_register.call_args_list}


# --- save_timelapse --------------------------------------------------------------


async def test_save_timelapse_writes_the_video_to_media(tmp_path):
    hass = _hass(tmp_path)

    path = await async_save_timelapse(hass, _client(), "sub/cube.mp4")

    assert path == tmp_path / "snapmaker_u1" / "cube.mp4"
    assert path.read_bytes() == b"video"
    assert [p.name for p in (tmp_path / "snapmaker_u1").iterdir()] == ["cube.mp4"]


async def test_failed_download_leaves_no_file(tmp_path):
    hass = _hass(tmp_path)

    with pytest.raises(ConnectionError):
        await async_save_timelapse(hass, _client(fail_after=1), "cube.mp4")

    assert list((tmp_path / "snapmaker_u1").iterdir()) == []


async def test_save_timelapse_service_defaults_to_the_last_video(tmp_path):
    hass = _hass(tmp_path)
    handlers = _services(hass, _client())

    result = await handlers["save_timelapse"](MagicMock(data={"config_entry_id": "entry1"}))

    assert result["path"].endswith("cube.mp4")
    assert result["media_content_id"] == "media-source://media_source/local/snapmaker_u1/cube.mp4"


async def test_save_timelapse_without_any_video(tmp_path):
    hass = _hass(tmp_path)
    handlers = _services(hass, _client(last=None))

    with pytest.raises(ServiceValidationError, match="no timelapse"):
        await handlers["save_timelapse"](MagicMock(data={"config_entry_id": "entry1"}))


async def test_save_timelapse_reports_a_failed_download(tmp_path):
    hass = _hass(tmp_path)
    handlers = _services(hass, _client(fail_after=0))

    with pytest.raises(HomeAssistantError, match="printer went away"):
        await handlers["save_timelapse"](MagicMock(data={"config_entry_id": "entry1"}))


# --- delete_file -----------------------------------------------------------------


async def test_delete_file_service(tmp_path):
    client = _client()
    handlers = _services(_hass(tmp_path), client)

    await handlers["delete_file"](
        MagicMock(data={"config_entry_id": "entry1", "filename": "cube.gcode"})
    )

    client.delete_file.assert_awaited_once_with("cube.gcode")


async def test_delete_file_refusal_is_a_validation_error(tmp_path):
    client = _client()
    client.delete_file.side_effect = ValueError("cube.gcode is being printed")
    handlers = _services(_hass(tmp_path), client)

    with pytest.raises(ServiceValidationError, match="being printed"):
        await handlers["delete_file"](
            MagicMock(data={"config_entry_id": "entry1", "filename": "cube.gcode"})
        )


# --- Pause at Layer --------------------------------------------------------------


@pytest.fixture(autouse=True)
def issues():
    """The issue registry as seen by the coordinator and the number."""
    registry = MagicMock()
    with patch(
        "custom_components.snapmaker_u1.coordinator.ir.async_create_issue",
        registry.create,
    ), patch(
        "custom_components.snapmaker_u1.coordinator.ir.async_delete_issue",
        registry.delete,
    ), patch(
        "custom_components.snapmaker_u1.pause_at_layer.ir.async_delete_issue",
        registry.delete,
    ), patch("custom_components.snapmaker_u1.coordinator.dr.async_get"):
        yield registry


def _coordinator(layer=0, state="printing", target=0):
    coordinator = MagicMock(spec=SnapmakerDataUpdateCoordinator)
    coordinator.entry = MagicMock(entry_id="entry1")
    coordinator.printer_name = "Workshop U1"
    coordinator._report_pause_failure = (
        lambda *a: SnapmakerDataUpdateCoordinator._report_pause_failure(coordinator, *a)
    )
    coordinator._last_layer = layer
    coordinator.pause_at_layer = target
    coordinator._client = MagicMock(pause_print=AsyncMock())
    coordinator.hass = MagicMock()
    coordinator.hass.async_create_task = lambda coro: asyncio.ensure_future(coro)
    data = SnapmakerPrinterData()
    data.print_stats.state = state
    data.print_stats.current_layer = layer
    coordinator.data = data
    return coordinator, data


async def _step(coordinator, data, layer):
    data.print_stats.current_layer = layer
    coordinator._async_pause_at_layer = (
        lambda target: SnapmakerDataUpdateCoordinator._async_pause_at_layer(coordinator, target)
    )
    SnapmakerDataUpdateCoordinator._fire_layer_events(coordinator, data)
    await asyncio.sleep(0)


async def test_pauses_once_when_the_layer_is_reached():
    coordinator, data = _coordinator(layer=9, target=10)

    await _step(coordinator, data, 10)

    coordinator._client.pause_print.assert_awaited_once()
    assert coordinator.pause_at_layer == 0
    coordinator.async_update_listeners.assert_called()

    # Resumed and printing on: no second pause
    await _step(coordinator, data, 11)
    coordinator._client.pause_print.assert_awaited_once()


async def test_pauses_when_a_layer_jump_skips_the_target():
    coordinator, data = _coordinator(layer=8, target=10)

    await _step(coordinator, data, 12)

    coordinator._client.pause_print.assert_awaited_once()


async def test_no_pause_before_the_layer_or_when_off():
    coordinator, data = _coordinator(layer=3, target=10)
    await _step(coordinator, data, 9)
    coordinator._client.pause_print.assert_not_awaited()

    coordinator, data = _coordinator(layer=3, target=0)
    await _step(coordinator, data, 9)
    coordinator._client.pause_print.assert_not_awaited()


async def test_a_failed_pause_is_reported_not_raised(caplog, issues):
    coordinator, data = _coordinator(layer=9, target=10)
    coordinator._client.pause_print.side_effect = RuntimeError("Klipper not ready")

    await _step(coordinator, data, 10)

    # Logged as an error...
    record = next(r for r in caplog.records if "Could not pause" in r.message)
    assert record.levelname == "ERROR"
    assert "at layer 10: Klipper not ready" in record.message
    # ...raised as a repair issue...
    issues.create.assert_called_once()
    args, kwargs = issues.create.call_args
    assert args[1:] == (DOMAIN, "pause_at_layer_failed_entry1")
    assert kwargs["translation_key"] == "pause_at_layer_failed"
    assert kwargs["translation_placeholders"] == {
        "printer": "Workshop U1",
        "layer": "10",
        "error": "Klipper not ready",
    }
    # ...and fired as an event for automations
    coordinator.hass.bus.async_fire.assert_called_once()
    event, event_data = coordinator.hass.bus.async_fire.call_args.args
    assert event == "snapmaker_u1_pause_at_layer_failed"
    assert event_data["layer"] == 10
    assert event_data["error"] == "Klipper not ready"
    # The setting is not reset as if the pause had happened
    assert coordinator.pause_at_layer == 10
    issues.delete.assert_not_called()


async def test_a_timeout_is_named_in_the_report(issues):
    coordinator, data = _coordinator(layer=9, target=10)
    coordinator._client.pause_print.side_effect = asyncio.TimeoutError()

    await _step(coordinator, data, 10)

    placeholders = issues.create.call_args.kwargs["translation_placeholders"]
    assert placeholders["error"] == "TimeoutError"


async def test_no_client_is_reported_too(issues):
    coordinator, data = _coordinator(layer=9, target=10)
    coordinator._client = None

    await _step(coordinator, data, 10)

    issues.create.assert_called_once()
    assert coordinator.pause_at_layer == 10


async def test_a_successful_pause_clears_an_earlier_failure(issues):
    coordinator, data = _coordinator(layer=9, target=10)

    await _step(coordinator, data, 10)

    issues.delete.assert_called_once_with(
        coordinator.hass, DOMAIN, "pause_at_layer_failed_entry1"
    )
    issues.create.assert_not_called()


async def test_a_target_changed_while_pausing_is_kept():
    coordinator, data = _coordinator(layer=9, target=10)

    async def pause():
        coordinator.pause_at_layer = 30  # set again while the command ran

    coordinator._client.pause_print.side_effect = pause
    await _step(coordinator, data, 10)

    assert coordinator.pause_at_layer == 30


async def test_setting_the_layer_clears_a_failure_issue(issues):
    coordinator, _data = _coordinator(layer=5)
    number = _number(coordinator)

    await number.async_set_native_value(42)

    issues.delete.assert_called_once_with(
        number.hass, DOMAIN, "pause_at_layer_failed_entry1"
    )


def _number(coordinator):
    number = PauseAtLayerNumber(coordinator)
    number.async_write_ha_state = MagicMock()
    return number


async def test_setting_the_layer():
    coordinator, _data = _coordinator(layer=5)
    number = _number(coordinator)

    await number.async_set_native_value(42)

    assert coordinator.pause_at_layer == 42
    assert number.native_value == 42
    assert number.extra_state_attributes == {"current_layer": 5}


async def test_a_layer_already_printed_is_refused():
    coordinator, _data = _coordinator(layer=50)
    number = _number(coordinator)

    with pytest.raises(ServiceValidationError, match="already at layer 50"):
        await number.async_set_native_value(20)
    assert coordinator.pause_at_layer == 0


async def test_any_layer_can_be_set_between_prints():
    coordinator, _data = _coordinator(layer=50, state="complete")

    await _number(coordinator).async_set_native_value(20)

    assert coordinator.pause_at_layer == 20


async def test_layer_is_restored_after_a_restart():
    coordinator, _data = _coordinator()
    number = _number(coordinator)
    number.async_get_last_number_data = AsyncMock(
        return_value=SimpleNamespace(native_value=120.0)
    )

    with patch(
        "custom_components.snapmaker_u1.pause_at_layer.RestoreNumber.async_added_to_hass",
        AsyncMock(),
    ):
        await number.async_added_to_hass()

    assert coordinator.pause_at_layer == 120


@pytest.mark.parametrize("name", ["/", ".", "..", "videos/.."])
async def test_bad_video_names_are_refused_before_writing(tmp_path, name):
    hass = _hass(tmp_path)

    with pytest.raises(ValueError):
        await async_save_timelapse(hass, _client(), name)

    assert list(tmp_path.iterdir()) == []


async def test_two_saves_at_once_do_not_share_a_temp_file(tmp_path):
    hass = _hass(tmp_path)
    seen = []
    real_append = timelapse_backup._append

    def spy(path, data):
        seen.append(path)
        real_append(path, data)

    with patch.object(timelapse_backup, "_append", spy):
        await asyncio.gather(
            async_save_timelapse(hass, _client(), "cube.mp4"),
            async_save_timelapse(hass, _client(), "cube.mp4"),
        )

    assert len(set(seen)) == 2
    assert (tmp_path / "snapmaker_u1" / "cube.mp4").read_bytes() == b"video"


async def test_no_media_link_without_a_local_media_folder(tmp_path):
    hass = _hass(tmp_path)
    hass.config.media_dirs = {}
    hass.config.path = lambda name: str(tmp_path / name)
    handlers = _services(hass, _client())

    result = await handlers["save_timelapse"](MagicMock(data={"config_entry_id": "entry1"}))

    assert "media_content_id" not in result
    assert result["path"].endswith("cube.mp4")


async def test_media_link_quotes_the_name(tmp_path):
    hass = _hass(tmp_path)
    handlers = _services(hass, _client(last="my cube #2.mp4"))

    result = await handlers["save_timelapse"](MagicMock(data={"config_entry_id": "entry1"}))

    assert result["media_content_id"].endswith("/snapmaker_u1/my%20cube%20%232.mp4")


@pytest.mark.parametrize("end", ["complete", "cancelled", "error"])
async def test_an_unreached_target_is_dropped_when_the_print_ends(end):
    coordinator, data = _coordinator(layer=30, target=50)
    coordinator._last_print_state = "printing"
    coordinator._fire_event = MagicMock()
    data.print_stats.state = end

    await SnapmakerDataUpdateCoordinator._fire_print_state_events(coordinator, data)

    assert coordinator.pause_at_layer == 0


async def test_a_target_set_after_the_print_ended_is_kept():
    coordinator, data = _coordinator(layer=30, state="complete", target=50)
    coordinator._last_print_state = "complete"

    await SnapmakerDataUpdateCoordinator._fire_print_state_events(coordinator, data)

    assert coordinator.pause_at_layer == 50


async def test_a_restored_layer_already_passed_is_dropped():
    coordinator, _data = _coordinator(layer=80)
    number = _number(coordinator)
    number.async_get_last_number_data = AsyncMock(
        return_value=SimpleNamespace(native_value=50.0)
    )

    with patch(
        "custom_components.snapmaker_u1.pause_at_layer.RestoreNumber.async_added_to_hass",
        AsyncMock(),
    ):
        await number.async_added_to_hass()

    assert coordinator.pause_at_layer == 0
