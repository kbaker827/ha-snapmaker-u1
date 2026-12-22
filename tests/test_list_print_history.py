"""The list_print_history service: Moonraker's recent jobs, for automations.

The integration already reads Moonraker's job history for the totals and the
Last Job sensor; this returns the recent jobs themselves, newest first, like
list_files does for the G-code files.
"""
from unittest.mock import AsyncMock, MagicMock

import pytest
import voluptuous as vol

pytest.importorskip("homeassistant")

from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

import custom_components.snapmaker_u1 as integration
from custom_components.snapmaker_u1.const import DOMAIN
from custom_components.snapmaker_u1.pysnapmaker import SnapmakerClient

INVALID = (vol.Invalid, integration.cv.probatio.Invalid) if hasattr(
    integration.cv, "probatio"
) else (vol.Invalid,)

CALL = {"config_entry_id": "entry1", "limit": 10}


def _handler(client):
    hass = MagicMock()
    hass.data = {DOMAIN: {"entry1": MagicMock(client=client)}}
    integration._register_services(hass)
    return {c.args[1]: c.args[2] for c in hass.services.async_register.call_args_list}[
        "list_print_history"
    ]


def _client(jobs=None, has_history=True):
    client = MagicMock()
    client.has_history = has_history
    client.list_history = AsyncMock(return_value=jobs or [])
    return client


async def test_jobs_are_returned_in_a_readable_form():
    client = _client(
        [
            {
                "job_id": "000012",
                "filename": "benchy.gcode",
                "status": "completed",
                "start_time": 1700000000.0,
                "end_time": 1700003600.4,
                "print_duration": 3300.6,
                "total_duration": 3600.4,
                "filament_used": 1234.567,
                "exists": True,
                "metadata": {"big": "blob"},
            },
            {
                "job_id": 11,
                "filename": "running.gcode",
                "status": "in_progress",
                "start_time": 1700000000,
                "end_time": None,
            },
            {"filename": ""},
            "junk",
        ]
    )

    result = await _handler(client)(MagicMock(data=CALL))

    client.list_history.assert_awaited_once_with(10)
    assert result == {
        "jobs": [
            {
                "filename": "benchy.gcode",
                "status": "completed",
                "start_time": "2023-11-14T22:13:20+00:00",
                "end_time": "2023-11-14T23:13:20.400000+00:00",
                "print_duration": 3301,
                "total_duration": 3600,
                "filament_used": 1234.6,
                "file_exists": True,
                "job_id": "000012",
            },
            {
                "filename": "running.gcode",
                "status": "in_progress",
                "start_time": "2023-11-14T22:13:20+00:00",
                "end_time": None,
                "print_duration": None,
                "total_duration": None,
                "filament_used": None,
                "file_exists": False,
                "job_id": "11",
            },
        ]
    }


async def test_printer_without_history_is_a_validation_error():
    client = _client(has_history=False)

    with pytest.raises(ServiceValidationError) as err:
        await _handler(client)(MagicMock(data=CALL))

    assert err.value.translation_key == "history_unavailable"
    client.list_history.assert_not_awaited()


async def test_failure_is_a_home_assistant_error():
    client = _client()
    client.list_history.side_effect = OSError("Connection refused")

    with pytest.raises(HomeAssistantError, match="Connection refused") as err:
        await _handler(client)(MagicMock(data=CALL))

    assert err.value.translation_key == "command_failed"


def test_limit_defaults_to_ten_and_is_bounded():
    schema = integration.LIST_PRINT_HISTORY_SCHEMA

    assert schema({"config_entry_id": "e"})["limit"] == 10
    assert schema({"device_id": "d", "limit": "25"})["limit"] == 25
    for bad in (0, 101):
        with pytest.raises(INVALID):
            schema({"config_entry_id": "e", "limit": bad})


def test_only_returns_a_response():
    hass = MagicMock()
    integration._register_services(hass)
    call = next(
        c
        for c in hass.services.async_register.call_args_list
        if c.args[1] == "list_print_history"
    )

    assert call.kwargs["supports_response"] is SupportsResponse.ONLY


# --- client ------------------------------------------------------------------------


async def test_client_asks_moonraker_for_the_newest_jobs():
    client = SnapmakerClient("192.0.2.10", 80)
    client._components = {"history"}
    client._get = AsyncMock(
        return_value={"result": {"count": 2, "jobs": [{"filename": "a.gcode"}, "junk"]}}
    )

    jobs = await client.list_history(5)

    assert jobs == [{"filename": "a.gcode"}]
    client._get.assert_awaited_once_with(
        "/server/history/list", params={"limit": 5, "order": "desc"}
    )


async def test_client_without_history_component_refuses():
    client = SnapmakerClient("192.0.2.10", 80)
    client._get = AsyncMock()

    with pytest.raises(ValueError):
        await client.list_history()

    client._get.assert_not_awaited()


async def test_client_tolerates_an_unexpected_answer():
    client = SnapmakerClient("192.0.2.10", 80)
    client._components = {"history"}
    client._get = AsyncMock(return_value={"result": {"jobs": None}})

    assert await client.list_history() == []
