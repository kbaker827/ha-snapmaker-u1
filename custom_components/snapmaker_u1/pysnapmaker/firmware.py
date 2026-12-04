"""Reading the U1's answer to a firmware update check.

The stock firmware asks Snapmaker Cloud for new firmware through its own
system service (``unisrv``). Moonraker passes ``system.upgrade_check_remote``
on to it over MQTT and returns its result. Snapmaker doesn't document that
result; the shape handled here follows Snapmaker's ``api/device/firmware/latest``
reply as mirrored by the U1 Extended Firmware project
(``{"code": 200, "data": {"version": ..., "note": ..., "name": ...}}``, with
``data: null`` for "no update"), and also accepts the descriptor on its own.
Anything else is "unknown" rather than a guess.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class FirmwareUpdateInfo:
    """Result of a firmware update check."""

    # None: no update available (the installed version is the latest)
    latest_version: Optional[str]
    title: Optional[str] = None
    release_url: Optional[str] = None


def parse_upgrade_check(result: Any) -> FirmwareUpdateInfo | None:
    """Turn the printer's upgrade-check result into update info.

    Returns None when the reply can't be read (not signed in to Snapmaker
    Cloud, the check failed, or an unknown format).
    """
    if not isinstance(result, dict):
        return None
    if str(result.get("state", "")).lower() in ("failed", "error"):
        return None
    if "data" in result:
        code = result.get("code", 200)
        if code not in (200, "200", 0, "0"):
            return None
        result = result["data"]
        if result is None:
            return FirmwareUpdateInfo(latest_version=None)
        if not isinstance(result, dict):
            return None
    version = result.get("version")
    if not isinstance(version, str) or not version.strip():
        return None
    note = result.get("note")
    name = result.get("name")
    return FirmwareUpdateInfo(
        latest_version=version.strip().removeprefix("v"),
        title=name if isinstance(name, str) and name else None,
        release_url=note if isinstance(note, str) and note.startswith("http") else None,
    )
