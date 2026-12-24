"""Test the fan and the light."""

import asyncio
from collections.abc import Callable
import itertools
from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)
from pytest_homeassistant.components.radio_frequency.common import (
    MockRadioFrequencyEntity,
)

from custom_components.arno_ultimate.command import ArnoUltimateCommand
from custom_components.arno_ultimate.models import ArnoUltimateButton as Button
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, ServiceCall, State
from homeassistant.exceptions import HomeAssistantError

from .conftest import FAN, LIGHT, SWITCH, TIMER, FakeClock, Transmitter

pytestmark = pytest.mark.usefixtures("init_radio_frequency")


async def call(hass: HomeAssistant, entity_id: str, service: str, **data: Any) -> None:
    """Call a service of the fan or the light."""
    await hass.services.async_call(
        entity_id.partition(".")[0],
        service,
        {"entity_id": entity_id, **data},
        blocking=True,
    )


def attributes(hass: HomeAssistant) -> dict[str, Any]:
    """Return the attributes of the fan."""
    state = hass.states.get(FAN)
    assert state is not None
    return dict(state.attributes)


def assert_states(hass: HomeAssistant, fan: str, light: str) -> None:
    """Assert the state of the fan and the light."""
    fan_state = hass.states.get(FAN)
    light_state = hass.states.get(LIGHT)
    assert fan_state is not None
    assert light_state is not None
    assert (fan_state.state, light_state.state) == (fan, light)


async def test_light(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
) -> None:
    """Test that the light is toggled only when needed."""
    await setup_integration()
    assert_states(hass, STATE_OFF, STATE_OFF)

    await call(hass, LIGHT, "turn_on")
    await call(hass, LIGHT, "turn_on")
    assert_states(hass, STATE_OFF, STATE_ON)
    assert transmitter.buttons == [Button.LIGHT]

    await call(hass, LIGHT, "turn_off")
    await call(hass, LIGHT, "turn_off")
    assert_states(hass, STATE_OFF, STATE_OFF)
    assert transmitter.buttons == [Button.LIGHT, Button.LIGHT]
    # A second between presses
    assert transmitter.presses[1][0] - transmitter.presses[0][0] == 1


@pytest.mark.parametrize(
    ("percentage", "level", "expected"),
    [
        pytest.param(1, 1, 16, id="lowest"),
        pytest.param(17, 1, 16, id="slider_step_1"),
        pytest.param(33, 2, 33, id="slider_step_2"),
        pytest.param(34, 3, 50, id="just_over_a_step"),
        pytest.param(35, 3, 50, id="rounds_up"),
        pytest.param(50, 3, 50, id="half"),
        pytest.param(67, 4, 66, id="slider_step_4"),
        pytest.param(83, 5, 83, id="slider_step_5"),
        pytest.param(100, 6, 100, id="full"),
    ],
)
async def test_set_percentage(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    percentage: int,
    level: int,
    expected: int,
) -> None:
    """Test that the speed is reached in steps, from full speed."""
    await setup_integration()

    await call(hass, FAN, "set_percentage", percentage=percentage)

    assert transmitter.buttons == [Button.POWER] + [Button.DECREASE] * (6 - level)
    assert attributes(hass)["percentage"] == expected
    if level < 6:
        # Three seconds after turning the fan on, then one between steps
        times = [time for time, _ in transmitter.presses]
        assert times[1] - times[0] == 3
        assert {b - a for a, b in itertools.pairwise(times[1:])} <= {1}


async def test_speed_steps(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
) -> None:
    """Test increase and decrease, and that the speed is kept while off."""
    await setup_integration()
    await call(hass, FAN, "turn_on", percentage=50)
    transmitter.clear()

    await call(hass, FAN, "increase_speed")
    await call(hass, FAN, "decrease_speed")
    await call(hass, FAN, "decrease_speed")
    assert transmitter.buttons == [Button.INCREASE, Button.DECREASE, Button.DECREASE]
    assert attributes(hass)["percentage"] == 33

    await call(hass, FAN, "turn_off")
    assert attributes(hass)["percentage"] == 33
    transmitter.clear()
    await call(hass, FAN, "turn_on")
    assert transmitter.buttons == [Button.POWER]


async def test_zero_percentage_turns_off(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
) -> None:
    """Test that zero percent turns the fan off."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    transmitter.clear()

    await call(hass, FAN, "set_percentage", percentage=0)
    await call(hass, FAN, "turn_on", percentage=0)

    assert transmitter.buttons == [Button.POWER]
    assert_states(hass, STATE_OFF, STATE_OFF)


async def test_waits_after_turning_off(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
) -> None:
    """Test that only turning the fan on waits for it to stop."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    off_at = transmitter.presses[-1][0]

    clock.now = off_at + 10
    await call(hass, LIGHT, "turn_on")
    assert transmitter.presses[-1][0] == off_at + 10

    await call(hass, FAN, "turn_on")
    assert transmitter.presses[-1][0] == off_at + 25
    # A fan that had stopped only needs the usual 3 seconds
    await call(hass, LIGHT, "turn_off")
    assert transmitter.presses[-1][0] == off_at + 28


@pytest.mark.parametrize(
    ("entity_id", "service", "data"),
    [
        pytest.param(FAN, "turn_on", {}, id="turn_on"),
        pytest.param(FAN, "increase_speed", {}, id="speed"),
        pytest.param(FAN, "set_direction", {"direction": "reverse"}, id="direction"),
        pytest.param(FAN, "set_preset_mode", {"preset_mode": "sleep"}, id="sleep"),
        pytest.param(TIMER, "select_option", {"option": "2h"}, id="timer"),
    ],
)
async def test_light_goes_ahead_of_a_waiting_fan(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    entity_id: str,
    service: str,
    data: dict[str, Any],
) -> None:
    """Test that the light doesn't queue behind a command waiting for the fan."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    off_at = transmitter.presses[-1][0]
    clock.now = off_at + 10
    transmitter.clear()
    asked: list[bool] = []

    async def ask_for_light(delay: float) -> None:
        if not asked:
            asked.append(True)
            async with asyncio.timeout(1):
                await call(hass, LIGHT, "turn_on")
        await clock.sleep(delay)

    monkeypatch.setattr(
        "custom_components.arno_ultimate.controller._sleep", ask_for_light
    )
    await call(hass, entity_id, service, **data)

    assert transmitter.presses[:2] == [
        (off_at + 10, Button.LIGHT),
        (off_at + 25, Button.POWER),
    ]


async def test_light_goes_ahead_when_a_press_slips_into_the_wait(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test a fan asked for in time, whose press can only go out too late."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    off_at = transmitter.presses[-1][0]
    clock.now = off_at + 7.5
    await call(hass, LIGHT, "turn_on")
    clock.now = off_at + 7.6
    transmitter.clear()
    asked: list[bool] = []

    async def ask_for_light(delay: float) -> None:
        if not asked:
            asked.append(True)
            async with asyncio.timeout(1):
                await call(hass, LIGHT, "turn_off")
        await clock.sleep(delay)

    monkeypatch.setattr(
        "custom_components.arno_ultimate.controller._sleep", ask_for_light
    )
    await call(hass, FAN, "turn_on")

    assert transmitter.presses == [
        (off_at + 8.5, Button.LIGHT),
        (off_at + 25, Button.POWER),
    ]


async def test_fan_commands_keep_their_order(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that turning off isn't lost while turning on waits."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    off_at = transmitter.presses[-1][0]
    clock.now = off_at + 10
    transmitter.clear()
    turned_off: list[asyncio.Task[None]] = []

    async def ask_to_turn_off(delay: float) -> None:
        if not turned_off:
            turned_off.append(hass.async_create_task(call(hass, FAN, "turn_off")))
        await clock.sleep(delay)

    monkeypatch.setattr(
        "custom_components.arno_ultimate.controller._sleep", ask_to_turn_off
    )
    await call(hass, FAN, "turn_on")
    await turned_off[0]

    assert transmitter.presses == [
        (off_at + 25, Button.POWER),
        (off_at + 28, Button.POWER),
    ]
    assert_states(hass, STATE_OFF, STATE_OFF)


async def test_light_is_free_once_a_restarted_fan_is_off_again(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
) -> None:
    """Test that turning off ends the wait for a fan to run."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    clock.now += 5
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    off_at = transmitter.presses[-1][0]

    await call(hass, LIGHT, "turn_on")

    assert transmitter.presses[-1] == (off_at + 1, Button.LIGHT)


async def test_power_cycle_ends_the_direction_wait(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
) -> None:
    """Test that a fan that lost power isn't inverting anymore."""
    await setup_integration()
    await call(hass, FAN, "set_direction", direction="reverse")
    hass.states.async_set(SWITCH, "off")
    hass.states.async_set(SWITCH, "on")
    await hass.async_block_till_done()
    powered_at = clock.now

    await call(hass, LIGHT, "turn_off")

    assert transmitter.presses[-1] == (powered_at + 1, Button.LIGHT)


async def test_power_cut_drops_queued_commands(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    switch_calls: list[ServiceCall],
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that a command queued behind a waiting one doesn't restore power."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    clock.now += 9
    transmitter.clear()
    switch_calls.clear()
    queued: list[asyncio.Task[None]] = []

    async def queue_then_cut(delay: float) -> None:
        if not queued:
            queued.append(hass.async_create_task(call(hass, FAN, "turn_on")))
            for _ in range(10):
                await asyncio.sleep(0)
            hass.states.async_set(SWITCH, "off")
        await clock.sleep(delay)

    monkeypatch.setattr(
        "custom_components.arno_ultimate.controller._sleep", queue_then_cut
    )
    await call(hass, FAN, "turn_on")
    await queued[0]

    assert transmitter.buttons == []
    assert switch_calls == []
    assert_states(hass, STATE_OFF, STATE_OFF)


async def test_power_cut_drops_a_queued_light(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    switch_calls: list[ServiceCall],
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that a light asked for before a power cut doesn't restore power."""
    await setup_integration()
    await call(hass, FAN, "set_direction", direction="reverse")
    switch_calls.clear()
    queued: list[asyncio.Task[None]] = []

    async def queue_then_cut(delay: float) -> None:
        if not queued:
            queued.append(hass.async_create_task(call(hass, LIGHT, "turn_on")))
            for _ in range(10):
                await asyncio.sleep(0)
            hass.states.async_set(SWITCH, "off")
        await clock.sleep(delay)

    monkeypatch.setattr(
        "custom_components.arno_ultimate.controller._sleep", queue_then_cut
    )
    await call(hass, FAN, "decrease_speed")
    await queued[0]

    assert switch_calls == []
    assert_states(hass, STATE_OFF, STATE_OFF)


@pytest.mark.parametrize(
    ("entity_id", "service", "data", "button", "delay"),
    [
        pytest.param(LIGHT, "turn_on", {}, Button.LIGHT, 10, id="light"),
        pytest.param(FAN, "decrease_speed", {}, Button.DECREASE, 10, id="speed"),
        pytest.param(
            FAN,
            "set_direction",
            {"direction": "reverse"},
            Button.DIRECTION,
            10,
            id="direction",
        ),
        pytest.param(FAN, "turn_off", {}, Button.POWER, 3, id="off_again"),
    ],
)
async def test_fan_turned_on_while_slowing_down(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
    entity_id: str,
    service: str,
    data: dict[str, Any],
    button: Button,
    delay: int,
) -> None:
    """Test that a fan turned on as it slows down only takes power for a while."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    clock.now += 5
    await call(hass, FAN, "turn_on")
    restarted_at = transmitter.presses[-1][0]

    await call(hass, entity_id, service, **data)

    assert transmitter.presses[-1] == (restarted_at + delay, button)


async def test_direction_while_slowing_down(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
) -> None:
    """Test that a direction change starts the fan and waits for it to run."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    clock.now += 5
    transmitter.clear()

    await call(hass, FAN, "set_direction", direction="reverse")

    (power_at, _), (direction_at, _) = transmitter.presses
    assert transmitter.buttons == [Button.POWER, Button.DIRECTION]
    assert direction_at - power_at == 10


async def test_toggles_are_offered(
    hass: HomeAssistant, setup_integration: Callable[[], Any]
) -> None:
    """Test that the frontend shows a toggle, not separate on and off buttons."""
    await setup_integration()

    for entity_id in (FAN, LIGHT):
        state = hass.states.get(entity_id)
        assert state is not None
        assert "assumed_state" not in state.attributes


async def test_direction(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
) -> None:
    """Test that the direction turns the fan on and then blocks commands."""
    await setup_integration()

    await call(hass, FAN, "set_direction", direction="reverse")
    assert transmitter.buttons == [Button.POWER, Button.DIRECTION]
    assert attributes(hass)["direction"] == "reverse"
    reversed_at = transmitter.presses[-1][0]

    await call(hass, FAN, "set_direction", direction="reverse")
    await call(hass, LIGHT, "turn_on")
    assert transmitter.buttons[2:] == [Button.LIGHT]
    assert transmitter.presses[-1][0] == reversed_at + 25


async def test_powering_up(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    switch_calls: list[ServiceCall],
) -> None:
    """Test that turning the fan on powers it and turns the light off."""
    await setup_integration()

    await call(hass, FAN, "turn_on")

    assert len(switch_calls) == 1
    assert switch_calls[0].data == {"entity_id": SWITCH}
    assert transmitter.buttons == [Button.LIGHT, Button.POWER]
    # A second for the fan to take presses after it gets power
    assert transmitter.presses[0][0] == 1001
    assert_states(hass, STATE_ON, STATE_OFF)


async def test_light_powers_up(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    switch_calls: list[ServiceCall],
) -> None:
    """Test that the light only needs power, and that the fan leaves it on."""
    await setup_integration()

    await call(hass, LIGHT, "turn_on")
    assert len(switch_calls) == 1
    assert transmitter.buttons == []
    assert_states(hass, STATE_OFF, STATE_ON)

    await call(hass, FAN, "turn_on")
    assert transmitter.buttons == [Button.POWER]
    assert_states(hass, STATE_ON, STATE_ON)


async def test_nothing_is_sent_while_unpowered(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    switch_calls: list[ServiceCall],
) -> None:
    """Test that turning off an unpowered fan does nothing."""
    await setup_integration()

    await call(hass, FAN, "turn_off")
    await call(hass, LIGHT, "turn_off")

    assert switch_calls == []
    assert transmitter.buttons == []


async def test_power_cut_resets_the_state(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
) -> None:
    """Test that cutting power resets the fan, and restoring it lights it."""
    await setup_integration()
    await call(hass, FAN, "set_direction", direction="reverse")
    await call(hass, FAN, "set_percentage", percentage=50)

    hass.states.async_set(SWITCH, "off")
    await hass.async_block_till_done()
    assert_states(hass, STATE_OFF, STATE_OFF)
    assert attributes(hass)["percentage"] == 100
    assert attributes(hass)["direction"] == "forward"

    hass.states.async_set(SWITCH, "on")
    await hass.async_block_till_done()
    assert_states(hass, STATE_OFF, STATE_ON)


async def test_brief_unavailability_keeps_the_state(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that only a longer unavailability counts as a power cut."""
    await setup_integration()
    await call(hass, FAN, "turn_on")

    hass.states.async_set(SWITCH, STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    assert_states(hass, STATE_UNAVAILABLE, STATE_UNAVAILABLE)

    hass.states.async_set(SWITCH, "on")
    await hass.async_block_till_done()
    freezer.tick(4)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert_states(hass, STATE_ON, STATE_OFF)

    hass.states.async_set(SWITCH, STATE_UNAVAILABLE)
    freezer.tick(4)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    hass.states.async_set(SWITCH, "on")
    await hass.async_block_till_done()
    assert_states(hass, STATE_OFF, STATE_ON)


async def test_unavailable_at_startup_keeps_the_state(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test that a switch that isn't connected yet doesn't reset the fan."""
    mock_restore_cache_with_extra_data(
        hass,
        (
            (
                State(FAN, STATE_ON),
                {"is_on": True, "level": 3, "direction": "reverse"},
            ),
        ),
    )
    hass.states.async_remove(SWITCH)
    await setup_integration()

    hass.states.async_set(SWITCH, STATE_UNAVAILABLE)
    freezer.tick(4)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    hass.states.async_set(SWITCH, "on")
    await hass.async_block_till_done()

    assert_states(hass, STATE_ON, STATE_OFF)
    assert attributes(hass)["percentage"] == 50


async def test_power_switch_that_stays_off(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test the error when the power switch doesn't turn on."""
    monkeypatch.setattr(
        "custom_components.arno_ultimate.controller.POWER_TIMEOUT", 0.01
    )
    await setup_integration()

    async def stay_off(service: ServiceCall) -> None:
        """Do nothing."""

    hass.services.async_register("switch", "turn_on", stay_off)

    with pytest.raises(HomeAssistantError, match="did not turn on"):
        await call(hass, FAN, "turn_on")
    assert transmitter.buttons == []


async def test_transmitter_unavailable(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    rf_entity: MockRadioFrequencyEntity,
) -> None:
    """Test that the fan and light follow the transmitter."""
    await setup_integration()

    rf_entity._attr_available = False
    rf_entity.async_write_ha_state()
    await hass.async_block_till_done()
    assert_states(hass, STATE_UNAVAILABLE, STATE_UNAVAILABLE)

    rf_entity._attr_available = True
    rf_entity.async_write_ha_state()
    await hass.async_block_till_done()
    assert_states(hass, STATE_OFF, STATE_OFF)


@pytest.mark.parametrize(
    ("switch_state", "fan_state", "light_state", "percentage"),
    [
        pytest.param("on", STATE_ON, STATE_ON, 50, id="powered"),
        pytest.param("off", STATE_OFF, STATE_OFF, 100, id="unpowered"),
    ],
)
async def test_restore(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    switch_state: str,
    fan_state: str,
    light_state: str,
    percentage: int,
) -> None:
    """Test that the state is restored unless the power was cut."""
    mock_restore_cache_with_extra_data(
        hass,
        (
            (
                State(FAN, STATE_UNAVAILABLE),
                {"is_on": True, "level": 3, "direction": "reverse"},
            ),
            (State(LIGHT, STATE_UNAVAILABLE), {"is_on": True}),
        ),
    )
    hass.states.async_set(SWITCH, switch_state)

    await setup_integration()

    assert_states(hass, fan_state, light_state)
    assert attributes(hass)["percentage"] == percentage


@pytest.mark.parametrize("button", [Button.POWER, Button.DECREASE])
async def test_power_cut_while_sending(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    rf_entity: MockRadioFrequencyEntity,
    button: Button,
) -> None:
    """Test that a press sent as the power goes doesn't count."""
    await setup_integration()
    send = rf_entity.async_send_command

    async def send_and_cut_power(command: ArnoUltimateCommand) -> None:
        await send(command)
        if command.button is button:
            hass.states.async_set(SWITCH, "off")

    rf_entity.async_send_command = send_and_cut_power  # type: ignore[method-assign]
    await call(hass, FAN, "turn_on", percentage=50)

    assert_states(hass, STATE_OFF, STATE_OFF)
    assert attributes(hass)["percentage"] == 100
    assert transmitter.buttons[-1] == button


async def test_concurrent_calls_toggle_once(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    rf_entity: MockRadioFrequencyEntity,
) -> None:
    """Test that two calls at once don't toggle the light back."""
    await setup_integration()
    send = rf_entity.async_send_command

    async def send_slowly(command: ArnoUltimateCommand) -> None:
        await asyncio.sleep(0)
        await send(command)

    rf_entity.async_send_command = send_slowly  # type: ignore[method-assign]
    await asyncio.gather(call(hass, LIGHT, "turn_on"), call(hass, LIGHT, "turn_on"))

    assert transmitter.buttons == [Button.LIGHT]
    assert_states(hass, STATE_OFF, STATE_ON)


@pytest.mark.parametrize(
    ("entity_id", "service", "data"),
    [
        pytest.param(FAN, "turn_on", {}, id="turn_on"),
        pytest.param(FAN, "increase_speed", {}, id="speed"),
        pytest.param(FAN, "set_direction", {"direction": "reverse"}, id="direction"),
        pytest.param(FAN, "set_preset_mode", {"preset_mode": "sleep"}, id="sleep"),
        pytest.param(TIMER, "select_option", {"option": "2h"}, id="timer"),
    ],
)
async def test_power_cut_while_waiting(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    switch_calls: list[ServiceCall],
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    entity_id: str,
    service: str,
    data: dict[str, Any],
) -> None:
    """Test that a waiting command doesn't undo a power cut."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    clock.now += 9
    transmitter.clear()
    switch_calls.clear()

    async def cut_power(delay: float) -> None:
        hass.states.async_set(SWITCH, "off")
        await clock.sleep(delay)

    monkeypatch.setattr("custom_components.arno_ultimate.controller._sleep", cut_power)
    await call(hass, entity_id, service, **data)

    assert transmitter.buttons == []
    assert switch_calls == []
    assert_states(hass, STATE_OFF, STATE_OFF)


async def test_power_cut_ends_the_wait(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
) -> None:
    """Test that a fan that got power again only needs a second."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    clock.now += 9
    hass.states.async_set(SWITCH, "off")
    hass.states.async_set(SWITCH, "on")
    await hass.async_block_till_done()
    transmitter.clear()
    powered_at = clock.now

    await call(hass, FAN, "turn_on")

    assert transmitter.presses == [(powered_at + 1, Button.POWER)]


async def test_unload_drops_a_waiting_command(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that nothing is sent once the entry is unloaded."""
    entry = await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    clock.now += 9
    transmitter.clear()

    async def unload(delay: float) -> None:
        await hass.config_entries.async_unload(entry.entry_id)
        await clock.sleep(delay)

    monkeypatch.setattr("custom_components.arno_ultimate.controller._sleep", unload)
    await call(hass, FAN, "turn_on")

    assert transmitter.buttons == []


async def test_unload_stops_the_speed_steps(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that unloading ends a change of speed."""
    entry = await setup_integration()
    await call(hass, FAN, "turn_on")
    transmitter.clear()

    async def unload(delay: float) -> None:
        await hass.config_entries.async_unload(entry.entry_id)
        await clock.sleep(delay)

    monkeypatch.setattr("custom_components.arno_ultimate.controller._sleep", unload)
    await call(hass, FAN, "set_percentage", percentage=16)

    assert transmitter.buttons == []


async def test_quick_speed_steps_add_up(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
) -> None:
    """Test that a step asked for while another is pending isn't lost."""
    await setup_integration()
    await call(hass, FAN, "turn_on", percentage=50)
    transmitter.clear()

    await asyncio.gather(
        call(hass, FAN, "increase_speed"), call(hass, FAN, "increase_speed")
    )

    assert transmitter.buttons == [Button.INCREASE, Button.INCREASE]
    assert attributes(hass)["percentage"] == 83


@pytest.mark.parametrize(
    ("service", "step", "state", "percentage"),
    [
        pytest.param("increase_speed", 20, STATE_ON, 83, id="up"),
        pytest.param("decrease_speed", 20, STATE_ON, 33, id="down"),
        pytest.param("decrease_speed", 100, STATE_OFF, 50, id="to_off"),
    ],
)
async def test_speed_steps_by_percentage(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    service: str,
    step: int,
    state: str,
    percentage: int,
) -> None:
    """Test a step of a chosen size."""
    await setup_integration()
    await call(hass, FAN, "turn_on", percentage=50)

    await call(hass, FAN, service, percentage_step=step)

    assert_states(hass, state, STATE_OFF)
    assert attributes(hass)["percentage"] == percentage


async def test_power_cycle_ends_a_wait(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that a waiting command doesn't sit out a wait that no longer holds."""
    await setup_integration()
    await call(hass, FAN, "turn_on")
    await call(hass, FAN, "turn_off")
    clock.now += 9
    transmitter.clear()
    started = clock.now
    cycled: list[bool] = []

    async def cycle_power(delay: float) -> None:
        await clock.sleep(delay)
        if not cycled:
            cycled.append(True)
            hass.states.async_set(SWITCH, "off")
            hass.states.async_set(SWITCH, "on")

    monkeypatch.setattr(
        "custom_components.arno_ultimate.controller._sleep", cycle_power
    )
    await call(hass, FAN, "turn_on")

    # A step of the wait, then the second the fan needs after power-up
    assert transmitter.presses == [(started + 2, Button.POWER)]
