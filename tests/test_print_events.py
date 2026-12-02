"""Print events fire on real changes, not on every Home Assistant restart.

Klipper keeps reporting "complete" until the next print starts, so the first
status after (re)loading used to fire snapmaker_u1_print_complete again.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("homeassistant")

from custom_components.snapmaker_u1 import coordinator as coordinator_module
from custom_components.snapmaker_u1.coordinator import SnapmakerDataUpdateCoordinator
from custom_components.snapmaker_u1.pysnapmaker.const import (
    EVENT_PRINT_COMPLETE,
    EVENT_PRINT_STARTED,
)


def _data(state):
    data = MagicMock()
    data.print_stats.state = state
    data.print_stats.filename = "benchy.gcode"
    return data


@pytest.fixture
def coordinator():
    coordinator = MagicMock(spec=SnapmakerDataUpdateCoordinator)
    coordinator.entry = MagicMock(entry_id="entry1", data={"host": "192.0.2.10"})
    coordinator.hass = MagicMock()
    coordinator._last_print_state = None
    return coordinator


async def _setup(coordinator, state):
    client = MagicMock()
    client.async_init = AsyncMock(return_value=True)
    client.async_start = AsyncMock()
    client.data = _data(state)
    with patch.object(coordinator_module, "SnapmakerClient", return_value=client):
        assert await SnapmakerDataUpdateCoordinator.async_setup(coordinator)


async def _push(coordinator, state):
    with patch.object(coordinator_module.dr, "async_get") as dev_reg:
        dev_reg.return_value.async_get_device.return_value = MagicMock(id="dev1")
        await SnapmakerDataUpdateCoordinator._fire_print_state_events(
            coordinator, _data(state)
        )


@pytest.mark.parametrize("state", ["complete", "printing", "cancelled"])
async def test_no_event_for_the_state_found_at_setup(coordinator, state):
    await _setup(coordinator, state)

    await _push(coordinator, state)

    coordinator.hass.bus.async_fire.assert_not_called()


async def test_real_change_after_setup_fires_with_device_id(coordinator):
    await _setup(coordinator, "printing")

    await _push(coordinator, "complete")

    coordinator.hass.bus.async_fire.assert_called_once()
    event, payload = coordinator.hass.bus.async_fire.call_args.args
    assert event == EVENT_PRINT_COMPLETE
    assert payload["device_id"] == "dev1"
    assert payload["filename"] == "benchy.gcode"


async def test_new_print_after_a_finished_one_fires_started(coordinator):
    await _setup(coordinator, "complete")

    await _push(coordinator, "printing")

    assert coordinator.hass.bus.async_fire.call_args.args[0] == EVENT_PRINT_STARTED
