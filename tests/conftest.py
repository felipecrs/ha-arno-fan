"""Common fixtures for the Arno Ultimate tests."""

import asyncio
from collections.abc import Callable, Generator
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.radio_frequency.common import (
    MockRadioFrequencyEntity,
    MockRadioFrequencyReceiverEntity,
    init_radio_frequency_fixture_helper,
    mock_rf_entity_fixture_helper,
    mock_rf_receiver_entity_fixture_helper,
)

from custom_components.arno_ultimate.command import ArnoUltimateCommand
from custom_components.arno_ultimate.const import (
    CONF_POWER_SWITCH,
    CONF_RECEIVER,
    CONF_REMOTE_ID,
    CONF_TRANSMITTER,
    DOMAIN,
)
from custom_components.arno_ultimate.models import ULTIMATE_VX10, ArnoUltimateButton
from homeassistant.components.radio_frequency import RadioFrequencyReceivedSignal
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import entity_registry as er

TRANSMITTER = "radio_frequency.test_rf_transmitter"
RECEIVER = "radio_frequency.test_rf_receiver"
SWITCH = "switch.fan_power"
FAN = "fan.arno_ultimate"
LIGHT = "light.arno_ultimate_light"
REMOTE = "event.arno_ultimate_remote"
TIMER = "select.arno_ultimate_timer"


class FakeClock:
    """Time that passes only when the integration waits."""

    def __init__(self) -> None:
        """Start the clock."""
        self.now = 1000.0

    def time(self) -> float:
        """Return the time."""
        return self.now

    async def sleep(self, delay: float) -> None:
        """Move the clock forward."""
        self.now += delay
        await asyncio.sleep(0)


class Transmitter:
    """What the mocked transmitter sent, and when."""

    def __init__(self, clock: FakeClock) -> None:
        """Initialize the log."""
        self._clock = clock
        self.presses: list[tuple[float, ArnoUltimateButton]] = []

    def record(self, command: ArnoUltimateCommand) -> None:
        """Record a sent command."""
        self.presses.append((self._clock.now, command.button))

    @property
    def buttons(self) -> list[ArnoUltimateButton]:
        """Return the buttons pressed so far."""
        return [button for _, button in self.presses]

    def clear(self) -> None:
        """Forget what was sent."""
        self.presses.clear()


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable custom integrations."""


@pytest.fixture
def clock() -> Generator[FakeClock]:
    """Replace the clock of the controller."""
    fake = FakeClock()
    with (
        patch("custom_components.arno_ultimate.controller._now", fake.time),
        patch("custom_components.arno_ultimate.controller._sleep", fake.sleep),
    ):
        yield fake


@pytest.fixture
async def init_radio_frequency(hass: HomeAssistant) -> None:
    """Set up the radio_frequency integration."""
    await init_radio_frequency_fixture_helper(hass)


@pytest.fixture
async def rf_entity(
    hass: HomeAssistant, init_radio_frequency: None
) -> MockRadioFrequencyEntity:
    """Add a transmitter."""
    return await mock_rf_entity_fixture_helper(hass)


@pytest.fixture
async def rf_receiver(
    hass: HomeAssistant, init_radio_frequency: None
) -> MockRadioFrequencyReceiverEntity:
    """Add a receiver."""
    return await mock_rf_receiver_entity_fixture_helper(hass)


@pytest.fixture
def transmitter(rf_entity: MockRadioFrequencyEntity, clock: FakeClock) -> Transmitter:
    """Log what the transmitter sends."""
    log = Transmitter(clock)
    original = rf_entity.async_send_command

    async def send(command: ArnoUltimateCommand) -> None:
        log.record(command)
        await original(command)

    rf_entity.async_send_command = send  # type: ignore[method-assign]
    return log


@pytest.fixture
def switch_calls(hass: HomeAssistant) -> list[ServiceCall]:
    """Provide a switch that turns on when asked to."""
    calls: list[ServiceCall] = []
    hass.states.async_set(SWITCH, "off")

    async def turn_on(call: ServiceCall) -> None:
        calls.append(call)
        hass.states.async_set(SWITCH, "on")

    async def turn_off(call: ServiceCall) -> None:
        hass.states.async_set(SWITCH, "off")

    hass.services.async_register("switch", "turn_on", turn_on)
    hass.services.async_register("switch", "turn_off", turn_off)
    return calls


@pytest.fixture
def entry_data() -> dict[str, Any]:
    """Return the data of the config entry."""
    return {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: 0xEF}


@pytest.fixture
def mock_config_entry(
    entry_data: dict[str, Any],
    rf_entity: MockRadioFrequencyEntity,
    entity_registry: er.EntityRegistry,
) -> MockConfigEntry:
    """Return a config entry."""
    transmitter_entry = entity_registry.async_get(TRANSMITTER)
    assert transmitter_entry is not None
    return MockConfigEntry(
        domain=DOMAIN,
        title="Arno Ultimate",
        data=entry_data,
        unique_id=f"{transmitter_entry.id}_ef",
    )


@pytest.fixture
def setup_integration(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, transmitter: Transmitter
) -> Callable[[], Any]:
    """Return a coroutine function that sets the integration up."""

    async def setup() -> MockConfigEntry:
        mock_config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        return mock_config_entry

    return setup


@pytest.fixture
def with_switch(entry_data: dict[str, Any], switch_calls: list[ServiceCall]) -> None:
    """Configure a power switch."""
    entry_data[CONF_POWER_SWITCH] = SWITCH


@pytest.fixture
def with_receiver(
    entry_data: dict[str, Any], rf_receiver: MockRadioFrequencyReceiverEntity
) -> None:
    """Configure a receiver."""
    entry_data[CONF_RECEIVER] = RECEIVER


def signal(button: ArnoUltimateButton, remote_id: int = 0xEF) -> Any:
    """Return what a receiver hears when a button is pressed."""
    command = ArnoUltimateCommand(
        model=ULTIMATE_VX10, remote_id=remote_id, button=button
    )
    return RadioFrequencyReceivedSignal(timings=command.get_raw_timings())
