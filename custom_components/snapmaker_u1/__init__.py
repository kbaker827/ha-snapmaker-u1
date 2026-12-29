"""Snapmaker U1 Home Assistant integration."""
from __future__ import annotations

import logging
from collections.abc import Awaitable
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform, UnitOfTemperature
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .const import (
    CONF_HOST,
    CONF_PORT,
    CONF_SERIAL,
    CONF_TEMPERATURE_UNIT,
    CONFIG_ENTRY_MINOR_VERSION,
    CONFIG_ENTRY_VERSION,
    DATA_POPSTATUS,
    DEFAULT_PORT,
    DEFAULT_TEMPERATURE_UNIT,
    DOMAIN,
    TEMP_UNIT_CELSIUS,
    TEMP_UNIT_FAHRENHEIT,
    is_accessory_entry,
    is_popknomi_entry,
    pause_failed_issue_id,
    printer_device_identifier,
    printer_moved_issue_id,
    unique_id_prefix,
)
from .coordinator import SnapmakerDataUpdateCoordinator
from .helpers import translated_error
from .maintenance import async_remove_counters
from .frontend import (
    async_ensure_card_resource,
    async_register_frontend,
    async_remove_lovelace_resource,
)
from .pysnapmaker import SnapmakerAuthError
from .pysnapmaker.const import STATE_PAUSED, STATE_PRINTING
from .pysnapmaker.popstatus import PopKnomiClient, PopStatusClient
from .timelapse_backup import async_save_timelapse, media_content_id

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.IMAGE,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SWITCH,
    Platform.UPDATE,
]
# A BIQU PopStatus light bar entry
POPSTATUS_PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.LIGHT,
    Platform.SELECT,
]
# A BIQU PopKnomi status display entry
POPKNOMI_PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.SELECT,
]


def _accessory_platforms(entry: ConfigEntry) -> list[Platform]:
    return POPKNOMI_PLATFORMS if is_popknomi_entry(entry) else POPSTATUS_PLATFORMS

# Service names
SERVICE_EXECUTE_GCODE = "execute_gcode"
SERVICE_SET_BED_TEMPERATURE = "set_bed_temperature"
SERVICE_SET_NOZZLE_TEMPERATURE = "set_nozzle_temperature"
SERVICE_START_PRINT = "start_print"
SERVICE_EXCLUDE_OBJECT = "exclude_object"
SERVICE_MOVE_AXIS = "move_axis"
SERVICE_EXTRUDE = "extrude"
SERVICE_DELETE_FILE = "delete_file"
SERVICE_SAVE_TIMELAPSE = "save_timelapse"
SERVICE_MOVE_FILE = "move_file"
SERVICE_PREHEAT = "preheat"
SERVICE_LIST_FILES = "list_files"
SERVICE_LIST_PRINT_HISTORY = "list_print_history"

ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_DEVICE_ID = "device_id"

# Which printer a service acts on. The UI offers a device picker limited to
# U1 printers ("device_id"); the config entry picker can't tell a printer from
# a PopStatus / PopKnomi entry. "config_entry_id" keeps working for existing
# automations and scripts.
_PRINTER_TARGET = {
    vol.Exclusive(ATTR_CONFIG_ENTRY_ID, "printer"): cv.string,
    vol.Exclusive(ATTR_DEVICE_ID, "printer"): cv.string,
}


def _printer_schema(fields: dict) -> vol.All:
    """A service schema: the printer (device or config entry) plus fields."""
    return vol.All(
        vol.Schema({**_PRINTER_TARGET, **fields}),
        cv.has_at_least_one_key(ATTR_DEVICE_ID, ATTR_CONFIG_ENTRY_ID),
    )


# Service schemas
EXECUTE_GCODE_SCHEMA = _printer_schema({vol.Required("script"): cv.string})
SET_BED_TEMPERATURE_SCHEMA = _printer_schema(
    {
        vol.Required("temperature"): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=120)
        ),
    }
)
SET_NOZZLE_TEMPERATURE_SCHEMA = _printer_schema(
    {
        vol.Required("temperature"): vol.All(
            vol.Coerce(float), vol.Range(min=0, max=300)
        ),
        # 0-3 is what the U1 can have; the handler checks the printer's count.
        vol.Optional("extruder_index", default=0): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=3)
        ),
    }
)
START_PRINT_SCHEMA = _printer_schema({vol.Required("filename"): cv.string})
EXCLUDE_OBJECT_SCHEMA = _printer_schema({vol.Required("name"): cv.string})
MOVE_AXIS_SCHEMA = _printer_schema(
    {
        vol.Required("axis"): vol.All(cv.string, vol.Upper, vol.In(["X", "Y", "Z"])),
        vol.Required("distance"): vol.All(
            vol.Coerce(float), vol.Range(min=-300, max=300), vol.NotIn([0.0])
        ),
    }
)
EXTRUDE_SCHEMA = _printer_schema(
    {
        vol.Required("length"): vol.All(
            vol.Coerce(float), vol.Range(min=-50, max=50), vol.NotIn([0.0])
        ),
        vol.Optional("speed", default=5): vol.All(
            vol.Coerce(float), vol.Range(min=1, max=20)
        ),
    }
)
DELETE_FILE_SCHEMA = _printer_schema({vol.Required("filename"): cv.string})
SAVE_TIMELAPSE_SCHEMA = _printer_schema({vol.Optional("filename"): cv.string})
MOVE_FILE_SCHEMA = _printer_schema(
    {
        vol.Required("filename"): cv.string,
        vol.Required("new_filename"): cv.string,
    }
)
PREHEAT_SCHEMA = _printer_schema(
    {
        vol.Optional("nozzle_temperature"): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=300)
        ),
        vol.Optional("bed_temperature"): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=120)
        ),
    }
)
LIST_FILES_SCHEMA = _printer_schema({})
# Moonraker caps a history page at 100 jobs
MAX_HISTORY_JOBS = 100
LIST_PRINT_HISTORY_SCHEMA = _printer_schema(
    {
        vol.Optional("limit", default=10): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=MAX_HISTORY_JOBS)
        ),
    }
)


def _printer_entry_id(hass: HomeAssistant, call: ServiceCall) -> str:
    """The config entry ID of the printer a service call is for."""
    entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
    if entry_id:
        return str(entry_id)
    device_id = str(call.data.get(ATTR_DEVICE_ID) or "")
    device = dr.async_get(hass).async_get(device_id)
    if device is not None:
        for candidate in device.config_entries:
            entry = hass.config_entries.async_get_entry(candidate)
            if entry is not None and entry.domain == DOMAIN:
                return candidate
    raise translated_error(
        ServiceValidationError, "device_not_found", device_id=device_id
    )


def _get_client(hass: HomeAssistant, call: ServiceCall):
    """Resolve the SnapmakerClient for a service call."""
    entry_id = _printer_entry_id(hass, call)
    coordinator: SnapmakerDataUpdateCoordinator | None = (
        hass.data.get(DOMAIN, {}).get(entry_id)
    )
    if coordinator is None or coordinator.client is None:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is not None and is_accessory_entry(entry):
            # Picked a PopStatus / PopKnomi: say so, not "not loaded"
            raise translated_error(
                ServiceValidationError, "not_a_printer", name=entry.title
            )
        raise translated_error(ServiceValidationError, "not_loaded", entry_id=entry_id)
    return coordinator.client


def _refuse_while_printing(client, key: str, **placeholders: Any) -> None:
    """Refuse a service while a print is running or paused."""
    if client.data.print_stats.state in (STATE_PRINTING, STATE_PAUSED):
        raise translated_error(ServiceValidationError, key, **placeholders)


def _get_idle_client(hass: HomeAssistant, call: ServiceCall):
    """The printer's client, refusing manual moves while a print is running."""
    client = _get_client(hass, call)
    _refuse_while_printing(client, "print_running_move")
    return client


async def _run_command(command: Awaitable[Any]) -> Any:
    """Await a printer command, reporting failures the way Home Assistant expects.

    A bad argument is the caller's mistake (ServiceValidationError); anything
    else -- printer unreachable, request rejected, timeout -- is a
    HomeAssistantError, so the service call fails visibly instead of
    surfacing a raw aiohttp error. Both carry translation keys.
    """
    try:
        return await command
    except ValueError as exc:
        raise translated_error(
            ServiceValidationError, "invalid_argument", error=str(exc)
        ) from exc
    except Exception as exc:  # noqa: BLE001 - reported to the caller
        # A timeout's message is empty; name the error instead.
        reason = str(exc) or type(exc).__name__
        raise translated_error(HomeAssistantError, "command_failed", error=reason) from exc


def _check_extruder_index(client, index: int) -> None:
    """Refuse a nozzle the connected printer doesn't have.

    The schema allows 0-3 (the most a U1 has); a printer with fewer
    toolheads reports fewer extruders, and Klipper would only answer with
    an "unknown heater" error.
    """
    count = getattr(client.data, "extruder_count", None)
    if isinstance(count, int) and count > 0 and index >= count:
        raise translated_error(
            ServiceValidationError,
            "nozzle_out_of_range",
            index=index,
            count=count,
            highest=count - 1,
        )


def _file_entry(item: Any) -> dict[str, Any] | None:
    """One G-code file for the list_files response (None for junk)."""
    if not isinstance(item, dict):
        return None
    path = item.get("path") or item.get("filename")
    if not isinstance(path, str) or not path:
        return None
    entry: dict[str, Any] = {"path": path}
    if isinstance(item.get("size"), (int, float)):
        entry["size"] = item["size"]
    modified = item.get("modified")
    if isinstance(modified, (int, float)):
        entry["modified"] = dt_util.utc_from_timestamp(modified).isoformat()
    return entry


def _iso_time(value: Any) -> str | None:
    """A Unix timestamp from Moonraker as ISO 8601 (None when unset)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return dt_util.utc_from_timestamp(value).isoformat()


def _seconds(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(value)


def _job_entry(job: Any) -> dict[str, Any] | None:
    """One print job for the list_print_history response (None for junk)."""
    if not isinstance(job, dict):
        return None
    filename = job.get("filename")
    if not isinstance(filename, str) or not filename:
        return None
    filament = job.get("filament_used")
    return {
        "filename": filename,
        # completed, cancelled, error, klippy_shutdown, in_progress, ...
        "status": str(job.get("status") or "unknown"),
        "start_time": _iso_time(job.get("start_time")),
        "end_time": _iso_time(job.get("end_time")),
        "print_duration": _seconds(job.get("print_duration")),
        "total_duration": _seconds(job.get("total_duration")),
        "filament_used": (
            round(filament, 1)
            if isinstance(filament, (int, float)) and not isinstance(filament, bool)
            else None
        ),
        # Whether the G-code is still on the printer, to print it again
        "file_exists": bool(job.get("exists", False)),
        "job_id": str(job.get("job_id") or "") or None,
    }


def _register_services(hass: HomeAssistant) -> None:
    """Register integration-level services (called once on first entry setup)."""

    async def handle_execute_gcode(call: ServiceCall) -> None:
        client = _get_client(hass, call)
        await _run_command(client.execute_gcode(call.data["script"]))

    async def handle_set_bed_temperature(call: ServiceCall) -> None:
        client = _get_client(hass, call)
        await _run_command(client.set_bed_temperature(call.data["temperature"]))

    async def handle_set_nozzle_temperature(call: ServiceCall) -> None:
        client = _get_client(hass, call)
        index = call.data.get("extruder_index", 0)
        _check_extruder_index(client, index)
        await _run_command(
            client.set_nozzle_temperature(call.data["temperature"], index)
        )

    async def handle_start_print(call: ServiceCall) -> None:
        client = _get_client(hass, call)
        _refuse_while_printing(
            client, "print_running_start", filename=call.data["filename"]
        )
        await _run_command(client.start_print(call.data["filename"]))

    # Raw G-code can restart the printer or rewrite its saved configuration:
    # admin users only (automations without a user context still work)
    async_register_admin_service(
        hass, DOMAIN, SERVICE_EXECUTE_GCODE, handle_execute_gcode, EXECUTE_GCODE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_BED_TEMPERATURE,
        handle_set_bed_temperature,
        SET_BED_TEMPERATURE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_NOZZLE_TEMPERATURE,
        handle_set_nozzle_temperature,
        SET_NOZZLE_TEMPERATURE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_START_PRINT, handle_start_print, START_PRINT_SCHEMA
    )

    async def handle_exclude_object(call: ServiceCall) -> None:
        client = _get_client(hass, call)
        await _run_command(client.exclude_object(call.data["name"]))

    hass.services.async_register(
        DOMAIN, SERVICE_EXCLUDE_OBJECT, handle_exclude_object, EXCLUDE_OBJECT_SCHEMA
    )

    async def handle_move_axis(call: ServiceCall) -> None:
        client = _get_idle_client(hass, call)
        await _run_command(client.move_axis(call.data["axis"], call.data["distance"]))

    async def handle_extrude(call: ServiceCall) -> None:
        client = _get_idle_client(hass, call)
        await _run_command(client.extrude(call.data["length"], call.data["speed"]))

    hass.services.async_register(
        DOMAIN, SERVICE_MOVE_AXIS, handle_move_axis, MOVE_AXIS_SCHEMA
    )
    hass.services.async_register(DOMAIN, SERVICE_EXTRUDE, handle_extrude, EXTRUDE_SCHEMA)

    async def handle_delete_file(call: ServiceCall) -> None:
        client = _get_client(hass, call)
        await _run_command(client.delete_file(call.data["filename"]))

    async def handle_save_timelapse(call: ServiceCall) -> ServiceResponse:
        client = _get_client(hass, call)
        filename = call.data.get("filename") or client.data.last_timelapse
        if not filename:
            raise translated_error(ServiceValidationError, "no_timelapse")
        result: dict[str, str] = {}

        async def save() -> None:
            path = await async_save_timelapse(hass, client, filename)
            result["path"] = str(path)
            content_id = media_content_id(hass, path)
            if content_id:
                result["media_content_id"] = content_id

        await _run_command(save())
        return result

    hass.services.async_register(
        DOMAIN, SERVICE_DELETE_FILE, handle_delete_file, DELETE_FILE_SCHEMA
    )

    async def handle_move_file(call: ServiceCall) -> None:
        client = _get_client(hass, call)
        await _run_command(
            client.move_file(call.data["filename"], call.data["new_filename"])
        )

    async def handle_preheat(call: ServiceCall) -> None:
        client = _get_client(hass, call)
        _refuse_while_printing(client, "print_running_preheat")
        if not client.data.is_ready:
            raise translated_error(ServiceValidationError, "klipper_not_ready_preheat")
        await _run_command(
            client.preheat(
                call.data.get("nozzle_temperature"), call.data.get("bed_temperature")
            )
        )

    async def handle_list_files(call: ServiceCall) -> ServiceResponse:
        """The printer's G-code files, newest first, for start_print & co."""
        client = _get_client(hass, call)
        items = await _run_command(client.list_files())
        files = [f for f in map(_file_entry, items or []) if f is not None]
        # Moonraker sorts newest first already; make sure of it.
        files.sort(key=lambda f: f.get("modified") or "", reverse=True)
        return {"files": files}

    async def handle_list_print_history(call: ServiceCall) -> ServiceResponse:
        """The printer's most recent print jobs, newest first."""
        client = _get_client(hass, call)
        if not client.has_history:
            raise translated_error(ServiceValidationError, "history_unavailable")
        jobs = await _run_command(client.list_history(call.data["limit"]))
        return {"jobs": [j for j in map(_job_entry, jobs or []) if j is not None]}

    hass.services.async_register(DOMAIN, SERVICE_MOVE_FILE, handle_move_file, MOVE_FILE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_PREHEAT, handle_preheat, PREHEAT_SCHEMA)
    hass.services.async_register(
        DOMAIN,
        SERVICE_SAVE_TIMELAPSE,
        handle_save_timelapse,
        SAVE_TIMELAPSE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LIST_FILES,
        handle_list_files,
        LIST_FILES_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LIST_PRINT_HISTORY,
        handle_list_print_history,
        LIST_PRINT_HISTORY_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services and the bundled dashboard card.

    The services are registered here, not per entry, so they exist even when
    no printer has loaded (e.g. it was off when Home Assistant started): a
    call then fails with a clear error instead of "action not found".
    """
    _register_services(hass)
    try:
        await async_register_frontend(hass)
    except Exception:  # noqa: BLE001 - the card is optional; never block setup
        _LOGGER.exception("Could not register the Snapmaker U1 dashboard card")
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate an entry created by an older version of the integration.

    Every step up to the current minor version runs in turn, then the entry
    is saved once.
    """
    if entry.version > CONFIG_ENTRY_VERSION:
        # Created by a newer version; don't guess at its layout.
        return False
    if entry.minor_version >= CONFIG_ENTRY_MINOR_VERSION:
        return True
    updates: dict = {"minor_version": CONFIG_ENTRY_MINOR_VERSION}
    if not is_accessory_entry(entry):
        if entry.minor_version < 2:
            await _async_migrate_ids_off_host(hass, entry)
            unique_id = _current_printer_unique_id(hass, entry)
            if unique_id is not None:
                updates["unique_id"] = unique_id
        if entry.minor_version < 3:
            await _async_migrate_runout_sensor_ids(hass, entry)
        if entry.minor_version < 4:
            unique_id = _serial_unique_id_for(hass, entry)
            if unique_id is not None:
                updates["unique_id"] = unique_id
    hass.config_entries.async_update_entry(entry, **updates)
    _LOGGER.debug(
        "Migrated %s to version %s.%s",
        entry.title,
        CONFIG_ENTRY_VERSION,
        CONFIG_ENTRY_MINOR_VERSION,
    )
    return True


async def _async_migrate_runout_sensor_ids(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Drop the space from filament runout sensor unique IDs (1.3).

    They were built from the Klipper object name, for example
    "<entry id>_filament_filament_motion_sensor e0_filament". Renaming in
    place keeps the entity ID, its history and automations.
    """
    registry = er.async_get(hass)
    prefix = f"{unique_id_prefix(entry)}filament_"

    @callback
    def _new_unique_id(reg_entry: er.RegistryEntry) -> dict[str, str] | None:
        unique_id = reg_entry.unique_id
        if (
            reg_entry.domain != "binary_sensor"
            or not unique_id.startswith(prefix)
            or " " not in unique_id
        ):
            return None
        new_unique_id = unique_id.replace(" ", "_")
        if registry.async_get_entity_id(
            reg_entry.domain, reg_entry.platform, new_unique_id
        ):
            _LOGGER.warning(
                "Not migrating %s: unique ID %s is already taken",
                reg_entry.entity_id,
                new_unique_id,
            )
            return None
        return {"new_unique_id": new_unique_id}

    await er.async_migrate_entries(hass, entry.entry_id, _new_unique_id)


def _serial_unique_id_for(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """The serial-number unique ID a printer entry should have (1.4).

    Entries used to be keyed on host and port, so the same printer could be
    added twice (by hostname and by IP) and a dismissed discovery came back
    when its address changed. None when the serial isn't known yet (it is
    learnt at setup), the entry already has it, or another entry holds it.
    """
    serial = str(entry.data.get(CONF_SERIAL) or "").strip().upper()
    if not serial or entry.unique_id == serial:
        return None
    if any(
        other.unique_id == serial
        for other in hass.config_entries.async_entries(DOMAIN)
        if other.entry_id != entry.entry_id
    ):
        _LOGGER.warning(
            "%s and another entry are the same printer (serial %s): remove one",
            entry.title,
            serial,
        )
        return None
    return serial


def _current_printer_unique_id(hass: HomeAssistant, entry: ConfigEntry) -> str | None:
    """The entry unique ID for its current address, if it is out of date.

    Reconfigure didn't update it before 1.18.0, so an entry moved to a new
    address still claimed the old one: adding a printer there was refused as a
    duplicate. None when it is already right or another entry holds it.
    """
    host = entry.data.get(CONF_HOST)
    if not host:
        return None
    unique_id = f"snapmaker_u1_{host}_{entry.data.get(CONF_PORT, DEFAULT_PORT)}"
    if entry.unique_id == unique_id or any(
        other.unique_id == unique_id
        for other in hass.config_entries.async_entries(DOMAIN)
        if other.entry_id != entry.entry_id
    ):
        return None
    return unique_id


async def _async_migrate_ids_off_host(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Re-key a printer's entities and device from its host to the entry ID.

    Up to 1.17.1 every unique ID started with the printer's IP address, so a
    new address orphaned all entities (new "_2" entity IDs, lost history,
    broken automations). Renaming in place keeps the entity IDs.
    """
    host = entry.data.get(CONF_HOST)
    if not host:
        return
    old_prefix = f"{host}_"
    new_prefix = unique_id_prefix(entry)
    registry = er.async_get(hass)

    @callback
    def _new_unique_id(reg_entry: er.RegistryEntry) -> dict[str, str] | None:
        if not reg_entry.unique_id.startswith(old_prefix):
            return None
        new_unique_id = new_prefix + reg_entry.unique_id[len(old_prefix):]
        if registry.async_get_entity_id(
            reg_entry.domain, reg_entry.platform, new_unique_id
        ):
            _LOGGER.warning(
                "Not migrating %s: unique ID %s is already taken",
                reg_entry.entity_id,
                new_unique_id,
            )
            return None
        return {"new_unique_id": new_unique_id}

    await er.async_migrate_entries(hass, entry.entry_id, _new_unique_id)

    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_device(identifiers={(DOMAIN, host)})
    if device is not None and entry.entry_id in device.config_entries:
        new_identifier = printer_device_identifier(entry)
        dev_reg.async_update_device(
            device.id,
            new_identifiers=(device.identifiers - {(DOMAIN, host)}) | {new_identifier},
        )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Snapmaker U1 from a config entry."""
    if is_accessory_entry(entry):
        return await _async_setup_popstatus(hass, entry)

    coordinator = SnapmakerDataUpdateCoordinator(hass, entry)

    try:
        connected = await coordinator.async_setup()
    except SnapmakerAuthError as exc:
        # Home Assistant shows a "Reauthenticate" prompt for a new API key.
        raise ConfigEntryAuthFailed(str(exc)) from exc
    if not connected:
        # Printer off or unreachable: Home Assistant retries setup with
        # back-off, so the integration recovers on its own once it's back.
        raise ConfigEntryNotReady(
            f"Cannot connect to Snapmaker U1 at {entry.data.get('host')}"
        )

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    # Remember the serial number, so discovery can follow the printer to a
    # new IP address, and key the entry on it (see the 1.4 migration). Saved
    # before the update listener is added: this mustn't trigger a reload.
    serial = coordinator.data.serial_number if coordinator.data else None
    if serial and entry.data.get(CONF_SERIAL) != serial:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_SERIAL: serial}
        )
    unique_id = _serial_unique_id_for(hass, entry)
    if unique_id is not None:
        hass.config_entries.async_update_entry(entry, unique_id=unique_id)
    # Reachable at its configured address: an old "printer moved" notice is moot
    ir.async_delete_issue(hass, DOMAIN, printer_moved_issue_id(entry))

    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        _apply_temperature_unit(hass, entry)
        await async_ensure_card_resource(hass)
    except Exception:
        # The WebSocket task and HTTP session are already running: stop them,
        # or every retry would leave another connection behind.
        hass.data[DOMAIN].pop(entry.entry_id, None)
        await coordinator.async_shutdown()
        raise

    # Reload the entry if options change (e.g. scan interval)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


# Entity registry options key (under this integration's domain) recording the
# unit this integration last set on an entity, so a unit the user picked in the
# entity's own settings can be told apart from ours and is left alone.
_APPLIED_UNIT = "applied_temperature_unit"


def _apply_temperature_unit(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Show printer temperatures in the unit chosen in the options.

    Home Assistant converts temperatures to its own unit system (°F on US
    installs). Setting the unit in the entity registry options overrides that
    per entity, for sensors and number setpoints alike. "Home Assistant
    default" removes the override again.

    The option is only applied to an entity that has none yet and when the
    option itself changes. An entity whose unit no longer matches the one this
    integration set has been changed by the user in its entity settings, and
    keeps that unit across restarts, reloads and option changes.
    """
    choice = entry.options.get(CONF_TEMPERATURE_UNIT, DEFAULT_TEMPERATURE_UNIT)
    unit = {
        TEMP_UNIT_CELSIUS: UnitOfTemperature.CELSIUS,
        TEMP_UNIT_FAHRENHEIT: UnitOfTemperature.FAHRENHEIT,
    }.get(choice)
    registry = er.async_get(hass)
    for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if reg_entry.domain not in ("sensor", "number"):
            continue
        device_class = reg_entry.device_class or reg_entry.original_device_class
        if device_class != "temperature":
            continue
        options = dict(reg_entry.options.get(reg_entry.domain, {}))
        current = options.get("unit_of_measurement")
        ours = dict(reg_entry.options.get(DOMAIN, {}))

        if _APPLIED_UNIT not in ours:
            # First time this integration sees the entity (new, or created by
            # 1.31.0 or older, which set the unit on every start). Give it the
            # chosen unit only if it has none; a unit already there is
            # treated as the user's if it differs from the option.
            if current is None and unit is not None:
                options["unit_of_measurement"] = unit
                registry.async_update_entity_options(
                    reg_entry.entity_id, reg_entry.domain, options
                )
            ours[_APPLIED_UNIT] = unit
            registry.async_update_entity_options(reg_entry.entity_id, DOMAIN, ours)
            continue

        applied = ours[_APPLIED_UNIT]
        if applied == unit:
            continue  # option unchanged since it was last applied
        if current == applied:
            # Still on the unit this integration set: follow the new option
            if unit is None:
                options.pop("unit_of_measurement", None)
            else:
                options["unit_of_measurement"] = unit
            registry.async_update_entity_options(
                reg_entry.entity_id, reg_entry.domain, options
            )
        # Changed by the user otherwise: keep their unit, remember the option
        ours[_APPLIED_UNIT] = unit
        registry.async_update_entity_options(reg_entry.entity_id, DOMAIN, ours)


async def _async_setup_popstatus(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a BIQU PopStatus light bar or PopKnomi display.

    Independent of the printer: the entities exist right away and show
    unavailable until the device answers (the client keeps retrying).
    """
    client_cls = PopKnomiClient if is_popknomi_entry(entry) else PopStatusClient
    client = client_cls(entry.data[CONF_HOST], async_get_clientsession(hass))
    hass.data.setdefault(DATA_POPSTATUS, {})[entry.entry_id] = client
    client.start()
    await hass.config_entries.async_forward_entry_setups(
        entry, _accessory_platforms(entry)
    )
    await async_ensure_card_resource(hass)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update by reloading the entry."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if is_accessory_entry(entry):
        if not await hass.config_entries.async_unload_platforms(
            entry, _accessory_platforms(entry)
        ):
            return False
        client = hass.data.get(DATA_POPSTATUS, {}).pop(entry.entry_id, None)
        if client is not None:
            await client.stop()
        return True

    # Unload the entities first so none of them use the client after it stops.
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unload_ok:
        return False
    coordinator: SnapmakerDataUpdateCoordinator | None = hass.data[DOMAIN].pop(
        entry.entry_id, None
    )
    if coordinator:
        await coordinator.async_shutdown()
    return unload_ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove the dashboard resource when the last printer is removed."""
    others = [
        e for e in hass.config_entries.async_entries(DOMAIN) if e.entry_id != entry.entry_id
    ]
    if not is_accessory_entry(entry):
        await async_remove_counters(hass, entry.entry_id)
        ir.async_delete_issue(hass, DOMAIN, pause_failed_issue_id(entry))
        ir.async_delete_issue(hass, DOMAIN, printer_moved_issue_id(entry))
    if not others:
        await async_remove_lovelace_resource(hass)
