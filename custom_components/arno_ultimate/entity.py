"""Base entity for the Arno Ultimate integration."""

from typing import override

from homeassistant.components.radio_frequency import (
    RadioFrequencyTransmitterConsumerEntity,
)
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import Event, EventStateChangedData, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.restore_state import RestoreEntity

from . import ArnoUltimateConfigEntry
from .const import CONF_TRANSMITTER, DOMAIN


def device_info(entry: ArnoUltimateConfigEntry) -> DeviceInfo:
    """Return the device of a config entry."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        manufacturer="Arno",
        model="Ultimate",
        name=entry.title,
    )


class ArnoUltimateEntity(RadioFrequencyTransmitterConsumerEntity, RestoreEntity):
    """A part of the fan that the integration controls."""

    _attr_assumed_state = True
    _attr_has_entity_name = True

    def __init__(self, entry: ArnoUltimateConfigEntry) -> None:
        """Initialize the entity."""
        self._controller = entry.runtime_data
        self._rf_transmitter_entity_id = entry.data[CONF_TRANSMITTER]
        self._required_entity_ids = [self._rf_transmitter_entity_id]
        if self._controller.power_switch:
            self._required_entity_ids.append(self._controller.power_switch)
        self._attr_device_info = device_info(entry)

    @property
    @override
    def available(self) -> bool:
        """Return whether the transmitter and the power switch can be used."""
        return all(
            (state := self.hass.states.get(entity_id)) is not None
            and state.state != STATE_UNAVAILABLE
            for entity_id in self._required_entity_ids
        )

    @override
    async def async_added_to_hass(self) -> None:
        """Write the state when the fan or its availability changes."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._controller.async_add_listener(self.async_write_ha_state)
        )
        # The transmitter base class only writes when its own flag changes
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, self._required_entity_ids, self._async_required_changed
            )
        )

    @callback
    def _async_required_changed(self, event: Event[EventStateChangedData]) -> None:
        self.async_write_ha_state()
