"""Printers are keyed on their serial number, and a moved printer is a repair.

Config entries used to be keyed on host and port: the same printer could be
added twice (by hostname and by IP) and a dismissed discovery came back when
DHCP handed out a new address. A printer with an API key announced at a new
address was only info-logged; it is now a fixable repair issue.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.config_entries import SOURCE_IGNORE
from homeassistant.data_entry_flow import AbortFlow, FlowResultType

import custom_components.snapmaker_u1 as integration
from custom_components.snapmaker_u1 import repairs
from custom_components.snapmaker_u1.config_flow import SnapmakerConfigFlow
from custom_components.snapmaker_u1.const import (
    CONF_API_KEY,
    CONF_HOST,
    CONF_PORT,
    CONF_SERIAL,
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)
from custom_components.snapmaker_u1.pysnapmaker.client import (
    CONNECTION_CANNOT_CONNECT,
    CONNECTION_INVALID_AUTH,
    CONNECTION_OK,
)

CHECK = "custom_components.snapmaker_u1.config_flow.SnapmakerClient.async_check_connection"
READ_SERIAL = "custom_components.snapmaker_u1.config_flow.SnapmakerClient.async_read_serial"
REPAIR_CHECK = "custom_components.snapmaker_u1.repairs.SnapmakerClient.async_check_connection"
REPAIR_SERIAL = "custom_components.snapmaker_u1.repairs.SnapmakerClient.async_read_serial"


def _entry(entry_id="entry1", host="192.0.2.10", serial=None, unique_id=None, **extra):
    data = {CONF_HOST: host, CONF_PORT: 80, CONF_API_KEY: None, **extra}
    if serial:
        data[CONF_SERIAL] = serial
    return MagicMock(
        entry_id=entry_id,
        data=data,
        unique_id=unique_id or f"snapmaker_u1_{host}_80",
        title=f"Snapmaker U1 ({host})",
        update_listeners=[object()],
        source="user",
        minor_version=CONFIG_ENTRY_MINOR_VERSION - 1,
        version=1,
    )


def _flow(source, entries=(), entry=None):
    flow = SnapmakerConfigFlow()
    flow.hass = MagicMock()
    flow.hass.config_entries.async_entries.return_value = list(entries)
    flow.hass.config_entries.async_get_entry.return_value = entry
    flow.context = {"source": source}
    if entry is not None:
        flow.context["entry_id"] = entry.entry_id
    flow.handler = DOMAIN
    flow.flow_id = "flow1"
    flow._async_current_entries = MagicMock(return_value=list(entries))
    return flow


# --- adding a printer by hand ----------------------------------------------------


async def test_manual_add_is_keyed_on_the_serial(shared_session):
    flow = _flow("user")
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)), patch(
        READ_SERIAL, AsyncMock(return_value="U1ABC123")
    ) as read_serial:
        result = await flow.async_step_printer(
            {CONF_HOST: "u1.local", CONF_PORT: 80, CONF_API_KEY: "key"}
        )

    # The key was just verified, so the serial is asked with it
    read_serial.assert_awaited_once_with(
        "u1.local", 80, session=shared_session, api_key="key"
    )
    flow.async_set_unique_id.assert_awaited_once_with("U1ABC123")
    flow._abort_if_unique_id_configured.assert_called_once()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SERIAL] == "U1ABC123"


async def test_same_printer_by_hostname_and_ip_is_one_printer():
    existing = _entry(serial="U1ABC123", unique_id="U1ABC123")
    flow = _flow("user", [existing])
    flow.async_set_unique_id = AsyncMock()

    def abort_if_configured():
        raise AbortFlow("already_configured")

    flow._abort_if_unique_id_configured = abort_if_configured
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)), patch(
        READ_SERIAL, AsyncMock(return_value="U1ABC123")
    ), pytest.raises(AbortFlow, match="already_configured"):
        await flow.async_step_printer({CONF_HOST: "u1.local", CONF_PORT: 80})


async def test_entry_knowing_the_serial_but_keyed_on_address_still_matches():
    legacy = _entry(serial="U1ABC123")  # unique ID still host-based
    flow = _flow("user", [legacy])
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)), patch(
        READ_SERIAL, AsyncMock(return_value="U1ABC123")
    ), pytest.raises(AbortFlow, match="already_configured"):
        await flow.async_step_printer({CONF_HOST: "u1.local", CONF_PORT: 80})


async def test_same_address_is_refused_before_connecting():
    flow = _flow("user", [_entry()])
    with patch(CHECK, AsyncMock()) as check, pytest.raises(AbortFlow):
        await flow.async_step_printer({CONF_HOST: "192.0.2.10", CONF_PORT: 80})
    check.assert_not_awaited()


async def test_printer_without_a_serial_falls_back_to_the_address():
    flow = _flow("user")
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)), patch(
        READ_SERIAL, AsyncMock(return_value=None)
    ):
        result = await flow.async_step_printer({CONF_HOST: "192.0.2.10", CONF_PORT: 80})

    flow.async_set_unique_id.assert_awaited_once_with("snapmaker_u1_192.0.2.10_80")
    assert CONF_SERIAL not in result["data"]


# --- discovery -----------------------------------------------------------------------


def _discovery(host="192.0.2.30", sn="u1abc123"):
    return SimpleNamespace(
        host=host,
        properties={"machine_type": "Snapmaker U1", "sn": sn, "device_name": "U1"},
    )


async def test_discovery_dismissed_before_1_29_stays_dismissed():
    ignored = MagicMock(
        source=SOURCE_IGNORE, unique_id="snapmaker_u1_192.0.2.30_80", entry_id="ign"
    )
    flow = _flow("zeroconf")
    flow._async_current_entries = MagicMock(
        side_effect=lambda include_ignore=True: [ignored] if include_ignore else []
    )
    flow.hass.config_entries.async_entries.return_value = [ignored]
    flow.async_set_unique_id = AsyncMock()

    result = await flow.async_step_zeroconf(_discovery())

    assert result["reason"] == "already_configured"
    # Re-keyed on the serial, so a new address won't bring it back
    flow.hass.config_entries.async_update_entry.assert_called_once_with(
        ignored, unique_id="U1ABC123"
    )
    flow.async_set_unique_id.assert_not_awaited()


async def test_printer_with_api_key_at_new_address_raises_a_repair_issue():
    entry = _entry(serial="U1ABC123", unique_id="U1ABC123", api_key="secret")
    entry.data[CONF_API_KEY] = "secret"
    flow = _flow("zeroconf", [entry])

    with patch(READ_SERIAL, AsyncMock()) as read_serial, patch(
        "custom_components.snapmaker_u1.config_flow.ir.async_create_issue"
    ) as create_issue:
        result = await flow.async_step_zeroconf(_discovery())

    assert result["reason"] == "already_configured"
    read_serial.assert_not_awaited()  # nothing sent to the new address
    flow.hass.config_entries.async_update_entry.assert_not_called()
    create_issue.assert_called_once()
    args, kwargs = create_issue.call_args
    assert args[1:] == (DOMAIN, "printer_moved_entry1")
    assert kwargs["is_fixable"] is True
    assert kwargs["translation_key"] == "printer_moved"
    assert kwargs["data"] == {"entry_id": "entry1", "host": "192.0.2.30"}
    assert kwargs["translation_placeholders"]["old_host"] == "192.0.2.10"


# --- reconfigure -----------------------------------------------------------------------


async def test_reconfigure_onto_a_different_printer_is_refused():
    entry = _entry(serial="U1ABC123", unique_id="U1ABC123")
    flow = _flow("reconfigure", [entry], entry)
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)), patch(
        READ_SERIAL, AsyncMock(return_value="U1OTHER")
    ):
        result = await flow.async_step_reconfigure({CONF_HOST: "192.0.2.20", CONF_PORT: 80})

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "wrong_printer"}
    flow.hass.config_entries.async_update_entry.assert_not_called()


async def test_reconfigure_onto_a_printer_set_up_as_another_entry_aborts():
    entry = _entry()
    other = _entry("entry2", host="192.0.2.99", serial="U1OTHER", unique_id="U1OTHER")
    flow = _flow("reconfigure", [entry, other], entry)
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)), patch(
        READ_SERIAL, AsyncMock(return_value="U1OTHER")
    ):
        result = await flow.async_step_reconfigure({CONF_HOST: "192.0.2.20", CONF_PORT: 80})

    assert result["reason"] == "already_configured"


async def test_reconfigure_keys_an_old_entry_on_its_serial():
    entry = _entry()
    flow = _flow("reconfigure", [entry], entry)
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)), patch(
        READ_SERIAL, AsyncMock(return_value="U1ABC123")
    ):
        result = await flow.async_step_reconfigure({CONF_HOST: "192.0.2.20", CONF_PORT: 80})

    assert result["reason"] == "reconfigure_successful"
    kwargs = flow.hass.config_entries.async_update_entry.call_args.kwargs
    assert kwargs["unique_id"] == "U1ABC123"
    assert kwargs["data"][CONF_SERIAL] == "U1ABC123"


async def test_reconfigure_keeps_the_serial_id_when_the_serial_cant_be_read():
    entry = _entry(serial="U1ABC123", unique_id="U1ABC123")
    flow = _flow("reconfigure", [entry], entry)
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)), patch(
        READ_SERIAL, AsyncMock(return_value=None)
    ):
        await flow.async_step_reconfigure({CONF_HOST: "192.0.2.20", CONF_PORT: 80})

    assert "unique_id" not in flow.hass.config_entries.async_update_entry.call_args.kwargs


# --- migration and setup -------------------------------------------------------------


@pytest.fixture
def registries():
    with patch.object(integration.er, "async_migrate_entries", AsyncMock()), patch.object(
        integration.er, "async_get"
    ), patch.object(integration.dr, "async_get"):
        yield


async def test_migration_keys_entries_with_a_known_serial(registries):
    entry = _entry(serial="u1abc123")
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]

    assert await integration.async_migrate_entry(hass, entry) is True

    hass.config_entries.async_update_entry.assert_called_once_with(
        entry, minor_version=CONFIG_ENTRY_MINOR_VERSION, unique_id="U1ABC123"
    )


async def test_migration_leaves_a_serial_another_entry_holds(registries, caplog):
    entry = _entry(serial="U1ABC123")
    other = _entry("entry2", serial="U1ABC123", unique_id="U1ABC123")
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry, other]

    await integration.async_migrate_entry(hass, entry)

    hass.config_entries.async_update_entry.assert_called_once_with(
        entry, minor_version=CONFIG_ENTRY_MINOR_VERSION
    )
    assert "same printer" in caplog.text


async def test_migration_without_a_serial_waits_for_setup(registries):
    entry = _entry()
    hass = MagicMock()

    await integration.async_migrate_entry(hass, entry)

    hass.config_entries.async_update_entry.assert_called_once_with(
        entry, minor_version=CONFIG_ENTRY_MINOR_VERSION
    )


async def test_setup_learns_the_serial_and_keys_the_entry_on_it():
    entry = _entry()
    hass = MagicMock()
    hass.data = {}
    hass.config_entries.async_entries.return_value = [entry]
    hass.config_entries.async_forward_entry_setups = AsyncMock()

    def update(e, **changes):
        if "data" in changes:
            e.data = changes["data"]
        if "unique_id" in changes:
            e.unique_id = changes["unique_id"]
        return True

    hass.config_entries.async_update_entry.side_effect = update
    coordinator = MagicMock(async_setup=AsyncMock(return_value=True))
    coordinator.data.serial_number = "U1ABC123"
    with patch.object(
        integration, "SnapmakerDataUpdateCoordinator", return_value=coordinator
    ), patch.object(integration, "async_ensure_card_resource", AsyncMock()), patch.object(
        integration, "_apply_temperature_unit"
    ), patch.object(integration.ir, "async_delete_issue") as delete_issue:
        assert await integration.async_setup_entry(hass, entry) is True

    assert entry.data[CONF_SERIAL] == "U1ABC123"
    assert entry.unique_id == "U1ABC123"
    # Reachable at its address again: a "printer moved" notice is moot
    delete_issue.assert_any_call(hass, DOMAIN, "printer_moved_entry1")


# --- the "printer moved" repair flow ---------------------------------------------------


def _repair(entry, host="192.0.2.30"):
    flow = repairs.PrinterMovedRepairFlow(entry.entry_id if entry else "gone", host)
    flow.hass = MagicMock()
    flow.hass.config_entries.async_get_entry.return_value = entry
    flow.flow_id = "repair1"
    flow.handler = DOMAIN
    return flow


def _keyed_entry():
    entry = _entry(serial="U1ABC123", unique_id="U1ABC123")
    entry.data[CONF_API_KEY] = "secret"
    return entry


async def test_repair_flow_asks_first():
    flow = _repair(_keyed_entry())

    result = await flow.async_step_init()

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"] == {
        "printer": "Snapmaker U1 (192.0.2.10)",
        "old_host": "192.0.2.10",
        "new_host": "192.0.2.30",
    }


async def test_repair_flow_moves_the_printer(shared_session):
    entry = _keyed_entry()
    flow = _repair(entry)
    with patch(
        "custom_components.snapmaker_u1.repairs.async_get_clientsession",
        return_value=shared_session,
    ), patch(REPAIR_SERIAL, AsyncMock(return_value="U1ABC123")) as read_serial, patch(
        REPAIR_CHECK, AsyncMock(return_value=CONNECTION_OK)
    ) as check:
        result = await flow.async_step_confirm({})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    # The serial is checked without the key before the key is sent
    read_serial.assert_awaited_once_with("192.0.2.30", 80, session=shared_session)
    check.assert_awaited_once_with("192.0.2.30", 80, "secret", session=shared_session)
    flow.hass.config_entries.async_update_entry.assert_called_once_with(
        entry,
        data={**entry.data, CONF_HOST: "192.0.2.30"},
        title="Snapmaker U1 (192.0.2.30)",
    )


async def test_repair_flow_reloads_an_entry_whose_setup_failed():
    entry = _keyed_entry()
    entry.update_listeners = []
    flow = _repair(entry)
    with patch("custom_components.snapmaker_u1.repairs.async_get_clientsession"), patch(
        REPAIR_SERIAL, AsyncMock(return_value="U1ABC123")
    ), patch(REPAIR_CHECK, AsyncMock(return_value=CONNECTION_OK)):
        await flow.async_step_confirm({})

    flow.hass.config_entries.async_schedule_reload.assert_called_once_with("entry1")


async def test_repair_flow_refuses_another_printer_without_sending_the_key():
    flow = _repair(_keyed_entry())
    with patch("custom_components.snapmaker_u1.repairs.async_get_clientsession"), patch(
        REPAIR_SERIAL, AsyncMock(return_value="U1EVIL")
    ), patch(REPAIR_CHECK, AsyncMock()) as check:
        result = await flow.async_step_confirm({})

    assert result["errors"] == {"base": "wrong_printer"}
    check.assert_not_awaited()
    flow.hass.config_entries.async_update_entry.assert_not_called()


async def test_repair_flow_rechecks_the_serial_with_the_key():
    # Moonraker that wants the key for everything answers nothing without it
    flow = _repair(_keyed_entry())
    with patch("custom_components.snapmaker_u1.repairs.async_get_clientsession"), patch(
        REPAIR_SERIAL, AsyncMock(side_effect=[None, "U1EVIL"])
    ), patch(REPAIR_CHECK, AsyncMock(return_value=CONNECTION_OK)):
        result = await flow.async_step_confirm({})

    assert result["errors"] == {"base": "wrong_printer"}


async def test_repair_flow_refuses_a_device_whose_serial_cant_be_read():
    # Regression: both serial reads come back empty while /server/info answers.
    # Without a serial the device can't be identified, so the move must not be
    # saved: any device answering at that address would get the key.
    flow = _repair(_keyed_entry())
    with patch("custom_components.snapmaker_u1.repairs.async_get_clientsession"), patch(
        REPAIR_SERIAL, AsyncMock(side_effect=[None, None])
    ) as read_serial, patch(REPAIR_CHECK, AsyncMock(return_value=CONNECTION_OK)):
        result = await flow.async_step_confirm({})

    assert read_serial.await_count == 2
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "serial_unavailable"}
    flow.hass.config_entries.async_update_entry.assert_not_called()
    flow.hass.config_entries.async_schedule_reload.assert_not_called()


async def test_repair_flow_moves_the_printer_when_the_keyed_serial_matches():
    # Moonraker withholds the serial without the key; with it, it matches.
    entry = _keyed_entry()
    flow = _repair(entry)
    with patch("custom_components.snapmaker_u1.repairs.async_get_clientsession"), patch(
        REPAIR_SERIAL, AsyncMock(side_effect=[None, "u1abc123"])
    ), patch(REPAIR_CHECK, AsyncMock(return_value=CONNECTION_OK)):
        result = await flow.async_step_confirm({})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    flow.hass.config_entries.async_update_entry.assert_called_once()


async def test_repair_flow_refuses_an_entry_without_a_known_serial():
    entry = _entry()
    entry.data[CONF_API_KEY] = "secret"
    flow = _repair(entry)
    with patch("custom_components.snapmaker_u1.repairs.async_get_clientsession"), patch(
        REPAIR_SERIAL, AsyncMock(return_value="U1ABC123")
    ), patch(REPAIR_CHECK, AsyncMock(return_value=CONNECTION_OK)) as check:
        result = await flow.async_step_confirm({})

    assert result["errors"] == {"base": "serial_unavailable"}
    check.assert_not_awaited()
    flow.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.parametrize(
    ("connection", "error"),
    [(CONNECTION_INVALID_AUTH, "invalid_auth"), (CONNECTION_CANNOT_CONNECT, "cannot_connect")],
)
async def test_repair_flow_reports_connection_problems(connection, error):
    flow = _repair(_keyed_entry())
    with patch("custom_components.snapmaker_u1.repairs.async_get_clientsession"), patch(
        REPAIR_SERIAL, AsyncMock(return_value="U1ABC123")
    ), patch(REPAIR_CHECK, AsyncMock(return_value=connection)):
        result = await flow.async_step_confirm({})

    assert result["errors"] == {"base": error}


async def test_repair_flow_for_a_removed_printer_aborts():
    result = await _repair(None).async_step_confirm()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "entry_removed"


async def test_fix_flow_factory():
    flow = await repairs.async_create_fix_flow(
        MagicMock(), "printer_moved_entry1", {"entry_id": "entry1", "host": "192.0.2.30"}
    )
    assert isinstance(flow, repairs.PrinterMovedRepairFlow)

    with pytest.raises(ValueError):
        await repairs.async_create_fix_flow(MagicMock(), "something_else", None)
