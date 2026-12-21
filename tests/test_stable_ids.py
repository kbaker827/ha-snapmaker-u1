"""A new IP address must not orphan the printer's entities.

Unique IDs and the device identifier used to start with the host, so changing
the address (DHCP, or Reconfigure) created a fresh set of "_2" entities and
lost history. They now use the config entry ID, and existing installs are
migrated in place.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.data_entry_flow import FlowResultType

import custom_components.snapmaker_u1 as integration
from custom_components.snapmaker_u1.button import (
    SnapmakerButton,
    SnapmakerButtonEntityDescription,
)
from custom_components.snapmaker_u1.config_flow import SnapmakerConfigFlow
from custom_components.snapmaker_u1.const import (
    CONF_API_KEY,
    CONF_ENTRY_TYPE,
    CONF_HOST,
    CONF_PORT,
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
    unique_id_prefix,
)
from custom_components.snapmaker_u1.coordinator import SnapmakerDataUpdateCoordinator
from custom_components.snapmaker_u1.pysnapmaker.client import CONNECTION_OK

HOST = "192.0.2.10"
CHECK = "custom_components.snapmaker_u1.config_flow.SnapmakerClient.async_check_connection"
READ_SERIAL = "custom_components.snapmaker_u1.config_flow.SnapmakerClient.async_read_serial"


def _entry(minor_version=1, **data):
    entry = MagicMock()
    entry.entry_id = "entry1"
    entry.version = 1
    entry.minor_version = minor_version
    entry.title = f"Snapmaker U1 ({HOST})"
    entry.unique_id = f"snapmaker_u1_{HOST}_80"
    entry.data = {CONF_HOST: HOST, CONF_PORT: 80, CONF_API_KEY: None, **data}
    entry.update_listeners = [object()]  # loaded: its listener reloads it
    return entry


# --- new IDs -----------------------------------------------------------------


def test_entity_unique_id_uses_entry_id_not_host():
    coordinator = MagicMock()
    coordinator.entry = _entry()
    description = SnapmakerButtonEntityDescription(key="pause_print", press_fn=AsyncMock())

    button = SnapmakerButton(coordinator, description)

    assert button.unique_id == "entry1_pause_print"
    assert HOST not in button.unique_id


def test_device_info_uses_entry_id_and_keeps_port_in_link():
    coordinator = MagicMock(spec=SnapmakerDataUpdateCoordinator)
    coordinator.entry = _entry()
    coordinator.printer_name = "U1"
    coordinator.data = MagicMock(firmware_version="1.2.3")
    coordinator._client = MagicMock(base_url=f"http://{HOST}:7125")

    info = SnapmakerDataUpdateCoordinator.device_info.fget(coordinator)

    assert info["identifiers"] == {(DOMAIN, "entry1")}
    assert info["configuration_url"] == f"http://{HOST}:7125"
    assert info["sw_version"] == "1.2.3"


# --- migration ---------------------------------------------------------------


@pytest.fixture
def registries():
    """Patched entity and device registries; returns (entity reg, device reg, device)."""
    entity_registry = MagicMock()
    entity_registry.async_get_entity_id.return_value = None
    device = MagicMock(id="dev1", config_entries={"entry1"}, identifiers={(DOMAIN, HOST)})
    device_registry = MagicMock()
    device_registry.async_get_device.return_value = device
    migrate = AsyncMock()
    with (
        patch.object(integration.er, "async_get", return_value=entity_registry),
        patch.object(integration.er, "async_migrate_entries", migrate),
        patch.object(integration.dr, "async_get", return_value=device_registry),
    ):
        yield entity_registry, device_registry, device, migrate


def _reg_entry(unique_id, domain="sensor"):
    return MagicMock(unique_id=unique_id, domain=domain, platform=DOMAIN, entity_id=f"{domain}.x")


async def test_migration_rekeys_entities_and_device(registries):
    entity_registry, device_registry, _device, migrate = registries
    hass = MagicMock()
    entry = _entry()

    assert await integration.async_migrate_entry(hass, entry) is True

    rename = migrate.await_args_list[0].args[2]
    assert rename(_reg_entry(f"{HOST}_print_progress")) == {
        "new_unique_id": "entry1_print_progress"
    }
    assert rename(_reg_entry(f"{HOST}_extruder1_temperature")) == {
        "new_unique_id": "entry1_extruder1_temperature"
    }
    # Leftovers from an even older address aren't this printer's current entities.
    assert rename(_reg_entry("192.0.2.99_print_progress")) is None

    device_registry.async_update_device.assert_called_once_with(
        "dev1", new_identifiers={(DOMAIN, "entry1")}
    )
    hass.config_entries.async_update_entry.assert_called_once_with(
        entry, minor_version=CONFIG_ENTRY_MINOR_VERSION
    )


async def test_migration_corrects_a_stale_entry_unique_id(registries):
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = []
    entry = _entry()
    entry.unique_id = "snapmaker_u1_192.0.2.99_80"  # reconfigured on 1.17.x

    await integration.async_migrate_entry(hass, entry)

    hass.config_entries.async_update_entry.assert_called_once_with(
        entry,
        minor_version=CONFIG_ENTRY_MINOR_VERSION,
        unique_id=f"snapmaker_u1_{HOST}_80",
    )


async def test_migration_skips_unique_id_already_taken(registries):
    entity_registry, _device_registry, _device, migrate = registries
    entity_registry.async_get_entity_id.return_value = "sensor.taken"

    await integration.async_migrate_entry(MagicMock(), _entry())

    rename = migrate.await_args_list[0].args[2]
    assert rename(_reg_entry(f"{HOST}_print_progress")) is None


async def test_migration_leaves_another_entrys_device_alone(registries):
    _entity_registry, device_registry, device, _migrate = registries
    device.config_entries = {"other-entry"}

    await integration.async_migrate_entry(MagicMock(), _entry())

    device_registry.async_update_device.assert_not_called()


async def test_accessory_entry_only_bumps_version(registries):
    _entity_registry, _device_registry, _device, migrate = registries
    hass = MagicMock()
    entry = _entry(**{CONF_ENTRY_TYPE: "popstatus"})

    assert await integration.async_migrate_entry(hass, entry) is True

    migrate.assert_not_awaited()
    hass.config_entries.async_update_entry.assert_called_once_with(
        entry, minor_version=CONFIG_ENTRY_MINOR_VERSION
    )


async def test_migrated_entry_is_left_alone(registries):
    _entity_registry, _device_registry, _device, migrate = registries
    hass = MagicMock()

    entry = _entry(minor_version=CONFIG_ENTRY_MINOR_VERSION)
    assert await integration.async_migrate_entry(hass, entry) is True

    migrate.assert_not_awaited()
    hass.config_entries.async_update_entry.assert_not_called()


# --- 1.3: runout sensor unique IDs without a space -------------------------------


async def test_runout_sensor_ids_lose_their_space(registries):
    _entity_registry, _device_registry, _device, migrate = registries
    hass = MagicMock()
    entry = _entry(minor_version=2)

    assert await integration.async_migrate_entry(hass, entry) is True

    # Only the runout step runs for a 1.2 entry
    migrate.assert_awaited_once()
    rename = migrate.await_args.args[2]
    old = "entry1_filament_filament_motion_sensor e0_filament"
    assert rename(_reg_entry(old, domain="binary_sensor")) == {
        "new_unique_id": "entry1_filament_filament_motion_sensor_e0_filament"
    }
    # Other entities and already-migrated IDs are left alone
    assert rename(_reg_entry("entry1_filament_used")) is None
    assert rename(_reg_entry("entry1_filament_x y", domain="sensor")) is None
    assert (
        rename(
            _reg_entry(
                "entry1_filament_filament_motion_sensor_e0_filament",
                domain="binary_sensor",
            )
        )
        is None
    )
    hass.config_entries.async_update_entry.assert_called_once_with(
        entry, minor_version=CONFIG_ENTRY_MINOR_VERSION
    )


async def test_runout_sensor_id_already_taken_is_skipped(registries):
    entity_registry, _device_registry, _device, migrate = registries
    entity_registry.async_get_entity_id.return_value = "binary_sensor.taken"

    await integration.async_migrate_entry(MagicMock(), _entry(minor_version=2))

    rename = migrate.await_args.args[2]
    old = "entry1_filament_filament_motion_sensor e0_filament"
    assert rename(_reg_entry(old, domain="binary_sensor")) is None


async def test_a_pre_1_2_entry_runs_every_step(registries):
    _entity_registry, _device_registry, _device, migrate = registries

    await integration.async_migrate_entry(MagicMock(), _entry(minor_version=1))

    assert migrate.await_count == 2  # host -> entry ID, then the runout IDs


async def test_entry_from_newer_version_is_refused(registries):
    entry = _entry()
    entry.version = 2

    assert await integration.async_migrate_entry(MagicMock(), entry) is False


def test_new_entries_start_at_the_current_minor_version():
    assert SnapmakerConfigFlow.MINOR_VERSION == CONFIG_ENTRY_MINOR_VERSION >= 3


# --- reconfigure ---------------------------------------------------------------


@pytest.fixture
def flow():
    entry = _entry()
    flow = SnapmakerConfigFlow()
    flow.hass = MagicMock()
    flow.hass.config_entries.async_get_entry.return_value = entry
    flow.hass.config_entries.async_entries.return_value = [entry]
    flow.context = {"source": "reconfigure", "entry_id": entry.entry_id}
    flow.handler = DOMAIN
    flow.flow_id = "flow1"
    # A printer that reports no serial: the address-based ID still applies
    # (serial-keyed reconfigure is in test_serial_unique_id_and_repairs.py).
    with patch(READ_SERIAL, AsyncMock(return_value=None)):
        yield flow, entry


async def test_reconfigure_new_address_keeps_entry_ids_in_step(flow):
    flow, entry = flow
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)):
        result = await flow.async_step_reconfigure(
            {CONF_HOST: "192.0.2.20", CONF_PORT: 80, CONF_API_KEY: ""}
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    flow.hass.config_entries.async_update_entry.assert_called_once_with(
        entry,
        unique_id="snapmaker_u1_192.0.2.20_80",
        title="Snapmaker U1 (192.0.2.20)",
        data={CONF_HOST: "192.0.2.20", CONF_PORT: 80, CONF_API_KEY: None},
    )
    # The loaded entry's update listener reloads it; a second reload here is
    # what Home Assistant 2026.12 stops allowing.
    flow.hass.config_entries.async_schedule_reload.assert_not_called()
    # Entity IDs don't depend on the address at all.
    assert unique_id_prefix(entry) == "entry1_"


async def test_reconfigure_reloads_an_entry_whose_setup_failed(flow):
    flow, entry = flow
    entry.update_listeners = []  # wrong address: setup never finished
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)):
        await flow.async_step_reconfigure({CONF_HOST: "192.0.2.20", CONF_PORT: 80})

    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("entry1")


async def test_reconfigure_with_unchanged_values_still_reloads(flow):
    flow, _entry_ = flow
    flow.hass.config_entries.async_update_entry.return_value = False  # no change
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)):
        await flow.async_step_reconfigure({CONF_HOST: HOST, CONF_PORT: 80})

    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("entry1")


async def test_reconfigure_keeps_a_renamed_title(flow):
    flow, entry = flow
    entry.title = "Workshop U1"
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)):
        await flow.async_step_reconfigure({CONF_HOST: "192.0.2.20", CONF_PORT: 80})

    update = flow.hass.config_entries.async_update_entry.call_args
    assert "title" not in update.kwargs


async def test_reconfigure_onto_another_printers_address_aborts(flow):
    flow, entry = flow
    other = MagicMock(entry_id="entry2", unique_id="snapmaker_u1_192.0.2.20_80")
    flow.hass.config_entries.async_entries.return_value = [entry, other]

    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)) as check:
        result = await flow.async_step_reconfigure({CONF_HOST: "192.0.2.20", CONF_PORT: 80})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    check.assert_not_awaited()
    flow.hass.config_entries.async_update_entry.assert_not_called()
