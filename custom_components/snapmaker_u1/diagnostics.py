"""Diagnostics support for the Snapmaker U1 integration.

Accessible via Settings → Devices & Services → Snapmaker U1 → Download diagnostics.
Sensitive values (API key, serial number, credentials in camera URLs) are
redacted, for printers and for PopStatus / PopKnomi entries alike.
"""
from __future__ import annotations

import dataclasses
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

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


def _redact_url(url: Any) -> Any:
    """A URL without the user name and password some webcam URLs carry."""
    if not isinstance(url, str) or "@" not in url:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return REDACTED
    if not (parts.username or parts.password):
        return url
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{REDACTED}@{host}" + (f":{parts.port}" if parts.port else "")
    return urlunsplit(parts._replace(netloc=netloc))


def _redact_webcam(info: Any) -> Any:
    if not isinstance(info, dict):
        return info
    return {
        key: _redact_url(value) if "url" in key else value for key, value in info.items()
    }


def _timestamp(value: Any) -> str | None:
    """A Unix timestamp as ISO 8601 (UTC), for people reading the file."""
    if not isinstance(value, (int, float)):
        return None
    return dt_util.utc_from_timestamp(value).isoformat()


def _connection(coordinator: SnapmakerDataUpdateCoordinator) -> dict[str, Any]:
    """How the printer connection is doing: WebSocket and fallback polling."""
    client = coordinator.client
    stats: dict[str, Any] = dict(client.connection_stats) if client else {
        "websocket_connected": False
    }
    for key in ("last_error_at", "last_connected_at"):
        if key in stats:
            stats[key] = _timestamp(stats[key])
    last_exception = getattr(coordinator, "last_exception", None)
    stats["last_update_success"] = bool(coordinator.last_update_success)
    stats["last_poll_error"] = (
        (str(last_exception) or type(last_exception).__name__)
        if last_exception
        else None
    )
    interval = coordinator.update_interval
    stats["poll_interval_s"] = interval.total_seconds() if interval else None
    return stats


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
            "config_entry": async_redact_data(dict(entry.data), _REDACT),
            "host": client.host if client else entry.data.get("host"),
            "state": _state_snapshot(client.data) if client else None,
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
        "connection": _connection(coordinator),
        "moonraker_components": (
            coordinator.client.moonraker_components if coordinator.client else []
        ),
        "klipper_objects": (
            coordinator.client.klipper_objects if coordinator.client else None
        ),
        "camera": {
            "snapshot_url": _redact_url(
                coordinator.client.camera_snapshot_url if coordinator.client else ""
            ),
            "stream_url": _redact_url(
                coordinator.client.camera_stream_url if coordinator.client else ""
            ),
            "moonraker_webcam": _redact_webcam(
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
