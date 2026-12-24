"""Fan platform for the Arno Ultimate integration."""

import math
from typing import Any, override

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import ExtraStoredData, RestoredExtraData
from homeassistant.util.percentage import ranged_value_to_percentage

from . import ArnoUltimateConfigEntry
from .const import PRESET_SLEEP
from .entity import ArnoUltimateEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ArnoUltimateConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the fan."""
    async_add_entities([ArnoUltimateFan(config_entry)])


class ArnoUltimateFan(ArnoUltimateEntity, FanEntity):
    """The motor of the fan."""

    _attr_name = None
    _attr_preset_modes = [PRESET_SLEEP]
    _attr_translation_key = "fan"
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.PRESET_MODE
        | FanEntityFeature.DIRECTION
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )

    def __init__(self, entry: ArnoUltimateConfigEntry) -> None:
        """Initialize the fan."""
        super().__init__(entry)
        self._attr_unique_id = entry.entry_id
        self._attr_speed_count = self._controller.model.speed_count
        # The levels the speed goes through
        self._levels = (1, self._controller.model.speed_count)

    def _level(self, percentage: int) -> int:
        """Return the speed level a percentage asks for, rounding up.

        The frontend's slider sends steps rounded to whole percentages, such as
        17 and 67, which are less than half a percent above their level.
        """
        return max(1, math.ceil((percentage - 0.5) * self._levels[1] / 100))

    @property
    @override
    def is_on(self) -> bool:
        """Return whether the fan is on."""
        return self._controller.fan_on

    @property
    @override
    def percentage(self) -> int | None:
        """Return the speed, which the fan keeps while it is off.

        In the sleep mode the fan sets its own.
        """
        if self._controller.sleep:
            return None
        return ranged_value_to_percentage(self._levels, self._controller.level)

    @property
    @override
    def preset_mode(self) -> str | None:
        """Return the active preset."""
        return PRESET_SLEEP if self._controller.sleep else None

    @property
    @override
    def current_direction(self) -> str:
        """Return the direction of the fan."""
        return self._controller.direction

    @property
    @override
    def extra_restore_state_data(self) -> ExtraStoredData:
        """Return the state to restore, kept even while unavailable."""
        return RestoredExtraData(
            {
                "is_on": self._controller.fan_on,
                "level": self._controller.level,
                "direction": self._controller.direction,
                "timer_hours": self._controller.timer_hours,
                "timer_ends": (ends := self._controller.timer_ends)
                and ends.isoformat(),
            }
        )

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the last state."""
        await super().async_added_to_hass()
        if data := await self.async_get_last_extra_data():
            stored = data.as_dict()
            self._controller.async_restore_fan(
                is_on=stored["is_on"],
                level=stored["level"],
                direction=stored["direction"],
                timer_hours=stored.get("timer_hours", 0),
                timer_ends=stored.get("timer_ends"),
            )

    @override
    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Turn the fan on."""
        if preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)
            return
        if percentage == 0:
            await self.async_turn_off()
            return
        await self._controller.async_turn_fan_on(
            self._send_command,
            self._context,
            None if percentage is None else self._level(percentage),
        )

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the fan off."""
        await self._controller.async_turn_fan_off(self._send_command)

    @override
    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Turn the fan on in its sleep mode, the only preset."""
        await self._controller.async_start_sleep(self._send_command, self._context)

    @override
    async def async_set_percentage(self, percentage: int) -> None:
        """Set the speed, turning the fan on first."""
        await self.async_turn_on(percentage)

    @override
    async def async_increase_speed(self, percentage_step: int | None = None) -> None:
        """Increase the speed of the fan."""
        await self._async_step(1, percentage_step)

    @override
    async def async_decrease_speed(self, percentage_step: int | None = None) -> None:
        """Decrease the speed of the fan."""
        await self._async_step(-1, percentage_step)

    async def _async_step(self, sign: int, percentage_step: int | None) -> None:
        """Step the speed from what it is after the commands ahead of this one.

        The base class reads the speed before that, so two quick steps would
        ask for the same one.
        """

        def new_level(level: int) -> int:
            if percentage_step is None:
                return level + sign
            percentage = ranged_value_to_percentage(self._levels, level)
            percentage += sign * percentage_step
            return self._level(min(percentage, 100)) if percentage > 0 else 0

        await self._controller.async_adjust_fan_speed(
            self._send_command, self._context, new_level
        )

    @override
    async def async_set_direction(self, direction: str) -> None:
        """Set the direction, turning the fan on first."""
        await self._controller.async_set_direction(
            direction, self._send_command, self._context
        )
