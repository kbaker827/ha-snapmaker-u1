"""Copy a timelapse video from the printer to Home Assistant's media folder.

The printer keeps only a few videos and its storage is small. A saved copy
shows up in the Media browser under My media → snapmaker_u1, and can be sent
in a notification or kept by Home Assistant's backups.
"""
from __future__ import annotations

import asyncio
import contextlib
import os
import uuid
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .pysnapmaker import SnapmakerClient

MEDIA_SUBFOLDER = DOMAIN
# Bytes gathered before each write, so a long video isn't thousands of jobs
WRITE_BATCH = 1 << 20


def media_folder(hass: HomeAssistant) -> Path:
    """Where saved timelapses go: <local media dir>/snapmaker_u1."""
    root = hass.config.media_dirs.get("local") or hass.config.path("media")
    return Path(root) / MEDIA_SUBFOLDER


def media_content_id(hass: HomeAssistant, path: Path) -> str | None:
    """Media browser ID of a saved video; None without a "local" media dir."""
    if "local" not in hass.config.media_dirs:
        return None
    return f"media-source://media_source/local/{MEDIA_SUBFOLDER}/{quote(path.name)}"


def video_name(filename: str) -> str:
    """The file name a video is saved under. Raises ValueError for a bad one."""
    name = PurePosixPath(filename.replace("\\", "/")).name
    if name in ("", ".", ".."):
        raise ValueError(f"Not a valid video file name: {filename!r}")
    return name


async def async_save_timelapse(
    hass: HomeAssistant, client: SnapmakerClient, filename: str
) -> Path:
    """Download ``filename`` from the printer's timelapse folder.

    Written to a temporary file of its own first and renamed when complete,
    so a failed, cancelled or simultaneous download never leaves a half video
    under the real name. Each write opens and closes the file, so no handle
    is left open when the call is cancelled. An existing copy is replaced.
    """
    target = media_folder(hass) / video_name(filename)
    partial = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
    try:
        await hass.async_add_executor_job(_start, partial)
        buffer = bytearray()
        async with contextlib.aclosing(client.stream_timelapse(filename)) as stream:
            async for chunk in stream:
                buffer += chunk
                if len(buffer) >= WRITE_BATCH:
                    await hass.async_add_executor_job(_append, partial, bytes(buffer))
                    buffer.clear()
        if buffer:
            await hass.async_add_executor_job(_append, partial, bytes(buffer))
        await hass.async_add_executor_job(os.replace, partial, target)
    except BaseException:
        # Clean up even while the call is being cancelled
        await asyncio.shield(hass.async_add_executor_job(_remove, partial))
        raise
    return target


def _start(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")


def _append(path: Path, data: bytes) -> None:
    with open(path, "ab") as handle:
        handle.write(data)


def _remove(path: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
