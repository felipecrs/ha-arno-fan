"""The Arno Fan integration."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import CONF_POWER_SWITCH, CONF_REMOTE_ID, CONF_TRANSMITTER
from .controller import ArnoFanController
from .models import ULTIMATE_VX10

PLATFORMS: list[Platform] = [
    Platform.EVENT,
    Platform.FAN,
    Platform.LIGHT,
    Platform.SELECT,
]

type ArnoFanConfigEntry = ConfigEntry[ArnoFanController]


async def async_setup_entry(hass: HomeAssistant, entry: ArnoFanConfigEntry) -> None:
    """Set up Arno Fan from a config entry."""
    controller = ArnoFanController(
        hass,
        entry,
        model=ULTIMATE_VX10,
        remote_id=entry.data[CONF_REMOTE_ID],
        transmitter=entry.data[CONF_TRANSMITTER],
        power_switch=entry.data.get(CONF_POWER_SWITCH),
    )
    entry.async_on_unload(controller.async_start())
    entry.runtime_data = controller

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: ArnoFanConfigEntry) -> None:
    """Unload a config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
