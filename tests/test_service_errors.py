"""Integration services fail with Home Assistant errors, not raw aiohttp ones."""
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("homeassistant")

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

import custom_components.snapmaker_u1 as integration
from custom_components.snapmaker_u1.const import DOMAIN


@pytest.fixture
def services():
    """Register the services on a mock hass; returns (handlers by name, client)."""
    client = MagicMock()
    hass = MagicMock()
    hass.data = {DOMAIN: {"entry1": MagicMock(client=client)}}
    # execute_gcode is an admin service: the mock calls come from an admin
    hass.auth.async_get_user = AsyncMock(return_value=MagicMock(is_admin=True))
    hass.async_run_hass_job.side_effect = lambda job, *args: job.target(*args)
    integration._register_services(hass)
    handlers = {
        call.args[1]: call.args[2] for call in hass.services.async_register.call_args_list
    }
    return handlers, client


def _call(**data):
    return MagicMock(data={"config_entry_id": "entry1", **data})


@pytest.mark.parametrize(
    ("service", "method", "data"),
    [
        ("execute_gcode", "execute_gcode", {"script": "G28"}),
        ("set_bed_temperature", "set_bed_temperature", {"temperature": 60}),
        ("set_nozzle_temperature", "set_nozzle_temperature", {"temperature": 215}),
        ("start_print", "start_print", {"filename": "benchy.gcode"}),
        ("exclude_object", "exclude_object", {"name": "part_1"}),
    ],
)
async def test_printer_failure_becomes_home_assistant_error(services, service, method, data):
    handlers, client = services
    setattr(client, method, AsyncMock(side_effect=OSError("Connection refused")))

    with pytest.raises(HomeAssistantError, match="Connection refused") as err:
        await handlers[service](_call(**data))
    assert not isinstance(err.value, ServiceValidationError)


async def test_timeout_names_the_error(services):
    handlers, client = services
    client.execute_gcode = AsyncMock(side_effect=TimeoutError())

    with pytest.raises(HomeAssistantError, match="TimeoutError"):
        await handlers["execute_gcode"](_call(script="BED_MESH_CALIBRATE"))


async def test_bad_argument_becomes_validation_error(services):
    handlers, client = services
    client.exclude_object = AsyncMock(side_effect=ValueError("No object named 'x'"))

    with pytest.raises(ServiceValidationError, match="No object named"):
        await handlers["exclude_object"](_call(name="x"))


async def test_success_passes_arguments_through(services):
    handlers, client = services
    client.set_nozzle_temperature = AsyncMock()

    await handlers["set_nozzle_temperature"](_call(temperature=215, extruder_index=2))

    client.set_nozzle_temperature.assert_awaited_once_with(215, 2)


async def test_unknown_entry_is_validation_error(services):
    handlers, _client = services

    with pytest.raises(ServiceValidationError):
        await handlers["execute_gcode"](
            MagicMock(data={"config_entry_id": "nope", "script": "G28"})
        )
