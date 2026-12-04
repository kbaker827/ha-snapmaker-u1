"""Every platform sets up against a fully featured U1 and its entities read state.

Builds the printer the way the client sees it after discovery (stock U1
objects, Snapmaker firmware objects, four toolheads), runs each platform's
async_setup_entry and reads every entity's state. This catches an import,
setup or property error that only shows on a real install, and duplicate
unique IDs across platforms.
"""
import importlib
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("homeassistant")

from custom_components.snapmaker_u1 import PLATFORMS
from custom_components.snapmaker_u1.const import DOMAIN
from custom_components.snapmaker_u1.pysnapmaker import SnapmakerClient

OBJECTS = [
    "print_stats",
    "virtual_sdcard",
    "display_status",
    "idle_timeout",
    "heater_bed",
    "fan",
    "toolhead",
    "gcode_move",
    "webhooks",
    "led cavity_led",
    "print_task_config",
    "machine_state_manager",
    "defect_detection",
    "filament_detect",
    "filament_feed left",
    "filament_feed right",
    "fan_generic cavity_fan",
    "bed_mesh",
    "timelapse",
    "temperature_sensor cavity",
    *(f"extruder{i or ''}" for i in range(4)),
    *(f"filament_motion_sensor e{i}_filament" for i in range(4)),
    *(f"filament_entangle_detect e{i}_filament" for i in range(4)),
]

STATUS = {
    "webhooks": {"state": "ready"},
    "print_stats": {"state": "standby", "exception": {"id": 522, "code": 0, "message": "class CodedException"}},
    "virtual_sdcard": {"pl_env_valid": False},
    "display_status": {"message": "Hello", "progress": 0},
    "idle_timeout": {"state": "Ready"},
    "machine_state_manager": {"main_state": 0, "action_code": 0},
    "print_task_config": {"auto_bed_leveling": True, "filament_entangle_sen": "medium", "filament_type": ["PLA"] * 4},
    "defect_detection": {"main_enable": True, "noodle": {"enable": True, "sensitivity": "high"}},
    "filament_detect": {"info": [{"MANUFACTURER": "Polymaker", "DIAMETER": 175}] * 4},
    "filament_feed left": {"extruder0": {"channel_state": "load_finish", "channel_error": "ok"}},
    "fan_generic cavity_fan": {"speed": 0.5, "rpm": 2000},
    "bed_mesh": {"profile_name": "default", "mesh_matrix": [[0.1, -0.05], [0.0, 0.2]]},
    "timelapse": {"is_active": False},
    **{f"extruder{i or ''}": {"temperature": 25.0, "nozzle_diameter": 0.4, "switch_count": 3} for i in range(4)},
    **{f"filament_entangle_detect e{i}_filament": {"detect_factor": 1.0} for i in range(4)},
}


@pytest.fixture
async def client():
    client = SnapmakerClient("192.0.2.10", 80)
    client._get = AsyncMock(return_value={"result": {"objects": OBJECTS}})
    await client._discover_dynamic_objects()
    await client._process_status(STATUS)
    return client


@pytest.fixture
def setup(client):
    entry = MagicMock(entry_id="entry1", data={"host": "192.0.2.10", "port": 80}, options={})
    coordinator = MagicMock()
    coordinator.entry = entry
    coordinator.client = client
    coordinator.data = client.data
    coordinator.last_update_success = True
    coordinator.device_info = {"identifiers": {(DOMAIN, "entry1")}}
    hass = MagicMock()
    hass.data = {DOMAIN: {"entry1": coordinator}}
    return hass, entry


async def _entities(hass, entry):
    entities = []
    for platform in PLATFORMS:
        module = importlib.import_module(f"custom_components.snapmaker_u1.{platform.value}")
        added = []
        await module.async_setup_entry(hass, entry, lambda new, *_args, **_kw: added.extend(new))
        entities.extend((platform.value, entity) for entity in added)
    return entities


async def test_unique_ids_do_not_collide(setup):
    entities = await _entities(*setup)

    ids = [(platform, entity.unique_id) for platform, entity in entities]
    assert len(ids) == len(set(ids))
    assert len(entities) > 100


@pytest.mark.parametrize(
    "unique_id",
    [
        "entry1_display_message",
        "entry1_idle_state",
        "entry1_cloud_download",
        "entry1_host_cpu_usage",
        "entry1_host_memory_usage",
        "entry1_bed_mesh_range",
        "entry1_timelapse_recording",
        "entry1_extruder3_tangle_factor",
        "entry1_cavity_fan",
        "entry1_print_pref_auto_bed_leveling",
        "entry1_defect_detection_noodle",
        "entry1_extruder_rescan_spool",
    ],
)
async def test_new_entities_are_created(setup, unique_id):
    entities = await _entities(*setup)

    assert unique_id in {entity.unique_id for _platform, entity in entities}


STATE_PROPERTIES = (
    "available",
    "native_value",
    "is_on",
    "current_option",
    "options",
    "extra_state_attributes",
    "native_min_value",
    "native_max_value",
)


async def test_every_entity_reads_its_state(setup):
    entities = await _entities(*setup)

    for platform, entity in entities:
        for name in STATE_PROPERTIES:
            if hasattr(type(entity), name):
                try:
                    getattr(entity, name)
                except Exception as exc:  # pragma: no cover - the failure message
                    pytest.fail(f"{platform} {entity.unique_id}.{name}: {exc!r}")


async def test_new_entity_states(setup):
    entities = {entity.unique_id: entity for _p, entity in await _entities(*setup)}

    assert entities["entry1_display_message"].native_value == "Hello"
    assert entities["entry1_idle_state"].native_value == "Ready"
    assert entities["entry1_cloud_download"].native_value == "idle"
    assert entities["entry1_bed_mesh_range"].native_value == 0.25
    assert entities["entry1_bed_mesh_range"].extra_state_attributes == {"profile": "default", "points": 4}
    assert entities["entry1_timelapse_recording"].is_on is False
    assert entities["entry1_extruder3_tangle_factor"].native_value == 1.0
    assert entities["entry1_cavity_fan"].native_value == 50.0
    assert entities["entry1_cavity_fan"].extra_state_attributes == {"rpm": 2000}


async def test_number_commands(setup, client):
    entities = {entity.unique_id: entity for _p, entity in await _entities(*setup)}
    client.execute_gcode = AsyncMock()

    await entities["entry1_extruder2_tangle_factor"].async_set_native_value(1.5)
    await entities["entry1_cavity_fan"].async_set_native_value(30)

    assert [c.args[0] for c in client.execute_gcode.await_args_list] == [
        "SET_FILAMENT_ENTANGLE_DETECT_FACTOR SENSOR=e2_filament DETECT_FACTOR=1.50",
        "SET_FAN_SPEED FAN=cavity_fan SPEED=0.3",
    ]
