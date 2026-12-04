"""Data models for the Snapmaker U1 (Moonraker/Klipper) printer."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from .const import KLIPPER_STARTUP, STATE_STANDBY

_LOGGER = logging.getLogger(__name__)


@dataclass
class ExtruderData:
    """Data for a single extruder/nozzle."""

    temperature: float = 0.0
    target: float = 0.0
    power: float = 0.0
    can_extrude: bool = False
    # Snapmaker toolhead data (None until the printer reports it)
    nozzle_diameter: Optional[float] = None  # mm
    switch_count: Optional[int] = None  # tool changes (picks) of this head
    retry_count: Optional[int] = None
    error_count: Optional[int] = None


@dataclass
class HeaterBedData:
    """Data for the heated bed."""

    temperature: float = 0.0
    target: float = 0.0
    power: float = 0.0


@dataclass
class ChamberHeaterData:
    """A Klipper ``heater_generic`` (e.g. a Panda Breath or DragonBreath)."""

    temperature: float = 0.0
    target: float = 0.0
    power: float = 0.0
    # Klipper accepts 0 (off) or a target between min_temp and max_temp.
    min_temp: float = 0.0
    max_temp: float = 80.0


@dataclass
class ChamberDeviceData:
    """State a chamber heater's Klipper module reports about the device.

    ``panda_breath`` (stock BIQU firmware) and ``dragonbreath`` (community
    firmware) share ``connected``; the rest is set only by the one that has it.
    """

    connected: Optional[bool] = None
    # DragonBreath
    fault: Optional[bool] = None
    inhibited: Optional[bool] = None
    fault_reason: Optional[str] = None
    heating: Optional[bool] = None
    element_temperature: Optional[float] = None  # PTC heater element
    blower_percent: Optional[int] = None
    blower_reason: Optional[str] = None
    chamber_status: Optional[str] = None
    element_status: Optional[str] = None
    firmware_version: Optional[str] = None
    # Panda Breath filament drying
    drying: Optional[bool] = None
    drying_temperature: Optional[int] = None
    drying_hours: Optional[int] = None
    drying_remaining: Optional[int] = None  # seconds


# Snapmaker's purifier modes (SET_PURIFIER_MODE MODE=...)
PURIFIER_MODE_IDLE = 0
PURIFIER_MODE_COOL = 1
PURIFIER_MODE_PREHEAT = 2
PURIFIER_MODE_HOT = 3


@dataclass
class TopCoverData:
    """The official Top Cover's air purifier (Klipper ``purifier`` object)."""

    detected: bool = False  # the cover is plugged in
    mode: int = PURIFIER_MODE_IDLE
    exhaust_speed: float = 0.0  # 0–1
    circulation_speed: float = 0.0  # 0–1
    circulation_rpm: Optional[float] = None
    exhaust_delay: int = 0  # seconds the fan keeps running after it's switched off
    circulation_delay: int = 0
    filter_seconds: float = 0.0  # circulation fan run time since the last reset
    desired_temp: float = 0.0


@dataclass
class FilamentSlot:
    """Filament loaded in one nozzle, as the U1 reports it.

    Comes from Snapmaker's ``print_task_config`` Klipper object, filled from
    the spool's RFID tag or from what was picked on the touchscreen.
    """

    vendor: str | None = None
    material: str | None = None  # e.g. "PLA"
    sub_type: str | None = None  # e.g. "Basic", "Matte"
    color: str | None = None  # "#RRGGBB"
    alpha: int = 255
    loaded: bool = False
    official: bool = False

    @property
    def name(self) -> str | None:
        """'PLA Basic', 'PETG' or None when nothing is known."""
        parts = [p for p in (self.material, self.sub_type) if p]
        return " ".join(parts) or None


@dataclass
class SpoolTag:
    """Details from a Snapmaker spool's RFID tag (``filament_detect``)."""

    manufacturer: Optional[str] = None
    diameter: Optional[float] = None  # mm
    weight: Optional[int] = None  # g
    length: Optional[int] = None  # m
    drying_temperature: Optional[int] = None  # °C
    drying_time: Optional[int] = None  # hours
    nozzle_temperature_min: Optional[int] = None  # °C
    nozzle_temperature_max: Optional[int] = None
    bed_temperature: Optional[int] = None
    manufactured: Optional[str] = None  # YYYY-MM-DD
    sku: Optional[int] = None


@dataclass
class PrintError:
    """Snapmaker's coded error for the current print (``print_stats.exception``).

    ``code`` 0 means no error. Snapmaker raises these for e.g. AI defect
    detection, feeder faults or a missing toolhead.
    """

    code: int = 0
    id: int = 0
    index: int = 0
    level: int = 0
    message: str = ""

    @property
    def active(self) -> bool:
        return self.code != 0


@dataclass
class PrintStats:
    """Current print job statistics."""

    state: str = STATE_STANDBY
    filename: str = ""
    total_duration: float = 0.0
    print_duration: float = 0.0
    filament_used: float = 0.0
    current_layer: int = 0
    total_layer: int = 0
    # Klipper's error text for a failed print, and Snapmaker's coded error
    message: str = ""
    error: PrintError = field(default_factory=PrintError)
    filament_total: float | None = None
    estimated_time: float | None = None


@dataclass
class VirtualSdCard:
    """Virtual SD card state (file progress)."""

    progress: float = 0.0
    is_active: bool = False
    file_position: int = 0
    file_size: int = 0
    # Snapmaker power-loss recovery: an interrupted print can be resumed
    # (None when the firmware doesn't report it)
    recoverable: Optional[bool] = None


@dataclass
class Toolhead:
    """Toolhead position and state."""

    position: list = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    homed_axes: str = ""
    max_velocity: float = 0.0
    max_accel: float = 0.0
    active_extruder: str = "extruder"


@dataclass
class FanData:
    """Part cooling fan data."""

    speed: float = 0.0


@dataclass
class IdleTimeout:
    """Idle timeout state."""

    state: str = "Idle"
    printing_time: float = 0.0


@dataclass
class GcodeMove:
    """Live G-code motion state (includes override factors)."""

    speed_factor: float = 1.0  # M220: 1.0 = 100 %
    extrude_factor: float = 1.0  # M221: 1.0 = 100 %


@dataclass
class FilamentSensor:
    """State of a single filament runout sensor."""

    enabled: bool = True
    filament_detected: bool = True  # True = filament present


@dataclass
class Webcam:
    """A camera the printer lists in Moonraker (internal, USB, ...)."""

    name: str
    snapshot_url: str
    stream_url: str
    primary: bool = False  # the first (internal) camera
    # RTSP stream from the Extended Firmware's camera service, if enabled
    rtsp_url: Optional[str] = None


@dataclass
class MachineState:
    """What the U1 is doing (Snapmaker's ``machine_state_manager``)."""

    main_state: Optional[int] = None
    action_code: Optional[int] = None


@dataclass
class PrintPreferences:
    """Per-print options in Snapmaker's ``print_task_config``.

    Set with SET_PRINT_PREFERENCES; the touchscreen and app show the same
    options when starting a print.
    """

    auto_bed_leveling: Optional[bool] = None
    flow_calibrate: Optional[bool] = None
    shaper_calibrate: Optional[bool] = None
    time_lapse_camera: Optional[bool] = None
    auto_replenish_filament: Optional[bool] = None
    replenish_ignore_color: Optional[bool] = None
    filament_entangle_detect: Optional[bool] = None
    filament_entangle_sen: Optional[str] = None  # low / medium / high
    end_led_turn_off: Optional[bool] = None


@dataclass
class DefectDetectionSettings:
    """AI camera checks (Snapmaker's ``defect_detection``)."""

    enabled: Optional[bool] = None  # main switch
    clean_bed: Optional[bool] = None  # plate is clear before printing
    noodle: Optional[bool] = None  # spaghetti
    residue: Optional[bool] = None  # leftovers on the plate
    nozzle: Optional[bool] = None  # read-only: no G-code sets it
    sensitivity: Optional[str] = None  # high / low


@dataclass
class FeederChannel:
    """One channel of a filament feeder module (``filament_feed left|right``)."""

    module_present: Optional[bool] = None
    filament_detected: Optional[bool] = None
    auto: Optional[bool] = None  # auto-feed on insert
    state: Optional[str] = None  # e.g. "load_feeding", "load_finish"
    error: Optional[str] = None  # "ok", "no_filament", "timeout", ...
    action: Optional[str] = None  # "load", "unload", "filament_runout", ...

    @property
    def has_error(self) -> bool:
        return self.error not in (None, "", "ok")


@dataclass
class GenericFan:
    """A Klipper ``fan_generic`` (e.g. the U1's cavity fan)."""

    speed: float = 0.0  # percent
    rpm: Optional[float] = None


@dataclass
class HostStats:
    """The printer's computer: Moonraker proc_stats, storage, last job."""

    cpu_temperature: Optional[float] = None
    storage_free: Optional[int] = None  # bytes
    storage_total: Optional[int] = None
    last_job: Optional[str] = None  # file name
    last_job_status: Optional[str] = None  # completed / cancelled / error ...
    last_job_end: Optional[float] = None  # Unix time
    cpu_usage: Optional[float] = None  # %
    memory_usage: Optional[float] = None  # % of RAM in use


@dataclass
class BedMesh:
    """The active Klipper bed mesh."""

    profile: Optional[str] = None
    range: Optional[float] = None  # mm, highest minus lowest point
    points: int = 0


@dataclass
class CloudDownload:
    """A file the printer downloads from the Snapmaker app or cloud."""

    state: str = "idle"  # downloading / extracting / ready / error / cancel ...
    percent: Optional[float] = None
    path: Optional[str] = None
    auto_start: bool = False
    message: Optional[str] = None


@dataclass
class HistoryTotals:
    """Lifetime job totals kept by Moonraker's [history] component."""

    total_jobs: int = 0
    total_time: float = 0.0  # seconds, including heating and pauses
    total_print_time: float = 0.0  # seconds actually printing
    total_filament_used: float = 0.0  # mm
    longest_job: float = 0.0  # seconds
    longest_print: float = 0.0  # seconds


@dataclass
class ExcludeObjectData:
    """Klipper ``exclude_object``: the labelled objects of the current print."""

    objects: list[str] = field(default_factory=list)
    excluded: list[str] = field(default_factory=list)
    current: Optional[str] = None

    @property
    def remaining(self) -> list[str]:
        return [o for o in self.objects if o not in self.excluded]


@dataclass
class Webcam:
    """A camera the printer lists in Moonraker (internal, USB, ...)."""

    name: str
    snapshot_url: str
    stream_url: str
    primary: bool = False  # the first (internal) camera
    # RTSP stream from the Extended Firmware's camera service, if enabled
    rtsp_url: Optional[str] = None


@dataclass
class MachineState:
    """What the U1 is doing (Snapmaker's ``machine_state_manager``)."""

    main_state: Optional[int] = None
    action_code: Optional[int] = None


@dataclass
class PrintPreferences:
    """Per-print options in Snapmaker's ``print_task_config``.

    Set with SET_PRINT_PREFERENCES; the touchscreen and app show the same
    options when starting a print.
    """

    auto_bed_leveling: Optional[bool] = None
    flow_calibrate: Optional[bool] = None
    shaper_calibrate: Optional[bool] = None
    time_lapse_camera: Optional[bool] = None
    auto_replenish_filament: Optional[bool] = None
    replenish_ignore_color: Optional[bool] = None
    filament_entangle_detect: Optional[bool] = None
    filament_entangle_sen: Optional[str] = None  # low / medium / high
    end_led_turn_off: Optional[bool] = None


@dataclass
class DefectDetectionSettings:
    """AI camera checks (Snapmaker's ``defect_detection``)."""

    enabled: Optional[bool] = None  # main switch
    clean_bed: Optional[bool] = None  # plate is clear before printing
    noodle: Optional[bool] = None  # spaghetti
    residue: Optional[bool] = None  # leftovers on the plate
    nozzle: Optional[bool] = None  # read-only: no G-code sets it
    sensitivity: Optional[str] = None  # high / low


@dataclass
class FeederChannel:
    """One channel of a filament feeder module (``filament_feed left|right``)."""

    module_present: Optional[bool] = None
    filament_detected: Optional[bool] = None
    auto: Optional[bool] = None  # auto-feed on insert
    state: Optional[str] = None  # e.g. "load_feeding", "load_finish"
    error: Optional[str] = None  # "ok", "no_filament", "timeout", ...
    action: Optional[str] = None  # "load", "unload", "filament_runout", ...

    @property
    def has_error(self) -> bool:
        return self.error not in (None, "", "ok")


@dataclass
class GenericFan:
    """A Klipper ``fan_generic`` (e.g. the U1's cavity fan)."""

    speed: float = 0.0  # percent
    rpm: Optional[float] = None


@dataclass
class HostStats:
    """The printer's computer: Moonraker proc_stats, storage, last job."""

    cpu_temperature: Optional[float] = None
    storage_free: Optional[int] = None  # bytes
    storage_total: Optional[int] = None
    last_job: Optional[str] = None  # file name
    last_job_status: Optional[str] = None  # completed / cancelled / error ...
    last_job_end: Optional[float] = None  # Unix time
    cpu_usage: Optional[float] = None  # %
    memory_usage: Optional[float] = None  # % of RAM in use


@dataclass
class BedMesh:
    """The active Klipper bed mesh."""

    profile: Optional[str] = None
    range: Optional[float] = None  # mm, highest minus lowest point
    points: int = 0


@dataclass
class CloudDownload:
    """A file the printer downloads from the Snapmaker app or cloud."""

    state: str = "idle"  # downloading / extracting / ready / error / cancel ...
    percent: Optional[float] = None
    path: Optional[str] = None
    auto_start: bool = False
    message: Optional[str] = None


@dataclass
class HistoryTotals:
    """Lifetime job totals kept by Moonraker's [history] component."""

    total_jobs: int = 0
    total_time: float = 0.0  # seconds, including heating and pauses
    total_print_time: float = 0.0  # seconds actually printing
    total_filament_used: float = 0.0  # mm
    longest_job: float = 0.0  # seconds
    longest_print: float = 0.0  # seconds


@dataclass
class ExcludeObjectData:
    """Klipper ``exclude_object``: the labelled objects of the current print."""

    objects: list[str] = field(default_factory=list)
    excluded: list[str] = field(default_factory=list)
    current: Optional[str] = None

    @property
    def remaining(self) -> list[str]:
        return [o for o in self.objects if o not in self.excluded]


@dataclass
class SnapmakerPrinterData:
    """Complete snapshot of Snapmaker U1 printer state."""

    # Klipper daemon state
    klipper_state: str = KLIPPER_STARTUP
    klipper_message: str = ""

    # Print job
    print_stats: PrintStats = field(default_factory=PrintStats)
    virtual_sdcard: VirtualSdCard = field(default_factory=VirtualSdCard)

    # Temperatures
    extruders: dict[str, ExtruderData] = field(default_factory=dict)
    heater_bed: HeaterBedData = field(default_factory=HeaterBedData)
    # Extra temperature sensors (e.g. "chamber", "mcu")
    chamber_sensors: dict[str, float] = field(default_factory=dict)
    # Chamber heaters {"heater_generic <name>": ChamberHeaterData}
    chamber_heaters: dict[str, ChamberHeaterData] = field(default_factory=dict)
    # Chamber filter / blower pins {"output_pin <name>": on}
    chamber_filters: dict[str, bool] = field(default_factory=dict)
    # Chamber heater device state {"panda_breath" | "dragonbreath": ...}
    chamber_devices: dict[str, ChamberDeviceData] = field(default_factory=dict)
    # Official Top Cover (None when the firmware has no purifier object)
    top_cover: Optional[TopCoverData] = None

    # Klipper exclude_object (None when Klipper has no [exclude_object])
    exclude_object: Optional[ExcludeObjectData] = None
    # Moonraker Spoolman: active spool (None = none set) and server link
    active_spool_id: Optional[int] = None
    spoolman_connected: Optional[bool] = None
    # Moonraker timelapse plugin
    timelapse_enabled: Optional[bool] = None
    last_timelapse: Optional[str] = None  # file name in the "timelapse" root

    # Motion / overrides
    toolhead: Toolhead = field(default_factory=Toolhead)
    gcode_move: GcodeMove = field(default_factory=GcodeMove)

    # Ancillary
    fan: FanData = field(default_factory=FanData)
    idle_timeout: IdleTimeout = field(default_factory=IdleTimeout)
    display_message: str = ""

    # Filament sensors  {object_key: FilamentSensor}
    filament_sensors: dict[str, FilamentSensor] = field(default_factory=dict)
    # Loaded filament per nozzle {0: FilamentSlot, ...}
    filament_slots: dict[int, FilamentSlot] = field(default_factory=dict)

    # File management
    available_files: list[str] = field(default_factory=list)

    # Hardware counts
    extruder_count: int = 0

    # Printer identity (from /printer/info)
    printer_name: str = "Snapmaker U1"
    firmware_version: str = ""
    # From /machine/system_info "product_info" (Snapmaker's Moonraker)
    product_firmware_version: Optional[str] = None
    serial_number: Optional[str] = None

    # Moonraker job history totals (None when [history] isn't loaded)
    history_totals: Optional[HistoryTotals] = None

    # Snapmaker firmware objects (None when the firmware doesn't have them)
    machine_state: Optional[MachineState] = None
    print_preferences: Optional[PrintPreferences] = None
    defect_detection: Optional[DefectDetectionSettings] = None
    cavity_fan: Optional[GenericFan] = None
    # Filament feeder channel and RFID tag per nozzle {0: ..., ...}
    feeders: dict[int, FeederChannel] = field(default_factory=dict)
    spool_tags: dict[int, SpoolTag] = field(default_factory=dict)
    host: HostStats = field(default_factory=HostStats)
    bed_mesh: Optional[BedMesh] = None
    # The printer's own timelapse (None when it has no timelapse object)
    timelapse_recording: Optional[bool] = None
    # Tangle detection factor per nozzle {0: 1.0, ...}
    tangle_factors: dict[int, float] = field(default_factory=dict)
    cloud_download: Optional[CloudDownload] = None

    # Work-light optimistic state
    work_light_on: bool = False

    # -------------------------------------------------------------------
    # Computed properties
    # -------------------------------------------------------------------

    @property
    def is_printing(self) -> bool:
        return self.print_stats.state == "printing"

    @property
    def is_paused(self) -> bool:
        return self.print_stats.state == "paused"

    @property
    def is_ready(self) -> bool:
        return self.klipper_state == "ready"

    @property
    def has_error(self) -> bool:
        return self.print_stats.state == "error" or self.klipper_state == "error"

    @property
    def print_progress_pct(self) -> float:
        """Print progress as a percentage (0–100)."""
        return round(self.virtual_sdcard.progress * 100, 1)

    @property
    def time_remaining(self) -> Optional[int]:
        """Estimated seconds remaining, or None when not calculable."""
        if not self.is_printing:
            return None
        if (
            self.print_stats.estimated_time
            and self.print_stats.filament_total
            and self.print_stats.filament_used is not None
        ):
            # Use the G-Code estimated time and filament total to estimate remaining time.
            total_estimated = self.print_stats.estimated_time
            pcg = self.print_stats.filament_used / self.print_stats.filament_total
            if pcg < 0:
                return None
            if pcg > 1.0:
                return 0
            return max(0, int(total_estimated * (1.0 - pcg)))
        else:
            # Fall back time remaining
            progress = self.virtual_sdcard.progress
            elapsed = self.print_stats.print_duration
            if progress <= 0 or elapsed <= 0:
                return None
            if progress >= 1.0:
                return 0
            total_estimated = elapsed / progress
            return max(0, int(total_estimated - elapsed))

    @property
    def speed_factor_pct(self) -> int:
        """Print speed override as a percentage (e.g. 100)."""
        return round(self.gcode_move.speed_factor * 100)

    @property
    def flow_rate_pct(self) -> int:
        """Extrusion flow-rate override as a percentage (e.g. 100)."""
        return round(self.gcode_move.extrude_factor * 100)

    @property
    def primary_extruder(self) -> Optional[ExtruderData]:
        return self.extruders.get("extruder")
