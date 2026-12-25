"""Test controlling the fan through its power switch alone."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pytest_homeassistant.components.radio_frequency.common import (
    MockRadioFrequencyEntity,
    MockRadioFrequencyReceiverEntity,
)

from custom_components.arno_fan.models import ArnoFanButton as Button
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .conftest import (
    FAN,
    LIGHT,
    SWITCH,
    TIMER,
    TRANSMITTER,
    FakeClock,
    Transmitter,
    signal,
)
from .test_entities import assert_states, attributes, call

pytestmark = pytest.mark.usefixtures("init_radio_frequency", "with_switch")


def reset_and(bursts: int) -> list[tuple[str, float]]:
    """Return the switching that resets the fan and gives it some bursts.

    Each step is the state of the switch and the seconds since the one before.
    """
    steps = [("off", 0), ("on", 3)]
    for burst in range(bursts):
        steps.append(("off", 10 if burst else 1.5))
        steps += [("on", 0.6), *[("off", 0.6), ("on", 0.6)] * 2]
    return steps


class Power:
    """The power switch of the fan, and what was done to it."""

    def __init__(self, hass: HomeAssistant, clock: FakeClock) -> None:
        """Take over the switch."""
        self.hass = hass
        self._clock = clock
        # Run after a number of changes, to do something in the middle of them
        self.after: dict[int, Callable[[], Awaitable[None]]] = {}
        # Turns of the event loop before a change is reported
        self.lag = 0
        self.clear()
        hass.services.async_register("switch", "turn_on", self._async_switch)
        hass.services.async_register("switch", "turn_off", self._async_switch)

    def clear(self) -> None:
        """Forget what was done."""
        self._changed_at = self._clock.now
        self.steps: list[tuple[str, float]] = []

    async def _async_switch(self, service: ServiceCall) -> None:
        state = service.service.removeprefix("turn_")
        self.steps.append((state, round(self._clock.now - self._changed_at, 1)))
        self._changed_at = self._clock.now
        self._report(state, self.lag)
        if then := self.after.get(len(self.steps)):
            await then()

    def _report(self, state: str, lag: int) -> None:
        if lag:
            self.hass.loop.call_soon(self._report, state, lag - 1)
        else:
            self.hass.states.async_set(SWITCH, state)

    def outside(self, state: str) -> Callable[[], Awaitable[None]]:
        """Return what changes the switch behind the back of the integration."""

        async def change() -> None:
            self.hass.loop.call_soon(self.hass.states.async_set, SWITCH, state)

        return change


@pytest.fixture
def power(hass: HomeAssistant, clock: FakeClock, with_switch: None) -> Power:
    """Return the power switch."""
    return Power(hass, clock)


@pytest.fixture
def set_transmitter(
    hass: HomeAssistant, rf_entity: MockRadioFrequencyEntity
) -> Callable[[bool], Awaitable[None]]:
    """Return what makes the transmitter come and go."""

    async def set_available(available: bool) -> None:
        rf_entity._attr_available = available
        rf_entity.async_write_ha_state()
        await hass.async_block_till_done()

    return set_available


@pytest.fixture
async def setup_by_power(
    hass: HomeAssistant,
    power: Power,
    setup_integration: Callable[[], Any],
    set_transmitter: Callable[[bool], Awaitable[None]],
) -> Any:
    """Set up with the power on and the transmitter gone."""
    hass.states.async_set(SWITCH, "on")
    await set_transmitter(False)
    entry = await setup_integration()
    power.clear()
    return entry


def assert_fan(hass: HomeAssistant, fan: str, light: str, direction: str) -> None:
    """Assert the state of the fan and the light."""
    assert_states(hass, fan, light)
    assert attributes(hass)["direction"] == direction
    assert attributes(hass)["percentage"] == 100


@pytest.mark.usefixtures("setup_by_power")
async def test_each_state_is_reset_and_bursts(
    hass: HomeAssistant, power: Power, transmitter: Transmitter
) -> None:
    """Test the switching that leads to each state of the fan and the light."""
    for entity_id, service, data, bursts, expected in (
        (FAN, "turn_on", {}, 2, (STATE_ON, STATE_OFF, "forward")),
        (LIGHT, "turn_on", {}, 1, (STATE_ON, STATE_ON, "forward")),
        (
            FAN,
            "set_direction",
            {"direction": "reverse"},
            4,
            (STATE_ON, STATE_ON, "reverse"),
        ),
        (LIGHT, "turn_off", {}, 3, (STATE_ON, STATE_OFF, "reverse")),
    ):
        power.clear()
        await call(hass, entity_id, service, **data)

        assert power.steps == reset_and(bursts), service
        assert_fan(hass, *expected)

    assert transmitter.buttons == []


@pytest.mark.usefixtures("setup_by_power")
async def test_turning_off(hass: HomeAssistant, power: Power) -> None:
    """Test that only the light left on takes a reset, and nothing takes less."""
    await call(hass, LIGHT, "turn_on")
    await call(hass, FAN, "turn_on")
    power.clear()

    await call(hass, FAN, "turn_off")

    assert power.steps == reset_and(0)
    assert_states(hass, STATE_OFF, STATE_ON)

    power.clear()
    await call(hass, LIGHT, "turn_off")

    assert power.steps == [("off", 0)]
    assert_states(hass, STATE_OFF, STATE_OFF)

    power.clear()
    await call(hass, LIGHT, "turn_off")
    await call(hass, FAN, "turn_off")

    assert power.steps == []


async def test_light_with_the_power_off_just_turns_it_on(
    hass: HomeAssistant,
    power: Power,
    setup_by_power: Any,
    clock: FakeClock,
) -> None:
    """Test that a power long off is only switched on, and a recent one waits."""
    await hass.services.async_call("switch", "turn_off", blocking=True)
    clock.now += 100
    power.clear()

    await call(hass, LIGHT, "turn_on")

    assert power.steps == [("on", 0)]
    assert_states(hass, STATE_OFF, STATE_ON)

    await hass.services.async_call("switch", "turn_off", blocking=True)
    await hass.async_block_till_done()
    clock.now += 1
    power.clear()
    await call(hass, LIGHT, "turn_on")

    assert power.steps == [("on", 2)]


@pytest.mark.usefixtures("setup_by_power")
async def test_fan_with_the_power_off(hass: HomeAssistant, power: Power) -> None:
    """Test that asking only for the fan leaves the light off."""
    hass.states.async_set(SWITCH, "off")
    await hass.async_block_till_done()
    power.clear()

    await call(hass, FAN, "turn_on", percentage=100)

    assert power.steps == reset_and(2)[1:]
    assert_states(hass, STATE_ON, STATE_OFF)


@pytest.mark.parametrize(
    ("entity_id", "service", "data"),
    [
        pytest.param(FAN, "set_percentage", {"percentage": 50}, id="speed"),
        pytest.param(FAN, "decrease_speed", {}, id="slower"),
        pytest.param(FAN, "set_preset_mode", {"preset_mode": "sleep"}, id="sleep"),
        pytest.param(TIMER, "select_option", {"option": "2h"}, id="timer"),
    ],
)
@pytest.mark.usefixtures("setup_by_power")
async def test_what_the_power_switch_cannot_do(
    hass: HomeAssistant,
    power: Power,
    entity_id: str,
    service: str,
    data: dict[str, Any],
) -> None:
    """Test the error for what needs the transmitter."""
    await call(hass, FAN, "turn_on")
    power.clear()

    with pytest.raises(ServiceValidationError, match="only runs at full speed"):
        await call(hass, entity_id, service, **data)

    assert power.steps == []


@pytest.mark.parametrize(
    ("changes", "state", "light_state"),
    [
        # During the wait of the reset
        pytest.param(1, "on", STATE_ON, id="turned on"),
        # In the middle of a burst
        pytest.param(4, "off", STATE_OFF, id="turned off"),
        pytest.param(4, STATE_UNAVAILABLE, STATE_UNAVAILABLE, id="unavailable"),
    ],
)
@pytest.mark.usefixtures("setup_by_power")
async def test_outside_change_ends_the_switching(
    hass: HomeAssistant, power: Power, changes: int, state: str, light_state: str
) -> None:
    """Test that someone else switching the power stops the integration."""
    power.after[changes] = power.outside(state)

    with pytest.raises(HomeAssistantError, match="was interrupted"):
        await call(hass, FAN, "turn_on")

    assert len(power.steps) == changes
    if state != STATE_UNAVAILABLE:
        assert_states(hass, STATE_OFF, light_state)
    else:
        assert_states(hass, STATE_UNAVAILABLE, light_state)


async def test_unload_ends_the_switching(
    hass: HomeAssistant, power: Power, setup_by_power: Any
) -> None:
    """Test that an unloaded entry stops switching the power."""

    async def unload() -> None:
        assert await hass.config_entries.async_unload(setup_by_power.entry_id)

    power.after[3] = unload

    with pytest.raises(HomeAssistantError, match="was interrupted"):
        await call(hass, FAN, "turn_on")

    assert power.steps == [*reset_and(1)[:3], ("on", 3)]
    assert hass.states.is_state(SWITCH, "on")


@pytest.mark.usefixtures("setup_by_power")
async def test_commands_wait_for_each_other(hass: HomeAssistant, power: Power) -> None:
    """Test that a command doesn't switch in the middle of another one."""
    await asyncio.gather(call(hass, FAN, "turn_on"), call(hass, LIGHT, "turn_on"))

    first, second = reset_and(2), reset_and(1)
    assert [state for state, _ in power.steps] == [state for state, _ in first + second]
    assert_states(hass, STATE_ON, STATE_ON)


@pytest.mark.usefixtures("setup_by_power")
async def test_switch_that_reports_late(hass: HomeAssistant, power: Power) -> None:
    """Test a switch that reports a change after the call for it returned."""

    async def late(service: ServiceCall) -> None:
        state = service.service.removeprefix("turn_")
        hass.loop.call_soon(hass.states.async_set, SWITCH, state)

    hass.services.async_register("switch", "turn_on", late)
    hass.services.async_register("switch", "turn_off", late)

    await call(hass, FAN, "turn_on")

    assert_states(hass, STATE_ON, STATE_OFF)


@pytest.mark.usefixtures("setup_by_power")
async def test_switch_that_does_not_report(hass: HomeAssistant) -> None:
    """Test the error for a switch that stays as it was."""

    async def nothing(service: ServiceCall) -> None:
        """Do nothing."""

    hass.services.async_register("switch", "turn_off", nothing)

    with pytest.raises(HomeAssistantError, match="did not report"):
        await call(hass, FAN, "turn_on")

    assert_states(hass, STATE_OFF, STATE_OFF)


@pytest.mark.usefixtures("setup_by_power")
async def test_the_transmitter_takes_over_again(
    hass: HomeAssistant,
    power: Power,
    transmitter: Transmitter,
    set_transmitter: Callable[[bool], Awaitable[None]],
) -> None:
    """Test that presses carry on from the state the switching left."""
    await call(hass, FAN, "set_direction", direction="reverse")
    power.clear()
    await set_transmitter(True)

    await call(hass, FAN, "set_percentage", percentage=50)

    assert power.steps == []
    assert transmitter.buttons == [Button.DECREASE] * 3


@pytest.mark.usefixtures("setup_by_power")
async def test_availability(hass: HomeAssistant) -> None:
    """Test that the fan is available while the power switch is."""
    assert_states(hass, STATE_OFF, STATE_OFF)
    timer = hass.states.get(TIMER)
    assert timer is not None
    assert timer.state != STATE_UNAVAILABLE

    hass.states.async_set(SWITCH, STATE_UNAVAILABLE)
    await hass.async_block_till_done()

    assert_states(hass, STATE_UNAVAILABLE, STATE_UNAVAILABLE)


@pytest.mark.usefixtures("with_receiver")
async def test_remote_turns_the_fan_on_through_the_power(
    hass: HomeAssistant,
    power: Power,
    setup_by_power: Any,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    clock: FakeClock,
) -> None:
    """Test a press that a fan without power couldn't take."""
    hass.states.async_set(SWITCH, "off")
    await hass.async_block_till_done()
    clock.now += 100
    power.clear()

    rf_receiver._handle_received_signal(signal(Button.POWER))
    await hass.async_block_till_done(wait_background_tasks=True)

    assert power.steps == [("on", 0), *reset_and(2)[2:]]
    assert_states(hass, STATE_ON, STATE_OFF)


@pytest.mark.parametrize(
    ("changes", "lag"),
    [
        pytest.param(1, 0, id="during the reset"),
        pytest.param(3, 0, id="in the middle of a burst"),
        pytest.param(1, 3, id="with a switch that reports late"),
    ],
)
@pytest.mark.usefixtures("setup_by_power")
async def test_cancelled_command_is_carried_out(
    hass: HomeAssistant, power: Power, changes: int, lag: int
) -> None:
    """Test a command that is stopped, as by an automation that restarts."""

    async def cancel() -> None:
        task.cancel()

    power.lag = lag
    power.after[changes] = cancel
    task = asyncio.create_task(call(hass, FAN, "turn_on"))
    with pytest.raises(asyncio.CancelledError):
        await task

    assert [state for state, _ in power.steps] == [state for state, _ in reset_and(2)]
    assert_states(hass, STATE_ON, STATE_OFF)

    # The next command gets its turn
    await call(hass, LIGHT, "turn_on")
    assert_states(hass, STATE_ON, STATE_ON)


@pytest.mark.usefixtures("setup_by_power")
async def test_outside_change_drops_what_waits(
    hass: HomeAssistant, power: Power
) -> None:
    """Test that a command given before someone used the switch doesn't run."""
    power.after[1] = power.outside("on")

    results = await asyncio.gather(
        call(hass, FAN, "turn_on"),
        call(hass, LIGHT, "turn_off"),
        return_exceptions=True,
    )

    assert isinstance(results[0], HomeAssistantError)
    assert results[1] is None
    assert power.steps == [("off", 0)]
    assert_states(hass, STATE_OFF, STATE_ON)


@pytest.mark.usefixtures("setup_by_power")
async def test_own_cut_keeps_what_waits(hass: HomeAssistant, power: Power) -> None:
    """Test that a command runs after one that turned everything off."""
    await call(hass, FAN, "turn_on")
    power.clear()

    # So that the second command waits before the first one cut the power
    power.lag = 3
    await asyncio.gather(call(hass, FAN, "turn_off"), call(hass, LIGHT, "turn_on"))

    assert [state for state, _ in power.steps] == ["off", "on"]
    assert_states(hass, STATE_OFF, STATE_ON)


@pytest.mark.usefixtures("setup_by_power")
async def test_switch_that_reports_after_the_next_change(
    hass: HomeAssistant, power: Power
) -> None:
    """Test a switch that is slower to report than the flicks are apart."""
    power.lag = 3

    await call(hass, FAN, "turn_on")

    assert [state for state, _ in power.steps] == [state for state, _ in reset_and(2)]
    assert_states(hass, STATE_ON, STATE_OFF)


@pytest.mark.usefixtures("setup_by_power")
async def test_attribute_of_the_switch_changes(
    hass: HomeAssistant, power: Power
) -> None:
    """Test that only its state counts as someone switching the power."""

    async def measure() -> None:
        hass.states.async_set(SWITCH, "on", {"power": 5})

    power.after[2] = measure

    await call(hass, FAN, "turn_on")

    assert power.steps == reset_and(2)


async def test_startup_with_the_power_off(
    hass: HomeAssistant,
    power: Power,
    setup_integration: Callable[[], Any],
    set_transmitter: Callable[[bool], Awaitable[None]],
) -> None:
    """Test that the power isn't taken to have been off for long."""
    hass.states.async_set(SWITCH, "off")
    await set_transmitter(False)
    await setup_integration()
    power.clear()

    await call(hass, LIGHT, "turn_on")

    assert power.steps == [("on", 3)]


@pytest.mark.usefixtures("setup_by_power")
async def test_state_follows_each_step(hass: HomeAssistant, power: Power) -> None:
    """Test that the fan and light show what was reached so far."""
    seen: list[tuple[str, str]] = []

    async def look() -> None:
        fan, light = hass.states.get(FAN), hass.states.get(LIGHT)
        assert fan is not None
        assert light is not None
        seen.append((fan.state, light.state))

    # After the reset, and after the first burst
    power.after = {3: look, 9: look}

    await call(hass, FAN, "turn_on")

    assert seen == [(STATE_OFF, STATE_ON), (STATE_ON, STATE_ON)]


@pytest.mark.parametrize(
    ("entity_id", "service", "data", "wait"),
    [
        pytest.param(FAN, "turn_on", {}, 3, id="fan just started"),
        pytest.param(
            FAN, "set_direction", {"direction": "reverse"}, 25, id="direction"
        ),
    ],
)
@pytest.mark.usefixtures("setup_by_power")
async def test_presses_wait_after_the_switching(
    hass: HomeAssistant,
    clock: FakeClock,
    transmitter: Transmitter,
    set_transmitter: Callable[[bool], Awaitable[None]],
    entity_id: str,
    service: str,
    data: dict[str, Any],
    wait: int,
) -> None:
    """Test that the fan gets the time it takes before a press."""
    await call(hass, entity_id, service, **data)
    done = clock.now
    await set_transmitter(True)

    await call(hass, FAN, "set_percentage", percentage=50)

    assert transmitter.presses[0][0] - done == pytest.approx(wait)


@pytest.mark.usefixtures("setup_by_power")
async def test_switch_that_stops_reporting(hass: HomeAssistant) -> None:
    """Test the error for a switch that never comes back on."""

    async def nothing(service: ServiceCall) -> None:
        """Do nothing."""

    hass.services.async_register("switch", "turn_on", nothing)

    with pytest.raises(HomeAssistantError, match="did not report"):
        await call(hass, FAN, "turn_on")

    assert_states(hass, STATE_OFF, STATE_OFF)


@pytest.mark.usefixtures("setup_by_power")
async def test_transmitter_that_no_longer_exists(
    hass: HomeAssistant, power: Power
) -> None:
    """Test that a wrong setting doesn't switch the power."""
    hass.states.async_remove(TRANSMITTER)
    await hass.async_block_till_done()

    assert_states(hass, STATE_UNAVAILABLE, STATE_UNAVAILABLE)
    await call(hass, LIGHT, "turn_on")
    assert power.steps == []


@pytest.mark.parametrize(
    ("changes", "back", "fan_state", "light_state", "restored"),
    [
        # Between two bursts, the power was never cut
        pytest.param(8, "on", STATE_ON, STATE_ON, [], id="with the power on"),
        # In the middle of one, it may come back off
        pytest.param(3, "off", STATE_OFF, STATE_ON, ["on"], id="with the power off"),
    ],
)
@pytest.mark.usefixtures("setup_by_power")
async def test_switch_that_drops_out(
    hass: HomeAssistant,
    power: Power,
    changes: int,
    back: str,
    fan_state: str,
    light_state: str,
    restored: list[str],
) -> None:
    """Test a switch that is unavailable for a moment."""

    def drop_out() -> None:
        hass.states.async_set(SWITCH, STATE_UNAVAILABLE)
        hass.loop.call_soon(hass.states.async_set, SWITCH, back)

    async def later() -> None:
        hass.loop.call_soon(drop_out)

    power.after[changes] = later

    with pytest.raises(HomeAssistantError, match="was interrupted"):
        await call(hass, FAN, "turn_on")

    assert [state for state, _ in power.steps[changes:]] == restored
    assert_states(hass, fan_state, light_state)


@pytest.mark.usefixtures("setup_by_power")
async def test_switch_that_drops_out_unnoticed(
    hass: HomeAssistant, power: Power
) -> None:
    """Test that coming back as it was isn't someone switching the power."""

    def blink() -> None:
        hass.states.async_set(SWITCH, STATE_UNAVAILABLE)
        hass.states.async_set(SWITCH, "on")

    async def later() -> None:
        hass.loop.call_soon(blink)

    power.after[8] = later

    await call(hass, FAN, "turn_on")

    assert power.steps == reset_and(2)
    assert_states(hass, STATE_ON, STATE_OFF)


@pytest.mark.usefixtures("setup_by_power")
async def test_nothing_to_change(hass: HomeAssistant, power: Power) -> None:
    """Test that the power is only cut for a change."""
    await call(hass, FAN, "turn_off")
    await call(hass, TIMER, "select_option", option="off")
    await call(hass, LIGHT, "turn_off")
    assert power.steps == []

    await call(hass, LIGHT, "turn_on")
    power.clear()
    await call(hass, LIGHT, "turn_on")
    await call(hass, FAN, "turn_off")
    assert power.steps == []

    await call(hass, FAN, "turn_on")
    power.clear()
    await call(hass, FAN, "turn_on", percentage=100)
    await call(hass, FAN, "set_direction", direction="forward")
    await call(hass, LIGHT, "turn_on")
    assert power.steps == []


async def test_unload_leaves_the_power_off_if_that_was_asked(
    hass: HomeAssistant, power: Power, setup_by_power: Any
) -> None:
    """Test that an abandoned switching off isn't undone."""
    await call(hass, LIGHT, "turn_on")
    power.clear()

    async def unload() -> None:
        assert await hass.config_entries.async_unload(setup_by_power.entry_id)

    # So that the unload is done before the switch reports
    power.lag = 3
    power.after[1] = unload

    with pytest.raises(HomeAssistantError, match="was interrupted"):
        await call(hass, LIGHT, "turn_off")

    assert [state for state, _ in power.steps] == ["off"]


@pytest.mark.usefixtures("setup_by_power")
async def test_bursts_wait_for_the_power_to_be_back(
    hass: HomeAssistant, power: Power
) -> None:
    """Test a switch that is slow to report the power after the reset."""
    power.lag = 10

    await call(hass, FAN, "turn_on")

    assert power.steps[2][1] > 1.5
