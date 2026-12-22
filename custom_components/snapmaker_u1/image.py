"""Image platform: preview thumbnail of the file being printed, and the print snapshot."""
from __future__ import annotations

import asyncio
import logging
import time

import aiohttp
from homeassistant.components.image import ImageEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN, unique_id_prefix
from .pysnapmaker import SnapmakerAuthError
from .pysnapmaker.const import STATE_PAUSED, STATE_PRINTING
from .coordinator import SnapmakerDataUpdateCoordinator
from .print_snapshot import PrintSnapshotImage
from .sensor import SnapmakerBaseEntity

_LOGGER = logging.getLogger(__name__)

# After a failed preview download, wait this long (seconds) before asking the
# printer again: the frontend requests the image on every dashboard load.
PREVIEW_RETRY_DELAY = 60


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: SnapmakerDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [SnapmakerPrintPreview(hass, coordinator), PrintSnapshotImage(hass, coordinator)]
    )


class SnapmakerPrintPreview(SnapmakerBaseEntity, ImageEntity):
    """Thumbnail embedded by the slicer in the current (or last) G-code file.

    The image is fetched from Moonraker when first requested and cached until
    the file name changes. With no file, there is no image. A file without a
    thumbnail is remembered as such, and a failed download isn't retried for
    PREVIEW_RETRY_DELAY, so a dashboard doesn't make the printer look the file
    up again on every load.
    """

    _attr_translation_key = "print_preview"
    _attr_content_type = "image/png"

    def __init__(
        self, hass: HomeAssistant, coordinator: SnapmakerDataUpdateCoordinator
    ) -> None:
        SnapmakerBaseEntity.__init__(self, coordinator)
        ImageEntity.__init__(self, hass)
        self._attr_unique_id = f"{unique_id_prefix(coordinator.entry)}print_preview"
        self._filename: str | None = None
        self._image: bytes | None = None
        # The current file has no thumbnail (until the file changes)
        self._no_preview = False
        # time.monotonic() before which a failed download isn't retried
        self._retry_at = 0.0
        self._print_state: str | None = None
        self._track_filename()

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        return {"filename": self._filename}

    @callback
    def _handle_coordinator_update(self) -> None:
        self._track_filename()
        super()._handle_coordinator_update()

    def _track_filename(self) -> None:
        """Drop the cached image when a different file is loaded.

        Also when a new print of the same file starts: it may have been
        sliced again and uploaded under the same name. Not on resume.
        """
        data = self.coordinator.data
        filename = (data.print_stats.filename if data else "") or None
        state = data.print_stats.state if data else None
        previous_state, self._print_state = self._print_state, state
        new_print = (
            state == STATE_PRINTING
            and previous_state is not None
            and previous_state not in (STATE_PRINTING, STATE_PAUSED)
        )
        if filename == self._filename and self._attr_image_last_updated and not new_print:
            return
        self._filename = filename
        self._image = None
        self._no_preview = False
        self._retry_at = 0.0
        self._attr_image_last_updated = dt_util.utcnow()

    async def async_image(self) -> bytes | None:
        filename = self._filename
        client = self.coordinator.client
        if self._image is not None or not filename or client is None:
            return self._image
        if self._no_preview or time.monotonic() < self._retry_at:
            return None
        try:
            result = await client.fetch_thumbnail(filename)
        except (
            aiohttp.ClientError,
            asyncio.TimeoutError,
            ValueError,
            SnapmakerAuthError,
        ) as exc:
            _LOGGER.debug(
                "No preview for %s: %s; trying again in %ss",
                filename,
                exc,
                PREVIEW_RETRY_DELAY,
            )
            if filename == self._filename:
                self._retry_at = time.monotonic() + PREVIEW_RETRY_DELAY
            return None
        if filename != self._filename:
            return None  # a different file was loaded meanwhile
        if result is None:
            self._no_preview = True
            return None
        self._image, self._attr_content_type = result
        return self._image
