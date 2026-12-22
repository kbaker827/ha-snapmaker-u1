"""Finding a U1 on the network (mDNS _snapmaker._tcp) and following it to a new IP."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

pytest.importorskip("homeassistant")

from homeassistant.data_entry_flow import AbortFlow, FlowResultType

from custom_components.snapmaker_u1.config_flow import SnapmakerConfigFlow
from custom_components.snapmaker_u1.const import (
    CONF_API_KEY,
    CONF_ENTRY_TYPE,
    CONF_HOST,
    CONF_PORT,
    CONF_SERIAL,
    DOMAIN,
)
from custom_components.snapmaker_u1.pysnapmaker.client import (
    CONNECTION_INVALID_AUTH,
    CONNECTION_OK,
)

CHECK = "custom_components.snapmaker_u1.config_flow.SnapmakerClient.async_check_connection"
READ_SERIAL = "custom_components.snapmaker_u1.config_flow.SnapmakerClient.async_read_serial"


def _discovery(host="192.0.2.30", **props):
    properties = {
        "machine_type": "Snapmaker U1",
        "sn": "u1abc123",
        "device_name": "Workshop",
        "ip": "192.0.2.30",
        **props,
    }
    return SimpleNamespace(host=host, properties=properties)


def _printer_entry(host, serial=None, entry_id="entry1", title=None):
    data = {CONF_HOST: host, CONF_PORT: 80, CONF_API_KEY: None}
    if serial:
        data[CONF_SERIAL] = serial
    return MagicMock(
        entry_id=entry_id,
        data=data,
        unique_id=f"snapmaker_u1_{host}_80",
        title=title or f"Snapmaker U1 ({host})",
        update_listeners=[object()],
    )


@pytest.fixture
def flow():
    flow = SnapmakerConfigFlow()
    flow.hass = MagicMock()
    flow.hass.config_entries.async_entries.return_value = []
    flow.context = {"source": "zeroconf"}
    flow.handler = DOMAIN
    flow.flow_id = "flow1"
    flow._async_current_entries = MagicMock(return_value=[])
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = MagicMock()
    return flow


async def test_other_snapmaker_machines_are_ignored(flow):
    result = await flow.async_step_zeroconf(_discovery(machine_type="Snapmaker J1"))

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_snapmaker_u1"


async def test_new_printer_asks_to_confirm(flow):
    result = await flow.async_step_zeroconf(_discovery())

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "zeroconf_confirm"
    assert result["description_placeholders"] == {"name": "Workshop", "host": "192.0.2.30"}
    # Keyed on the serial number, not the address (1.29)
    flow.async_set_unique_id.assert_awaited_once_with("U1ABC123")
    assert flow.context["title_placeholders"] == {"name": "Workshop (192.0.2.30)"}


async def test_confirm_creates_entry_with_serial(flow):
    await flow.async_step_zeroconf(_discovery())
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)):
        result = await flow.async_step_zeroconf_confirm({CONF_API_KEY: ""})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_HOST: "192.0.2.30",
        CONF_PORT: 80,
        CONF_API_KEY: None,
        CONF_SERIAL: "U1ABC123",
    }


async def test_announcement_without_serial_reads_it_before_adding(flow):
    """Without "sn" the flow was keyed on the address only, so the printer
    was added again; it is now asked for its serial, like the manual step."""
    await flow.async_step_zeroconf(_discovery(sn=""))
    flow.async_set_unique_id.reset_mock()
    read = AsyncMock(return_value="U1ABC123")
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)), patch(READ_SERIAL, read):
        result = await flow.async_step_zeroconf_confirm({CONF_API_KEY: "key"})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SERIAL] == "U1ABC123"
    assert read.await_args.kwargs["api_key"] == "key"
    flow.async_set_unique_id.assert_awaited_once_with(
        "U1ABC123", raise_on_progress=False
    )
    flow._abort_if_unique_id_configured.assert_called()


async def test_announcement_without_serial_of_a_known_printer_aborts(flow):
    """The printer set up by hostname, discovered by IP without "sn"."""
    known = _printer_entry("u1.local", serial="U1ABC123")
    await flow.async_step_zeroconf(_discovery(sn=""))
    flow._async_current_entries.return_value = [known]
    with (
        patch(CHECK, AsyncMock(return_value=CONNECTION_OK)),
        patch(READ_SERIAL, AsyncMock(return_value="U1ABC123")),
        pytest.raises(AbortFlow) as raised,
    ):
        await flow.async_step_zeroconf_confirm({CONF_API_KEY: ""})

    assert raised.value.reason == "already_configured"


async def test_announcement_without_serial_is_added_when_unreadable(flow):
    await flow.async_step_zeroconf(_discovery(sn=""))
    with (
        patch(CHECK, AsyncMock(return_value=CONNECTION_OK)),
        patch(READ_SERIAL, AsyncMock(return_value=None)),
    ):
        result = await flow.async_step_zeroconf_confirm({CONF_API_KEY: ""})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_SERIAL not in result["data"]


async def test_announced_serial_is_not_read_again(flow):
    await flow.async_step_zeroconf(_discovery())
    read = AsyncMock()
    with patch(CHECK, AsyncMock(return_value=CONNECTION_OK)), patch(READ_SERIAL, read):
        await flow.async_step_zeroconf_confirm({CONF_API_KEY: ""})

    read.assert_not_awaited()


async def test_confirm_reports_rejected_key(flow):
    await flow.async_step_zeroconf(_discovery())
    with patch(CHECK, AsyncMock(return_value=CONNECTION_INVALID_AUTH)):
        result = await flow.async_step_zeroconf_confirm({CONF_API_KEY: "bad"})

    assert result["errors"] == {"base": "invalid_auth"}


async def test_known_printer_at_new_address_is_followed(flow, shared_session):
    entry = _printer_entry("192.0.2.10", serial="U1ABC123")
    flow._async_current_entries.return_value = [entry]
    flow.hass.config_entries.async_entries.return_value = [entry]

    with patch(READ_SERIAL, AsyncMock(return_value="U1ABC123")) as read_serial:
        result = await flow.async_step_zeroconf(_discovery())

    read_serial.assert_awaited_once_with("192.0.2.30", 80, session=shared_session)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    flow.hass.config_entries.async_update_entry.assert_called_once_with(
        entry,
        data={**entry.data, CONF_HOST: "192.0.2.30"},
        unique_id="U1ABC123",
        title="Snapmaker U1 (192.0.2.30)",
    )


async def test_printer_set_up_by_hostname_keeps_it(flow):
    entry = _printer_entry("u1.local", serial="U1ABC123")
    flow._async_current_entries.return_value = [entry]

    result = await flow.async_step_zeroconf(_discovery())

    assert result["reason"] == "already_configured"
    flow.hass.config_entries.async_update_entry.assert_not_called()


async def test_same_address_learns_the_serial(flow):
    entry = _printer_entry("192.0.2.30")
    flow._async_current_entries.return_value = [entry]

    result = await flow.async_step_zeroconf(_discovery())

    assert result["reason"] == "already_configured"
    flow.hass.config_entries.async_update_entry.assert_called_once_with(
        entry, data={**entry.data, CONF_SERIAL: "U1ABC123"}, unique_id="U1ABC123"
    )


async def test_accessory_entries_are_skipped(flow):
    accessory = MagicMock(data={CONF_ENTRY_TYPE: "popstatus", CONF_HOST: "192.0.2.30"})
    flow._async_current_entries.return_value = [accessory]

    result = await flow.async_step_zeroconf(_discovery())

    assert result["step_id"] == "zeroconf_confirm"


async def test_ipv6_announcement_uses_the_advertised_ipv4(flow):
    result = await flow.async_step_zeroconf(_discovery(host="fe80::1"))

    assert result["description_placeholders"]["host"] == "192.0.2.30"


async def test_no_ipv4_address_aborts(flow):
    result = await flow.async_step_zeroconf(_discovery(host="fe80::1", ip=""))

    assert result["type"] is FlowResultType.ABORT


async def test_serials_match_whatever_their_case(flow):
    entry = _printer_entry("192.0.2.10", serial="u1abc123")
    flow._async_current_entries.return_value = [entry]
    flow.hass.config_entries.async_entries.return_value = [entry]

    with patch(READ_SERIAL, AsyncMock(return_value="U1ABC123")):
        result = await flow.async_step_zeroconf(_discovery(sn="U1abc123"))

    assert result["reason"] == "already_configured"
    flow.hass.config_entries.async_update_entry.assert_called_once()


async def test_new_address_reporting_another_serial_is_not_followed(flow):
    entry = _printer_entry("192.0.2.10", serial="U1ABC123")
    flow._async_current_entries.return_value = [entry]

    with patch(READ_SERIAL, AsyncMock(return_value=None)):
        result = await flow.async_step_zeroconf(_discovery())

    assert result["reason"] == "already_configured"
    flow.hass.config_entries.async_update_entry.assert_not_called()


async def test_entry_with_api_key_is_not_moved(flow):
    entry = _printer_entry("192.0.2.10", serial="U1ABC123")
    entry.data[CONF_API_KEY] = "secret"
    flow._async_current_entries.return_value = [entry]

    with patch(READ_SERIAL, AsyncMock()) as read_serial:
        result = await flow.async_step_zeroconf(_discovery())

    assert result["reason"] == "already_configured"
    read_serial.assert_not_awaited()
    flow.hass.config_entries.async_update_entry.assert_not_called()
