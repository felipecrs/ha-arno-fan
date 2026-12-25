"""Light platform for the Arno Fan integration."""

from typing import Any, override

from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoredExtraData

from . import ArnoFanConfigEntry
from .entity import ArnoFanEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ArnoFanConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the light."""
    async_add_entities([ArnoFanLight(config_entry)])


class ArnoFanLight(ArnoFanEntity, LightEntity):
    """The light of the fan."""

    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}
    _attr_translation_key = "light"

    def __init__(self, entry: ArnoFanConfigEntry) -> None:
        """Initialize the light."""
        super().__init__(entry)
        self._attr_unique_id = entry.entry_id

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the light is on."""
        return self._controller.light_on

    @property
    @override
    def extra_restore_state_data(self) -> ExtraStoredData:
        """Return the state to restore, kept even while unavailable."""
        return RestoredExtraData({"is_on": self._controller.light_on})

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the last state."""
        await super().async_added_to_hass()
        if data := await self.async_get_last_extra_data():
            self._controller.async_restore_light(**data.as_dict())

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the light on."""
        await self._controller.async_turn_light_on(self._send_command, self._context)

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the light off."""
        await self._controller.async_turn_light_off(self._send_command, self._context)
