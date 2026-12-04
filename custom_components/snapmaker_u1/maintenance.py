"""Usage counters for maintenance reminders.

The U1 counts tool changes per toolhead (shown as T<n> Tool Changes), but no
heater time, filament or fan run time. Home Assistant counts those from the
live data while it is watching:

- per nozzle: time its heater had a target (wear on heater and thermistor),
  filament pushed through it (taken from the print's filament use while that
  tool was active) and its part-cooling fan's run time;
- the part-cooling fans' total run time. Klipper's ``fan`` is always the
  active toolhead's fan, so its run time is put on the active tool.

Counters are saved per printer and survive restarts. A reset button per
nozzle and for the fan starts them again after a replacement.
"""
from __future__ import annotations

import time
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .pysnapmaker.const import STATE_PAUSED, STATE_PRINTING
from .pysnapmaker.models import SnapmakerPrinterData

STORAGE_VERSION = 1
# Save at most this often while counters change (seconds)
SAVE_DELAY = 60
# A gap longer than this between updates (printer offline, Home Assistant
# busy or asleep) isn't counted: nothing is known about that time. The
# coordinator ticks the tracker more often than this while connected.
MAX_STEP = 60.0

PART_FAN = "part_fan"
HEATER_SECONDS = "heater_seconds"
FILAMENT_MM = "filament_mm"
FAN_SECONDS = "fan_seconds"  # per nozzle: its part fan
RUN_SECONDS = "run_seconds"


def _store(hass: HomeAssistant, entry_id: str) -> Store:
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.maintenance.{entry_id}")


async def async_remove_counters(hass: HomeAssistant, entry_id: str) -> None:
    """Delete a removed printer's saved counters."""
    await _store(hass, entry_id).async_remove()


def extruder_key(index: int) -> str:
    """Klipper object name of nozzle T<index>."""
    return "extruder" if index == 0 else f"extruder{index}"


class MaintenanceTracker:
    """Accumulates usage counters from coordinator updates."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store = _store(hass, entry_id)
        # {"extruder": {"heater_seconds": .., "filament_mm": ..}, "part_fan": {...}}
        self._counters: dict[str, dict[str, float]] = {}
        self._last_update: float | None = None
        # What was running since the previous update: elapsed time is
        # counted against the state the printer was in during it.
        self._heated: tuple[str, ...] = ()
        self._fan_on = False
        self._fan_tool = "extruder"
        self._last_filament: float | None = None
        self._last_filename: str | None = None

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        counters = stored.get("counters") if isinstance(stored, dict) else None
        if isinstance(counters, dict):
            self._counters = {
                str(part): {
                    str(name): float(value)
                    for name, value in values.items()
                    if isinstance(value, (int, float))
                }
                for part, values in counters.items()
                if isinstance(values, dict)
            }

    async def async_save_now(self) -> None:
        await self._store.async_save(self._data_to_save())

    def _data_to_save(self) -> dict[str, Any]:
        return {"counters": self._counters}

    def value(self, part: str, name: str) -> float:
        return self._counters.get(part, {}).get(name, 0.0)

    def reset(self, part: str) -> None:
        """Start a part's counters again (e.g. after fitting a new nozzle)."""
        self._counters.pop(part, None)
        self._store.async_delay_save(self._data_to_save, 0)

    def _add(self, part: str, name: str, amount: float) -> None:
        if amount <= 0:
            return
        values = self._counters.setdefault(part, {})
        values[name] = values.get(name, 0.0) + amount

    def update(self, data: SnapmakerPrinterData, now: float | None = None) -> None:
        """Count the time since the previous update, and new filament use."""
        now = time.monotonic() if now is None else now
        step = 0.0 if self._last_update is None else now - self._last_update
        self._last_update = now
        changed = False

        if 0 < step <= MAX_STEP:
            for key in self._heated:
                self._add(key, HEATER_SECONDS, step)
                changed = True
            if self._fan_on:
                self._add(PART_FAN, RUN_SECONDS, step)
                self._add(self._fan_tool, FAN_SECONDS, step)
                changed = True
        self._heated = tuple(
            key for key, extruder in data.extruders.items() if extruder.target > 0
        )
        self._fan_on = data.fan.speed > 0
        self._fan_tool = data.toolhead.active_extruder or "extruder"

        changed |= self._count_filament(data)
        if changed:
            self._store.async_delay_save(self._data_to_save, SAVE_DELAY)

    def _count_filament(self, data: SnapmakerPrinterData) -> bool:
        stats = data.print_stats
        if stats.state not in (STATE_PRINTING, STATE_PAUSED):
            self._last_filament = None
            self._last_filename = None
            return False
        used = stats.filament_used
        if (
            self._last_filament is None
            or stats.filename != self._last_filename
            or used < self._last_filament
        ):
            # First look at this print (or a new one): start from here, so a
            # print already under way when Home Assistant started isn't
            # counted twice.
            self._last_filament = used
            self._last_filename = stats.filename
            return False
        delta = used - self._last_filament
        self._last_filament = used
        if delta <= 0:
            return False
        self._add(data.toolhead.active_extruder or "extruder", FILAMENT_MM, delta)
        return True
