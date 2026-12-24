"""Select platform for the Arno Ultimate integration."""

from typing import override

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import ArnoUltimateConfigEntry
from .const import TIMER_HOURS
from .entity import ArnoUltimateEntity

PARALLEL_UPDATES = 0


def _option(hours: int) -> str:
    return f"{hours}h" if hours else "off"


_HOURS = {_option(hours): hours for hours in TIMER_HOURS}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ArnoUltimateConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the timer."""
    async_add_entities([ArnoUltimateTimer(config_entry)])


class ArnoUltimateTimer(ArnoUltimateEntity, SelectEntity):
    """The timer that turns the fan off."""

    _attr_options = list(_HOURS)
    _attr_translation_key = "timer"

    def __init__(self, entry: ArnoUltimateConfigEntry) -> None:
        """Initialize the timer."""
        super().__init__(entry)
        self._attr_unique_id = entry.entry_id

    @property
    @override
    def current_option(self) -> str:
        """Return what the timer is set to."""
        return _option(self._controller.timer_hours)

    @override
    async def async_select_option(self, option: str) -> None:
        """Set the timer, turning the fan on first."""
        await self._controller.async_set_timer(
            _HOURS[option], self._send_command, self._context
        )
