"""Homed sensor, Preheat and Restart Moonraker buttons, bed mesh select, services."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("homeassistant")

from homeassistant.exceptions import ServiceValidationError

import custom_components.snapmaker_u1 as integration
from custom_components.snapmaker_u1.button import BUTTON_DESCRIPTIONS
from custom_components.snapmaker_u1.const import DOMAIN
from custom_components.snapmaker_u1.definitions import PRINTER_BINARY_SENSORS
from custom_components.snapmaker_u1.pysnapmaker.models import BedMesh, SnapmakerPrinterData
from custom_components.snapmaker_u1.select import BedMeshProfileSelect

BUTTONS = {d.key: d for d in BUTTON_DESCRIPTIONS}
HOMED = next(d for d in PRINTER_BINARY_SENSORS if d.key == "all_homed")


def _coordinator(state="standby", homed="", klipper="ready"):
    data = SnapmakerPrinterData()
    data.print_stats.state = state
    data.klipper_state = klipper
    data.toolhead.homed_axes = homed
    return SimpleNamespace(data=data)


@pytest.mark.parametrize(("homed", "expected"), [("xyz", True), ("xy", False), ("", False)])
def test_all_homed(homed, expected):
    entity = SimpleNamespace(coordinator=_coordinator(homed=homed))

    assert HOMED.value_fn(entity) is expected
    assert HOMED.extra_attributes_fn(entity) == {"homed_axes": homed}


def test_homed_is_unavailable_while_klipper_is_down():
    entity = SimpleNamespace(coordinator=_coordinator(homed="xyz", klipper="shutdown"))
    assert not HOMED.available_fn(entity)


@pytest.mark.parametrize("key", ["restart_moonraker", "preheat"])
@pytest.mark.parametrize("state", ["printing", "paused"])
def test_buttons_are_off_during_a_print(key, state):
    assert not BUTTONS[key].available_fn(_coordinator(state))


@pytest.mark.parametrize("key", ["restart_moonraker", "preheat"])
def test_buttons_work_when_idle(key):
    assert BUTTONS[key].available_fn(_coordinator("complete"))


def test_restart_moonraker_works_after_a_shutdown_mid_print():
    assert BUTTONS["restart_moonraker"].available_fn(_coordinator("printing", klipper="shutdown"))


def test_restart_moonraker_works_while_klipper_is_down():
    assert BUTTONS["restart_moonraker"].available_fn(_coordinator("error", klipper="shutdown"))


def _select(state="standby", profiles=("default", "pei_100"), active="default"):
    coordinator = MagicMock()
    coordinator.entry = MagicMock(entry_id="entry1")
    coordinator.last_update_success = True
    coordinator.data = _coordinator(state).data
    coordinator.data.bed_mesh = BedMesh(profile=active, profiles=list(profiles))
    coordinator.client.load_bed_mesh = AsyncMock()
    return BedMeshProfileSelect(coordinator), coordinator


async def test_bed_mesh_select():
    select, coordinator = _select()

    assert select.options == ["default", "pei_100"]
    assert select.current_option == "default"
    assert select.available
    await select.async_select_option("pei_100")
    coordinator.client.load_bed_mesh.assert_awaited_once_with("pei_100")


def test_bed_mesh_select_off_during_a_print_or_without_profiles():
    assert not _select("printing")[0].available
    assert not _select(profiles=())[0].available


def test_unsaved_mesh_shows_no_option():
    assert _select(active="adaptive")[0].current_option is None


async def test_bed_mesh_refusal_is_a_validation_error():
    select, coordinator = _select()
    coordinator.client.load_bed_mesh.side_effect = ValueError("No saved bed mesh")

    with pytest.raises(ServiceValidationError):
        await select.async_select_option("gone")


def _services(state="standby", ready=True):
    client = MagicMock()
    client.data.print_stats.state = state
    client.data.is_ready = ready
    client.move_file = AsyncMock()
    client.preheat = AsyncMock()
    hass = MagicMock()
    hass.data = {DOMAIN: {"entry1": MagicMock(client=client)}}
    integration._register_services(hass)
    calls = hass.services.async_register.call_args_list
    return client, {c.args[1]: c.args[2] for c in calls}, {c.args[1]: c.args[3] for c in calls}


async def test_move_file_service():
    client, handlers, schemas = _services()
    data = schemas["move_file"](
        {"config_entry_id": "entry1", "filename": "a.gcode", "new_filename": "b.gcode"}
    )

    await handlers["move_file"](MagicMock(data=data))

    client.move_file.assert_awaited_once_with("a.gcode", "b.gcode")


async def test_preheat_service_passes_overrides():
    client, handlers, schemas = _services()
    data = schemas["preheat"]({"config_entry_id": "entry1", "bed_temperature": "65"})

    await handlers["preheat"](MagicMock(data=data))

    client.preheat.assert_awaited_once_with(None, 65)


@pytest.mark.parametrize("state", ["printing", "paused"])
async def test_preheat_service_refuses_during_a_print(state):
    client, handlers, schemas = _services(state)
    data = schemas["preheat"]({"config_entry_id": "entry1"})

    with pytest.raises(ServiceValidationError, match="print is running"):
        await handlers["preheat"](MagicMock(data=data))
    client.preheat.assert_not_awaited()


async def test_preheat_without_filament_is_a_validation_error():
    client, handlers, schemas = _services()
    client.preheat.side_effect = ValueError("No nozzle has filament loaded")

    with pytest.raises(ServiceValidationError, match="No nozzle"):
        await handlers["preheat"](MagicMock(data=schemas["preheat"]({"config_entry_id": "entry1"})))


async def test_preheat_service_refuses_while_klipper_is_down():
    client, handlers, schemas = _services(ready=False)

    with pytest.raises(ServiceValidationError, match="isn't ready"):
        await handlers["preheat"](MagicMock(data=schemas["preheat"]({"config_entry_id": "entry1"})))
    client.preheat.assert_not_awaited()
