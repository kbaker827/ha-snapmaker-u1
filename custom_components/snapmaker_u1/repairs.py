"""Repair flows for the Snapmaker U1 integration.

``printer_moved``: a printer with an API key was announced (mDNS) at a new
address. The config flow doesn't follow it on its own, because that would send
the key to whoever announced the printer's serial number. This flow lets the
user confirm the move: it checks the new address reports the same serial
number, that the stored key works there, and then updates the entry.
"""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import CONF_API_KEY, CONF_HOST, CONF_PORT, CONF_SERIAL, DEFAULT_PORT
from .pysnapmaker.client import (
    CONNECTION_INVALID_AUTH,
    CONNECTION_OK,
    SnapmakerClient,
)


class PrinterMovedRepairFlow(RepairsFlow):
    """Move a printer entry to the address it was announced at."""

    def __init__(self, entry_id: str, host: str) -> None:
        self._entry_id = entry_id
        self._host = host

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> data_entry_flow.FlowResult:
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        if entry is None:
            return self.async_abort(reason="entry_removed")
        old_host = str(entry.data.get(CONF_HOST, ""))
        placeholders = {
            "printer": entry.title,
            "old_host": old_host,
            "new_host": self._host,
        }
        errors: dict[str, str] = {}
        if user_input is not None:
            error = await self._async_check_new_address(entry.data)
            if error is None:
                changes: dict[str, Any] = {
                    "data": {**entry.data, CONF_HOST: self._host}
                }
                if entry.title == f"Snapmaker U1 ({old_host})":
                    changes["title"] = f"Snapmaker U1 ({self._host})"
                changed = self.hass.config_entries.async_update_entry(entry, **changes)
                # A loaded entry reloads through its update listener; one whose
                # setup failed at the old address has none yet.
                if not changed or not entry.update_listeners:
                    self.hass.config_entries.async_schedule_reload(entry.entry_id)
                return self.async_create_entry(data={})
            errors["base"] = error
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def _async_check_new_address(self, data: Any) -> str | None:
        """None only when the new address is this printer and takes its key.

        The move is allowed only when the serial number read at the new
        address matches the one this entry knows. A device that answers but
        doesn't report a serial (or an entry that doesn't know its own) can't
        be identified, so it is refused: saving it would hand the API key and
        the printer's entities to an unverified device.
        """
        port = data.get(CONF_PORT, DEFAULT_PORT)
        session = async_get_clientsession(self.hass)
        known = str(data.get(CONF_SERIAL) or "").strip().upper()
        if not known:
            return "serial_unavailable"
        # Asked without the key first: nothing secret goes to another device.
        serial = _normalize(
            await SnapmakerClient.async_read_serial(self._host, port, session=session)
        )
        if serial and serial != known:
            return "wrong_printer"
        result = await SnapmakerClient.async_check_connection(
            self._host, port, data.get(CONF_API_KEY), session=session
        )
        if result == CONNECTION_INVALID_AUTH:
            return "invalid_auth"
        if result != CONNECTION_OK:
            return "cannot_connect"
        if not serial:
            # Moonraker only answered with the key: check the serial again.
            serial = _normalize(
                await SnapmakerClient.async_read_serial(
                    self._host, port, session=session, api_key=data.get(CONF_API_KEY)
                )
            )
        if not serial:
            return "serial_unavailable"
        if serial != known:
            return "wrong_printer"
        return None


def _normalize(serial: str | None) -> str:
    """A reported serial number, comparable with the stored one ("" if none)."""
    return str(serial or "").strip().upper()

async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Create the flow that fixes a repair issue."""
    if issue_id.startswith("printer_moved_") and data:
        return PrinterMovedRepairFlow(str(data["entry_id"]), str(data["host"]))
    raise ValueError(f"Unknown repair issue {issue_id}")
