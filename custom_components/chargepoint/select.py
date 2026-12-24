"""Select platform for ChargePoint."""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from aiohttp import ClientError
from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfElectricCurrent
from homeassistant.core import CALLBACK_TYPE, HassJob, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_call_later
from python_chargepoint.exceptions import APIError

from . import ChargePointChargerEntity
from .const import ACCT_HOME_CRGS, DATA_CLIENT, DATA_COORDINATOR, DOMAIN

_LOGGER = logging.getLogger(__name__)

_EXCEPTION_MSG = (
    "ChargePoint returned an exception, you might want to "
    "double check the amperage in the app."
)

# ChargePoint accepts a new limit at once, but can keep reporting the old one for a
# while. Show the new limit for this long (seconds), then trust what is reported.
_NEW_LIMIT_HOLD = 60


@dataclass(frozen=True)
class ChargePointChargerSelectEntityDescription(SelectEntityDescription):
    name_suffix: str = ""


_AMPERAGE_LIMIT_DESCRIPTION = ChargePointChargerSelectEntityDescription(
    key="charging_amperage_limit",
    name_suffix="Charging Amperage Limit",
    unit_of_measurement=UnitOfElectricCurrent.AMPERE,
    icon="mdi:lightning-bolt",
)


class ChargePointChargerChargeLimitSelectEntity(SelectEntity, ChargePointChargerEntity):
    """Select entity for controlling the charging amperage limit."""

    def __init__(self, client, coordinator, description, charger_id):
        super().__init__(client, coordinator, charger_id)
        self.entity_description = description
        self._attr_name = f"{self.short_charger_model} {description.name_suffix}"
        self._attr_unique_id = f"{charger_id}_{description.key}"
        self._attr_options = [
            str(v) for v in self.charger_status.possible_amperage_limits
        ]
        self._new_limit: Optional[str] = None
        self._cancel_hold: Optional[CALLBACK_TYPE] = None

    @property
    def current_option(self) -> str:
        return self._new_limit or str(self.charger_status.amperage_limit)

    async def async_will_remove_from_hass(self) -> None:
        if self._cancel_hold:
            self._cancel_hold()
        await super().async_will_remove_from_hass()

    async def _end_hold(self, _now: datetime) -> None:
        self._new_limit = None
        await self.coordinator.async_refresh()

    async def async_select_option(self, option: str) -> None:
        try:
            _LOGGER.warning(
                "Setting new ChargePoint amperage on Device ID: %s to %d",
                self.charger_id,
                int(option),
            )
            await self.client.set_amperage_limit(self.charger_id, int(option))
        except (APIError, ClientError, TimeoutError) as exc:
            _LOGGER.exception(_EXCEPTION_MSG)
            raise HomeAssistantError(f"Cannot set new amperage limit! {exc!r}") from exc

        if self._cancel_hold:
            self._cancel_hold()
        self._new_limit = option
        self._cancel_hold = async_call_later(
            self.hass,
            _NEW_LIMIT_HOLD,
            HassJob(self._end_hold, cancel_on_shutdown=True),
        )
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the select platform."""
    client = hass.data[DOMAIN][config_entry.entry_id][DATA_CLIENT]
    coordinator = hass.data[DOMAIN][config_entry.entry_id][DATA_COORDINATOR]

    async_add_entities(
        [
            ChargePointChargerChargeLimitSelectEntity(
                client, coordinator, _AMPERAGE_LIMIT_DESCRIPTION, charger_id
            )
            for charger_id in coordinator.data[ACCT_HOME_CRGS].keys()
        ]
    )
