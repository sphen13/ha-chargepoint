"""Tests for ChargePoint select entities."""

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import ClientConnectionError
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from python_chargepoint.web_auth import RenewalUnavailable

from custom_components.chargepoint.const import DATA_COORDINATOR, DOMAIN

from .conftest import (
    CHARGER_ID,
    get_entity_id,
    make_communication_error,
    make_mock_charger_status,
)


async def test_amperage_select_exists(hass, setup_integration):
    entity_id = get_entity_id(hass, "select", f"{CHARGER_ID}_charging_amperage_limit")
    assert entity_id is not None


async def test_amperage_select_options(hass, setup_integration):
    entity_id = get_entity_id(hass, "select", f"{CHARGER_ID}_charging_amperage_limit")
    state = hass.states.get(entity_id)
    assert state.attributes["options"] == ["16", "20", "24", "32"]


async def test_amperage_select_current_value(hass, setup_integration):
    entity_id = get_entity_id(hass, "select", f"{CHARGER_ID}_charging_amperage_limit")
    state = hass.states.get(entity_id)
    assert state.state == "24"


async def test_set_amperage_limit_success(hass, config_entry, mock_client):
    mock_client.get_home_charger_status = AsyncMock(
        return_value=make_mock_charger_status(plugged_in=True)
    )
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    entity_id = get_entity_id(hass, "select", f"{CHARGER_ID}_charging_amperage_limit")
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity_id, "option": "32"},
        blocking=True,
    )
    mock_client.set_amperage_limit.assert_awaited_once_with(CHARGER_ID, 32)


async def test_set_amperage_limit_works_when_not_plugged_in(
    hass, setup_integration, mock_client
):
    # Default mock has is_plugged_in=False — limit should still be settable
    entity_id = get_entity_id(hass, "select", f"{CHARGER_ID}_charging_amperage_limit")
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity_id, "option": "32"},
        blocking=True,
    )
    mock_client.set_amperage_limit.assert_awaited_once_with(CHARGER_ID, 32)


@pytest.mark.parametrize(
    "error",
    [
        make_communication_error(),
        ClientConnectionError("offline"),
        TimeoutError(),
        RenewalUnavailable("offline"),
    ],
    ids=["communication", "connection", "timeout", "renewal"],
)
async def test_set_amperage_limit_failure_raises_and_keeps_the_limit(
    hass, setup_integration, mock_client, error
):
    mock_client.set_amperage_limit = AsyncMock(side_effect=error)

    with pytest.raises(HomeAssistantError, match="Cannot set new amperage limit"):
        await _select(hass, "32")
    assert _limit(hass) == "24"


# ---------------------------------------------------------------------------
# Following the charger
# ---------------------------------------------------------------------------


def _limit(hass):
    entity_id = get_entity_id(hass, "select", f"{CHARGER_ID}_charging_amperage_limit")
    return hass.states.get(entity_id).state


async def _select(hass, option):
    entity_id = get_entity_id(hass, "select", f"{CHARGER_ID}_charging_amperage_limit")
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity_id, "option": option},
        blocking=True,
    )


async def _refresh(hass, entry):
    await hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR].async_refresh()
    await hass.async_block_till_done()


async def _advance(hass, freezer, seconds):
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_amperage_select_follows_a_change_made_elsewhere(
    hass, setup_integration, mock_client
):
    mock_client.get_home_charger_status.return_value.amperage_limit = 16
    await _refresh(hass, setup_integration)
    assert _limit(hass) == "16"


async def test_amperage_select_holds_a_new_limit_until_chargepoint_reports_it(
    hass, freezer, setup_integration, mock_client
):
    """ChargePoint can report the old limit for a while after accepting a new one."""
    await _select(hass, "32")
    assert _limit(hass) == "32"
    await _refresh(hass, setup_integration)
    assert _limit(hass) == "32"

    mock_client.get_home_charger_status.return_value.amperage_limit = 32
    await _advance(hass, freezer, 61)
    assert _limit(hass) == "32"

    mock_client.get_home_charger_status.return_value.amperage_limit = 16
    await _refresh(hass, setup_integration)
    assert _limit(hass) == "16"


async def test_amperage_select_drops_a_limit_the_charger_never_took(
    hass, freezer, setup_integration
):
    await _select(hass, "32")
    await _advance(hass, freezer, 59)
    assert _limit(hass) == "32"
    await _advance(hass, freezer, 2)
    assert _limit(hass) == "24"


async def test_amperage_select_holds_each_new_limit_for_the_full_time(
    hass, freezer, setup_integration
):
    await _select(hass, "32")
    await _advance(hass, freezer, 40)
    await _select(hass, "20")
    await _advance(hass, freezer, 40)
    assert _limit(hass) == "20"
    await _advance(hass, freezer, 21)
    assert _limit(hass) == "24"


async def test_amperage_select_stops_waiting_when_unloaded(
    hass, freezer, setup_integration, mock_client
):
    await _select(hass, "32")
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()

    mock_client.get_home_charger_status.reset_mock()
    await _advance(hass, freezer, 61)
    mock_client.get_home_charger_status.assert_not_awaited()
