"""More printer state: bed mesh, timelapse, tangle factor, host load, cloud downloads.

Field names from the U1's Klipper and Moonraker source:
- ``bed_mesh``: ``profile_name`` and ``mesh_matrix`` (stock Klipper)
- ``timelapse``: ``is_active`` while the printer's own timelapse records
- ``filament_entangle_detect e<N>_filament``: ``detect_factor``, set with
  ``SET_FILAMENT_ENTANGLE_DETECT_FACTOR SENSOR=e<N>_filament DETECT_FACTOR=``
  (minimum 0.5, default 1.0)
- Moonraker ``notify_proc_stat_update``: ``system_cpu_usage`` {"cpu": %, ...}
  and ``system_memory`` {total, available, used} in kB
- Moonraker ``notify_file_pull_progress`` (Snapmaker cloud component): a
  download from the Snapmaker app or cloud, {state, percent, path,
  auto_start, message}
- ``/server/files/get_userdata_space`` (POST): free and total space in MiB
"""
from __future__ import annotations

import re
from typing import Any, Optional

from .models import BedMesh, CloudDownload, HostStats, SnapmakerPrinterData

BED_MESH_OBJECT = "bed_mesh"
BED_MESH_FIELDS = ("profile_name", "mesh_matrix", "profiles")
TIMELAPSE_OBJECT = "timelapse"
TANGLE_DETECT_PREFIX = "filament_entangle_detect "
TANGLE_FACTOR_MIN = 0.5
TANGLE_FACTOR_MAX = 5.0

_RE_TANGLE_SENSOR = re.compile(r"^filament_entangle_detect e(\d+)_filament$")
_MIB = 1024 * 1024


def tangle_sensor_index(name: str) -> Optional[int]:
    """Nozzle index of a ``filament_entangle_detect e<N>_filament`` object."""
    match = _RE_TANGLE_SENSOR.match(name)
    return int(match.group(1)) if match else None


def tangle_sensor_name(index: int) -> str:
    return f"e{index}_filament"


def update_bed_mesh(data: SnapmakerPrinterData, st: dict[str, Any]) -> None:
    mesh = data.bed_mesh or BedMesh()
    if "profile_name" in st:
        mesh.profile = st["profile_name"] or None
    if "mesh_matrix" in st:
        mesh.range, mesh.points = _mesh_range(st["mesh_matrix"])
    if "profiles" in st:
        profiles = st["profiles"]
        mesh.profiles = sorted(str(p) for p in profiles) if isinstance(profiles, dict) else []
    data.bed_mesh = mesh


def _mesh_range(matrix: Any) -> tuple[Optional[float], int]:
    """Highest minus lowest point of the mesh, in mm, and the point count."""
    if not isinstance(matrix, list):
        return None, 0
    values = [
        float(z)
        for row in matrix
        if isinstance(row, list)
        for z in row
        if isinstance(z, (int, float))
    ]
    if not values:
        return None, 0
    return round(max(values) - min(values), 3), len(values)


def update_timelapse(data: SnapmakerPrinterData, st: dict[str, Any]) -> None:
    if "is_active" in st:
        data.timelapse_recording = bool(st["is_active"])


def update_tangle_factor(data: SnapmakerPrinterData, index: int, st: dict[str, Any]) -> None:
    factor = st.get("detect_factor")
    if isinstance(factor, (int, float)):
        data.tangle_factors[index] = float(factor)


def update_host_load(host: HostStats, params: Any) -> bool:
    """CPU and memory use from a notify_proc_stat_update. True if changed."""
    info = params[0] if isinstance(params, list) and params else params
    if not isinstance(info, dict):
        return False
    before = (host.cpu_usage, host.memory_usage)
    cpu = info.get("system_cpu_usage")
    if isinstance(cpu, dict) and isinstance(cpu.get("cpu"), (int, float)):
        host.cpu_usage = float(round(cpu["cpu"]))
    memory = info.get("system_memory")
    if isinstance(memory, dict):
        total, used = memory.get("total"), memory.get("used")
        if isinstance(total, (int, float)) and isinstance(used, (int, float)) and total > 0:
            host.memory_usage = float(round(used / total * 100))
    return (host.cpu_usage, host.memory_usage) != before


def update_userdata_space(host: HostStats, result: Any) -> bool:
    """Storage from get_userdata_space (MiB). False if the answer is unusable."""
    if not isinstance(result, dict) or result.get("state") not in (None, "success"):
        return False
    free, total = result.get("free_space"), result.get("total_space")
    if not isinstance(free, (int, float)) or not isinstance(total, (int, float)) or total <= 0:
        return False
    host.storage_free = int(free) * _MIB
    host.storage_total = int(total) * _MIB
    return True


def update_cloud_download(data: SnapmakerPrinterData, params: Any) -> None:
    info = params[0] if isinstance(params, list) and params else params
    if not isinstance(info, dict) or not isinstance(info.get("state"), str):
        return
    previous = data.cloud_download
    state = info["state"]
    percent = info.get("percent")
    if not isinstance(percent, (int, float)):
        # Only "downloading" events carry a percentage
        percent = 100 if state == "ready" else None
    data.cloud_download = CloudDownload(
        state=state,
        percent=percent,
        path=info.get("path") or (previous.path if previous else None),
        auto_start=bool(info.get("auto_start", False)),
        message=info.get("message") or None,
    )
