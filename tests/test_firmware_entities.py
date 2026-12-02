"""Entities for Snapmaker's own firmware features, and the entity fixes."""
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("homeassistant")

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.snapmaker_u1 import button as button_module
from custom_components.snapmaker_u1 import camera as camera_module
from custom_components.snapmaker_u1.binary_sensor import SnapmakerBinarySensor
from custom_components.snapmaker_u1.camera import SnapmakerCamera
from custom_components.snapmaker_u1.definitions_firmware import (
    ACTIVITY_SENSOR,
    HOST_SENSORS,
    PRINT_ERROR_SENSOR,
    RECOVERABLE_PRINT_SENSOR,
    feeder_problem_sensor,
    spool_tag_attributes,
    toolhead_sensors,
)
from custom_components.snapmaker_u1.diagnostics import async_get_config_entry_diagnostics
from custom_components.snapmaker_u1.firmware_controls import (
    FirmwareSelect,
    FirmwareSwitch,
    firmware_select_descriptions,
    firmware_switch_descriptions,
)
from custom_components.snapmaker_u1.pysnapmaker import snapmaker_status as sm
from custom_components.snapmaker_u1.pysnapmaker.models import (
    DefectDetectionSettings,
    ExtruderData,
    FeederChannel,
    MachineState,
    PrintError,
    PrintPreferences,
    SnapmakerPrinterData,
    SpoolTag,
)


@pytest.fixture
def data():
    data = SnapmakerPrinterData()
    data.klipper_state = "ready"
    return data


@pytest.fixture
def coordinator(data):
    coordinator = MagicMock()
    coordinator.entry.entry_id = "entry1"
    coordinator.entry.data = {"host": "192.0.2.10"}
    coordinator.data = data
    coordinator.client = MagicMock()
    coordinator.client.set_print_preference = AsyncMock()
    coordinator.client.set_defect_detection = AsyncMock()
    return coordinator


def _entity(coordinator):
    """What a description's value_fn is given."""
    return SimpleNamespace(coordinator=coordinator)


# --- sensors ------------------------------------------------------------------------


def test_no_print_error(coordinator):
    assert PRINT_ERROR_SENSOR.value_fn(_entity(coordinator)) == "none"
    assert PRINT_ERROR_SENSOR.extra_attributes_fn(_entity(coordinator)) == {}


def test_coded_print_error(coordinator, data):
    data.print_stats.error = PrintError(code=4, id=532, index=0, level=2, message="noodle detected")

    assert PRINT_ERROR_SENSOR.value_fn(_entity(coordinator)) == "noodle detected"
    assert PRINT_ERROR_SENSOR.extra_attributes_fn(_entity(coordinator))["code"] == 4


def test_klipper_error_without_a_code(coordinator, data):
    data.print_stats.state = "error"
    data.print_stats.message = "Move out of range"

    assert PRINT_ERROR_SENSOR.value_fn(_entity(coordinator)) == "Move out of range"


def test_code_without_text(coordinator, data):
    data.print_stats.error = PrintError(code=9, message="")

    assert PRINT_ERROR_SENSOR.value_fn(_entity(coordinator)) == "Error 9"


def test_activity(coordinator, data):
    data.machine_state = MachineState(main_state=3, action_code=257)

    assert ACTIVITY_SENSOR.value_fn(_entity(coordinator)) == "bed_leveling"
    assert ACTIVITY_SENSOR.extra_attributes_fn(_entity(coordinator)) == {"action": "bed_preheating"}


def test_unknown_activity_is_unknown_not_an_invalid_option(coordinator, data):
    data.machine_state = MachineState(main_state=99, action_code=0)

    assert ACTIVITY_SENSOR.value_fn(_entity(coordinator)) is None


def test_activity_only_with_the_firmware_object(coordinator):
    coordinator.client.has_object.return_value = False
    assert not ACTIVITY_SENSOR.exists_fn(coordinator)
    coordinator.client.has_object.return_value = True
    assert ACTIVITY_SENSOR.exists_fn(coordinator)


def test_host_sensors(coordinator, data):
    data.host.cpu_temperature = 52.0
    data.host.storage_free = 100
    data.host.storage_total = 200
    data.host.last_job = "benchy.gcode"
    data.host.last_job_status = "completed"
    data.host.last_job_end = 0.0
    cpu, storage, last_job = HOST_SENSORS

    assert cpu.value_fn(_entity(coordinator)) == 52.0
    assert storage.extra_attributes_fn(_entity(coordinator)) == {"total": 200}
    assert last_job.value_fn(_entity(coordinator)) == "benchy.gcode"
    assert last_job.extra_attributes_fn(_entity(coordinator)) == {"status": "completed", "end_time": None}


def test_toolhead_sensors_only_for_what_was_reported(coordinator, data):
    data.extruders["extruder"] = ExtruderData(nozzle_diameter=0.4, switch_count=5, retry_count=1)
    data.extruders["extruder1"] = ExtruderData()
    data.feeders[0] = FeederChannel(state="load_finish", error="ok")

    t0 = {d.key: d for d in toolhead_sensors(0, coordinator)}
    assert set(t0) == {"extruder_nozzle_diameter", "extruder_tool_changes", "extruder_feeder"}
    assert t0["extruder_tool_changes"].value_fn(_entity(coordinator)) == 5
    assert t0["extruder_tool_changes"].extra_attributes_fn(_entity(coordinator))["retries"] == 1
    assert t0["extruder_feeder"].value_fn(_entity(coordinator)) == "load_finish"
    assert toolhead_sensors(1, coordinator) == []


def test_feeder_problem(coordinator, data):
    description = feeder_problem_sensor(2)
    assert description.value_fn(_entity(coordinator)) is None

    data.feeders[2] = FeederChannel(error="ok")
    assert description.value_fn(_entity(coordinator)) is False
    data.feeders[2] = FeederChannel(error="no_filament")
    assert description.value_fn(_entity(coordinator)) is True


def test_recoverable_print_only_when_reported(coordinator, data):
    assert not RECOVERABLE_PRINT_SENSOR.exists_fn(coordinator)
    data.virtual_sdcard.recoverable = False
    assert RECOVERABLE_PRINT_SENSOR.exists_fn(coordinator)


def test_spool_tag_attributes_skip_empty_values():
    assert spool_tag_attributes(None) == {}
    assert spool_tag_attributes(SpoolTag(manufacturer="Polymaker", diameter=1.75)) == {
        "manufacturer": "Polymaker",
        "diameter": 1.75,
    }


def test_binary_sensor_with_no_value_is_unknown(coordinator):
    sensor = SnapmakerBinarySensor(coordinator, feeder_problem_sensor(0))

    assert sensor.is_on is None


# --- switches and selects -------------------------------------------------------------


def test_no_controls_without_the_firmware_objects(coordinator):
    assert firmware_switch_descriptions(coordinator) == []
    assert firmware_select_descriptions(coordinator) == []


def _controls(coordinator, data):
    data.print_preferences = PrintPreferences(auto_bed_leveling=True, filament_entangle_sen="medium")
    data.defect_detection = DefectDetectionSettings(enabled=True, noodle=False, sensitivity="high")
    switches = {d.key: FirmwareSwitch(coordinator, d) for d in firmware_switch_descriptions(coordinator)}
    selects = {d.key: FirmwareSelect(coordinator, d) for d in firmware_select_descriptions(coordinator)}
    return switches, selects


def test_controls_reflect_the_printer(coordinator, data):
    switches, selects = _controls(coordinator, data)

    assert len(switches) == 12
    assert switches["print_pref_auto_bed_leveling"].unique_id == "entry1_print_pref_auto_bed_leveling"
    assert switches["print_pref_auto_bed_leveling"].is_on is True
    assert switches["print_pref_flow_calibrate"].is_on is None
    assert switches["defect_detection_noodle"].is_on is False
    assert selects["print_pref_tangle_sensitivity"].current_option == "medium"
    assert selects["defect_detection_sensitivity"].current_option == "high"


async def test_controls_send_commands(coordinator, data):
    switches, selects = _controls(coordinator, data)

    await switches["print_pref_time_lapse_camera"].async_turn_on()
    await switches["defect_detection_enabled"].async_turn_off()
    await selects["print_pref_tangle_sensitivity"].async_select_option("low")

    coordinator.client.set_print_preference.assert_any_await("time_lapse_camera", True)
    coordinator.client.set_print_preference.assert_any_await("filament_entangle_sen", "low")
    coordinator.client.set_defect_detection.assert_awaited_once_with("enabled", False)


def test_calibration_switches_lock_during_a_print(coordinator, data):
    switches, _ = _controls(coordinator, data)
    data.print_stats.state = "printing"

    assert not switches["print_pref_auto_bed_leveling"].available
    assert not switches["print_pref_time_lapse_camera"].available
    # Refill and tangle options can change mid-print
    assert switches["print_pref_auto_replenish_filament"].available
    assert switches["defect_detection_noodle"].available


async def test_control_errors_reach_the_ui(coordinator, data):
    switches, selects = _controls(coordinator, data)
    coordinator.client.set_print_preference.side_effect = RuntimeError("klippy busy")
    coordinator.client.set_defect_detection.side_effect = ValueError("bad sensitivity")

    with pytest.raises(HomeAssistantError, match="klippy busy"):
        await switches["print_pref_auto_bed_leveling"].async_turn_off()
    with pytest.raises(ServiceValidationError):
        await selects["defect_detection_sensitivity"].async_select_option("low")


# --- buttons ----------------------------------------------------------------------------


def test_firmware_buttons(coordinator, data):
    coordinator.client.has_object.side_effect = lambda name: name == sm.FILAMENT_DETECT_OBJECT
    data.extruder_count = 2
    data.virtual_sdcard.recoverable = False

    keys = [d.key for d in button_module.firmware_buttons(coordinator)]

    assert keys == ["reboot_host", "resume_interrupted_print", "extruder_rescan_spool", "extruder1_rescan_spool"]


def test_resume_only_when_something_to_resume(coordinator, data):
    available = button_module.RESUME_INTERRUPTED_PRINT.available_fn
    data.virtual_sdcard.recoverable = False
    assert not available(coordinator)
    data.virtual_sdcard.recoverable = True
    assert available(coordinator)
    data.print_stats.state = "printing"
    assert not available(coordinator)


def test_no_reboot_mid_print(coordinator, data):
    available = button_module.REBOOT_PRINTER.available_fn
    assert available(coordinator)
    data.print_stats.state = "paused"
    assert not available(coordinator)


@pytest.mark.parametrize(("main_state", "allowed"), [(0, True), (7, True), (6, False), (3, False), (9, False)])
def test_no_reboot_during_upgrade_or_calibration(coordinator, data, main_state, allowed):
    data.machine_state = MachineState(main_state=main_state, action_code=0)

    assert button_module.REBOOT_PRINTER.available_fn(coordinator) is allowed


def test_api_key_with_a_mixed_case_host_name():
    camera = _camera()
    camera._client.host = "Snapmaker-U1.local"

    assert camera._headers_for("http://Snapmaker-U1.local/webcam/?action=snapshot")


# --- camera ---------------------------------------------------------------------------------


def _camera():
    camera = SnapmakerCamera.__new__(SnapmakerCamera)
    camera._client = MagicMock(host="192.0.2.10", headers={"X-Api-Key": "secret"})
    return camera


@pytest.mark.parametrize(
    ("url", "sends_key"),
    [
        ("http://192.0.2.10/webcam/?action=snapshot", True),
        ("http://192.0.2.10:8080/stream", True),
        ("http://camera.example.com/snapshot.jpg", False),
        ("http://192.0.2.100/webcam/", False),
        ("http://[::1", False),
    ],
)
def test_api_key_only_goes_to_the_printer(url, sends_key):
    assert bool(_camera()._headers_for(url)) is sends_key


async def test_camera_backs_off_after_a_failure(monkeypatch):
    camera = _camera()
    camera._image_lock = camera_module.asyncio.Lock()
    camera._retry_after = 0.0
    monkeypatch.setattr(SnapmakerCamera, "available", property(lambda self: True))
    camera._camera_image = AsyncMock(return_value=None)

    assert await camera.async_camera_image() is None
    assert await camera.async_camera_image() is None
    camera._camera_image.assert_awaited_once()

    camera._retry_after = time.monotonic() - 1
    camera._camera_image.return_value = b"jpeg"
    assert await camera.async_camera_image() == b"jpeg"


# --- diagnostics ---------------------------------------------------------------------------


async def test_diagnostics_while_setup_is_retrying():
    hass = MagicMock()
    hass.data = {}
    entry = MagicMock(entry_id="entry1", data={"host": "192.0.2.10", "api_key": "secret"}, options={})
    entry.state.value = "setup_retry"

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["loaded"] is False
    assert result["state"] == "setup_retry"
    assert result["config"]["host"] == "192.0.2.10"
    assert result["config"]["api_key"] != "secret"


# --- setup --------------------------------------------------------------------------------


async def test_failed_platform_setup_stops_the_connection():
    from unittest.mock import patch

    from custom_components.snapmaker_u1 import DOMAIN
    import custom_components.snapmaker_u1 as integration

    hass = MagicMock()
    hass.data = {}
    hass.services.has_service.return_value = True
    hass.config_entries.async_forward_entry_setups = AsyncMock(side_effect=RuntimeError("boom"))
    entry = MagicMock(entry_id="entry1", data={"host": "192.0.2.10", "port": 80})
    coordinator = MagicMock()
    coordinator.async_setup = AsyncMock(return_value=True)
    coordinator.async_shutdown = AsyncMock()
    coordinator.data.serial_number = None

    with patch.object(integration, "SnapmakerDataUpdateCoordinator", return_value=coordinator):
        with pytest.raises(RuntimeError):
            await integration.async_setup_entry(hass, entry)

    coordinator.async_shutdown.assert_awaited_once()
    assert "entry1" not in hass.data[DOMAIN]


# --- display message, idle state, cloud download ---------------------------------------


def _extra(key):
    from custom_components.snapmaker_u1.definitions_firmware import EXTRA_SENSORS

    return next(d for d in EXTRA_SENSORS if d.key == key)


def test_no_display_message_is_unknown(coordinator, data):
    assert _extra("display_message").value_fn(_entity(coordinator)) is None
    data.display_message = "x" * 300
    assert len(_extra("display_message").value_fn(_entity(coordinator))) == 255


def test_unexpected_idle_state_is_unknown(coordinator, data):
    data.idle_timeout.state = "Busy"

    assert _extra("idle_state").value_fn(_entity(coordinator)) is None


def test_cloud_download_sensor(coordinator, data):
    from custom_components.snapmaker_u1.pysnapmaker.models import CloudDownload

    description = _extra("cloud_download")
    assert description.value_fn(_entity(coordinator)) == "idle"
    assert description.extra_attributes_fn(_entity(coordinator)) == {}

    data.cloud_download = CloudDownload(state="downloading", percent=40, path="a.gcode")
    assert description.value_fn(_entity(coordinator)) == "downloading"
    assert description.extra_attributes_fn(_entity(coordinator))["percent"] == 40
