"""Diagnostics support for the Snapmaker U1 integration.

Accessible via Settings → Devices & Services → Snapmaker U1 → Download diagnostics.
Sensitive values (API key) are automatically redacted.
"""
from __future__ import annotations

import dataclasses
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_API_KEY,
    CONF_ENTRY_TYPE,
    CONF_SERIAL,
    DATA_POPSTATUS,
    DOMAIN,
    is_accessory_entry,
)
from .coordinator import SnapmakerDataUpdateCoordinator

# The serial number is redacted too: diagnostics often end up in public issues
_REDACT = {CONF_API_KEY, CONF_SERIAL}


def _state_snapshot(data: Any) -> dict[str, Any] | None:
    """Everything the integration knows about the printer, for bug reports."""
    if data is None:
        return None
    try:
        return async_redact_data(dataclasses.asdict(data), _REDACT)
    except Exception as exc:  # noqa: BLE001 - diagnostics must still download
        return {"error": f"Could not read the state: {exc}"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    if is_accessory_entry(entry):
        client = hass.data.get(DATA_POPSTATUS, {}).get(entry.entry_id)
        return {
            "entry_type": entry.data[CONF_ENTRY_TYPE],
            "host": client.host if client else entry.data.get("host"),
            "state": dataclasses.asdict(client.data) if client else None,
        }
    coordinator: SnapmakerDataUpdateCoordinator | None = hass.data.get(DOMAIN, {}).get(
        entry.entry_id
    )
    if coordinator is None:
        # Printer off and setup retrying, or setup failed: that's when the
        # configuration is most needed.
        return {
            "config": async_redact_data(dict(entry.data), _REDACT),
            "options": dict(entry.options),
            "state": entry.state.value,
            "loaded": False,
        }
    data = coordinator.data

    config_info = async_redact_data(dict(entry.data), _REDACT)

    extruder_info: dict[str, Any] = {}
    if data:
        for key, ext in data.extruders.items():
            extruder_info[key] = {
                "temperature": ext.temperature,
                "target": ext.target,
                "power": round(ext.power, 3),
                "can_extrude": ext.can_extrude,
            }

    return {
        "config_entry": config_info,
        "options": dict(entry.options),
        "state": _state_snapshot(data),
        "printer": {
            "name": data.printer_name if data else "unknown",
            "firmware_version": data.firmware_version if data else "unknown",
            "klipper_state": data.klipper_state if data else "unknown",
            "klipper_message": data.klipper_message if data else "",
            "extruder_count": data.extruder_count if data else 0,
        },
        "connection": {
            "websocket_connected": (
                coordinator.client.connected
                if coordinator.client
                else False
            ),
        },
        "camera": {
            "snapshot_url": (
                coordinator.client.camera_snapshot_url if coordinator.client else ""
            ),
            "stream_url": (
                coordinator.client.camera_stream_url if coordinator.client else ""
            ),
            "moonraker_webcam": (
                coordinator.client.webcam_info if coordinator.client else None
            ),
        },
        "print_job": {
            "state": data.print_stats.state if data else "unknown",
            "filename": data.print_stats.filename if data else "",
            "progress_pct": data.print_progress_pct if data else 0,
            "current_layer": data.print_stats.current_layer if data else 0,
            "total_layers": data.print_stats.total_layer if data else 0,
            "print_duration_s": int(data.print_stats.print_duration) if data else 0,
            "filament_used_mm": round(data.print_stats.filament_used, 1) if data else 0,
        },
        "temperatures": {
            "bed": {
                "current": data.heater_bed.temperature if data else 0,
                "target": data.heater_bed.target if data else 0,
                "power": round(data.heater_bed.power, 3) if data else 0,
            },
            "extruders": extruder_info,
        },
        "toolhead": {
            "position": data.toolhead.position if data else [0, 0, 0, 0],
            "homed_axes": data.toolhead.homed_axes if data else "",
        },
        "fan": {
            "speed_pct": data.fan.speed if data else 0,
        },
        "top_cover": (
            dataclasses.asdict(data.top_cover) if data and data.top_cover else None
        ),
    }
