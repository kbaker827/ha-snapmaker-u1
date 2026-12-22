"""Klipper recovery, typed-in addresses, preview refresh, diagnostics and Online."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.data_entry_flow import FlowResultType

from custom_components.snapmaker_u1.binary_sensor import SnapmakerOnlineSensor
from custom_components.snapmaker_u1.button import BUTTON_DESCRIPTIONS
from custom_components.snapmaker_u1.config_flow import (
    SnapmakerConfigFlow,
    normalize_address,
)
from custom_components.snapmaker_u1.const import CONF_HOST, CONF_PORT, DOMAIN
from custom_components.snapmaker_u1.diagnostics import async_get_config_entry_diagnostics
from custom_components.snapmaker_u1.image import SnapmakerPrintPreview
from custom_components.snapmaker_u1.pysnapmaker.client import CONNECTION_OK
from custom_components.snapmaker_u1.pysnapmaker.models import SnapmakerPrinterData

CHECK = "custom_components.snapmaker_u1.config_flow.SnapmakerClient.async_check_connection"
RESTART = {d.key: d for d in BUTTON_DESCRIPTIONS}["restart_klipper"]


# --- Restart Klipper ----------------------------------------------------------------


def _coordinator(state, klipper):
    data = SnapmakerPrinterData()
    data.print_stats.state = state
    data.klipper_state = klipper
    return SimpleNamespace(data=data)


@pytest.mark.parametrize("klipper", ["shutdown", "error", "startup"])
def test_restart_klipper_after_a_crash_mid_print(klipper):
    # A thermal runaway shuts Klipper down; print_stats can still say
    # "printing", and restarting is the way out.
    assert RESTART.available_fn(_coordinator("printing", klipper))


def test_restart_klipper_stays_off_while_a_print_runs():
    assert not RESTART.available_fn(_coordinator("printing", "ready"))
    assert not RESTART.available_fn(_coordinator("paused", "ready"))


# --- typed-in addresses ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "port", "expected"),
    [
        ("192.0.2.10", 80, ("192.0.2.10", 80)),
        ("  192.0.2.10  ", 80, ("192.0.2.10", 80)),
        ("http://192.0.2.10", 80, ("192.0.2.10", 80)),
        ("http://192.0.2.10/", 80, ("192.0.2.10", 80)),
        ("http://192.0.2.10/#/", 80, ("192.0.2.10", 80)),
        ("192.0.2.10:7125", 80, ("192.0.2.10", 7125)),
        ("http://u1.local:7125/", 80, ("u1.local", 7125)),
        ("https://u1.example.com", 80, ("u1.example.com", 443)),
        ("https://u1.example.com", 8443, ("u1.example.com", 8443)),
        ("fd00::10", 80, ("fd00::10", 80)),
        ("[fd00::10]:7125", 80, ("fd00::10", 7125)),
        ("http://[fd00::10]/", 80, ("fd00::10", 80)),
    ],
)
def test_normalize_address(typed, port, expected):
    assert normalize_address(typed, port) == expected


async def test_printer_step_accepts_a_pasted_url(shared_session):
    flow = SnapmakerConfigFlow()
    flow.hass = MagicMock()
    flow.hass.config_entries.async_entries.return_value = []
    flow.context = {"source": "user"}
    flow.handler = DOMAIN
    flow.flow_id = "flow1"
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)) as check:
        result = await flow.async_step_printer(
            {CONF_HOST: "http://192.0.2.10:7125/", CONF_PORT: 80, "api_key": ""}
        )

    check.assert_awaited_once_with("192.0.2.10", 7125, None, session=shared_session)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_HOST] == "192.0.2.10"
    assert result["data"][CONF_PORT] == 7125


# --- print preview --------------------------------------------------------------------


def _preview(state="complete"):
    coordinator = MagicMock()
    coordinator.entry.entry_id = "entry1"
    coordinator.data = SnapmakerPrinterData()
    coordinator.data.print_stats.filename = "cube.gcode"
    coordinator.data.print_stats.state = state
    with patch("homeassistant.components.image.ImageEntity.__init__", return_value=None):
        entity = SnapmakerPrintPreview(MagicMock(), coordinator)
    entity.async_write_ha_state = MagicMock()
    entity._image = b"old"
    return entity, coordinator


def test_reprint_of_the_same_file_reloads_the_preview():
    # The file may have been sliced again and uploaded under the same name
    entity, coordinator = _preview("complete")

    coordinator.data.print_stats.state = "printing"
    entity._handle_coordinator_update()

    assert entity._image is None


def test_resume_keeps_the_preview():
    entity, coordinator = _preview("paused")

    coordinator.data.print_stats.state = "printing"
    entity._handle_coordinator_update()

    assert entity._image == b"old"


# --- diagnostics ----------------------------------------------------------------------


async def test_diagnostics_show_options_and_state_without_the_serial():
    data = SnapmakerPrinterData()
    data.serial_number = "U1ABC123"
    data.print_stats.estimated_time = 3600.0
    coordinator = MagicMock(data=data)
    coordinator.client.connected = True
    hass = MagicMock()
    hass.data = {DOMAIN: {"entry1": coordinator}}
    entry = MagicMock(
        entry_id="entry1",
        data={"host": "192.0.2.10", "api_key": "secret", "serial_number": "U1ABC123"},
        options={"refresh_interval": 5},
    )

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["options"] == {"refresh_interval": 5}
    assert result["state"]["print_stats"]["estimated_time"] == 3600.0
    assert "U1ABC123" not in repr(result)
    assert "secret" not in repr(result)


# --- Online ---------------------------------------------------------------------------


def test_online_sensor_reports_reachability_and_is_always_available():
    coordinator = MagicMock()
    coordinator.entry.entry_id = "entry1"
    coordinator.last_update_success = False
    sensor = SnapmakerOnlineSensor(coordinator)

    assert sensor.unique_id == "entry1_online"
    assert sensor.available is True
    assert sensor.is_on is False

    coordinator.last_update_success = True
    assert sensor.is_on is True
