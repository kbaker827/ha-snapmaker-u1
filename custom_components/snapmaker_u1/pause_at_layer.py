"""Pause at Layer: pause the running print when it reaches a chosen layer.

Handy for a colour swap, or for dropping a magnet or nut into a print. The
coordinator watches the layer counter and pauses the print when it reaches
the layer set here, then sets this back to 0 (off). If the printer does not
pause, the setting stays, and a repair issue and the
snapmaker_u1_pause_at_layer_failed event say so. Needs a slicer that
reports layers (SET_PRINT_STATS_INFO, as the U1 profiles do).
"""
from __future__ import annotations

from homeassistant.components.number import NumberMode, RestoreNumber
from homeassistant.const import EntityCategory
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN, pause_failed_issue_id, unique_id_prefix
from .helpers import translated_error
from .coordinator import SnapmakerDataUpdateCoordinator
from .pysnapmaker.const import STATE_PAUSED, STATE_PRINTING
from .sensor import SnapmakerBaseEntity

MAX_PAUSE_LAYER = 10000


def pause_layer(coordinator: SnapmakerDataUpdateCoordinator) -> int:
    """The layer to pause at, 0 when off."""
    layer = getattr(coordinator, "pause_at_layer", 0)
    return layer if isinstance(layer, int) else 0


class PauseAtLayerNumber(SnapmakerBaseEntity, RestoreNumber):
    """Layer at which the running (or next) print pauses, 0 = off."""

    _attr_translation_key = "pause_at_layer"
    _attr_icon = "mdi:layers-outline"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = MAX_PAUSE_LAYER
    _attr_native_step = 1

    def __init__(self, coordinator: SnapmakerDataUpdateCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{unique_id_prefix(coordinator.entry)}pause_at_layer"

    @property
    def available(self) -> bool:
        """Can be set before the printer is on, for the next print."""
        return True

    @property
    def native_value(self) -> int:
        return pause_layer(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, int | None]:
        data = self.coordinator.data
        return {"current_layer": data.print_stats.current_layer if data else None}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Survives a Home Assistant restart in the middle of a long print
        last = await self.async_get_last_number_data()
        if last is None or not last.native_value:
            return
        layer = round(last.native_value)
        data = self.coordinator.data
        current = (data.print_stats.current_layer or 0) if data else 0
        if data is not None and data.print_stats.state in (
            STATE_PRINTING,
            STATE_PAUSED,
        ) and layer <= current:
            # Passed while Home Assistant was down: don't pause the next print
            return
        self.coordinator.pause_at_layer = layer

    async def async_set_native_value(self, value: float) -> None:
        layer = max(0, min(MAX_PAUSE_LAYER, round(value)))
        data = self.coordinator.data
        if layer and data is not None and data.print_stats.state in (
            STATE_PRINTING,
            STATE_PAUSED,
        ):
            current = data.print_stats.current_layer or 0
            if layer <= current:
                raise translated_error(
                    ServiceValidationError, "print_layer_passed", layer=current
                )
        self.coordinator.pause_at_layer = layer
        # A new setting answers an earlier "the print did not pause" issue.
        ir.async_delete_issue(
            self.hass, DOMAIN, pause_failed_issue_id(self.coordinator.entry)
        )
        self.async_write_ha_state()
