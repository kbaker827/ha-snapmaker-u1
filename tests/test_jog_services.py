"""move_axis and extrude services (ported from ha-bambulab)."""
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("homeassistant")

import voluptuous as vol
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

import custom_components.snapmaker_u1 as integration
from custom_components.snapmaker_u1.const import DOMAIN


def _setup(state="standby"):
    client = MagicMock()
    client.data.print_stats.state = state
    client.move_axis = AsyncMock()
    client.extrude = AsyncMock()
    hass = MagicMock()
    hass.data = {DOMAIN: {"entry1": MagicMock(client=client)}}
    integration._register_services(hass)
    calls = hass.services.async_register.call_args_list
    handlers = {c.args[1]: c.args[2] for c in calls}
    schemas = {c.args[1]: c.args[3] for c in calls}
    return client, handlers, schemas


async def test_move_axis_jogs_the_printer():
    client, handlers, schemas = _setup()
    data = schemas["move_axis"]({"config_entry_id": "entry1", "axis": "y", "distance": "-12.5"})

    await handlers["move_axis"](MagicMock(data=data))

    client.move_axis.assert_awaited_once_with("Y", -12.5)


async def test_extrude_feeds_filament():
    client, handlers, schemas = _setup()
    data = schemas["extrude"]({"config_entry_id": "entry1", "length": -3})

    await handlers["extrude"](MagicMock(data=data))

    client.extrude.assert_awaited_once_with(-3.0, 5.0)


@pytest.mark.parametrize("state", ["printing", "paused"])
@pytest.mark.parametrize(
    ("service", "fields"),
    [("move_axis", {"axis": "X", "distance": 10}), ("extrude", {"length": 10})],
)
async def test_jog_services_refuse_during_a_print(state, service, fields):
    client, handlers, schemas = _setup(state)
    data = schemas[service]({"config_entry_id": "entry1", **fields})

    with pytest.raises(ServiceValidationError, match="print is running"):
        await handlers[service](MagicMock(data=data))
    client.move_axis.assert_not_awaited()
    client.extrude.assert_not_awaited()


async def test_unhomed_axis_reaches_the_caller_as_a_validation_error():
    client, handlers, schemas = _setup()
    client.move_axis.side_effect = ValueError("Home the Z axis before moving it")
    data = schemas["move_axis"]({"config_entry_id": "entry1", "axis": "Z", "distance": 1})

    with pytest.raises(ServiceValidationError, match="Home the Z axis"):
        await handlers["move_axis"](MagicMock(data=data))


async def test_klipper_refusal_is_reported():
    client, handlers, schemas = _setup()
    client.move_axis.side_effect = RuntimeError("Move out of range: 300.000 0.000 0.000")
    data = schemas["move_axis"]({"config_entry_id": "entry1", "axis": "X", "distance": 300})

    with pytest.raises(HomeAssistantError, match="out of range"):
        await handlers["move_axis"](MagicMock(data=data))


@pytest.mark.parametrize(
    ("service", "fields"),
    [
        ("move_axis", {"axis": "E", "distance": 1}),
        ("move_axis", {"axis": "X", "distance": 0}),
        ("move_axis", {"axis": "X", "distance": 500}),
        ("extrude", {"length": 0}),
        ("extrude", {"length": 60}),
        ("extrude", {"length": 5, "speed": 50}),
    ],
)
def test_schemas_reject_bad_values(service, fields):
    _, _, schemas = _setup()
    with pytest.raises(vol.Invalid):
        schemas[service]({"config_entry_id": "entry1", **fields})
