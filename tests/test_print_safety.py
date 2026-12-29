"""Controls that would ruin a running print, services and print event details."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.exceptions import ServiceValidationError

import custom_components.snapmaker_u1 as integration
from custom_components.snapmaker_u1 import coordinator as coordinator_module
from custom_components.snapmaker_u1.button import BUTTON_DESCRIPTIONS
from custom_components.snapmaker_u1.const import DOMAIN
from custom_components.snapmaker_u1.coordinator import SnapmakerDataUpdateCoordinator
from custom_components.snapmaker_u1.number import STATIC_NUMBER_DESCRIPTIONS
from custom_components.snapmaker_u1.pysnapmaker.models import SnapmakerPrinterData

BUTTONS = {d.key: d for d in BUTTON_DESCRIPTIONS}
NUMBERS = {d.key: d for d in STATIC_NUMBER_DESCRIPTIONS}


def _coordinator(state="standby", klipper="ready"):
    data = SnapmakerPrinterData()
    data.klipper_state = klipper
    data.print_stats.state = state
    return SimpleNamespace(data=data)


# --- buttons -----------------------------------------------------------------------


@pytest.mark.parametrize("key", ["home_all", "home_x", "home_y", "home_z", "restart_klipper"])
@pytest.mark.parametrize("state", ["printing", "paused"])
def test_print_ruining_buttons_are_off_during_a_print(key, state):
    assert not BUTTONS[key].available_fn(_coordinator(state))


@pytest.mark.parametrize("key", ["home_all", "home_x", "home_y", "home_z", "restart_klipper"])
def test_print_ruining_buttons_work_when_idle(key):
    assert BUTTONS[key].available_fn(_coordinator("complete"))


def test_restart_klipper_works_while_klipper_is_down():
    # The way out of a Klipper error or shutdown
    assert BUTTONS["restart_klipper"].available_fn(_coordinator("error", "shutdown"))


def test_homing_needs_klipper_ready():
    assert not BUTTONS["home_all"].available_fn(_coordinator("standby", "shutdown"))


def test_emergency_stop_is_always_there():
    assert BUTTONS["emergency_stop"].available_fn is None


def test_bed_target_needs_klipper_ready():
    assert not NUMBERS["bed_target"].available_fn(_coordinator(klipper="shutdown"))
    assert NUMBERS["bed_target"].available_fn(_coordinator())


# --- services ----------------------------------------------------------------------


async def test_services_exist_before_any_printer_loads():
    # A printer that is off when Home Assistant starts never loads its entry:
    # automations calling the services should get a clear error, not
    # "action not found".
    hass = MagicMock()
    hass.data = {}
    with patch.object(integration, "async_register_frontend", AsyncMock()):
        assert await integration.async_setup(hass, {})

    registered = {c.args[1] for c in hass.services.async_register.call_args_list}
    assert registered == {
        "execute_gcode",
        "set_bed_temperature",
        "set_nozzle_temperature",
        "start_print",
        "exclude_object",
        "move_axis",
        "extrude",
        "delete_file",
        "save_timelapse",
        "move_file",
        "preheat",
        "list_files",
        "list_print_history",
    }


async def test_service_for_a_printer_that_is_not_loaded():
    hass = MagicMock()
    hass.data = {}
    # execute_gcode is an admin service: the mock calls come from an admin
    hass.auth.async_get_user = AsyncMock(return_value=MagicMock(is_admin=True))
    hass.async_run_hass_job.side_effect = lambda job, *args: job.target(*args)
    integration._register_services(hass)
    handler = {c.args[1]: c.args[2] for c in hass.services.async_register.call_args_list}

    with pytest.raises(ServiceValidationError, match="not loaded"):
        await handler["execute_gcode"](
            MagicMock(data={"config_entry_id": "entry1", "script": "G28"})
        )


@pytest.mark.parametrize("state", ["printing", "paused"])
async def test_start_print_refuses_while_printing(state):
    client = MagicMock()
    client.data.print_stats.state = state
    client.start_print = AsyncMock()
    hass = MagicMock()
    hass.data = {DOMAIN: {"entry1": MagicMock(client=client)}}
    integration._register_services(hass)
    handler = {c.args[1]: c.args[2] for c in hass.services.async_register.call_args_list}

    with pytest.raises(ServiceValidationError, match="already running"):
        await handler["start_print"](
            MagicMock(data={"config_entry_id": "entry1", "filename": "cube.gcode"})
        )
    client.start_print.assert_not_awaited()


# --- print event details -----------------------------------------------------------


def _fire(state, **stats):
    coordinator = MagicMock(spec=SnapmakerDataUpdateCoordinator)
    coordinator.entry = MagicMock(entry_id="entry1")
    coordinator.hass = MagicMock()
    data = SnapmakerPrinterData()
    data.print_stats.state = state
    data.print_stats.filename = "cube.gcode"
    for name, value in stats.items():
        setattr(data.print_stats, name, value)
    data.virtual_sdcard.progress = 0.42
    with patch.object(coordinator_module.dr, "async_get"):
        SnapmakerDataUpdateCoordinator._fire_event(coordinator, "evt", data)
    return coordinator.hass.bus.async_fire.call_args.args[1]


def test_print_event_carries_the_print_details():
    payload = _fire(
        "complete",
        print_duration=3600.4,
        total_duration=3700.9,
        filament_used=1234.56,
        filament_weight=3.7,
    )

    assert payload["print_duration"] == 3600
    assert payload["total_duration"] == 3701
    assert payload["filament_used"] == 1234.6
    assert payload["filament_weight"] == 3.7
    assert payload["progress"] == 42.0
    assert "message" not in payload


def test_failed_print_event_carries_the_error():
    payload = _fire("error", message="Heater extruder not heating at expected rate")

    assert payload["message"] == "Heater extruder not heating at expected rate"
    assert payload["filament_weight"] is None
