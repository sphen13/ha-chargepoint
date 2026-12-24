"""Tests for ChargePoint button entities."""

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import ClientConnectionError
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from python_chargepoint.types import HomeChargerStatus
from python_chargepoint.web_auth import RenewalUnavailable

from .conftest import (
    CHARGER_ID,
    PUBLIC_STATION_ID,
    USER_ID,
    get_entity_id,
    make_charging_status_validation_error,
    make_communication_error,
    make_datadome_captcha,
    make_mock_charger_status,
    make_mock_session,
    make_mock_user_charging_status,
)

# ---------------------------------------------------------------------------
# Restart charger button
# ---------------------------------------------------------------------------


async def test_restart_button_exists(hass, setup_integration):
    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_restart_charger")
    assert entity_id is not None
    assert hass.states.get(entity_id) is not None


async def test_restart_button_press(hass, setup_integration, mock_client):
    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_restart_charger")
    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id}, blocking=True
    )
    mock_client.restart_home_charger.assert_awaited_once_with(CHARGER_ID)


async def test_restart_button_communication_error_raises(
    hass, setup_integration, mock_client
):
    mock_client.restart_home_charger = AsyncMock(side_effect=make_communication_error())
    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_restart_charger")

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )


# ---------------------------------------------------------------------------
# Start charging button
# ---------------------------------------------------------------------------


async def test_start_charging_button_exists(hass, setup_integration):
    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_start_charging_session")
    assert entity_id is not None


async def test_start_charging_button_press(hass, config_entry, mock_client):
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

    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_start_charging_session")
    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id}, blocking=True
    )
    mock_client.start_charging_session.assert_awaited_once_with(CHARGER_ID)


async def test_start_charging_button_raises_when_not_plugged_in(
    hass, setup_integration, mock_client
):
    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_start_charging_session")
    # Default mock has is_plugged_in=False
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )
    mock_client.start_charging_session.assert_not_awaited()


@pytest.mark.parametrize(
    "error",
    [make_communication_error(), make_charging_status_validation_error()],
    ids=["communication", "no_session_details"],
)
async def test_start_charging_error_after_start_is_logged_not_raised(
    hass, config_entry, mock_client, error
):
    """ChargePoint sometimes errors even when the session started — treat as warning."""
    mock_client.get_home_charger_status = AsyncMock(
        return_value=make_mock_charger_status(plugged_in=True)
    )
    mock_client.start_charging_session = AsyncMock(side_effect=error)

    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_start_charging_session")
    # Should not raise — documented API quirk
    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id}, blocking=True
    )


# ---------------------------------------------------------------------------
# Stop charging button
# ---------------------------------------------------------------------------


async def test_stop_charging_button_exists(hass, setup_integration):
    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_stop_charging_session")
    assert entity_id is not None


async def test_stop_charging_button_unavailable_when_no_session(
    hass, setup_integration
):
    """Stop button should be unavailable when there is no active session."""
    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_stop_charging_session")
    state = hass.states.get(entity_id)
    assert state.state == "unavailable"


async def test_stop_charging_button_available_when_session_in_use(
    hass, setup_integration_with_session
):
    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_stop_charging_session")
    state = hass.states.get(entity_id)
    assert state.state != "unavailable"


async def test_stop_charging_button_unavailable_when_session_not_in_use(
    hass, config_entry, mock_client
):
    from .conftest import make_mock_user_charging_status

    mock_client.get_user_charging_status = AsyncMock(
        return_value=make_mock_user_charging_status()
    )
    mock_client.get_charging_session = AsyncMock(
        return_value=make_mock_session(state="FULLY_CHARGED")
    )
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_stop_charging_session")
    assert hass.states.get(entity_id).state == "unavailable"


async def test_stop_charging_button_press(
    hass, setup_integration_with_session, mock_client_with_session
):
    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_stop_charging_session")
    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id}, blocking=True
    )
    # session.stop() should have been called on the mock session object
    session = mock_client_with_session.get_charging_session.return_value
    session.stop.assert_awaited_once()


_STOP_ERRORS = pytest.mark.parametrize(
    "error",
    [make_communication_error(), ClientConnectionError("offline"), TimeoutError()],
    ids=["communication", "connection", "timeout"],
)


async def _press(hass, entity_id):
    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id}, blocking=True
    )


@_STOP_ERRORS
async def test_stop_charging_failure_raises_and_keeps_the_button(
    hass, setup_integration_with_session, mock_client_with_session, error
):
    session = mock_client_with_session.get_charging_session.return_value
    session.stop = AsyncMock(side_effect=error)

    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_stop_charging_session")
    with pytest.raises(HomeAssistantError, match="did not confirm"):
        await _press(hass, entity_id)
    assert hass.states.get(entity_id).state != "unavailable"


@_STOP_ERRORS
async def test_stop_charging_error_after_charging_ended_does_not_raise(
    hass, setup_integration_with_session, mock_client_with_session, error
):
    """The stop can work even though ChargePoint never confirms it."""
    session = mock_client_with_session.get_charging_session.return_value
    session.stop = AsyncMock(side_effect=error)
    mock_client_with_session.get_user_charging_status.return_value = None

    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_stop_charging_session")
    await _press(hass, entity_id)
    assert hass.states.get(entity_id).state == "unavailable"


async def test_stop_charging_failure_raises_when_result_is_unknown(
    hass, setup_integration_with_session, mock_client_with_session
):
    """Without a fresh status, a failed stop must not pass for a successful one."""
    session = mock_client_with_session.get_charging_session.return_value
    session.stop = AsyncMock(side_effect=make_communication_error())
    mock_client_with_session.get_home_charger_status.side_effect = (
        make_communication_error()
    )

    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_stop_charging_session")
    with pytest.raises(HomeAssistantError, match="did not confirm"):
        await _press(hass, entity_id)


# ---------------------------------------------------------------------------
# Stopping while the session details are missing
# ---------------------------------------------------------------------------


async def _setup_charging(hass, config_entry, client, *, sessions, session=None):
    """Set up with a charging charger, and with session details only if given."""
    client.get_home_charger_status = AsyncMock(
        return_value=HomeChargerStatus.model_validate(
            {
                "brand": "CP",
                "model": "CPH50-NEMA6-50-L23",
                "chargingStatus": "CHARGING",
                "isPluggedIn": True,
                "isConnected": True,
                "sessions": sessions,
            }
        )
    )
    client.get_charging_session = AsyncMock(
        return_value=session,
        side_effect=None if session else make_charging_status_validation_error(),
    )
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()
    return get_entity_id(hass, "button", f"{CHARGER_ID}_stop_charging_session")


def _sent_stop(client):
    """Return the body of the stop command, which is sent before its confirmation."""
    return client._request.await_args_list[0].kwargs["json"]


async def test_stop_charging_uses_session_reported_by_charger(
    hass, config_entry, mock_client
):
    mock_client.get_user_charging_status.return_value = make_mock_user_charging_status(
        session_id=0
    )
    entity_id = await _setup_charging(
        hass, config_entry, mock_client, sessions=[{"port": 2, "id": "4242"}]
    )
    assert hass.states.get(entity_id).state != "unavailable"

    await _press(hass, entity_id)
    assert _sent_stop(mock_client) == {
        "deviceId": CHARGER_ID,
        "portNumber": 2,
        "sessionId": 4242,
    }


async def test_stop_charging_ignores_details_of_an_earlier_session(
    hass, config_entry, mock_client
):
    earlier = make_mock_session()
    mock_client.get_user_charging_status.return_value = make_mock_user_charging_status()
    entity_id = await _setup_charging(
        hass,
        config_entry,
        mock_client,
        sessions=[{"port": 1, "id": "4242"}],
        session=earlier,
    )

    await _press(hass, entity_id)
    earlier.stop.assert_not_awaited()
    assert _sent_stop(mock_client)["sessionId"] == 4242


@pytest.mark.parametrize("sessions", [[], [{"port": 1}], [{"id": "?", "port": 1}]])
async def test_stop_charging_falls_back_to_user_status(
    hass, config_entry, mock_client, sessions
):
    mock_client.get_user_charging_status.return_value = make_mock_user_charging_status()
    entity_id = await _setup_charging(
        hass, config_entry, mock_client, sessions=sessions
    )

    await _press(hass, entity_id)
    assert _sent_stop(mock_client) == {
        "deviceId": CHARGER_ID,
        "portNumber": 1,
        "sessionId": 99999,
    }


@pytest.mark.parametrize(
    "user_status",
    [
        None,
        make_mock_user_charging_status(session_id=0),
        make_mock_user_charging_status(station_id=PUBLIC_STATION_ID),
    ],
    ids=["none", "no_id", "other_station"],
)
async def test_stop_charging_raises_without_a_session_of_this_charger(
    hass, config_entry, mock_client, user_status
):
    mock_client.get_user_charging_status.return_value = user_status
    entity_id = await _setup_charging(hass, config_entry, mock_client, sessions=[])

    with pytest.raises(HomeAssistantError, match="Cannot stop"):
        await _press(hass, entity_id)
    mock_client._request.assert_not_awaited()


# ---------------------------------------------------------------------------
# Errors that mean the command was never sent
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [RenewalUnavailable("offline"), make_datadome_captcha()],
    ids=["renewal", "datadome"],
)
async def test_restart_button_library_error_raises(
    hass, setup_integration, mock_client, error
):
    mock_client.restart_home_charger = AsyncMock(side_effect=error)
    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_restart_charger")

    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )


async def test_start_charging_renewal_error_raises(hass, config_entry, mock_client):
    """Unlike CommunicationError, a renewal failure means nothing was sent."""
    mock_client.get_home_charger_status = AsyncMock(
        return_value=make_mock_charger_status(plugged_in=True)
    )
    mock_client.start_charging_session = AsyncMock(
        side_effect=RenewalUnavailable("offline")
    )
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_start_charging_session")
    with pytest.raises(HomeAssistantError, match="Failed to start charging"):
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )


async def test_stop_charging_renewal_error_raises(
    hass, setup_integration_with_session, mock_client_with_session
):
    session = mock_client_with_session.get_charging_session.return_value
    session.stop = AsyncMock(side_effect=RenewalUnavailable("offline"))

    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_stop_charging_session")
    with pytest.raises(HomeAssistantError, match="Failed to stop charging"):
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )


# ---------------------------------------------------------------------------
# Fast polling after charging actions
# ---------------------------------------------------------------------------


async def test_start_charging_schedules_fast_poll(hass, config_entry, mock_client):
    """Pressing start should schedule extra refreshes to pick up the new session state."""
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

    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_start_charging_session")
    with patch(
        "custom_components.chargepoint.button.async_call_later"
    ) as mock_call_later:
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )

    from custom_components.chargepoint.button import _CHARGING_FAST_POLL_DELAYS

    assert mock_call_later.call_count == len(_CHARGING_FAST_POLL_DELAYS)
    actual_delays = {call.args[1] for call in mock_call_later.call_args_list}
    assert actual_delays == set(_CHARGING_FAST_POLL_DELAYS)


@pytest.mark.parametrize("reported_after", [31, 61])
async def test_stop_button_appears_soon_after_a_slow_start(
    hass, freezer, config_entry, mock_client, reported_after
):
    """ChargePoint can take a minute to report that charging started."""
    status = make_mock_charger_status(plugged_in=True)
    mock_client.get_home_charger_status = AsyncMock(return_value=status)
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    async def _advance(seconds):
        for _ in range(seconds):
            freezer.tick(timedelta(seconds=1))
            async_fire_time_changed(hass, dt_util.utcnow())
            await hass.async_block_till_done(wait_background_tasks=True)

    stop_id = get_entity_id(hass, "button", f"{CHARGER_ID}_stop_charging_session")
    await _press(
        hass, get_entity_id(hass, "button", f"{CHARGER_ID}_start_charging_session")
    )
    await _advance(reported_after)
    assert hass.states.get(stop_id).state == "unavailable"

    status.charging_status = "CHARGING"
    await _advance(reported_after // 2)
    assert hass.states.get(stop_id).state != "unavailable"


async def test_stop_charging_schedules_fast_poll(
    hass, setup_integration_with_session, mock_client_with_session
):
    """Pressing stop should schedule extra refreshes to pick up the cleared session state."""
    entity_id = get_entity_id(hass, "button", f"{CHARGER_ID}_stop_charging_session")
    with patch(
        "custom_components.chargepoint.button.async_call_later"
    ) as mock_call_later:
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )

    from custom_components.chargepoint.button import _CHARGING_FAST_POLL_DELAYS

    assert mock_call_later.call_count == len(_CHARGING_FAST_POLL_DELAYS)
    actual_delays = {call.args[1] for call in mock_call_later.call_args_list}
    assert actual_delays == set(_CHARGING_FAST_POLL_DELAYS)


# ---------------------------------------------------------------------------
# Stop public charging button (account-level)
# ---------------------------------------------------------------------------

_PUBLIC_STOP_UID = f"{USER_ID}_stop_public_charging_session"


async def test_stop_public_charging_button_exists(hass, setup_integration):
    """Button is always created regardless of whether public stations are configured."""
    entity_id = get_entity_id(hass, "button", _PUBLIC_STOP_UID)
    assert entity_id is not None


async def test_stop_public_charging_button_unavailable_when_no_session(
    hass, setup_integration
):
    """Button is unavailable when there is no active session."""
    entity_id = get_entity_id(hass, "button", _PUBLIC_STOP_UID)
    assert hass.states.get(entity_id).state == "unavailable"


async def test_stop_public_charging_button_unavailable_when_session_at_home_charger(
    hass, setup_integration_with_session
):
    """Button is unavailable when the active session is at a home charger."""
    entity_id = get_entity_id(hass, "button", _PUBLIC_STOP_UID)
    assert hass.states.get(entity_id).state == "unavailable"


async def test_stop_public_charging_button_available_when_public_session_in_use(
    hass, setup_integration_with_public_session
):
    """Button is available when an IN_USE session is at a public (non-home) station."""
    entity_id = get_entity_id(hass, "button", _PUBLIC_STOP_UID)
    assert hass.states.get(entity_id).state != "unavailable"


async def test_stop_public_charging_button_unavailable_when_session_not_in_use(
    hass, config_entry, mock_client
):
    """Button is unavailable when the public session state is not IN_USE."""
    mock_client.get_user_charging_status = AsyncMock(
        return_value=make_mock_user_charging_status()
    )
    mock_client.get_charging_session = AsyncMock(
        return_value=make_mock_session(
            state="FULLY_CHARGED", device_id=PUBLIC_STATION_ID
        )
    )
    with patch(
        "custom_components.chargepoint.ChargePoint.create",
        new_callable=AsyncMock,
        return_value=mock_client,
    ):
        config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(config_entry.entry_id)
        await hass.async_block_till_done()

    entity_id = get_entity_id(hass, "button", _PUBLIC_STOP_UID)
    assert hass.states.get(entity_id).state == "unavailable"


async def test_stop_public_charging_button_press(
    hass, setup_integration_with_public_session, mock_client_with_public_session
):
    """Pressing the button calls stop() on the active public session."""
    entity_id = get_entity_id(hass, "button", _PUBLIC_STOP_UID)
    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id}, blocking=True
    )
    session = mock_client_with_public_session.get_charging_session.return_value
    session.stop.assert_awaited_once()


@_STOP_ERRORS
async def test_stop_public_charging_failure_raises_and_keeps_the_button(
    hass, setup_integration_with_public_session, mock_client_with_public_session, error
):
    session = mock_client_with_public_session.get_charging_session.return_value
    session.stop = AsyncMock(side_effect=error)

    entity_id = get_entity_id(hass, "button", _PUBLIC_STOP_UID)
    with pytest.raises(HomeAssistantError, match="did not confirm"):
        await _press(hass, entity_id)
    assert hass.states.get(entity_id).state != "unavailable"


async def test_stop_public_charging_button_schedules_fast_poll(
    hass, setup_integration_with_public_session
):
    """Pressing stop schedules extra refreshes to pick up the cleared session state."""
    entity_id = get_entity_id(hass, "button", _PUBLIC_STOP_UID)
    with patch(
        "custom_components.chargepoint.button.async_call_later"
    ) as mock_call_later:
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )

    from custom_components.chargepoint.button import _CHARGING_FAST_POLL_DELAYS

    assert mock_call_later.call_count == len(_CHARGING_FAST_POLL_DELAYS)
    actual_delays = {call.args[1] for call in mock_call_later.call_args_list}
    assert actual_delays == set(_CHARGING_FAST_POLL_DELAYS)
