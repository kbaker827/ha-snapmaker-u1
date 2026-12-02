"""Parsers for Snapmaker's own Klipper objects and Moonraker extras.

Field names and values come from Snapmaker's U1 firmware sources
(klippy/extras/*.py in the u1-klipper fork). Every update can be partial:
only the fields present are applied, so these merge into existing data.
"""
from __future__ import annotations

from typing import Any, Optional

from .models import (
    DefectDetectionSettings,
    ExtruderData,
    FeederChannel,
    GenericFan,
    HostStats,
    MachineState,
    PrintError,
    PrintPreferences,
    SnapmakerPrinterData,
    SpoolTag,
)

# Klipper objects
MACHINE_STATE_OBJECT = "machine_state_manager"
DEFECT_DETECTION_OBJECT = "defect_detection"
FILAMENT_DETECT_OBJECT = "filament_detect"
FEEDER_OBJECTS = ("filament_feed left", "filament_feed right")
CAVITY_FAN_OBJECT = "fan_generic cavity_fan"
CAVITY_FAN_NAME = "cavity_fan"
# Only the RFID info is needed from filament_detect
FILAMENT_DETECT_FIELDS = ("info",)
# print_task_config fields holding the print preferences
PRINT_PREFERENCE_FIELDS = (
    "auto_bed_leveling",
    "flow_calibrate",
    "shaper_calibrate",
    "time_lapse_camera",
    "auto_replenish_filament",
    "replenish_ignore_color",
    "filament_entangle_detect",
    "filament_entangle_sen",
    "end_led_turn_off",
)
# SET_PRINT_PREFERENCES parameter for each preference
PRINT_PREFERENCE_PARAMS = {
    "auto_bed_leveling": "BED_LEVEL",
    "flow_calibrate": "FLOW_CALIBRATE",
    "shaper_calibrate": "SHAPER_CALIBRATE",
    "time_lapse_camera": "TIME_LAPSE_CAMERA",
    "auto_replenish_filament": "AUTO_REPLENISH_FILAMENT",
    "replenish_ignore_color": "REPLENISH_IGNORE_COLOR",
    "filament_entangle_detect": "FILAMENT_ENTANGLE_DETECT",
    "filament_entangle_sen": "FILAMENT_ENTANGLE_SEN",
    "end_led_turn_off": "END_LED_TURN_OFF",
}
# The firmware refuses these while a print runs or is paused
PREFERENCES_LOCKED_WHILE_PRINTING = (
    "auto_bed_leveling",
    "flow_calibrate",
    "shaper_calibrate",
    "time_lapse_camera",
)
ENTANGLE_SENSITIVITIES = ("low", "medium", "high")
# DEFECT_DETECTION_CONFIG parameter for each switch
DEFECT_DETECTION_PARAMS = {
    "enabled": "MAIN_ENABLE",
    "clean_bed": "CLEAN_BED_ENABLE",
    "noodle": "NOODLE_ENABLE",
    "residue": "RESIDUE_ENABLE",
}
DEFECT_SENSITIVITIES = ("low", "high")

# machine_state_manager MachineMainState
MAIN_STATES: dict[int, str] = {
    0: "idle",
    1: "printing",
    2: "xyz_offset_calibration",
    3: "bed_leveling",
    4: "flow_calibration",
    5: "shaper_calibration",
    6: "upgrading",
    7: "abnormal",
    8: "screws_tilt_adjust",
    9: "auto_load",
    10: "auto_unload",
    11: "manual_load",
    12: "park_point_calibration",
    13: "homing_origin_calibration",
}
# machine_state_manager ActionCode (what's happening within the state)
ACTION_CODES: dict[int, str] = {
    0: "idle",
    1: "homing",
    2: "detect_plate",
    3: "preheat_chamber",
    128: "power_loss_restore",
    129: "paused",
    130: "resuming",
    131: "replenishing",
    132: "switch_checking",
    133: "auto_feeding",
    134: "preextruding",
    135: "auto_unloading",
    136: "bed_detecting",
    192: "clean_nozzle_t0",
    193: "clean_nozzle_t1",
    194: "clean_nozzle_t2",
    195: "clean_nozzle_t3",
    196: "offset_probe_t0",
    197: "offset_probe_t1",
    198: "offset_probe_t2",
    199: "offset_probe_t3",
    200: "auto_clean_nozzle",
    201: "wait_nozzle_cooling",
    256: "bed_leveling",
    257: "bed_preheating",
    258: "bed_prescanning",
    320: "flow_calibrating_t0",
    321: "flow_calibrating_t1",
    322: "flow_calibrating_t2",
    323: "flow_calibrating_t3",
    384: "shaper_calibrating",
    512: "reset_to_initial",
    513: "probe_reference_points",
    514: "manual_tuning",
    515: "probing_adjust_verify",
    576: "auto_loading",
    640: "auto_unloading",
    704: "manual_loading",
    768: "park_point_calibrating",
    769: "extruder_pick_verify",
    770: "extruder_park_verify",
    832: "homing_origin_calibrating",
}
# Placeholder text of a Snapmaker CodedException without a real error
_DEFAULT_ERROR_MESSAGE = "class CodedException"
# RFID tags store unset text as "NONE" and unset dates as 1970-01-01
_UNSET_DATE = "19700101"


def _bool(value: Any) -> Optional[bool]:
    return None if value is None else bool(value)


def _int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _positive(value: Any) -> Optional[int]:
    number = _int(value)
    return number if number and number > 0 else None


def _text(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value.strip() or value.strip().upper() == "NONE":
        return None
    return value.strip()


def main_state_name(code: Optional[int]) -> Optional[str]:
    if code is None:
        return None
    return MAIN_STATES.get(code, f"state_{code}")


def action_name(code: Optional[int]) -> Optional[str]:
    if code is None:
        return None
    return ACTION_CODES.get(code, f"action_{code}")


def update_print_error(data: SnapmakerPrinterData, ps: dict[str, Any]) -> None:
    """print_stats ``message`` and Snapmaker's ``exception``."""
    if "message" in ps:
        data.print_stats.message = str(ps.get("message") or "")
    exc = ps.get("exception")
    if not isinstance(exc, dict):
        return
    code = _int(exc.get("code")) or 0
    message = str(exc.get("message") or "")
    if message == _DEFAULT_ERROR_MESSAGE:
        message = ""
    data.print_stats.error = PrintError(
        code=code,
        id=_int(exc.get("id")) or 0,
        index=_int(exc.get("index")) or 0,
        level=_int(exc.get("level")) or 0,
        message=message if code else "",
    )


def update_extruder_extras(extruder: ExtruderData, ext: dict[str, Any]) -> None:
    """Nozzle size and tool-change counters a U1 toolhead reports."""
    if "nozzle_diameter" in ext:
        try:
            extruder.nozzle_diameter = round(float(ext["nozzle_diameter"]), 2)
        except (TypeError, ValueError):
            extruder.nozzle_diameter = None
    for name in ("switch_count", "retry_count", "error_count"):
        if name in ext:
            setattr(extruder, name, _int(ext[name]))


def update_machine_state(data: SnapmakerPrinterData, st: dict[str, Any]) -> None:
    state = data.machine_state or MachineState()
    if "main_state" in st:
        state.main_state = _int(st["main_state"])
    if "action_code" in st:
        state.action_code = _int(st["action_code"])
    data.machine_state = state


def update_print_preferences(data: SnapmakerPrinterData, config: dict[str, Any]) -> None:
    present = [name for name in PRINT_PREFERENCE_FIELDS if name in config]
    if not present:
        return
    prefs = data.print_preferences or PrintPreferences()
    for name in present:
        value = config[name]
        if name == "filament_entangle_sen":
            prefs.filament_entangle_sen = value if value in ENTANGLE_SENSITIVITIES else None
        else:
            setattr(prefs, name, _bool(value))
    data.print_preferences = prefs


def update_defect_detection(data: SnapmakerPrinterData, st: dict[str, Any]) -> None:
    settings = data.defect_detection or DefectDetectionSettings()
    if "main_enable" in st:
        settings.enabled = _bool(st["main_enable"])
    for name in ("clean_bed", "noodle", "residue", "nozzle"):
        check = st.get(name)
        if isinstance(check, dict) and "enable" in check:
            setattr(settings, name, _bool(check["enable"]))
    # DEFECT_DETECTION_CONFIG SENSITIVITY= sets all checks alike; show the
    # spaghetti check's, the one most people care about.
    noodle = st.get("noodle")
    if isinstance(noodle, dict) and noodle.get("sensitivity") in DEFECT_SENSITIVITIES:
        settings.sensitivity = noodle["sensitivity"]
    data.defect_detection = settings


def update_feeder(data: SnapmakerPrinterData, st: dict[str, Any]) -> None:
    """A feeder module reports one dict per channel, keyed "extruder<N>"."""
    for key, channel in st.items():
        if not isinstance(channel, dict) or not key.startswith("extruder"):
            continue
        index = _int(key[len("extruder"):] or 0)
        if index is None:
            continue
        feeder = data.feeders.setdefault(index, FeederChannel())
        if "module_exist" in channel:
            feeder.module_present = _bool(channel["module_exist"])
        if "filament_detected" in channel:
            feeder.filament_detected = _bool(channel["filament_detected"])
        if "disable_auto" in channel:
            feeder.auto = not channel["disable_auto"]
        for field_name, attr in (
            ("channel_state", "state"),
            ("channel_error", "error"),
            ("channel_action_state", "action"),
        ):
            if field_name in channel:
                setattr(feeder, attr, _text(channel[field_name]))


def _spool_tag(info: dict[str, Any]) -> SpoolTag:
    diameter = _positive(info.get("DIAMETER"))
    made = str(info.get("MF_DATE") or "")
    manufactured = None
    if len(made) == 8 and made.isdigit() and made != _UNSET_DATE:
        manufactured = f"{made[:4]}-{made[4:6]}-{made[6:]}"
    return SpoolTag(
        manufacturer=_text(info.get("MANUFACTURER")) or _text(info.get("VENDOR")),
        # The tag stores hundredths of a millimetre (175 = 1.75 mm)
        diameter=round(diameter / 100, 2) if diameter else None,
        weight=_positive(info.get("WEIGHT")),
        length=_positive(info.get("LENGTH")),
        drying_temperature=_positive(info.get("DRYING_TEMP")),
        drying_time=_positive(info.get("DRYING_TIME")),
        nozzle_temperature_min=_positive(info.get("HOTEND_MIN_TEMP")),
        nozzle_temperature_max=_positive(info.get("HOTEND_MAX_TEMP")),
        bed_temperature=_positive(info.get("BED_TEMP")),
        manufactured=manufactured,
        sku=_positive(info.get("SKU")),
    )


def update_spool_tags(data: SnapmakerPrinterData, st: dict[str, Any]) -> None:
    info = st.get("info")
    if not isinstance(info, list):
        return
    for index, tag in enumerate(info[:4]):
        if isinstance(tag, dict):
            data.spool_tags[index] = _spool_tag(tag)


def update_generic_fan(fan: Optional[GenericFan], st: dict[str, Any]) -> GenericFan:
    fan = fan or GenericFan()
    if "speed" in st:
        fan.speed = round(float(st["speed"] or 0) * 100, 1)
    if "rpm" in st:
        fan.rpm = None if st["rpm"] is None else round(float(st["rpm"]))
    return fan


def cpu_temperature(params: Any) -> Optional[float]:
    """CPU temperature from a notify_proc_stat_update (whole degrees)."""
    info = params[0] if isinstance(params, list) and params else params
    if not isinstance(info, dict):
        return None
    temp = info.get("cpu_temp")
    if not isinstance(temp, (int, float)):
        return None
    return float(round(temp))


def update_disk_usage(host: HostStats, result: Any) -> None:
    usage = result.get("disk_usage") if isinstance(result, dict) else None
    if not isinstance(usage, dict):
        return
    host.storage_free = _int(usage.get("free"))
    host.storage_total = _int(usage.get("total"))


def update_last_job(host: HostStats, result: Any) -> None:
    jobs = result.get("jobs") if isinstance(result, dict) else None
    if not isinstance(jobs, list) or not jobs or not isinstance(jobs[0], dict):
        return
    job = jobs[0]
    host.last_job = _text(job.get("filename"))
    host.last_job_status = _text(job.get("status"))
    end = job.get("end_time")
    host.last_job_end = float(end) if isinstance(end, (int, float)) and end > 0 else None
