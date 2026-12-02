"""Parsing Snapmaker's own Klipper objects (field names from the U1 firmware)."""
import pytest

from pysnapmaker import snapmaker_status as sm
from pysnapmaker.models import ExtruderData, HostStats, SnapmakerPrinterData


@pytest.fixture
def data():
    return SnapmakerPrinterData()


# --- print errors --------------------------------------------------------------


def test_default_exception_is_no_error(data):
    # What print_stats reports when nothing went wrong
    sm.update_print_error(data, {
        "message": "",
        "exception": {"id": 522, "index": 0, "code": 0, "message": "class CodedException", "level": 3},
    })

    assert not data.print_stats.error.active
    assert data.print_stats.error.message == ""


def test_coded_error_is_read(data):
    sm.update_print_error(data, {
        "message": "Spaghetti detected",
        "exception": {"id": 532, "index": 0, "code": 4, "message": "noodle detected", "level": 2},
    })

    error = data.print_stats.error
    assert error.active
    assert (error.id, error.code, error.level, error.message) == (532, 4, 2, "noodle detected")
    assert data.print_stats.message == "Spaghetti detected"


def test_partial_print_stats_keep_the_error(data):
    sm.update_print_error(data, {"exception": {"code": 4, "message": "x"}})
    sm.update_print_error(data, {"print_duration": 10})

    assert data.print_stats.error.code == 4


# --- machine state ---------------------------------------------------------------


def test_machine_state(data):
    sm.update_machine_state(data, {"main_state": 3, "action_code": 257})

    assert sm.main_state_name(data.machine_state.main_state) == "bed_leveling"
    assert sm.action_name(data.machine_state.action_code) == "bed_preheating"


def test_unknown_codes_get_a_name():
    assert sm.main_state_name(99) == "state_99"
    assert sm.action_name(999) == "action_999"
    assert sm.main_state_name(None) is None


# --- print preferences -------------------------------------------------------------


def test_print_preferences(data):
    sm.update_print_preferences(data, {
        "auto_bed_leveling": True,
        "time_lapse_camera": False,
        "filament_entangle_sen": "high",
        "filament_type": ["PLA"],  # not a preference
    })

    prefs = data.print_preferences
    assert prefs.auto_bed_leveling is True
    assert prefs.time_lapse_camera is False
    assert prefs.filament_entangle_sen == "high"
    assert prefs.flow_calibrate is None


def test_filament_only_update_does_not_create_preferences(data):
    sm.update_print_preferences(data, {"filament_type": ["PLA"]})

    assert data.print_preferences is None


def test_unknown_tangle_sensitivity_is_ignored(data):
    sm.update_print_preferences(data, {"filament_entangle_sen": "extreme"})

    assert data.print_preferences.filament_entangle_sen is None


# --- AI defect detection -----------------------------------------------------------


def test_defect_detection(data):
    sm.update_defect_detection(data, {
        "main_enable": True,
        "sen_high_factor": 0.2,
        "clean_bed": {"enable": True, "check_window": 3, "sensitivity": "low"},
        "noodle": {"enable": True, "check_window": 3, "sensitivity": "high"},
        "residue": {"enable": False, "check_window": 3, "sensitivity": "high"},
        "nozzle": {"enable": False, "sensitivity": "low"},
    })

    dd = data.defect_detection
    assert (dd.enabled, dd.clean_bed, dd.noodle, dd.residue, dd.nozzle) == (True, True, True, False, False)
    assert dd.sensitivity == "high"


# --- feeders ------------------------------------------------------------------------


def test_feeder_channels_are_keyed_by_nozzle(data):
    # filament_feed left: channel 1 feeds extruder1, channel 2 extruder0
    sm.update_feeder(data, {
        "extruder1": {
            "module_exist": True,
            "filament_detected": True,
            "disable_auto": False,
            "channel_state": "load_finish",
            "channel_error": "ok",
            "channel_error_state": "none",
            "channel_action_state": "load",
        },
        "extruder0": {"channel_error": "no_filament", "disable_auto": True},
    })

    assert data.feeders[1].state == "load_finish"
    assert data.feeders[1].auto is True
    assert not data.feeders[1].has_error
    assert data.feeders[0].has_error
    assert data.feeders[0].auto is False


# --- RFID tags ---------------------------------------------------------------------------


def test_spool_tag(data):
    sm.update_spool_tags(data, {
        "info": [
            {
                "VENDOR": "Snapmaker",
                "MANUFACTURER": "Polymaker",
                "DIAMETER": 175,
                "WEIGHT": 1000,
                "LENGTH": 330,
                "DRYING_TEMP": 55,
                "DRYING_TIME": 8,
                "HOTEND_MIN_TEMP": 190,
                "HOTEND_MAX_TEMP": 230,
                "BED_TEMP": 60,
                "MF_DATE": "20260115",
                "SKU": 1234,
            },
            {"VENDOR": "NONE", "MANUFACTURER": "NONE", "DIAMETER": 0, "MF_DATE": "19700101"},
        ]
    })

    tag = data.spool_tags[0]
    assert tag.manufacturer == "Polymaker"
    assert tag.diameter == 1.75
    assert (tag.weight, tag.length, tag.drying_temperature, tag.drying_time) == (1000, 330, 55, 8)
    assert (tag.nozzle_temperature_min, tag.nozzle_temperature_max, tag.bed_temperature) == (190, 230, 60)
    assert tag.manufactured == "2026-01-15"
    empty = data.spool_tags[1]
    assert (empty.manufacturer, empty.diameter, empty.manufactured) == (None, None, None)


# --- toolhead, fans, host --------------------------------------------------------------


def test_extruder_extras():
    extruder = ExtruderData()
    sm.update_extruder_extras(extruder, {
        "nozzle_diameter": 0.4,
        "switch_count": 1520,
        "retry_count": 3,
        "error_count": 1,
    })

    assert (extruder.nozzle_diameter, extruder.switch_count, extruder.retry_count, extruder.error_count) == (0.4, 1520, 3, 1)


def test_generic_fan():
    fan = sm.update_generic_fan(None, {"speed": 0.5, "rpm": 3012.6})
    fan = sm.update_generic_fan(fan, {"rpm": None})

    assert fan.speed == 50.0
    assert fan.rpm is None


@pytest.mark.parametrize(
    ("params", "expected"),
    [([{"cpu_temp": 48.6, "system_cpu_usage": {}}], 49.0), ([{"cpu_temp": None}], None), ([], None)],
)
def test_cpu_temperature(params, expected):
    assert sm.cpu_temperature(params) == expected


def test_disk_usage_and_last_job():
    host = HostStats()
    sm.update_disk_usage(host, {"dirs": [], "disk_usage": {"free": 5_000_000_000, "total": 8_000_000_000, "used": 3}})
    sm.update_last_job(host, {"count": 1, "jobs": [{"filename": "benchy.gcode", "status": "completed", "end_time": 1767225600.0}]})

    assert (host.storage_free, host.storage_total) == (5_000_000_000, 8_000_000_000)
    assert (host.last_job, host.last_job_status, host.last_job_end) == ("benchy.gcode", "completed", 1767225600.0)


def test_no_jobs_keeps_last_job_empty():
    host = HostStats()
    sm.update_last_job(host, {"count": 0, "jobs": []})

    assert host.last_job is None


def test_error_clears_when_the_exception_resets(data):
    sm.update_print_error(data, {"exception": {"code": 4, "message": "x"}})
    sm.update_print_error(data, {"exception": {"id": 522, "code": 0, "message": "class CodedException"}})

    assert not data.print_stats.error.active
