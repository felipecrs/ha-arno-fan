"""Test setting up and unloading the integration."""

from collections.abc import Callable
from typing import Any

import pytest

from custom_components.arno_fan.const import DOMAIN
from custom_components.arno_fan.diagnostics import async_get_config_entry_diagnostics
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .conftest import FAN, LIGHT, SWITCH, TIMER

pytestmark = pytest.mark.usefixtures("init_radio_frequency")


async def test_setup_and_unload(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test the device and entities of a fan, and unloading them."""
    entry = await setup_integration()

    assert entry.state is ConfigEntryState.LOADED
    devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    assert [(device.name, device.manufacturer, device.model) for device in devices] == [
        ("Arno Fan", "Arno", "Ultimate VX10")
    ]
    assert {
        entity.entity_id
        for entity in er.async_entries_for_config_entry(entity_registry, entry.entry_id)
    } == {FAN, LIGHT, TIMER}

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    state = hass.states.get(FAN)
    assert state is not None
    assert state.state == STATE_UNAVAILABLE


async def test_diagnostics(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
) -> None:
    """Test what the diagnostics show."""
    entry = await setup_integration()

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)

    assert diagnostics["config_entry"]["domain"] == DOMAIN
    assert set(diagnostics["used_entities"]) == {"transmitter", "power_switch"}
    assert diagnostics["used_entities"]["power_switch"]["entity_id"] == SWITCH
    assert len(diagnostics["entities"]) == 3
    assert diagnostics["state"] == {
        "powered": False,
        "light_on": False,
        "fan_on": False,
        "level": 6,
        "direction": "forward",
        "sleep": False,
        "timer_hours": 0,
        "timer_ends": None,
    }
