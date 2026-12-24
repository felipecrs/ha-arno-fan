"""Base entity for the Arno Ultimate integration."""

from typing import override

from homeassistant.components.radio_frequency import (
    RadioFrequencyTransmitterConsumerEntity,
)
from homeassistant.helpers.device_registry import DeviceInfo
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

    # No assumed_state: the frontend would show separate on and off buttons, and
    # a press is only sent when the state differs anyway
    _attr_has_entity_name = True

    def __init__(self, entry: ArnoUltimateConfigEntry) -> None:
        """Initialize the entity."""
        self._controller = entry.runtime_data
        self._rf_transmitter_entity_id = entry.data[CONF_TRANSMITTER]
        self._attr_device_info = device_info(entry)

    @override
    async def async_added_to_hass(self) -> None:
        """Follow the fan, and be unavailable while the power switch is."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._controller.async_add_listener(self.async_write_ha_state)
        )
        if power_switch := self._controller.power_switch:
            # The base class tracks any entity, not only the transmitter
            self.async_on_remove(self._async_track_availability(power_switch))
