"""Preheat targets from the filament loaded in each nozzle.

A Snapmaker spool's RFID tag gives its own nozzle and bed temperatures. For
other spools, the material picked on the touchscreen selects a typical
starting point. The nozzle is heated to the low end of the range: enough to
load, purge or start, without cooking filament while you wait.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .models import SnapmakerPrinterData

MAX_NOZZLE_TEMP = 300
MAX_BED_TEMP = 120
# Used when the material is unknown: the coolest common one, so nothing burns
FALLBACK_MATERIAL = "PLA"

# (nozzle °C, bed °C) per material family, matched on the start of the name
MATERIAL_TEMPS: dict[str, tuple[int, int]] = {
    "PETG": (235, 70),
    "PCTG": (240, 70),
    "PLA": (200, 60),
    "ABS": (250, 100),
    "ASA": (250, 100),
    "HIPS": (240, 100),
    "TPU": (220, 40),
    "TPE": (220, 40),
    "PA": (260, 90),
    "NYLON": (260, 90),
    "PC": (270, 100),
    "PVA": (200, 60),
    "PET": (240, 70),
}


@dataclass
class PreheatPlan:
    """Bed target, and a nozzle target per extruder index."""

    bed: int | None = None
    nozzles: dict[int, int] = field(default_factory=dict)


def material_temps(material: str | None) -> tuple[int, int]:
    """Typical (nozzle, bed) temperatures for a material name like 'PLA-CF'."""
    name = (material or "").strip().upper()
    # Longest key first, so PETG wins over PET and PCTG over PC
    for key in sorted(MATERIAL_TEMPS, key=len, reverse=True):
        if name.startswith(key):
            return MATERIAL_TEMPS[key]
    return MATERIAL_TEMPS[FALLBACK_MATERIAL]


def plan_preheat(
    data: SnapmakerPrinterData,
    nozzle: int | None = None,
    bed: int | None = None,
) -> PreheatPlan:
    """Targets for every nozzle with filament loaded, and the bed.

    ``nozzle`` and ``bed`` override what the filament says. The bed goes to
    the warmest any loaded filament wants. Raises ValueError when no nozzle
    has filament loaded.
    """
    plan = PreheatPlan()
    bed_wanted: list[int] = []
    for index, slot in sorted(data.filament_slots.items()):
        if not slot.loaded:
            continue
        # Only a Snapmaker RFID spool's own tag: after a swap to another
        # spool, the old tag's values may still be reported.
        tag = data.spool_tags.get(index) if slot.official else None
        default_nozzle, default_bed = material_temps(slot.material)
        nozzle_temp = (tag.nozzle_temperature_min if tag else None) or default_nozzle
        bed_temp = (tag.bed_temperature if tag else None) or default_bed
        plan.nozzles[index] = min(nozzle if nozzle is not None else nozzle_temp, MAX_NOZZLE_TEMP)
        bed_wanted.append(bed_temp)
    if not plan.nozzles:
        raise ValueError("No nozzle has filament loaded: load a spool to preheat for it")
    plan.bed = min(bed if bed is not None else max(bed_wanted), MAX_BED_TEMP)
    return plan
