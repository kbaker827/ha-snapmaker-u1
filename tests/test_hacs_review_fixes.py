"""Regression tests for the HACS review (hacs/default#16406) fixes in 1.31.1."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("homeassistant")

from homeassistant.const import UnitOfTemperature
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers.selector import TextSelector, TextSelectorType

import custom_components.snapmaker_u1 as integration
from custom_components.snapmaker_u1 import config_flow
from custom_components.snapmaker_u1.camera import SnapmakerCamera
from custom_components.snapmaker_u1.const import (
    CONF_API_KEY,
    CONF_TEMPERATURE_UNIT,
    DOMAIN,
    TEMP_UNIT_CELSIUS,
    TEMP_UNIT_FAHRENHEIT,
    TEMP_UNIT_SYSTEM,
)
from custom_components.snapmaker_u1.pysnapmaker import client as client_module
from custom_components.snapmaker_u1.pysnapmaker.client import SnapmakerClient
from custom_components.snapmaker_u1.pysnapmaker.redact import redact_url, redact_urls

COMPONENT = Path(integration.__file__).parent
CREDS_URL = "http://admin:hunter2@192.0.2.10/webcam/?action=snapshot"


# --- 1. API key field is a password selector -----------------------------------------


def _api_key_validator(schema):
    for key, value in schema.schema.items():
        if key == CONF_API_KEY:
            return value
    raise AssertionError("no API key field")


def test_user_form_masks_the_api_key():
    selector = _api_key_validator(config_flow._STEP_USER_SCHEMA)
    assert isinstance(selector, TextSelector)
    assert selector.config["type"] == TextSelectorType.PASSWORD


def test_no_form_asks_for_the_api_key_as_plain_text():
    source = (COMPONENT / "config_flow.py").read_text()
    # Every CONF_API_KEY field in a schema uses the password selector
    # user, zeroconf confirm, reconfigure and reauth forms
    assert len(re.findall(r"\)\s*:\s*_API_KEY_SELECTOR\b", source)) == 4
    assert not re.search(r"CONF_API_KEY,[^\n]*\)\s*:\s*str\b", source)


# --- 2. camera URLs are redacted ------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (CREDS_URL, "http://**REDACTED**@192.0.2.10/webcam/?action=snapshot"),
        ("rtsp://u:p@192.0.2.10:8554/s", "rtsp://**REDACTED**@192.0.2.10:8554/s"),
        ("http://192.0.2.10/x", "http://192.0.2.10/x"),
        ("", ""),
        (None, None),
    ],
)
def test_redact_url(url, expected):
    assert redact_url(url) == expected


def test_redact_urls_in_free_text():
    text = f"{CREDS_URL}: Cannot connect to host 192.0.2.10"
    assert "hunter2" not in redact_urls(text)
    assert "admin" not in redact_urls(text)
    assert redact_urls("no url here") == "no url here"


def test_camera_attributes_carry_no_credentials():
    entity = SnapmakerCamera.__new__(SnapmakerCamera)
    entity._client = MagicMock(
        camera_snapshot_url=CREDS_URL,
        camera_stream_url="http://user:pw@192.0.2.10/webcam/?action=stream",
    )
    entity._webcam = MagicMock(primary=True, rtsp_url="rtsp://u:p@192.0.2.10:8554/s")

    attrs = entity.extra_state_attributes

    assert attrs["snapshot_url"] == "http://**REDACTED**@192.0.2.10/webcam/?action=snapshot"
    assert attrs["stream_url"] == "http://**REDACTED**@192.0.2.10/webcam/?action=stream"
    assert attrs["rtsp_url"] == "rtsp://**REDACTED**@192.0.2.10:8554/s"


async def test_camera_logs_carry_no_credentials(caplog, monkeypatch):
    from custom_components.snapmaker_u1 import camera as camera_module

    entity = SnapmakerCamera.__new__(SnapmakerCamera)
    entity._hass = MagicMock()
    entity._client = MagicMock(host="192.0.2.10")
    entity._working_source = None
    entity._warned_unavailable = False
    entity._snapshot_candidates = lambda: [("snapshot", CREDS_URL)]
    entity._fetch_snapshot = AsyncMock(
        side_effect=camera_module.aiohttp.ClientError(f"bad {CREDS_URL}")
    )
    monkeypatch.setattr(camera_module, "async_get_clientsession", lambda _hass: None)
    caplog.set_level(logging.DEBUG)

    assert await entity._camera_image() is None
    entity._fetch_snapshot = AsyncMock(return_value=b"jpeg")
    assert await entity._camera_image() == b"jpeg"

    assert caplog.records
    assert "hunter2" not in caplog.text


async def test_client_webcam_debug_log_carries_no_credentials(caplog):
    client = SnapmakerClient("192.0.2.10", 80)
    client._get = AsyncMock(
        return_value={
            "result": {
                "webcams": [
                    {
                        "name": "cam",
                        "snapshot_url": CREDS_URL,
                        "stream_url": "http://user:pw@192.0.2.10/webcam/?action=stream",
                    }
                ]
            }
        }
    )
    client._discover_rtsp = AsyncMock()
    caplog.set_level(logging.DEBUG, logger=client_module.__name__)

    await client._discover_webcams()

    assert "Discovered webcams" in caplog.text
    assert "hunter2" not in caplog.text
    assert ":pw@" not in caplog.text
    # The client itself still uses the real URL to fetch images
    assert client.camera_snapshot_url == CREDS_URL


# --- 3. execute_gcode is admin only ---------------------------------------------------


def _gcode_handler(user):
    client = MagicMock(execute_gcode=AsyncMock())
    hass = MagicMock()
    hass.data = {DOMAIN: {"entry1": MagicMock(client=client)}}
    hass.auth.async_get_user = AsyncMock(return_value=user)
    hass.async_run_hass_job.side_effect = lambda job, *args: job.target(*args)
    integration._register_services(hass)
    handlers = {
        c.args[1]: c.args[2] for c in hass.services.async_register.call_args_list
    }
    return handlers["execute_gcode"], client


def _gcode_call(user_id):
    return MagicMock(
        data={"config_entry_id": "entry1", "script": "G28"},
        context=SimpleNamespace(user_id=user_id),
    )


async def test_execute_gcode_refuses_a_non_admin_user():
    handler, client = _gcode_handler(MagicMock(is_admin=False))
    with pytest.raises(Unauthorized):
        await handler(_gcode_call("user1"))
    client.execute_gcode.assert_not_awaited()


async def test_execute_gcode_runs_for_an_admin_user():
    handler, client = _gcode_handler(MagicMock(is_admin=True))
    await handler(_gcode_call("admin1"))
    client.execute_gcode.assert_awaited_once()


async def test_execute_gcode_runs_without_a_user_context():
    # Automations and scripts call services without a user
    handler, client = _gcode_handler(None)
    await handler(_gcode_call(None))
    client.execute_gcode.assert_awaited_once()


# --- 4. a unit set on an entity survives setup ----------------------------------------


class FakeRegistry:
    def __init__(self, entries):
        self.entries = {e.entity_id: e for e in entries}
        self.writes = 0

    def async_update_entity_options(self, entity_id, domain, options):
        entry = self.entries[entity_id]
        entry.options = {**entry.options, domain: dict(options)}
        self.writes += 1


def _reg_entry(entity_id="sensor.u1_bed", options=None, domain="sensor"):
    return SimpleNamespace(
        entity_id=entity_id,
        domain=domain,
        device_class=None,
        original_device_class="temperature",
        options=options or {},
    )


def _apply(monkeypatch, registry, choice):
    monkeypatch.setattr(integration.er, "async_get", lambda _hass: registry)
    monkeypatch.setattr(
        integration.er,
        "async_entries_for_config_entry",
        lambda _registry, _entry_id: list(registry.entries.values()),
    )
    entry = MagicMock(entry_id="entry1", options={CONF_TEMPERATURE_UNIT: choice})
    integration._apply_temperature_unit(MagicMock(), entry)


def _unit(reg_entry):
    return reg_entry.options.get(reg_entry.domain, {}).get("unit_of_measurement")


def test_new_entity_gets_the_chosen_unit(monkeypatch):
    sensor = _reg_entry()
    registry = FakeRegistry([sensor])
    _apply(monkeypatch, registry, TEMP_UNIT_CELSIUS)
    assert _unit(sensor) == UnitOfTemperature.CELSIUS


def test_unit_set_on_an_entity_survives_a_restart(monkeypatch):
    sensor = _reg_entry()
    registry = FakeRegistry([sensor])
    _apply(monkeypatch, registry, TEMP_UNIT_CELSIUS)
    # The user switches this one sensor to °F in its entity settings
    registry.async_update_entity_options(
        sensor.entity_id, "sensor", {"unit_of_measurement": UnitOfTemperature.FAHRENHEIT}
    )
    writes = registry.writes

    _apply(monkeypatch, registry, TEMP_UNIT_CELSIUS)  # restart / reload

    assert _unit(sensor) == UnitOfTemperature.FAHRENHEIT
    assert registry.writes == writes  # nothing rewritten


def test_unit_set_on_an_entity_survives_home_assistant_default(monkeypatch):
    sensor = _reg_entry()
    registry = FakeRegistry([sensor])
    _apply(monkeypatch, registry, TEMP_UNIT_SYSTEM)
    registry.async_update_entity_options(
        sensor.entity_id, "sensor", {"unit_of_measurement": UnitOfTemperature.FAHRENHEIT}
    )

    _apply(monkeypatch, registry, TEMP_UNIT_SYSTEM)

    assert _unit(sensor) == UnitOfTemperature.FAHRENHEIT


def test_changing_the_option_updates_entities_left_on_it(monkeypatch):
    follows = _reg_entry("sensor.u1_bed")
    custom = _reg_entry("number.u1_bed_target", domain="number")
    registry = FakeRegistry([follows, custom])
    _apply(monkeypatch, registry, TEMP_UNIT_CELSIUS)
    registry.async_update_entity_options(
        custom.entity_id, "number", {"unit_of_measurement": UnitOfTemperature.KELVIN}
    )

    _apply(monkeypatch, registry, TEMP_UNIT_FAHRENHEIT)
    assert _unit(follows) == UnitOfTemperature.FAHRENHEIT
    assert _unit(custom) == UnitOfTemperature.KELVIN

    _apply(monkeypatch, registry, TEMP_UNIT_SYSTEM)
    assert _unit(follows) is None  # follows Home Assistant again
    assert _unit(custom) == UnitOfTemperature.KELVIN


def test_entity_from_an_older_version_keeps_its_unit(monkeypatch):
    # 1.31.0 forced the option on every start; a differing unit is the user's
    sensor = _reg_entry(
        options={"sensor": {"unit_of_measurement": UnitOfTemperature.FAHRENHEIT}}
    )
    registry = FakeRegistry([sensor])
    _apply(monkeypatch, registry, TEMP_UNIT_CELSIUS)
    assert _unit(sensor) == UnitOfTemperature.FAHRENHEIT


def test_non_temperature_entities_are_untouched(monkeypatch):
    other = _reg_entry("sensor.u1_progress")
    other.original_device_class = None
    registry = FakeRegistry([other])
    _apply(monkeypatch, registry, TEMP_UNIT_CELSIUS)
    assert registry.writes == 0


# --- 5. the card escapes action values ------------------------------------------------


def test_card_escapes_every_data_action():
    card = (COMPONENT / "www" / "snapmaker-u1-card.js").read_text()
    actions = re.findall(r'data-action="\$\{([^}]*)\}"', card)
    assert actions
    assert all(a.startswith("esc(") for a in actions), actions
