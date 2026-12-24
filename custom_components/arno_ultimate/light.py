"""Light platform for Arno Ultimate integration."""

import logging

from homeassistant.components.light import ColorMode, LightEntity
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
    """Set up Arno Ultimate light entities via discovery."""
    if discovery_info is None:
        return

    name = discovery_info["name"]
    unique_id = discovery_info.get("unique_id")
    device: ArnoUltimateDevice = hass.data[DOMAIN][name]

    light_unique_id = f"{unique_id}_light" if unique_id else None
    async_add_entities([ArnoUltimateLight(device, name, light_unique_id)])


class ArnoUltimateLight(LightEntity):
    """Light entity for the built-in light of an Arno Ultimate ceiling fan."""

    _attr_should_poll = False
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}

    def __init__(
        self,
        device: ArnoUltimateDevice,
        name: str,
        unique_id: str | None,
    ) -> None:
        self._device = device
        self._attr_name = name
        self._attr_unique_id = unique_id

    @property
    def is_on(self) -> bool:
        return self._device.light_is_on

    @property
    def available(self) -> bool:
        return self._device.available

    async def async_added_to_hass(self) -> None:
        self._device.register_listener(self._on_device_update)

    @callback
    def _on_device_update(self) -> None:
        self.async_write_ha_state()

    async def async_turn_on(self, **kwargs) -> None:
        await self._device.async_turn_on_light()

    async def async_turn_off(self, **kwargs) -> None:
        await self._device.async_turn_off_light()
