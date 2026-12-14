"""Preheat planning, move_file, bed mesh profiles and Restart Moonraker."""
from unittest.mock import AsyncMock

import aiohttp
import pytest

from pysnapmaker import SnapmakerClient
from pysnapmaker import extras_status as ex
from pysnapmaker.models import BedMesh, FilamentSlot, SnapmakerPrinterData, SpoolTag
from pysnapmaker.preheat import material_temps, plan_preheat


def _data(*slots):
    data = SnapmakerPrinterData()
    for index, (material, loaded, tag) in enumerate(slots):
        data.filament_slots[index] = FilamentSlot(
            material=material, loaded=loaded, official=tag is not None
        )
        if tag:
            data.spool_tags[index] = tag
    return data


@pytest.mark.parametrize(
    ("material", "temps"),
    [("PLA", (200, 60)), ("PLA-CF", (200, 60)), ("petg", (235, 70)),
     ("PET", (240, 70)), ("PC", (270, 100)), ("PCTG", (240, 70)),
     ("Unobtanium", (200, 60)), (None, (200, 60))],
)
def test_material_temps(material, temps):
    assert material_temps(material) == temps


def test_preheat_uses_the_rfid_tag_then_the_material():
    tag = SpoolTag(nozzle_temperature_min=190, bed_temperature=55)
    data = _data(("PLA", True, tag), ("PETG", True, None), ("ABS", False, None))

    plan = plan_preheat(data)

    assert plan.nozzles == {0: 190, 1: 235}  # T2 has nothing loaded
    assert plan.bed == 70  # the warmest a loaded filament wants


def test_preheat_overrides_and_limits():
    data = _data(("PLA", True, None), ("PLA", True, None))

    plan = plan_preheat(data, nozzle=400, bed=150)

    assert plan.nozzles == {0: 300, 1: 300}
    assert plan.bed == 120


def test_preheat_needs_a_loaded_nozzle():
    with pytest.raises(ValueError, match="No nozzle has filament"):
        plan_preheat(_data(("PLA", False, None)))


@pytest.fixture
def client():
    client = SnapmakerClient("192.0.2.10", 80)
    client._post = AsyncMock(return_value={})
    return client


async def test_preheat_sends_one_script_without_tool_changes(client):
    client._data = _data(("PLA", True, None), (None, False, None), ("PETG", True, None))

    await client.preheat()

    script = client._post.await_args.args[1]["script"].split("\n")
    assert script == [
        "M140 S70",
        "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=200",
        "SET_HEATER_TEMPERATURE HEATER=extruder2 TARGET=235",
    ]


async def test_move_file(client):
    await client.move_file("cube.gcode", "/done/cube v2.gcode")

    endpoint, body = client._post.await_args.args
    assert endpoint == "/server/files/move"
    assert body == {"source": "gcodes/cube.gcode", "dest": "gcodes/done/cube v2.gcode"}


@pytest.mark.parametrize(
    ("source", "dest"),
    [("cube.gcode", "../printer.cfg"), ("../x", "y.gcode"), ("a.gcode", "a.gcode")],
)
async def test_move_file_refuses_bad_paths(client, source, dest):
    with pytest.raises(ValueError):
        await client.move_file(source, dest)
    client._post.assert_not_awaited()


async def test_move_file_refuses_the_file_being_printed(client):
    client._data.print_stats.state = "paused"
    client._data.print_stats.filename = "cube.gcode"

    with pytest.raises(ValueError, match="being printed"):
        await client.move_file("cube.gcode", "old/cube.gcode")


def test_bed_mesh_profiles_are_read():
    data = SnapmakerPrinterData()

    ex.update_bed_mesh(data, {"profiles": {"hot_bed": {}, "default": {}}})

    assert data.bed_mesh.profiles == ["default", "hot_bed"]


async def test_load_bed_mesh(client):
    client._data.bed_mesh = BedMesh(profiles=["default", "pei_100"])

    await client.load_bed_mesh("pei_100")

    assert client._post.await_args.args[1]["script"] == "BED_MESH_PROFILE LOAD=pei_100"


@pytest.mark.parametrize("name", ["missing", "has space", "a;b"])
async def test_load_bed_mesh_refuses_unknown_or_unsafe_names(client, name):
    client._data.bed_mesh = BedMesh(profiles=["default", "has space", "a;b"])

    with pytest.raises(ValueError):
        await client.load_bed_mesh(name)
    client._post.assert_not_awaited()


async def test_restart_moonraker(client):
    await client.restart_moonraker()

    assert client._post.await_args.args[0] == "/server/restart"


async def test_restart_moonraker_tolerates_the_dropped_connection(client):
    client._post.side_effect = aiohttp.ServerDisconnectedError()

    await client.restart_moonraker()


def test_preheat_ignores_a_tag_left_from_an_earlier_rfid_spool():
    data = _data(("PETG", True, None))
    data.spool_tags[0] = SpoolTag(nozzle_temperature_min=190, bed_temperature=55)

    plan = plan_preheat(data)

    assert plan.nozzles == {0: 235}
    assert plan.bed == 70
