"""Diagnostics support for the Arno Ultimate integration."""

from typing import Any

from homeassistant.components.diagnostics import entity_entry_as_dict
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from . import ArnoUltimateConfigEntry
from .const import CONF_POWER_SWITCH, CONF_RECEIVER, CONF_TRANSMITTER


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, config_entry: ArnoUltimateConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    registry = er.async_get(hass)
    entities = registry.entities.get_entries_for_config_entry_id(config_entry.entry_id)
    controller = config_entry.runtime_data
    states = {
        key: state.as_dict() if (state := hass.states.get(entity_id)) else None
        for key in (CONF_TRANSMITTER, CONF_RECEIVER, CONF_POWER_SWITCH)
        if (entity_id := config_entry.data.get(key))
    }
    return {
        "config_entry": config_entry.as_dict(),
        "entities": [
            entity_entry_as_dict(entity)
            for entity in sorted(entities, key=lambda entity: entity.entity_id)
        ],
        "used_entities": states,
        "state": {
            "powered": controller.powered,
            "light_on": controller.light_on,
            "fan_on": controller.fan_on,
            "level": controller.level,
            "direction": controller.direction,
            "sleep": controller.sleep,
            "timer_hours": controller.timer_hours,
            "timer_ends": controller.timer_ends,
        },
    }
