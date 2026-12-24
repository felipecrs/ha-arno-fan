"""Event platform for the Arno Fan integration.

With an RF receiver, presses of the physical remote show up as events and keep
the fan and the light up to date.
"""

from functools import partial
from typing import override

from homeassistant.components.event import (
    DOMAIN as EVENT_DOMAIN,
    EventDeviceClass,
    EventEntity,
)
from homeassistant.components.radio_frequency import (
    RadioFrequencyReceivedSignal,
    RadioFrequencyReceiverConsumerEntity,
    async_send_command,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ArnoFanConfigEntry
from .command import decode_button
from .const import CONF_RECEIVER, CONF_TRANSMITTER, DOMAIN
from .entity import device_info

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ArnoFanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the remote, if a receiver was chosen."""
    if CONF_RECEIVER in config_entry.data:
        async_add_entities([ArnoFanRemote(config_entry)])
        return
    # The receiver was removed when reconfiguring
    registry = er.async_get(hass)
    if entity_id := registry.async_get_entity_id(
        EVENT_DOMAIN, DOMAIN, config_entry.entry_id
    ):
        registry.async_remove(entity_id)


class ArnoFanRemote(RadioFrequencyReceiverConsumerEntity, EventEntity):
    """The physical remote of the fan."""

    _attr_device_class = EventDeviceClass.BUTTON
    _attr_has_entity_name = True
    _attr_translation_key = "remote"

    def __init__(self, entry: ArnoFanConfigEntry) -> None:
        """Initialize the remote."""
        self._controller = entry.runtime_data
        self._attr_event_types = [
            button.value for button in self._controller.model.buttons
        ]
        self._rf_receiver_entity_id = entry.data[CONF_RECEIVER]
        self._transmitter = entry.data[CONF_TRANSMITTER]
        self._attr_device_info = device_info(entry)
        self._attr_unique_id = entry.entry_id

    @callback
    @override
    def _handle_signal(self, signal: RadioFrequencyReceivedSignal) -> None:
        button = decode_button(
            signal.timings, self._controller.model, self._controller.remote_id
        )
        # For a press that turns the fan's power on
        send = partial(async_send_command, self.hass, self._transmitter)
        if button is None or not self._controller.async_handle_press(button, send):
            return
        self._trigger_event(button.value)
        self.async_write_ha_state()
