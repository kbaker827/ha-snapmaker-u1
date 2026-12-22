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
    EVENT_FIRST_LAYER_COMPLETE,
    EVENT_FIRST_LAYER_STARTED,
    EVENT_PRINT_COMPLETE,
    EVENT_PRINT_STARTED,
)


def _data(state, layer=0):
    data = MagicMock()
    data.print_stats.state = state
    data.print_stats.filename = "benchy.gcode"
    data.print_stats.current_layer = layer
    return data


@pytest.fixture
def coordinator():
    coordinator = MagicMock(spec=SnapmakerDataUpdateCoordinator)
    coordinator.entry = MagicMock(entry_id="entry1", data={"host": "192.0.2.10"})
    coordinator.hass = MagicMock()
    coordinator._last_print_state = None
    coordinator._last_layer = None
    coordinator.pause_at_layer = 0
    coordinator.maintenance = MagicMock(async_load=AsyncMock())
    # Run the real event helpers on the mock
    for name in ("_fire_event", "_fire_layer_events", "_update_maintenance"):
        method = getattr(SnapmakerDataUpdateCoordinator, name)
        setattr(coordinator, name, lambda *a, _m=method: _m(coordinator, *a))
    return coordinator


async def _setup(coordinator, state, layer=0):
    client = MagicMock()
    client.async_init = AsyncMock(return_value=True)
    client.async_start = AsyncMock()
    client.data = _data(state, layer)
    with patch.object(coordinator_module, "SnapmakerClient", return_value=client), patch.object(
        coordinator_module, "async_track_time_interval"
    ) as track:
        assert await SnapmakerDataUpdateCoordinator.async_setup(coordinator)
    coordinator._unsub_maintenance_tick = track.return_value
    coordinator._client = client
    return client


async def _push(coordinator, state, layer=0):
    with patch.object(coordinator_module.dr, "async_get") as dev_reg:
        dev_reg.return_value.async_get_device.return_value = MagicMock(id="dev1")
        data = _data(state, layer)
        await SnapmakerDataUpdateCoordinator._fire_print_state_events(coordinator, data)
        SnapmakerDataUpdateCoordinator._fire_layer_events(coordinator, data)


def _fired(coordinator):
    return [c.args[0] for c in coordinator.hass.bus.async_fire.call_args_list]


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


# --- first layer -------------------------------------------------------------


async def test_first_layer_events_fire_once_each(coordinator):
    await _setup(coordinator, "standby")

    await _push(coordinator, "printing", 0)  # heating and probing
    await _push(coordinator, "printing", 1)
    await _push(coordinator, "printing", 1)
    await _push(coordinator, "printing", 2)
    await _push(coordinator, "printing", 3)

    assert _fired(coordinator) == [
        EVENT_PRINT_STARTED,
        EVENT_FIRST_LAYER_STARTED,
        EVENT_FIRST_LAYER_COMPLETE,
    ]


async def test_skipped_layer_report_still_fires_both(coordinator):
    await _setup(coordinator, "printing", 0)

    await _push(coordinator, "printing", 3)

    assert _fired(coordinator) == [EVENT_FIRST_LAYER_STARTED, EVENT_FIRST_LAYER_COMPLETE]


async def test_no_layer_events_for_a_print_already_running_at_setup(coordinator):
    await _setup(coordinator, "printing", 40)

    await _push(coordinator, "printing", 41)

    coordinator.hass.bus.async_fire.assert_not_called()


async def test_no_layer_events_while_not_printing(coordinator):
    await _setup(coordinator, "paused", 0)

    await _push(coordinator, "paused", 2)

    assert EVENT_FIRST_LAYER_STARTED not in _fired(coordinator)


async def test_next_print_fires_again(coordinator):
    await _setup(coordinator, "complete", 120)

    await _push(coordinator, "printing", 0)
    await _push(coordinator, "printing", 1)

    assert _fired(coordinator) == [EVENT_PRINT_STARTED, EVENT_FIRST_LAYER_STARTED]


async def test_polls_fire_events_while_the_websocket_is_down(coordinator):
    client = await _setup(coordinator, "standby")
    client.connected = False
    client.fetch_state = AsyncMock()
    client.data = _data("printing", layer=1)

    async def fire_state(data):
        await SnapmakerDataUpdateCoordinator._fire_print_state_events(coordinator, data)

    coordinator._fire_print_state_events = fire_state
    with patch.object(coordinator_module.dr, "async_get") as dev_reg:
        dev_reg.return_value.async_get_device.return_value = MagicMock(id="dev1")
        await SnapmakerDataUpdateCoordinator._async_update_data(coordinator)

    assert _fired(coordinator) == [EVENT_PRINT_STARTED, EVENT_FIRST_LAYER_STARTED]
    coordinator.maintenance.update.assert_called_with(client.data)


async def test_maintenance_tick_counts_only_while_connected(coordinator):
    client = await _setup(coordinator, "standby")
    coordinator.maintenance.update.reset_mock()

    client.connected = True
    SnapmakerDataUpdateCoordinator._maintenance_tick(coordinator)
    client.connected = False
    SnapmakerDataUpdateCoordinator._maintenance_tick(coordinator)

    coordinator.maintenance.update.assert_called_once_with(client.data)


async def test_counter_failure_does_not_stop_events(coordinator):
    await _setup(coordinator, "standby")
    coordinator.maintenance.update.side_effect = ValueError("bug")

    SnapmakerDataUpdateCoordinator._update_maintenance(coordinator, _data("printing"))
    # no exception escaped


async def test_shutdown_stops_the_tick(coordinator):
    client = await _setup(coordinator, "standby")
    client.remove_callback = MagicMock()
    client.async_stop = AsyncMock()
    coordinator.maintenance.async_save_now = AsyncMock()
    coordinator._debounced_refresh = MagicMock()
    unsub = coordinator._unsub_maintenance_tick

    await SnapmakerDataUpdateCoordinator.async_shutdown(coordinator)

    unsub.assert_called_once()
    coordinator.maintenance.async_save_now.assert_awaited_once()


# --- shared aiohttp session ------------------------------------------------------


async def test_client_uses_home_assistants_shared_session(coordinator, shared_session):
    client = MagicMock(async_init=AsyncMock(return_value=True), async_start=AsyncMock())
    client.data = _data("standby")
    with patch.object(
        coordinator_module, "SnapmakerClient", return_value=client
    ) as client_cls, patch.object(coordinator_module, "async_track_time_interval"):
        await SnapmakerDataUpdateCoordinator.async_setup(coordinator)

    assert client_cls.call_args.kwargs["session"] is shared_session
