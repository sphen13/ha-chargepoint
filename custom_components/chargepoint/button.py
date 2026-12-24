"""Button platform for ChargePoint."""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)
from pydantic import ValidationError
from python_chargepoint.exceptions import APIError, CommunicationError
from python_chargepoint.session import ChargingSession
from python_chargepoint.types import HomeChargerStatus

from . import READ_ERRORS, ChargePointChargerEntity, ChargePointEntity
from .const import (
    ACCT_CRG_STATUS,
    ACCT_HOME_CRGS,
    ACCT_SESSION,
    CHARGER_SESSION_STATE_IN_USE,
    CHARGER_STATUS_CHARGING,
    DATA_CLIENT,
    DATA_COORDINATOR,
    DOMAIN,
    EXCEPTION_WARNING_MSG,
)

_LOGGER = logging.getLogger(__name__)

# After a start/stop action, poll after these delays (seconds) to pick up the
# new charging state as soon as the API reflects it, which can take a minute.
_CHARGING_FAST_POLL_DELAYS = (3, 8, 15, 30, 45, 60, 90)


def _schedule_charging_update(
    hass: HomeAssistant, coordinator: DataUpdateCoordinator
) -> None:
    """Schedule extra coordinator refreshes after a charging state change."""

    async def _refresh(_now: datetime) -> None:
        await coordinator.async_refresh()

    for delay in _CHARGING_FAST_POLL_DELAYS:
        async_call_later(hass, delay, _refresh)


def _in_use(session: Optional[ChargingSession]) -> bool:
    return (
        session is not None
        and session.charging_state.upper() == CHARGER_SESSION_STATE_IN_USE
    )


def _reported_session(status: HomeChargerStatus) -> Optional[tuple[int, int]]:
    """Return the port and ID of the session that the charger itself reports."""
    # The library passes this field through without declaring it.
    for session in (status.model_extra or {}).get("sessions") or []:
        try:
            return int(session["port"]), int(session["id"])
        except (KeyError, TypeError, ValueError):
            continue
    return None


@dataclass(frozen=True)
class ChargePointChargerButtonEntityDescription(ButtonEntityDescription):
    name_suffix: str = ""


class ChargePointChargerRestartChargerButton(ButtonEntity, ChargePointChargerEntity):
    """Button entity for restarting the home charger."""

    def __init__(self, client, coordinator, description, charger_id):
        super().__init__(client, coordinator, charger_id)
        self.entity_description = description
        self._attr_name = f"{self.short_charger_model} {description.name_suffix}"
        self._attr_unique_id = f"{charger_id}_{description.key}"

    async def async_press(self) -> None:
        try:
            await self.client.restart_home_charger(self.charger_id)
        except APIError as exc:
            raise HomeAssistantError(
                f"Failed to restart charger {self.charger_id}: {exc}"
            ) from exc
        await self.coordinator.async_request_refresh()


class ChargePointChargerStartChargingButton(ButtonEntity, ChargePointChargerEntity):
    """Button entity for starting a charging session."""

    def __init__(self, client, coordinator, description, charger_id):
        super().__init__(client, coordinator, charger_id)
        self.entity_description = description
        self._attr_name = f"{self.short_charger_model} {description.name_suffix}"
        self._attr_unique_id = f"{charger_id}_{description.key}"

    async def async_press(self) -> None:
        if not self.charger_status.is_plugged_in:
            raise HomeAssistantError("Cannot start session if charger not plugged in!")
        try:
            _LOGGER.info(
                "Starting new ChargePoint session on Device ID: %s", self.charger_id
            )
            self.session = await self.client.start_charging_session(self.charger_id)
        except ValidationError:
            # Only the session details can fail to parse, and the library reads them
            # after ChargePoint has confirmed the start.
            _LOGGER.debug("Charging started, but its session has no details yet")
        except CommunicationError:
            # ChargePoint sometimes returns an error even when the session started.
            _LOGGER.warning(EXCEPTION_WARNING_MSG)
        except APIError as exc:
            raise HomeAssistantError(f"Failed to start charging: {exc}") from exc
        await self.coordinator.async_request_refresh()
        _schedule_charging_update(self.hass, self.coordinator)


class ChargePointStopButton(ButtonEntity, CoordinatorEntity):
    """Common behavior of the buttons that stop a charging session."""

    @property
    def _is_charging(self) -> bool:
        raise NotImplementedError

    @property
    def available(self) -> bool:
        return super().available and self._is_charging

    async def _async_stop(self, session: ChargingSession) -> None:
        """Stop a session, and raise unless charging has ended."""
        _LOGGER.info("Stopping ChargePoint session: %s", session.session_id)
        try:
            await session.stop()
        except READ_ERRORS as exc:
            # The session can end without ChargePoint confirming it, so check.
            await self.coordinator.async_refresh()
            _schedule_charging_update(self.hass, self.coordinator)
            if super().available and not self._is_charging:
                _LOGGER.warning(EXCEPTION_WARNING_MSG)
                return
            raise HomeAssistantError(
                f"ChargePoint did not confirm that charging stopped: {exc!r}"
            ) from exc
        except APIError as exc:
            raise HomeAssistantError(f"Failed to stop charging: {exc}") from exc
        self.coordinator.data[ACCT_SESSION] = None
        await self.coordinator.async_request_refresh()
        _schedule_charging_update(self.hass, self.coordinator)


class ChargePointChargerStopChargingButton(
    ChargePointStopButton, ChargePointChargerEntity
):
    """Button entity for stopping a charging session."""

    def __init__(self, client, coordinator, description, charger_id):
        super().__init__(client, coordinator, charger_id)
        self.entity_description = description
        self._attr_name = f"{self.short_charger_model} {description.name_suffix}"
        self._attr_unique_id = f"{charger_id}_{description.key}"

    @property
    def _is_charging(self) -> bool:
        """Whether the charger or its session says it is charging.

        The charger reports this right away, while the session details can take
        many minutes to appear.
        """
        return (
            self.charger_status.charging_status.upper() == CHARGER_STATUS_CHARGING
            or _in_use(self.session)
        )

    def _session_to_stop(self) -> Optional[ChargingSession]:
        """Return the running session, built from its ID if it has no details yet."""
        reported = _reported_session(self.charger_status)
        details = self.session
        if details and _in_use(details):
            # Details from before an outage can belong to an earlier session.
            if reported is None or reported[1] == details.session_id:
                return details

        if reported is None:
            user_status = self.coordinator.data[ACCT_CRG_STATUS]
            if not user_status or not user_status.session_id:
                return None
            if self.charger_id not in (s.id for s in user_status.stations):
                return None
            reported = 1, user_status.session_id

        port, session_id = reported
        session = ChargingSession(
            session_id=session_id, device_id=self.charger_id, outlet_number=port
        )
        session._client = self.client
        return session

    async def async_press(self) -> None:
        session = self._session_to_stop() if self._is_charging else None
        if not session:
            raise HomeAssistantError("Cannot stop a session that doesn't exist!")
        await self._async_stop(session)


class ChargePointStopPublicChargingButton(ChargePointStopButton, ChargePointEntity):
    """Account-level button for stopping an active public charging session.

    Available whenever the account has an IN_USE session that is not associated
    with any of the user's home chargers (i.e. a public station session).
    """

    def __init__(self, client, coordinator) -> None:
        super().__init__(client, coordinator)
        self._attr_name = f"{self.account.user.username} Stop Public Charging"
        self._attr_unique_id = (
            f"{self.account.user.user_id}_stop_public_charging_session"
        )
        self._attr_icon = "mdi:stop"

    @property
    def _public_session(self):
        """Return the active session only if it is at a public station."""
        session = self.session
        if not session:
            return None
        home_charger_ids = set(self.coordinator.data.get(ACCT_HOME_CRGS, {}).keys())
        if session.device_id in home_charger_ids:
            return None
        return session

    @property
    def _is_charging(self) -> bool:
        return _in_use(self._public_session)

    async def async_press(self) -> None:
        session = self._public_session
        if not session:
            raise HomeAssistantError("Cannot stop a session that doesn't exist!")
        await self._async_stop(session)


_RESTART_DESCRIPTION = ChargePointChargerButtonEntityDescription(
    key="restart_charger",
    name_suffix="Restart Charger",
    device_class=ButtonDeviceClass.RESTART,
    icon="mdi:restart",
)
_START_CHARGING_DESCRIPTION = ChargePointChargerButtonEntityDescription(
    key="start_charging_session",
    name_suffix="Start Charging",
    icon="mdi:lightning-bolt",
)
_STOP_CHARGING_DESCRIPTION = ChargePointChargerButtonEntityDescription(
    key="stop_charging_session",
    name_suffix="Stop Charging",
    icon="mdi:stop",
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the button platform."""
    client = hass.data[DOMAIN][config_entry.entry_id][DATA_CLIENT]
    coordinator = hass.data[DOMAIN][config_entry.entry_id][DATA_COORDINATOR]

    entities: list[ButtonEntity] = []
    for charger_id in coordinator.data[ACCT_HOME_CRGS].keys():
        entities += [
            ChargePointChargerRestartChargerButton(
                client, coordinator, _RESTART_DESCRIPTION, charger_id
            ),
            ChargePointChargerStartChargingButton(
                client, coordinator, _START_CHARGING_DESCRIPTION, charger_id
            ),
            ChargePointChargerStopChargingButton(
                client, coordinator, _STOP_CHARGING_DESCRIPTION, charger_id
            ),
        ]

    entities.append(ChargePointStopPublicChargingButton(client, coordinator))

    async_add_entities(entities)
