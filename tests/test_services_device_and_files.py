"""Service targeting, nozzle validation, list_files and translated errors.

- The config entry picker also listed PopStatus / PopKnomi entries, which
  aren't printers. Services now take a device picker limited to U1 printers;
  config_entry_id keeps working.
- set_nozzle_temperature accepted nozzles 0-3 whatever the printer had.
- list_files returns the printer's files for start_print / delete_file / move_file.
- Error messages come from the "exceptions" section of strings.json.
"""
import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
import voluptuous as vol
import yaml

pytest.importorskip("homeassistant")

from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

import custom_components.snapmaker_u1 as integration
from custom_components.snapmaker_u1.const import CONF_ENTRY_TYPE, DOMAIN

# Home Assistant aliases voluptuous to probatio when it's imported first; in a
# test run the real voluptuous may already be loaded, so accept either error.
INVALID = (vol.Invalid, integration.cv.probatio.Invalid) if hasattr(
    integration.cv, "probatio"
) else (vol.Invalid,)

INTEGRATION = Path(__file__).parents[1] / "custom_components" / "snapmaker_u1"
STRINGS = json.loads((INTEGRATION / "strings.json").read_text())


def _hass(client=None, entries=None, devices=None):
    hass = MagicMock()
    hass.data = {DOMAIN: {"entry1": MagicMock(client=client)}} if client else {}
    # execute_gcode is an admin service: the mock calls come from an admin
    hass.auth.async_get_user = AsyncMock(return_value=MagicMock(is_admin=True))
    hass.async_run_hass_job.side_effect = lambda job, *args: job.target(*args)
    entries = entries or {}
    hass.config_entries.async_get_entry.side_effect = entries.get
    registry = MagicMock()
    registry.async_get.side_effect = (devices or {}).get
    return hass, registry


def _handlers(hass, monkeypatch, registry):
    monkeypatch.setattr(integration.dr, "async_get", lambda _hass: registry)
    integration._register_services(hass)
    return {c.args[1]: c.args[2] for c in hass.services.async_register.call_args_list}


def _client(extruders=4, state="standby"):
    client = MagicMock()
    client.data.extruder_count = extruders
    client.data.print_stats.state = state
    client.set_nozzle_temperature = AsyncMock()
    client.list_files = AsyncMock(return_value=[])
    return client


# --- choosing the printer -------------------------------------------------------------


async def test_device_picker_resolves_the_printer(monkeypatch):
    client = _client()
    printer_entry = MagicMock(domain=DOMAIN)
    device = MagicMock(config_entries={"other_domain_entry", "entry1"})
    hass, registry = _hass(
        client,
        entries={"entry1": printer_entry, "other_domain_entry": MagicMock(domain="mqtt")},
        devices={"dev1": device},
    )
    handlers = _handlers(hass, monkeypatch, registry)

    await handlers["set_nozzle_temperature"](
        MagicMock(data={"device_id": "dev1", "temperature": 200, "extruder_index": 1})
    )

    client.set_nozzle_temperature.assert_awaited_once_with(200, 1)


async def test_unknown_device_is_a_validation_error(monkeypatch):
    hass, registry = _hass(_client())
    handlers = _handlers(hass, monkeypatch, registry)

    with pytest.raises(ServiceValidationError) as err:
        await handlers["execute_gcode"](MagicMock(data={"device_id": "nope", "script": "G28"}))

    assert err.value.translation_key == "device_not_found"
    assert err.value.translation_placeholders == {"device_id": "nope"}


async def test_an_accessory_entry_is_named_as_not_a_printer(monkeypatch):
    popstatus = MagicMock(domain=DOMAIN, data={CONF_ENTRY_TYPE: "popstatus"})
    popstatus.title = "PopStatus (192.0.2.50)"
    hass, registry = _hass(entries={"pop1": popstatus})
    handlers = _handlers(hass, monkeypatch, registry)

    with pytest.raises(ServiceValidationError, match="not a printer") as err:
        await handlers["execute_gcode"](
            MagicMock(data={"config_entry_id": "pop1", "script": "G28"})
        )

    assert err.value.translation_key == "not_a_printer"


def test_schema_takes_a_device_or_a_config_entry_not_both():
    schema = integration.EXECUTE_GCODE_SCHEMA

    assert schema({"device_id": "dev1", "script": "G28"})
    assert schema({"config_entry_id": "entry1", "script": "G28"})
    with pytest.raises(INVALID):
        schema({"script": "G28"})
    with pytest.raises(INVALID):
        schema({"device_id": "dev1", "config_entry_id": "entry1", "script": "G28"})


def test_every_service_offers_the_u1_device_picker():
    services = yaml.safe_load((INTEGRATION / "services.yaml").read_text())

    for name, service in services.items():
        device = service["fields"]["device_id"]["selector"]["device"]
        assert device["filter"] == [{"integration": DOMAIN, "model": "U1"}], name
        # The old field stays for existing automations, out of the way
        old = service["fields"]["config_entry_id"]
        assert old["required"] is False and old["advanced"] is True, name
        assert STRINGS["services"][name]["fields"]["device_id"]["name"] == "Printer"


# --- nozzle index ------------------------------------------------------------------------


async def test_nozzle_the_printer_lacks_is_refused(monkeypatch):
    client = _client(extruders=2)
    hass, registry = _hass(client)
    handlers = _handlers(hass, monkeypatch, registry)

    with pytest.raises(ServiceValidationError, match="has 2 nozzle") as err:
        await handlers["set_nozzle_temperature"](
            MagicMock(
                data={"config_entry_id": "entry1", "temperature": 200, "extruder_index": 3}
            )
        )

    assert err.value.translation_placeholders == {"index": "3", "count": "2", "highest": "1"}
    client.set_nozzle_temperature.assert_not_awaited()


@pytest.mark.parametrize(("extruders", "index"), [(2, 1), (4, 3), (0, 3)])
async def test_nozzle_the_printer_has_is_set(monkeypatch, extruders, index):
    # 0 = count not known yet: leave it to the printer
    client = _client(extruders=extruders)
    hass, registry = _hass(client)
    handlers = _handlers(hass, monkeypatch, registry)

    await handlers["set_nozzle_temperature"](
        MagicMock(
            data={"config_entry_id": "entry1", "temperature": 200, "extruder_index": index}
        )
    )

    client.set_nozzle_temperature.assert_awaited_once_with(200, index)


# --- list_files ----------------------------------------------------------------------------


async def test_list_files_returns_the_printers_files_newest_first(monkeypatch):
    client = _client()
    client.list_files.return_value = [
        {"path": "old.gcode", "modified": 1700000000.0, "size": 1234, "permissions": "rw"},
        {"path": ".udisk/new.gcode", "modified": 1800000000.5, "size": 99},
        {"filename": "legacy.gcode"},  # older Moonraker
        {"path": ""},
        "junk",
    ]
    hass, registry = _hass(client)
    handlers = _handlers(hass, monkeypatch, registry)

    result = await handlers["list_files"](MagicMock(data={"config_entry_id": "entry1"}))

    assert result == {
        "files": [
            {"path": ".udisk/new.gcode", "size": 99, "modified": "2027-01-15T08:00:00.500000+00:00"},
            {"path": "old.gcode", "size": 1234, "modified": "2023-11-14T22:13:20+00:00"},
            {"path": "legacy.gcode"},
        ]
    }


async def test_list_files_failure_is_a_home_assistant_error(monkeypatch):
    client = _client()
    client.list_files.side_effect = OSError("Connection refused")
    hass, registry = _hass(client)
    handlers = _handlers(hass, monkeypatch, registry)

    with pytest.raises(HomeAssistantError, match="Connection refused") as err:
        await handlers["list_files"](MagicMock(data={"config_entry_id": "entry1"}))

    assert err.value.translation_key == "command_failed"


def test_list_files_only_returns_a_response():
    hass = MagicMock()
    integration._register_services(hass)
    call = next(
        c for c in hass.services.async_register.call_args_list if c.args[1] == "list_files"
    )

    assert call.kwargs["supports_response"] is SupportsResponse.ONLY


# --- translations --------------------------------------------------------------------------


def _keys_used_in_code():
    used = set()
    for path in INTEGRATION.glob("*.py"):
        used |= set(
            re.findall(
                r'(?:translated_error|_refuse_while_printing)\(\s*\w+,\s*"(\w+)"',
                path.read_text(),
            )
        )
    return used


def test_every_error_key_has_a_message():
    used = _keys_used_in_code()

    assert used  # the scan found them
    assert used <= set(STRINGS["exceptions"])


def test_no_message_is_left_unused():
    assert set(STRINGS["exceptions"]) <= _keys_used_in_code()


def test_translations_match_strings():
    english = json.loads((INTEGRATION / "translations" / "en.json").read_text())

    assert english == STRINGS
