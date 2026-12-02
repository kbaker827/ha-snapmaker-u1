"""The client reads and controls Snapmaker's own firmware objects."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from pysnapmaker import SnapmakerClient
from pysnapmaker import snapmaker_status as sm
from pysnapmaker.models import Webcam

OBJECTS = [
    "print_stats",
    "extruder",
    "print_task_config",
    "machine_state_manager",
    "defect_detection",
    "filament_detect",
    "filament_feed left",
    "filament_feed right",
    "fan_generic cavity_fan",
    "fan_generic e1_fan",
]


@pytest.fixture
def client():
    client = SnapmakerClient("192.0.2.10", 80)
    client._get = AsyncMock()
    client._post = AsyncMock(return_value={})
    client.execute_gcode = AsyncMock()
    return client


async def _discover(client, objects=OBJECTS):
    client._get.return_value = {"result": {"objects": objects}}
    await client._discover_dynamic_objects()


async def test_snapmaker_objects_are_subscribed(client):
    await _discover(client)

    fields = client._object_fields()
    for name in ("machine_state_manager", "defect_detection", "filament_feed left",
                 "filament_feed right", "fan_generic cavity_fan"):
        assert name in fields
    assert fields["filament_detect"] == ["info"]
    assert "auto_bed_leveling" in fields["print_task_config"]
    assert "filament_type" in fields["print_task_config"]
    # Per-tool part fans aren't read: Klipper's "fan" is the active tool's
    assert "fan_generic e1_fan" not in fields
    assert client.has_object("defect_detection")


async def test_stock_klipper_without_snapmaker_objects(client):
    await _discover(client, ["print_stats", "extruder"])

    assert not client.has_object("machine_state_manager")
    assert "filament_detect" not in client._object_fields()


async def test_status_update_fills_the_model(client):
    await _discover(client)

    await client._process_status({
        "print_stats": {"state": "error", "message": "Toolhead missing",
                        "exception": {"id": 531, "index": 1, "code": 7, "message": "T1 not found", "level": 2}},
        "virtual_sdcard": {"pl_env_valid": True},
        "extruder": {"temperature": 20.0, "nozzle_diameter": 0.4, "switch_count": 12},
        "machine_state_manager": {"main_state": 7, "action_code": 0},
        "fan_generic cavity_fan": {"speed": 0.25, "rpm": 1500.0},
        "print_task_config": {"flow_calibrate": True},
    })

    data = client.data
    assert data.print_stats.error.message == "T1 not found"
    assert data.virtual_sdcard.recoverable is True
    assert data.extruders["extruder"].switch_count == 12
    assert data.machine_state.main_state == 7
    assert data.cavity_fan.speed == 25.0
    assert data.print_preferences.flow_calibrate is True


async def test_cpu_temperature_only_notifies_on_change(client):
    callback = AsyncMock()
    client.register_callback(callback)
    message = {"method": "notify_proc_stat_update", "params": [{"cpu_temp": 51.2}]}

    await client._handle_ws_message(message)
    await client._handle_ws_message({"method": "notify_proc_stat_update", "params": [{"cpu_temp": 50.9}]})

    assert client.data.host.cpu_temperature == 51.0
    callback.assert_awaited_once()


async def test_host_stats_are_fetched(client):
    client._components = {"history"}

    async def get(endpoint, params=None):
        if endpoint == "/server/files/directory":
            assert params == {"path": "gcodes"}
            return {"result": {"disk_usage": {"free": 100, "total": 200}}}
        assert params == {"limit": 1, "order": "desc"}
        return {"result": {"jobs": [{"filename": "a.gcode", "status": "completed", "end_time": 5.0}]}}

    client._get.side_effect = get
    await client.fetch_host_stats()

    assert client.data.host.storage_free == 100
    assert client.data.host.last_job == "a.gcode"


async def test_host_stats_failures_are_not_fatal(client):
    client._components = {"history"}
    client._get.side_effect = OSError("down")

    await client.fetch_host_stats()

    assert client.data.host.storage_free is None


# --- commands ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "value", "gcode"),
    [
        ("auto_bed_leveling", True, "SET_PRINT_PREFERENCES BED_LEVEL=1"),
        ("time_lapse_camera", False, "SET_PRINT_PREFERENCES TIME_LAPSE_CAMERA=0"),
        ("filament_entangle_sen", "high", "SET_PRINT_PREFERENCES FILAMENT_ENTANGLE_SEN=high"),
    ],
)
async def test_set_print_preference(client, name, value, gcode):
    await client.set_print_preference(name, value)

    client.execute_gcode.assert_awaited_once_with(gcode)


@pytest.mark.parametrize(
    ("name", "value"), [("bogus", True), ("filament_entangle_sen", "extreme")]
)
async def test_bad_print_preference_is_refused(client, name, value):
    with pytest.raises(ValueError):
        await client.set_print_preference(name, value)
    client.execute_gcode.assert_not_awaited()


@pytest.mark.parametrize(
    ("name", "value", "gcode"),
    [
        ("enabled", False, "DEFECT_DETECTION_CONFIG MAIN_ENABLE=0"),
        ("noodle", True, "DEFECT_DETECTION_CONFIG NOODLE_ENABLE=1"),
        ("sensitivity", "low", "DEFECT_DETECTION_CONFIG SENSITIVITY=low"),
    ],
)
async def test_set_defect_detection(client, name, value, gcode):
    await client.set_defect_detection(name, value)

    client.execute_gcode.assert_awaited_once_with(gcode)


async def test_bad_defect_sensitivity_is_refused(client):
    with pytest.raises(ValueError):
        await client.set_defect_detection("sensitivity", "medium")


async def test_other_commands(client):
    await client.rescan_spool(2)
    await client.resume_interrupted_print()
    await client.set_cavity_fan(40)
    await client.set_fan_speed(29)

    assert [c.args[0] for c in client.execute_gcode.await_args_list] == [
        "FILAMENT_DT_UPDATE CHANNEL=2",
        "SDCARD_PRINT_PL_RESTORE",
        "SET_FAN_SPEED FAN=cavity_fan SPEED=0.4",
        "M106 S74",  # 29 % rounds to 74, which reads back as 29 %
    ]


@pytest.mark.parametrize("call", [lambda c: c.rescan_spool(4), lambda c: c.set_cavity_fan(120)])
async def test_out_of_range_commands_are_refused(client, call):
    with pytest.raises(ValueError):
        await call(client)


async def test_reboot_host(client):
    await client.reboot_host()

    client._post.assert_awaited_once_with("/machine/reboot")


# --- connection ------------------------------------------------------------------------


async def test_dropped_connection_fails_pending_requests_readably(client):
    future = asyncio.get_running_loop().create_future()
    client._pending_requests[3] = future

    client._on_disconnected()

    with pytest.raises(ConnectionError):
        future.result()


async def test_camera_change_on_reconnect_reloads(client):
    client._webcams = [Webcam("Webcam", "/s", "/m", primary=True)]
    reload = MagicMock()
    client.register_objects_changed_callback(reload)

    async def rediscover():
        client._webcams = [Webcam("Webcam", "/s", "/m", primary=True, rtsp_url="rtsp://x")]

    client._discover_webcams = rediscover
    await client._check_webcams_changed()

    reload.assert_called_once()


async def test_unchanged_cameras_do_not_reload(client):
    client._webcams = [Webcam("Webcam", "/s", "/m", primary=True)]
    reload = MagicMock()
    client.register_objects_changed_callback(reload)
    client._discover_webcams = AsyncMock()

    await client._check_webcams_changed()

    reload.assert_not_called()


def test_firmware_object_names_match_the_parsers():
    assert sm.CAVITY_FAN_OBJECT == f"fan_generic {sm.CAVITY_FAN_NAME}"


async def test_rtsp_not_up_yet_keeps_the_stream_without_reloading(client):
    # After a printer reboot Moonraker can answer before the RTSP server
    client._webcams = [Webcam("Webcam", "/s", "/m", primary=True, rtsp_url="rtsp://x")]
    reload = MagicMock()
    client.register_objects_changed_callback(reload)

    async def rediscover():
        client._webcams = [Webcam("Webcam", "/s", "/m", primary=True)]

    client._discover_webcams = rediscover
    await client._check_webcams_changed()

    reload.assert_not_called()
    assert client._webcams[0].rtsp_url == "rtsp://x"


async def test_rejected_key_is_not_hidden_by_host_stats(client):
    from pysnapmaker import SnapmakerAuthError

    client._get.side_effect = SnapmakerAuthError("401")

    with pytest.raises(SnapmakerAuthError):
        await client.fetch_host_stats()


async def test_reboot_tolerates_the_connection_closing(client):
    import aiohttp

    client._post.side_effect = aiohttp.ServerDisconnectedError()

    await client.reboot_host()
