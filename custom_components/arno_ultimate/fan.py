"""Fan platform for Arno Ultimate integration."""

import logging

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import ConfigType, DiscoveryInfoType

from .const import DOMAIN
from .coordinator import ArnoUltimateDevice

_LOGGER = logging.getLogger(__name__)


async def async_setup_platform(
    hass: HomeAssistant,
    config: ConfigType,
    async_add_entities: AddEntitiesCallback,
    discovery_info: DiscoveryInfoType | None = None,
) -> None:
    """Set up Arno Ultimate fan entities via discovery."""
    if discovery_info is None:
        return

    name = discovery_info["name"]
    unique_id = discovery_info.get("unique_id")
    device: ArnoUltimateDevice = hass.data[DOMAIN][name]

    async_add_entities([ArnoUltimateFan(device, unique_id)])


class ArnoUltimateFan(FanEntity):
    """Fan entity for an Arno Ultimate ceiling fan."""

    _attr_should_poll = False
    _attr_supported_features = (
        FanEntityFeature.SET_SPEED
        | FanEntityFeature.DIRECTION
        | FanEntityFeature.TURN_ON
        | FanEntityFeature.TURN_OFF
    )

    def __init__(self, device: ArnoUltimateDevice, unique_id: str | None) -> None:
        self._device = device
        self._attr_name = device.name
        self._attr_unique_id = unique_id

    @property
    def speed_count(self) -> int:
        return self._device.speed_count

    @property
    def is_on(self) -> bool:
        return self._device.fan_is_on

    @property
    def percentage(self) -> int | None:
        if not self._device.fan_is_on:
            return 0
        return int(self._device.speed_percentage)

    @property
    def current_direction(self) -> str | None:
        return self._device.direction

    @property
    def available(self) -> bool:
        return self._device.available

    async def async_added_to_hass(self) -> None:
        self._device.register_listener(self._on_device_update)

    @callback
    def _on_device_update(self) -> None:
        self.async_write_ha_state()

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs,
    ) -> None:
        if percentage is not None:
            await self._device.async_set_percentage(percentage)
        else:
            await self._device.async_turn_on_fan()

    async def async_turn_off(self, **kwargs) -> None:
        await self._device.async_turn_off_fan()

    async def async_set_percentage(self, percentage: int) -> None:
        await self._device.async_set_percentage(percentage)

    async def async_set_direction(self, direction: str) -> None:
        await self._device.async_set_direction(direction)
