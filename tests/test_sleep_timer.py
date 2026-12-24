"""Test the sleep mode and the timer."""

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.arno_ultimate.command import ArnoUltimateButton as Button
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant, State
from homeassistant.util import dt as dt_util

from .conftest import FAN, LIGHT, SWITCH, TIMER, FakeClock, Transmitter
from .test_entities import assert_states, attributes, call

pytestmark = pytest.mark.usefixtures("init_radio_frequency")


async def select(hass: HomeAssistant, option: str) -> None:
    """Set the timer."""
    await call(hass, TIMER, "select_option", option=option)


def timer(hass: HomeAssistant) -> str:
    """Return what the timer is set to."""
    state = hass.states.get(TIMER)
    assert state is not None
    return state.state


async def pass_time(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: timedelta
) -> None:
    """Move the wall clock forward."""
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_sleep(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
) -> None:
    """Test that sleep turns the fan on, and that choosing it again presses again."""
    await setup_integration()

    await call(hass, FAN, "set_preset_mode", preset_mode="sleep")
    await call(hass, FAN, "set_preset_mode", preset_mode="sleep")
    await call(hass, FAN, "turn_on")

    assert transmitter.buttons == [Button.POWER, Button.SLEEP, Button.SLEEP]
    # A fan running forward has no direction to turn, so nothing is held up
    assert transmitter.presses[2][0] - transmitter.presses[1][0] == 1
    assert_states(hass, STATE_ON, STATE_OFF)
    assert attributes(hass)["preset_mode"] == "sleep"
    # The fan sets its own speed
    assert attributes(hass)["percentage"] is None


@pytest.mark.parametrize(
    ("service", "data", "steps", "percentage"),
    [
        pytest.param("set_percentage", {"percentage": 100}, 6, 100, id="max"),
        pytest.param("set_percentage", {"percentage": 66}, 4, 66, id="set"),
        pytest.param("turn_on", {"percentage": 16}, 1, 16, id="turn_on"),
        pytest.param("increase_speed", {}, 1, 16, id="step"),
    ],
)
async def test_a_speed_ends_sleep(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    service: str,
    data: dict[str, Any],
    steps: int,
    percentage: int,
) -> None:
    """Test that the speeds are counted up from the sleep mode, which is below them."""
    await setup_integration()
    await call(hass, FAN, "turn_on", preset_mode="sleep")
    transmitter.clear()

    await call(hass, FAN, service, **data)

    assert transmitter.buttons == [Button.INCREASE] * steps
    assert attributes(hass)["preset_mode"] is None
    assert attributes(hass)["percentage"] == percentage


async def test_sleep_outlives_turning_off(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
) -> None:
    """Test that the fan comes back on in the sleep mode."""
    await setup_integration()
    await call(hass, FAN, "turn_on", preset_mode="sleep")

    # Nothing is below the sleep mode but off
    await call(hass, FAN, "decrease_speed")
    assert_states(hass, STATE_OFF, STATE_OFF)
    await call(hass, FAN, "turn_on")

    assert_states(hass, STATE_ON, STATE_OFF)
    assert attributes(hass)["preset_mode"] == "sleep"
    assert transmitter.buttons == [
        Button.POWER,
        Button.SLEEP,
        Button.POWER,
        Button.POWER,
    ]


async def test_direction_ends_sleep(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
) -> None:
    """Test that changing the direction leaves the fan at the first speed."""
    await setup_integration()
    await call(hass, FAN, "turn_on", preset_mode="sleep")
    transmitter.clear()

    await call(hass, FAN, "set_direction", direction="forward")
    await call(hass, FAN, "set_direction", direction="reverse")

    assert transmitter.buttons == [Button.DIRECTION]
    assert attributes(hass)["preset_mode"] is None
    assert attributes(hass)["percentage"] == 16


async def test_sleep_while_exhausting(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
) -> None:
    """Test that sleep turns an exhausting fan forward, which takes a while."""
    await setup_integration()
    await call(hass, FAN, "set_direction", direction="reverse")
    transmitter.clear()

    await call(hass, FAN, "set_preset_mode", preset_mode="sleep")

    assert transmitter.buttons == [Button.SLEEP]
    assert attributes(hass)["direction"] == "forward"
    assert attributes(hass)["preset_mode"] == "sleep"
    slept_at = transmitter.presses[-1][0]

    await call(hass, FAN, "increase_speed")

    assert transmitter.presses[-1] == (slept_at + 25, Button.INCREASE)


async def test_timer(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
) -> None:
    """Test that the timer button is pressed until the chosen time."""
    await setup_integration()
    assert timer(hass) == "off"

    await select(hass, "6h")
    assert transmitter.buttons == [Button.POWER] + [Button.TIMER] * 3
    assert timer(hass) == "6h"
    assert_states(hass, STATE_ON, STATE_OFF)

    transmitter.clear()
    await select(hass, "6h")
    assert transmitter.buttons == []

    # Around through off
    await select(hass, "2h")
    assert transmitter.buttons == [Button.TIMER] * 3

    transmitter.clear()
    await select(hass, "off")
    assert transmitter.buttons == [Button.TIMER] * 4
    assert timer(hass) == "off"


async def test_timer_off_leaves_a_stopped_fan(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
) -> None:
    """Test that choosing off doesn't turn the fan on."""
    await setup_integration()

    await select(hass, "off")

    assert transmitter.buttons == []
    assert_states(hass, STATE_OFF, STATE_OFF)


async def test_timer_off_doesnt_wait_for_a_coasting_fan(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
) -> None:
    """Test that there is nothing to wait for when dropping the timer."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    clock.now += 10
    asked_at = clock.now
    transmitter.clear()

    await select(hass, "off")

    assert transmitter.buttons == []
    assert clock.now == asked_at


async def test_timer_runs_out(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that the fan is taken as off when the time is over."""
    await setup_integration()
    await call(hass, LIGHT, "turn_on")
    await call(hass, FAN, "set_preset_mode", preset_mode="sleep")
    await select(hass, "2h")
    transmitter.clear()

    await pass_time(hass, freezer, timedelta(hours=1, minutes=59))
    assert_states(hass, STATE_ON, STATE_ON)

    await pass_time(hass, freezer, timedelta(minutes=1))
    assert_states(hass, STATE_OFF, STATE_ON)
    assert timer(hass) == "off"
    assert attributes(hass)["preset_mode"] == "sleep"
    assert transmitter.buttons == []


async def test_turning_off_drops_the_timer(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that a timer doesn't outlive the fan being turned off."""
    await setup_integration()
    await select(hass, "2h")

    await call(hass, FAN, "turn_off")
    assert timer(hass) == "off"
    await call(hass, FAN, "turn_on")
    await pass_time(hass, freezer, timedelta(hours=3))

    assert_states(hass, STATE_ON, STATE_OFF)


async def test_power_cut_drops_the_timer(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
) -> None:
    """Test that the timer goes with the power."""
    await setup_integration()
    await call(hass, FAN, "turn_on", preset_mode="sleep")
    await select(hass, "4h")

    hass.states.async_set(SWITCH, "off")
    await hass.async_block_till_done()

    assert timer(hass) == "off"
    assert attributes(hass)["preset_mode"] is None


@pytest.mark.parametrize(
    ("ends_in", "fan", "option"),
    [
        pytest.param(timedelta(hours=1), STATE_ON, "4h", id="running"),
        pytest.param(timedelta(hours=-1), STATE_OFF, "off", id="ran_out"),
    ],
)
async def test_restore_timer(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    freezer: FrozenDateTimeFactory,
    ends_in: timedelta,
    fan: str,
    option: str,
) -> None:
    """Test that a timer keeps counting while Home Assistant restarts."""
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(FAN, STATE_ON),
                {
                    "is_on": True,
                    "level": 0,
                    "direction": "forward",
                    "timer_hours": 4,
                    "timer_ends": (dt_util.utcnow() + ends_in).isoformat(),
                },
            )
        ],
    )

    await setup_integration()

    assert_states(hass, fan, STATE_OFF)
    assert timer(hass) == option
    assert attributes(hass)["preset_mode"] == "sleep"

    await pass_time(hass, freezer, timedelta(hours=1))
    assert_states(hass, STATE_OFF, STATE_OFF)
    assert timer(hass) == "off"


async def test_timer_that_ran_out_during_a_restart_leaves_the_fan_coasting(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that a fan the timer just stopped isn't turned on too soon."""
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(FAN, STATE_ON),
                {
                    "is_on": True,
                    "level": 3,
                    "direction": "forward",
                    "timer_hours": 2,
                    "timer_ends": (
                        dt_util.utcnow() - timedelta(seconds=12)
                    ).isoformat(),
                },
            )
        ],
    )
    await setup_integration()
    restored_at = clock.now

    await call(hass, FAN, "turn_on")

    assert transmitter.presses == [(restored_at + 13, Button.POWER)]
