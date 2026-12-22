"""PopStatus light and entity base, the dashboard card plumbing, the options
flow, the print preview cache and the diagnostics download."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

pytest.importorskip("homeassistant")

from homeassistant.components.light import ATTR_BRIGHTNESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError

from custom_components.snapmaker_u1 import diagnostics, frontend, image, light
from custom_components.snapmaker_u1.config_flow import (
    SnapmakerConfigFlow,
    SnapmakerOptionsFlow,
)
from custom_components.snapmaker_u1.const import (
    CONF_ENTRY_TYPE,
    CONF_PRINTER_ENTRY_ID,
    CONF_REFRESH_INTERVAL,
    CONF_SCAN_INTERVAL,
    CONF_TEMPERATURE_UNIT,
    DATA_POPSTATUS,
    DOMAIN,
)
from custom_components.snapmaker_u1.pysnapmaker.models import SnapmakerPrinterData
from custom_components.snapmaker_u1.pysnapmaker.popstatus import (
    PopKnomiData,
    PopStatusClient,
    PopStatusData,
)


# --- PopStatus light and accessory entities ------------------------------------------


def _popstatus(entry_type="popstatus", printer=None):
    entry = MagicMock(entry_id="pop1")
    entry.data = {CONF_ENTRY_TYPE: entry_type, "host": "192.0.2.50"}
    if printer:
        entry.data[CONF_PRINTER_ENTRY_ID] = printer.entry_id
    client = MagicMock(spec=PopStatusClient)
    client.data = PopStatusData(
        connected=True, light_on=True, light_mode=1, brightness=50, printer_state=3
    )
    client.web_url = "http://192.0.2.50"
    client.set_light = AsyncMock()
    client.set_brightness = AsyncMock()
    hass = MagicMock()
    hass.data = {DATA_POPSTATUS: {"pop1": client}}
    hass.config_entries.async_get_entry.side_effect = (
        lambda entry_id: printer if printer and entry_id == printer.entry_id else None
    )
    return hass, entry, client


async def test_light_is_only_set_up_for_a_popstatus():
    for kind, expected in (("popstatus", 1), ("popknomi", 0)):
        hass, entry, _client = _popstatus(kind)
        added = []
        await light.async_setup_entry(hass, entry, added.extend)
        assert len(added) == expected


def test_light_state_brightness_and_attributes():
    printer = MagicMock(entry_id="printer1")
    hass, entry, client = _popstatus(printer=printer)
    entity = light.PopStatusLight(hass, entry, client)

    assert entity.unique_id == "popstatus_pop1_light"
    assert entity.translation_key == "popstatus_light"
    assert entity.available is True
    assert entity.is_on is True
    assert entity.brightness == 128  # 50 % of 255
    assert entity.extra_state_attributes == {
        "light_mode": "advanced",
        "printer_connected": True,
        "web_ui": "http://192.0.2.50",
    }
    info = entity.device_info
    assert info["identifiers"] == {(DOMAIN, "popstatus_pop1")}
    assert info["model"] == "PopStatus"
    assert info["via_device"] == (DOMAIN, "printer1")

    client.data.brightness = None
    client.data.connected = False
    assert entity.brightness is None
    assert entity.available is False


async def test_light_turn_on_sets_brightness_and_turns_on_when_off():
    hass, entry, client = _popstatus()
    client.data.light_on = False
    entity = light.PopStatusLight(hass, entry, client)

    await entity.async_turn_on(**{ATTR_BRIGHTNESS: 1})

    client.set_light.assert_awaited_once_with(True)
    client.set_brightness.assert_awaited_once_with(1)  # never 0 while on

    client.data.light_on = True
    client.set_light.reset_mock()
    await entity.async_turn_on()
    client.set_light.assert_not_awaited()  # already on, nothing to send

    await entity.async_turn_off()
    client.set_light.assert_awaited_once_with(False)


@pytest.mark.parametrize("action", ["async_turn_on", "async_turn_off"])
async def test_light_failure_is_a_home_assistant_error(action):
    hass, entry, client = _popstatus()
    client.data.light_on = False
    client.set_light.side_effect = ConnectionError("PopStatus is not connected")
    entity = light.PopStatusLight(hass, entry, client)

    with pytest.raises(HomeAssistantError, match="didn't take the change") as err:
        await getattr(entity, action)()

    assert err.value.translation_key == "accessory_failed"


async def test_accessory_entity_follows_client_updates():
    hass, entry, client = _popstatus()
    remove = MagicMock()
    client.register_callback.return_value = remove
    entity = light.PopStatusLight(hass, entry, client)
    entity.async_on_remove = MagicMock()

    await entity.async_added_to_hass()

    client.register_callback.assert_called_once_with(entity.async_write_ha_state)
    entity.async_on_remove.assert_called_once_with(remove)


def test_popknomi_device_is_named_as_such():
    hass, entry, client = _popstatus("popknomi")
    client.data = PopKnomiData(connected=True)
    entity = light.PopStatusLight(hass, entry, client)

    assert entity.device_info["model"] == "PopKnomi"
    assert "via_device" not in entity.device_info


# --- dashboard card --------------------------------------------------------------------


def _resources(items):
    resources = MagicMock()
    resources.async_get_info = AsyncMock()
    resources.async_items.return_value = items
    resources.async_create_item = AsyncMock()
    resources.async_update_item = AsyncMock()
    resources.async_delete_item = AsyncMock()
    return resources


def _hass_with_resources(resources):
    hass = MagicMock()
    hass.data = {"lovelace": SimpleNamespace(resources=resources)}
    return hass


URL = f"{frontend.CARD_URL}?v=1.30.0"


async def test_card_resource_is_added_when_missing():
    resources = _resources([])

    assert await frontend._async_ensure_lovelace_resource(_hass_with_resources(resources), URL)

    resources.async_create_item.assert_awaited_once_with({"res_type": "module", "url": URL})


async def test_card_resource_is_updated_and_duplicates_removed():
    resources = _resources(
        [
            {"id": "1", "url": f"{frontend.CARD_URL}?v=1.0.0", "type": "module"},
            {"id": "2", "url": frontend.CARD_URL, "type": "js"},
            {"id": "3", "url": "/local/other-card.js", "type": "module"},
        ]
    )

    assert await frontend._async_ensure_lovelace_resource(_hass_with_resources(resources), URL)

    resources.async_update_item.assert_awaited_once_with(
        "1", {"res_type": "module", "url": URL}
    )
    resources.async_delete_item.assert_awaited_once_with("2")
    resources.async_create_item.assert_not_awaited()


async def test_current_card_resource_is_left_alone():
    resources = _resources([{"id": "1", "url": URL, "type": "module"}])

    assert await frontend._async_ensure_lovelace_resource(_hass_with_resources(resources), URL)

    resources.async_update_item.assert_not_awaited()
    resources.async_create_item.assert_not_awaited()


async def test_yaml_dashboards_and_errors_fall_back():
    hass = MagicMock()
    hass.data = {}
    assert not await frontend._async_ensure_lovelace_resource(hass, URL)

    broken = _resources([])
    broken.async_get_info.side_effect = RuntimeError("storage broken")
    assert not await frontend._async_ensure_lovelace_resource(
        _hass_with_resources(broken), URL
    )


async def test_register_serves_the_card_and_falls_back_to_an_extra_module():
    hass = MagicMock()
    hass.data = {}  # YAML-mode dashboards
    hass.http.async_register_static_paths = AsyncMock()

    async def executor(func, *args):
        return func(*args)

    hass.async_add_executor_job = executor
    with patch.object(frontend.websocket_api, "async_register_command") as register, patch.object(
        frontend.frontend, "add_extra_js_url"
    ) as extra:
        await frontend.async_register_frontend(hass)

    (paths,), _ = hass.http.async_register_static_paths.call_args
    assert paths[0].url_path == frontend.CARD_URL_BASE
    assert paths[0].path.endswith("www")
    register.assert_called_once_with(hass, frontend.ws_entities)
    url = hass.data[frontend.DATA_CARD_URL]
    assert url.startswith(f"{frontend.CARD_URL}?v=")
    extra.assert_called_once_with(hass, url)


async def test_card_resource_is_restored_and_removed():
    resources = _resources([])
    hass = _hass_with_resources(resources)

    await frontend.async_ensure_card_resource(hass)  # not registered yet: no-op
    resources.async_create_item.assert_not_awaited()

    hass.data[frontend.DATA_CARD_URL] = URL
    await frontend.async_ensure_card_resource(hass)
    resources.async_create_item.assert_awaited_once()

    resources.async_items.return_value = [
        {"id": "1", "url": URL},
        {"id": "2", "url": "/local/other.js"},
    ]
    await frontend.async_remove_lovelace_resource(hass)
    resources.async_delete_item.assert_awaited_once_with("1")


def test_card_learns_each_printers_entities_by_role():
    printer = MagicMock(entry_id="printer1", data={"host": "192.0.2.10"}, title="Workshop")
    pop = MagicMock(
        entry_id="pop1",
        data={CONF_ENTRY_TYPE: "popstatus", CONF_PRINTER_ENTRY_ID: "printer1"},
    )
    coordinator = MagicMock(printer_name="U1 Workshop")
    coordinator.client.screen_url = "http://192.0.2.10/screen/"
    hass = MagicMock()
    hass.data = {DOMAIN: {"printer1": coordinator}}
    hass.config_entries.async_entries.return_value = [printer, pop]

    def reg(entity_id, unique_id, disabled=None):
        domain = entity_id.split(".")[0]
        return MagicMock(
            entity_id=entity_id, unique_id=unique_id, domain=domain, disabled_by=disabled
        )

    registry_entries = {
        "printer1": [
            reg("sensor.u1_progress", "printer1_print_progress"),
            reg("sensor.u1_off", "printer1_extra", disabled="user"),
            reg("sensor.foreign", "someone_else"),
        ],
        "pop1": [reg("light.pop", "popstatus_pop1_light")],
    }
    connection = MagicMock()
    with patch.object(frontend.er, "async_get"), patch.object(
        frontend.er,
        "async_entries_for_config_entry",
        side_effect=lambda _reg, entry_id: registry_entries[entry_id],
    ):
        frontend.ws_entities(hass, connection, {"id": 7, "type": frontend.WS_TYPE_ENTITIES})

    msg_id, result = connection.send_result.call_args.args
    assert msg_id == 7
    assert result == {
        "printers": [
            {
                "entry_id": "printer1",
                "title": "U1 Workshop",
                "entities": {
                    "sensor.print_progress": "sensor.u1_progress",
                    "light.popstatus_light": "light.pop",
                },
                "screen_url": "http://192.0.2.10/screen/",
            }
        ]
    }


# --- options flow ------------------------------------------------------------------------


def _options_flow(options=None, data=None):
    entry = MagicMock(options=options or {}, data=data or {})
    flow = SnapmakerOptionsFlow(entry)
    flow.hass = MagicMock()
    flow.handler = "entry1"
    flow.flow_id = "opt1"
    return flow


async def test_options_form_starts_from_the_defaults():
    result = await _options_flow().async_step_init()

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    defaults = {
        key.schema: key.default() for key in result["data_schema"].schema
    }
    assert defaults == {
        CONF_SCAN_INTERVAL: 30,
        CONF_REFRESH_INTERVAL: 0,
        CONF_TEMPERATURE_UNIT: "celsius",
    }


async def test_options_form_shows_current_values():
    flow = _options_flow(
        options={CONF_SCAN_INTERVAL: 60, CONF_TEMPERATURE_UNIT: "system"},
        data={CONF_REFRESH_INTERVAL: 5},  # set at setup by older versions
    )

    result = await flow.async_step_init()

    defaults = {key.schema: key.default() for key in result["data_schema"].schema}
    assert defaults[CONF_SCAN_INTERVAL] == 60
    assert defaults[CONF_REFRESH_INTERVAL] == 5
    assert defaults[CONF_TEMPERATURE_UNIT] == "system"


async def test_options_are_saved_and_validated():
    flow = _options_flow()
    result = await flow.async_step_init()
    schema = result["data_schema"]

    assert schema({CONF_SCAN_INTERVAL: "45"})[CONF_SCAN_INTERVAL] == 45
    with pytest.raises(Exception):
        schema({CONF_SCAN_INTERVAL: 5})  # below the 10 s minimum

    user_input = {CONF_SCAN_INTERVAL: 45, CONF_REFRESH_INTERVAL: 2, CONF_TEMPERATURE_UNIT: "fahrenheit"}
    result = await flow.async_step_init(user_input)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == user_input


def test_options_are_offered_for_printers_only():
    printer = MagicMock(data={"host": "192.0.2.10"})
    pop = MagicMock(data={CONF_ENTRY_TYPE: "popknomi"})

    assert SnapmakerConfigFlow.async_supports_options_flow(printer) is True
    assert SnapmakerConfigFlow.async_supports_options_flow(pop) is False
    assert isinstance(SnapmakerConfigFlow.async_get_options_flow(printer), SnapmakerOptionsFlow)


# --- print preview cache (review item 10) ----------------------------------------------


def _preview(filename="cube.gcode"):
    coordinator = MagicMock()
    coordinator.entry.entry_id = "entry1"
    coordinator.data = SnapmakerPrinterData()
    coordinator.data.print_stats.filename = filename
    coordinator.data.print_stats.state = "printing"
    coordinator.client.fetch_thumbnail = AsyncMock(return_value=None)
    with patch("homeassistant.components.image.ImageEntity.__init__", return_value=None):
        entity = image.SnapmakerPrintPreview(MagicMock(), coordinator)
    entity.async_write_ha_state = MagicMock()
    return entity, coordinator


async def test_a_file_without_a_thumbnail_is_looked_up_once():
    entity, coordinator = _preview()

    for _ in range(5):  # every dashboard load asks for the image
        assert await entity.async_image() is None

    coordinator.client.fetch_thumbnail.assert_awaited_once_with("cube.gcode")


async def test_a_failed_download_waits_before_trying_again(monkeypatch):
    entity, coordinator = _preview()
    coordinator.client.fetch_thumbnail.side_effect = aiohttp.ClientError("offline")
    now = [1000.0]
    monkeypatch.setattr(image.time, "monotonic", lambda: now[0])

    assert await entity.async_image() is None
    assert await entity.async_image() is None
    assert coordinator.client.fetch_thumbnail.await_count == 1

    now[0] += image.PREVIEW_RETRY_DELAY + 1
    coordinator.client.fetch_thumbnail.side_effect = None
    coordinator.client.fetch_thumbnail.return_value = (b"png", "image/png")
    assert await entity.async_image() == b"png"
    assert coordinator.client.fetch_thumbnail.await_count == 2
    # Cached from now on
    assert await entity.async_image() == b"png"
    assert coordinator.client.fetch_thumbnail.await_count == 2


async def test_a_new_file_is_looked_up_again():
    entity, coordinator = _preview()
    await entity.async_image()

    coordinator.data.print_stats.filename = "benchy.gcode"
    entity._handle_coordinator_update()
    coordinator.client.fetch_thumbnail.return_value = (b"jpg", "image/jpeg")

    assert await entity.async_image() == b"jpg"
    assert entity.content_type == "image/jpeg"
    assert coordinator.client.fetch_thumbnail.await_count == 2


# --- diagnostics (review addition D) ------------------------------------------------------


def _diagnostics_hass():
    client = MagicMock()
    client.connection_stats = {
        "websocket_connected": False,
        "connected_once": True,
        "reconnect_count": 3,
        "last_error": "closed by the printer",
        "last_error_at": 1800000000.0,
        "last_connected_at": None,
    }
    client.moonraker_components = ["file_manager", "spoolman", "timelapse"]
    client.klipper_objects = {"all": ["extruder", "heater_bed"], "snapmaker": []}
    client.camera_snapshot_url = "http://admin:hunter2@192.0.2.10/webcam/?action=snapshot"
    client.camera_stream_url = "rtsp://192.0.2.10:8554/stream"
    client.webcam_info = {
        "name": "cam",
        "stream_url": "http://user:pw@192.0.2.10/webcam/?action=stream",
    }
    coordinator = MagicMock(data=SnapmakerPrinterData(), client=client)
    coordinator.last_update_success = False
    coordinator.last_exception = TimeoutError()
    coordinator.update_interval.total_seconds.return_value = 30.0
    hass = MagicMock()
    hass.data = {DOMAIN: {"entry1": coordinator}}
    entry = MagicMock(
        entry_id="entry1",
        data={"host": "192.0.2.10", "api_key": "secret", "serial_number": "U1ABC123"},
        options={},
    )
    return hass, entry


async def test_diagnostics_show_connection_health_components_and_objects():
    hass, entry = _diagnostics_hass()

    result = await diagnostics.async_get_config_entry_diagnostics(hass, entry)

    assert result["connection"] == {
        "websocket_connected": False,
        "connected_once": True,
        "reconnect_count": 3,
        "last_error": "closed by the printer",
        "last_error_at": "2027-01-15T08:00:00+00:00",
        "last_connected_at": None,
        "last_update_success": False,
        "last_poll_error": "TimeoutError",
        "poll_interval_s": 30.0,
    }
    assert result["moonraker_components"] == ["file_manager", "spoolman", "timelapse"]
    assert result["klipper_objects"]["all"] == ["extruder", "heater_bed"]


async def test_diagnostics_redact_credentials_key_and_serial():
    hass, entry = _diagnostics_hass()

    result = await diagnostics.async_get_config_entry_diagnostics(hass, entry)

    text = repr(result)
    for secret in ("hunter2", "admin", "user:pw", "secret", "U1ABC123"):
        assert secret not in text
    assert result["camera"]["snapshot_url"] == (
        "http://**REDACTED**@192.0.2.10/webcam/?action=snapshot"
    )
    assert result["camera"]["stream_url"] == "rtsp://192.0.2.10:8554/stream"
    assert result["camera"]["moonraker_webcam"]["name"] == "cam"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://a:b@[fd00::10]:8080/x", "http://**REDACTED**@[fd00::10]:8080/x"),
        ("http://192.0.2.10/x", "http://192.0.2.10/x"),
        ("http://example.com/a@b", "http://example.com/a@b"),
        (None, None),
    ],
)
def test_redact_url(url, expected):
    assert diagnostics._redact_url(url) == expected


async def test_accessory_diagnostics_are_redacted_too():
    client = MagicMock(host="192.0.2.50")
    client.data = PopStatusData(connected=True, printer_host="192.0.2.10")
    hass = MagicMock()
    hass.data = {DATA_POPSTATUS: {"pop1": client}}
    entry = MagicMock(
        entry_id="pop1",
        data={CONF_ENTRY_TYPE: "popstatus", "host": "192.0.2.50", "api_key": "leaked"},
    )

    with patch.object(
        diagnostics, "async_redact_data", wraps=diagnostics.async_redact_data
    ) as redact:
        result = await diagnostics.async_get_config_entry_diagnostics(hass, entry)

    assert redact.call_count == 2  # entry data and the device state
    assert "leaked" not in repr(result)
    assert result["state"]["connected"] is True
    assert result["config_entry"]["host"] == "192.0.2.50"
