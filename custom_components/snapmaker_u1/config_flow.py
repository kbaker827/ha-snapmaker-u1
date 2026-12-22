"""Config flow for the Snapmaker U1 integration."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit
import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    CONF_API_KEY,
    CONF_ENTRY_TYPE,
    CONF_HOST,
    CONF_PORT,
    CONF_PRINTER_ENTRY_ID,
    CONF_REFRESH_INTERVAL,
    CONF_SCAN_INTERVAL,
    CONF_SERIAL,
    CONF_TEMPERATURE_UNIT,
    DEFAULT_PORT,
    DEFAULT_REFRESH_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_TEMPERATURE_UNIT,
    DOMAIN,
    ENTRY_TYPE_POPKNOMI,
    ENTRY_TYPE_POPSTATUS,
    TEMP_UNIT_CELSIUS,
    TEMP_UNIT_FAHRENHEIT,
    TEMP_UNIT_SYSTEM,
    is_accessory_entry,
)
from .helpers import schedule_entry_reload
from .pysnapmaker.client import (
    CONNECTION_INVALID_AUTH,
    CONNECTION_OK,
    SnapmakerClient,
)
from .pysnapmaker.popstatus import PopStatusClient

_LOGGER = logging.getLogger(__name__)

_STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Optional(CONF_PORT, default=DEFAULT_PORT): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=65535)
        ),
        vol.Optional(CONF_API_KEY, default=""): str,
    }
)


# BIQU accessories that can be added: entry type -> display name
_ACCESSORY_NAMES = {ENTRY_TYPE_POPSTATUS: "PopStatus", ENTRY_TYPE_POPKNOMI: "PopKnomi"}


def _accessory_unique_id(kind: str, host: str) -> str:
    return f"{kind}_{host.strip().lower()}"


# mDNS "machine_type" of a U1 (Snapmaker's Moonraker advertises
# _snapmaker._tcp, which other Snapmaker machines may use too)
_U1_MACHINE_TYPE = "snapmaker u1"


def normalize_address(text: str, port: int) -> tuple[str, int]:
    """Host and port from what was typed: a bare host, host:port or a URL.

    People paste the printer's web address ("http://192.168.1.50/") or add
    the port to the host. A port in the address wins over the port field;
    an https:// address with the default port uses 443.
    """
    text = text.strip()
    if not text:
        return text, port
    if "://" not in text and text.count(":") > 1 and not text.startswith("["):
        return text, port  # a bare IPv6 address
    parts = urlsplit(text if "://" in text else f"//{text}")
    host = parts.hostname or text
    try:
        explicit_port = parts.port
    except ValueError:
        explicit_port = None
    if explicit_port:
        port = explicit_port
    elif parts.scheme == "https" and port == DEFAULT_PORT:
        port = 443
    return host, port


def _is_ip_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _discovered_address(discovery_info: Any) -> str | None:
    """IPv4 address of a discovered printer.

    The printer also lists its address in the "ip" property; prefer the
    address the announcement came from, unless that's IPv6.
    """
    host = str(getattr(discovery_info, "host", "") or "")
    if host and ":" not in host:
        return host
    ip = str(discovery_info.properties.get("ip") or "")
    return ip or None


def _connection_error(result: str) -> str:
    """Form error key for a failed SnapmakerClient.async_check_connection."""
    return "invalid_auth" if result == CONNECTION_INVALID_AUTH else "cannot_connect"


def _printer_unique_id(host: str, port: int) -> str:
    """Config entry unique ID of a printer, used to spot duplicates."""
    return f"snapmaker_u1_{host}_{port}"


class SnapmakerConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Snapmaker U1."""

    VERSION = 1
    # 1.2: printer entity unique IDs and the device identifier use the entry
    # ID instead of the host (see async_migrate_entry in __init__.py).
    MINOR_VERSION = 2

    @staticmethod
    @config_entries.callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SnapmakerOptionsFlow:
        """Return the options flow handler."""
        return SnapmakerOptionsFlow(config_entry)

    @classmethod
    @callback
    def async_supports_options_flow(cls, config_entry: ConfigEntry) -> bool:
        """Options (poll interval, units) are for printers only."""
        return not is_accessory_entry(config_entry)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Ask what to add: a printer or one of BIQU's accessories."""
        return self.async_show_menu(
            step_id="user", menu_options=["printer", "popstatus", "popknomi"]
        )

    async def async_step_popstatus(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Add a BIQU PopStatus light bar."""
        return await self._async_step_accessory(ENTRY_TYPE_POPSTATUS, user_input)

    async def async_step_popknomi(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Add a BIQU PopKnomi status display."""
        return await self._async_step_accessory(ENTRY_TYPE_POPKNOMI, user_input)

    async def _async_step_accessory(
        self, kind: str, user_input: dict[str, Any] | None
    ) -> FlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            host, _port = normalize_address(user_input[CONF_HOST], DEFAULT_PORT)
            await self.async_set_unique_id(_accessory_unique_id(kind, host))
            self._abort_if_unique_id_configured()
            # Both devices use the same WebSocket and push their settings on connect.
            if await PopStatusClient.test_connection(
                host, async_get_clientsession(self.hass)
            ):
                return self.async_create_entry(
                    title=f"{_ACCESSORY_NAMES[kind]} ({host})",
                    data={
                        CONF_ENTRY_TYPE: kind,
                        CONF_HOST: host,
                        CONF_PRINTER_ENTRY_ID: user_input.get(CONF_PRINTER_ENTRY_ID, ""),
                    },
                )
            errors["base"] = "accessory_cannot_connect"
        return self.async_show_form(
            step_id=kind,
            data_schema=self._popstatus_schema(user_input or {}),
            errors=errors,
        )

    def _popstatus_schema(self, current: dict[str, Any]) -> vol.Schema:
        """Address, plus which printer it belongs to (for the dashboard card)."""
        printers = [
            e
            for e in self.hass.config_entries.async_entries(DOMAIN)
            if not is_accessory_entry(e)
        ]
        fields: dict[Any, Any] = {
            vol.Required(CONF_HOST, default=current.get(CONF_HOST, "")): str,
        }
        if printers:
            fields[
                vol.Optional(
                    CONF_PRINTER_ENTRY_ID,
                    default=current.get(CONF_PRINTER_ENTRY_ID) or printers[0].entry_id,
                )
            ] = SelectSelector(
                SelectSelectorConfig(
                    options=[{"value": e.entry_id, "label": e.title} for e in printers],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            )
        return vol.Schema(fields)

    async def async_step_zeroconf(self, discovery_info: Any) -> FlowResult:
        """A U1 announced itself on the network (_snapmaker._tcp)."""
        props = discovery_info.properties
        if not str(props.get("machine_type", "")).lower().startswith(_U1_MACHINE_TYPE):
            return self.async_abort(reason="not_snapmaker_u1")
        host = _discovered_address(discovery_info)
        if host is None:
            return self.async_abort(reason="cannot_connect")
        serial = str(props.get("sn") or "").upper() or None

        for entry in self._async_current_entries(include_ignore=False):
            if is_accessory_entry(entry):
                continue
            if serial and str(entry.data.get(CONF_SERIAL) or "").upper() == serial:
                if await self._async_should_follow(entry, host, serial):
                    return self._async_follow_new_address(entry, host)
                return self.async_abort(reason="already_configured")
            if entry.data.get(CONF_HOST) == host:
                if serial and not entry.data.get(CONF_SERIAL):
                    # Learn the serial so a later address change is followed.
                    self.hass.config_entries.async_update_entry(
                        entry, data={**entry.data, CONF_SERIAL: serial}
                    )
                return self.async_abort(reason="already_configured")

        await self.async_set_unique_id(_printer_unique_id(host, DEFAULT_PORT))
        self._abort_if_unique_id_configured()
        name = str(props.get("device_name") or "") or "Snapmaker U1"
        self._discovered = {CONF_HOST: host, CONF_SERIAL: serial, "name": name}
        self.context["title_placeholders"] = {"name": f"{name} ({host})"}
        return await self.async_step_zeroconf_confirm()

    async def _async_should_follow(
        self, entry: ConfigEntry, host: str, serial: str
    ) -> bool:
        """Whether a known printer announced at a new address should be followed.

        mDNS isn't authenticated, so the entry only moves when:
        - it was set up by IP (an entry set up by hostname keeps its hostname);
        - it has no API key, which would otherwise be sent to whoever
          announced the serial (with a key, reconfigure the entry instead);
        - the new address itself reports the same serial number.
        """
        current = str(entry.data.get(CONF_HOST, ""))
        if current == host or not _is_ip_address(current):
            return False
        if entry.data.get(CONF_API_KEY):
            _LOGGER.info(
                "Snapmaker U1 %s was announced at %s; it has an API key, so it "
                "isn't moved automatically. Reconfigure it to use the new address",
                entry.title,
                host,
            )
            return False
        port = entry.data.get(CONF_PORT, DEFAULT_PORT)
        reported = await SnapmakerClient.async_read_serial(
            host, port, session=async_get_clientsession(self.hass)
        )
        if reported != serial:
            _LOGGER.debug(
                "%s announced serial %s but reports %s; not following",
                host,
                serial,
                reported,
            )
            return False
        return True

    @callback
    def _async_follow_new_address(self, entry: ConfigEntry, host: str) -> FlowResult:
        port = entry.data.get(CONF_PORT, DEFAULT_PORT)
        unique_id = _printer_unique_id(host, port)
        changes: dict[str, Any] = {"data": {**entry.data, CONF_HOST: host}}
        if not any(
            e.unique_id == unique_id and e.entry_id != entry.entry_id
            for e in self.hass.config_entries.async_entries(DOMAIN)
        ):
            changes["unique_id"] = unique_id
        if entry.title == f"Snapmaker U1 ({entry.data.get(CONF_HOST)})":
            changes["title"] = f"Snapmaker U1 ({host})"
        _LOGGER.info(
            "Snapmaker U1 %s moved from %s to %s", entry.title, entry.data.get(CONF_HOST), host
        )
        return self._async_update_and_finish(entry, "already_configured", **changes)

    async def async_step_zeroconf_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Confirm adding a discovered printer (and ask for a key if it needs one)."""
        errors: dict[str, str] = {}
        host = self._discovered[CONF_HOST]
        if user_input is not None:
            api_key = user_input.get(CONF_API_KEY, "").strip() or None
            result = await SnapmakerClient.async_check_connection(
                host, DEFAULT_PORT, api_key, session=async_get_clientsession(self.hass)
            )
            if result == CONNECTION_OK:
                data = {CONF_HOST: host, CONF_PORT: DEFAULT_PORT, CONF_API_KEY: api_key}
                if self._discovered[CONF_SERIAL]:
                    data[CONF_SERIAL] = self._discovered[CONF_SERIAL]
                return self.async_create_entry(title=f"Snapmaker U1 ({host})", data=data)
            errors["base"] = _connection_error(result)

        return self.async_show_form(
            step_id="zeroconf_confirm",
            data_schema=vol.Schema({vol.Optional(CONF_API_KEY, default=""): str}),
            errors=errors,
            description_placeholders={"name": self._discovered["name"], "host": host},
        )

    async def async_step_printer(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Add a printer – enter its IP / port / API key."""
        errors: dict[str, str] = {}

        if user_input is not None:
            host, port = normalize_address(
                user_input[CONF_HOST], user_input.get(CONF_PORT, DEFAULT_PORT)
            )
            api_key = user_input.get(CONF_API_KEY, "").strip() or None

            # Test connectivity before saving
            result = await SnapmakerClient.async_check_connection(
                host, port, api_key, session=async_get_clientsession(self.hass)
            )
            if result == CONNECTION_OK:
                await self.async_set_unique_id(_printer_unique_id(host, port))
                self._abort_if_unique_id_configured()

                return self.async_create_entry(
                    title=f"Snapmaker U1 ({host})",
                    data={
                        CONF_HOST: host,
                        CONF_PORT: port,
                        CONF_API_KEY: api_key,
                    },
                )
            errors["base"] = _connection_error(result)

        return self.async_show_form(
            step_id="printer",
            data_schema=_STEP_USER_SCHEMA,
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle reconfiguration of an existing entry."""
        errors: dict[str, str] = {}
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        if entry is not None and is_accessory_entry(entry):
            return await self.async_step_reconfigure_accessory(user_input)

        if user_input is not None:
            host, port = normalize_address(
                user_input[CONF_HOST], user_input.get(CONF_PORT, DEFAULT_PORT)
            )
            api_key = user_input.get(CONF_API_KEY, "").strip() or None

            unique_id = _printer_unique_id(host, port)
            # The add step uses the address to spot duplicates, so keep the ID
            # in step with it and don't move onto another printer's address.
            if any(
                e.unique_id == unique_id and e.entry_id != entry.entry_id
                for e in self.hass.config_entries.async_entries(DOMAIN)
            ):
                return self.async_abort(reason="already_configured")
            result = await SnapmakerClient.async_check_connection(
                host, port, api_key, session=async_get_clientsession(self.hass)
            )
            if result == CONNECTION_OK:
                updates: dict[str, Any] = {"unique_id": unique_id}
                old_host = entry.data.get(CONF_HOST)
                if entry.title == f"Snapmaker U1 ({old_host})":
                    # Default title: follow the new address. A renamed entry
                    # keeps the user's name.
                    updates["title"] = f"Snapmaker U1 ({host})"
                return self._async_update_and_finish(
                    entry,
                    "reconfigure_successful",
                    data={
                        **entry.data,
                        CONF_HOST: host,
                        CONF_PORT: port,
                        CONF_API_KEY: api_key,
                    },
                    **updates,
                )
            errors["base"] = _connection_error(result)

        # Pre-fill the form with current values
        current_data = entry.data if entry else {}
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_HOST, default=current_data.get(CONF_HOST, "")
                ): str,
                vol.Optional(
                    CONF_PORT, default=current_data.get(CONF_PORT, DEFAULT_PORT)
                ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
                vol.Optional(
                    CONF_API_KEY, default=current_data.get(CONF_API_KEY) or ""
                ): str,
            }
        )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=schema,
            errors=errors,
        )

    @callback
    def _async_update_and_finish(
        self, entry: ConfigEntry, reason: str, **changes: Any
    ) -> FlowResult:
        """Save changes to an entry, make sure it reloads, and end the flow.

        A loaded entry reloads itself through its update listener; reloading
        it here as well (async_update_reload_and_abort) is reported by Home
        Assistant and stops working in 2026.12. The listener only runs when
        something changed, so an unchanged entry (e.g. the same key entered
        again after fixing Moonraker) and one whose setup failed (no listener
        yet) are reloaded here.
        """
        changed = self.hass.config_entries.async_update_entry(entry, **changes)
        if not changed or not entry.update_listeners:
            schedule_entry_reload(self.hass, entry.entry_id)
        return self.async_abort(reason=reason)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> FlowResult:
        """The printer rejected the stored API key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Ask for the printer's new API key."""
        errors: dict[str, str] = {}
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        host = entry.data[CONF_HOST]
        port = entry.data.get(CONF_PORT, DEFAULT_PORT)

        if user_input is not None:
            api_key = user_input.get(CONF_API_KEY, "").strip() or None
            result = await SnapmakerClient.async_check_connection(
                host, port, api_key, session=async_get_clientsession(self.hass)
            )
            if result == CONNECTION_OK:
                return self._async_update_and_finish(
                    entry,
                    "reauth_successful",
                    data={**entry.data, CONF_API_KEY: api_key},
                )
            errors["base"] = _connection_error(result)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Optional(CONF_API_KEY, default=""): str}),
            errors=errors,
            description_placeholders={"host": host},
        )

    async def async_step_reconfigure_accessory(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Change a PopStatus / PopKnomi's address or printer."""
        errors: dict[str, str] = {}
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        kind = entry.data[CONF_ENTRY_TYPE]
        if user_input is not None:
            host, _port = normalize_address(user_input[CONF_HOST], DEFAULT_PORT)
            unique_id = _accessory_unique_id(kind, host)
            # The add step uses the address to spot duplicates, so keep the ID
            # in step with it and don't move onto another entry's address.
            if any(
                e.unique_id == unique_id and e.entry_id != entry.entry_id
                for e in self.hass.config_entries.async_entries(DOMAIN)
            ):
                return self.async_abort(reason="already_configured")
            if await PopStatusClient.test_connection(
                host, async_get_clientsession(self.hass)
            ):
                return self._async_update_and_finish(
                    entry,
                    "reconfigure_successful",
                    unique_id=unique_id,
                    title=f"{_ACCESSORY_NAMES[kind]} ({host})",
                    data={
                        **entry.data,
                        CONF_HOST: host,
                        CONF_PRINTER_ENTRY_ID: user_input.get(CONF_PRINTER_ENTRY_ID, ""),
                    },
                )
            errors["base"] = "accessory_cannot_connect"
        return self.async_show_form(
            step_id="reconfigure_accessory",
            data_schema=self._popstatus_schema(user_input or dict(entry.data)),
            errors=errors,
            description_placeholders={"device": _ACCESSORY_NAMES[kind]},
        )


class SnapmakerOptionsFlow(config_entries.OptionsFlow):
    """Handle options for the Snapmaker U1 integration."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        # Newer Home Assistant provides a read-only `config_entry` property and
        # raises if it's assigned, which broke this dialog; keep our own copy.
        self._entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage the options."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current_interval = self._entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
        )
        current_refresh_interval = self._entry.options.get(
            CONF_REFRESH_INTERVAL,
            self._entry.data.get(CONF_REFRESH_INTERVAL, DEFAULT_REFRESH_INTERVAL),
        )
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=current_interval,
                ): vol.All(vol.Coerce(int), vol.Range(min=10, max=300)),
                vol.Optional(
                    CONF_REFRESH_INTERVAL,
                    default=current_refresh_interval,
                ): vol.All(vol.Coerce(int), vol.Range(min=0, max=300)),
                vol.Optional(
                    CONF_TEMPERATURE_UNIT,
                    default=self._entry.options.get(
                        CONF_TEMPERATURE_UNIT, DEFAULT_TEMPERATURE_UNIT
                    ),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            TEMP_UNIT_CELSIUS,
                            TEMP_UNIT_FAHRENHEIT,
                            TEMP_UNIT_SYSTEM,
                        ],
                        translation_key=CONF_TEMPERATURE_UNIT,
                        mode=SelectSelectorMode.DROPDOWN,
                    )
                ),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
