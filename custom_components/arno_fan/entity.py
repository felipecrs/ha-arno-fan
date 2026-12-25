"""Base entity for the Arno Fan integration."""

from typing import override

from homeassistant.components.radio_frequency import (
    RadioFrequencyTransmitterConsumerEntity,
)
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import Event, EventStateChangedData, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.restore_state import RestoreEntity

from . import ArnoFanConfigEntry
from .const import CONF_TRANSMITTER, DOMAIN


def device_info(entry: ArnoFanConfigEntry) -> DeviceInfo:
    """Return the device of a config entry."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        manufacturer="Arno",
        model=entry.runtime_data.model.name,
        name=entry.title,
    )


class ArnoFanEntity(RadioFrequencyTransmitterConsumerEntity, RestoreEntity):
    """A part of the fan that the integration controls."""

    # No assumed_state: the frontend would show separate on and off buttons, and
    # a press is only sent when the state differs anyway
    _attr_has_entity_name = True

    def __init__(self, entry: ArnoFanConfigEntry) -> None:
        """Initialize the entity."""
        self._controller = entry.runtime_data
        self._rf_transmitter_entity_id = entry.data[CONF_TRANSMITTER]
        self._attr_device_info = device_info(entry)

    @property
    @override
    def available(self) -> bool:
        """Return whether the fan can be controlled.

        With a power switch the transmitter only has to exist: the fan can be
        controlled through its power while the transmitter is unavailable.
        """
        if (power_switch := self._controller.power_switch) is None:
            return super().available
        switch = self.hass.states.get(power_switch)
        return (
            self.hass.states.get(self._rf_transmitter_entity_id) is not None
            and switch is not None
            and switch.state != STATE_UNAVAILABLE
        )

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the fan, and the entities it is controlled with."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._controller.async_add_listener(self.async_write_ha_state)
        )
        if power_switch := self._controller.power_switch:
            # The base class tracks any entity, and logs when it comes and goes
            self.async_on_remove(self._async_track_availability(power_switch))
            # It writes nothing when an unavailable transmitter stops existing
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass,
                    self._rf_transmitter_entity_id,
                    self._async_transmitter_changed,
                )
            )

    @callback
    def _async_transmitter_changed(self, _: Event[EventStateChangedData]) -> None:
        self.async_write_ha_state()
