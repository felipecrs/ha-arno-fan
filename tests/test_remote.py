"""Test following the physical remote through a receiver."""

from collections.abc import Callable
from typing import Any

import pytest
from pytest_homeassistant.components.radio_frequency.common import (
    MockRadioFrequencyEntity,
    MockRadioFrequencyReceiverEntity,
)

from custom_components.arno_fan.command import ArnoFanCommand
from custom_components.arno_fan.models import ArnoFanButton as Button
from homeassistant.components.radio_frequency import RadioFrequencyReceivedSignal
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.event import async_track_state_change_event

from .conftest import FAN, LIGHT, REMOTE, SWITCH, TIMER, FakeClock, Transmitter, signal
from .test_entities import call

pytestmark = pytest.mark.usefixtures("init_radio_frequency", "with_receiver")


class Remote:
    """A remote whose presses the receiver hears."""

    def __init__(
        self, receiver: MockRadioFrequencyReceiverEntity, clock: FakeClock
    ) -> None:
        """Initialize the remote."""
        self._receiver = receiver
        self._clock = clock

    def wait(self, seconds: float) -> None:
        """Let time pass."""
        self._clock.now += seconds

    async def press(
        self, button: Button, *, after: float = 5, remote_id: int = 0xEF
    ) -> None:
        """Press a button some seconds after whatever happened last."""
        self.wait(after)
        self._receiver._handle_received_signal(signal(button, remote_id))
        await self._receiver.hass.async_block_till_done(wait_background_tasks=True)


@pytest.fixture
def remote(rf_receiver: MockRadioFrequencyReceiverEntity, clock: FakeClock) -> Remote:
    """Return the remote."""
    return Remote(rf_receiver, clock)


def state(hass: HomeAssistant, entity_id: str) -> Any:
    """Return a state."""
    current = hass.states.get(entity_id)
    assert current is not None
    return current


async def test_presses_update_the_state(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    remote: Remote,
) -> None:
    """Test that presses move the state without sending anything."""
    await setup_integration()
    assert state(hass, REMOTE).state == STATE_UNKNOWN

    await remote.press(Button.LIGHT)
    assert state(hass, LIGHT).state == STATE_ON
    assert state(hass, REMOTE).attributes["event_type"] == "light"

    # Speed and direction only change while the fan is on
    await remote.press(Button.DECREASE)
    await remote.press(Button.DIRECTION)
    assert state(hass, FAN).attributes["percentage"] == 100
    assert state(hass, FAN).attributes["direction"] == "forward"

    await remote.press(Button.POWER)
    await remote.press(Button.DECREASE)
    await remote.press(Button.DECREASE)
    await remote.press(Button.INCREASE)
    await remote.press(Button.INCREASE)
    await remote.press(Button.INCREASE)
    await remote.press(Button.DECREASE)
    await remote.press(Button.DIRECTION)
    fan = state(hass, FAN)
    assert fan.state == STATE_ON
    assert fan.attributes["percentage"] == 83
    assert fan.attributes["direction"] == "reverse"

    await remote.press(Button.DIRECTION)
    await remote.press(Button.POWER)
    assert state(hass, FAN).state == STATE_OFF
    assert state(hass, FAN).attributes["direction"] == "forward"
    assert transmitter.buttons == []


async def test_a_held_button_counts_once(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    remote: Remote,
) -> None:
    """Test that signals closer than a second are one press."""
    await setup_integration()

    await remote.press(Button.LIGHT)
    await remote.press(Button.LIGHT, after=0.5)
    await remote.press(Button.LIGHT, after=0.9)
    assert state(hass, LIGHT).state == STATE_ON

    await remote.press(Button.LIGHT, after=1.1)
    assert state(hass, LIGHT).state == STATE_OFF


async def test_a_press_delivered_frame_by_frame(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    rf_receiver: MockRadioFrequencyReceiverEntity,
) -> None:
    """Test a receiver that ends a signal at each sync mark.

    ESPHome does with an idle time shorter than the mark. A signal then holds a
    single frame, without the durations at its ends.
    """
    await setup_integration()
    timings = signal(Button.LIGHT).timings
    events = []
    async_track_state_change_event(hass, [REMOTE], events.append)

    for start in range(1, len(timings), 48):
        frame = RadioFrequencyReceivedSignal(timings=timings[start + 1 : start + 47])
        rf_receiver._handle_received_signal(frame)
    await hass.async_block_till_done()

    assert len(events) == 1
    assert state(hass, LIGHT).state == STATE_ON


async def test_own_presses_are_ignored(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    remote: Remote,
) -> None:
    """Test that hearing what was just sent changes nothing."""
    await setup_integration()
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": LIGHT}, blocking=True
    )

    await remote.press(Button.LIGHT, after=1)
    assert state(hass, LIGHT).state == STATE_ON
    assert state(hass, REMOTE).state == STATE_UNKNOWN

    await remote.press(Button.LIGHT)
    assert state(hass, LIGHT).state == STATE_OFF


async def test_waits_after_the_remote_turned_the_fan_off(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    remote: Remote,
    clock: FakeClock,
) -> None:
    """Test that only turning the fan on waits, as after our own press."""
    await setup_integration()
    await remote.press(Button.POWER)
    await remote.press(Button.POWER)
    off_at = clock.now

    clock.now = off_at + 9
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": LIGHT}, blocking=True
    )
    await hass.services.async_call("fan", "turn_on", {"entity_id": FAN}, blocking=True)

    assert transmitter.presses == [
        (off_at + 9, Button.LIGHT),
        (off_at + 25, Button.POWER),
    ]


async def test_a_press_during_a_wait_is_not_undone(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    remote: Remote,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that what the remote did while a command waited isn't toggled back."""
    await setup_integration()
    await remote.press(Button.POWER)
    await remote.press(Button.POWER)
    clock.now += 9

    pressed: list[Button] = []

    async def press_while_waiting(delay: float) -> None:
        if not pressed:
            pressed.append(Button.POWER)
            rf_receiver._handle_received_signal(signal(Button.POWER))
        await clock.sleep(delay)

    monkeypatch.setattr(
        "custom_components.arno_fan.controller._sleep", press_while_waiting
    )
    await hass.services.async_call("fan", "turn_on", {"entity_id": FAN}, blocking=True)

    assert state(hass, FAN).state == STATE_ON
    assert transmitter.buttons == []


async def test_remote_turns_on_a_slowing_fan(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    remote: Remote,
    clock: FakeClock,
) -> None:
    """Test that the light also waits when the remote starts a coasting fan."""
    await setup_integration()
    await remote.press(Button.POWER)
    await remote.press(Button.POWER)
    await remote.press(Button.POWER)
    restarted_at = clock.now

    await hass.services.async_call(
        "light", "turn_on", {"entity_id": LIGHT}, blocking=True
    )

    assert transmitter.presses == [(restarted_at + 10, Button.LIGHT)]


async def test_other_remotes_are_ignored(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    remote: Remote,
) -> None:
    """Test that another remote ID does nothing."""
    await setup_integration()

    await remote.press(Button.LIGHT, remote_id=0x12)

    assert state(hass, LIGHT).state == STATE_OFF
    assert state(hass, REMOTE).state == STATE_UNKNOWN


async def test_light_press_while_unpowered(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    switch_calls: list[ServiceCall],
    transmitter: Transmitter,
    remote: Remote,
) -> None:
    """Test that the light button turns the power on, which lights the fan."""
    await setup_integration()

    await remote.press(Button.LIGHT)

    assert [call.data for call in switch_calls] == [{"entity_id": SWITCH}]
    assert transmitter.buttons == []
    assert state(hass, LIGHT).state == STATE_ON
    assert state(hass, FAN).state == STATE_OFF
    assert state(hass, REMOTE).attributes["event_type"] == "light"


async def test_power_press_while_unpowered(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    switch_calls: list[ServiceCall],
    transmitter: Transmitter,
    remote: Remote,
) -> None:
    """Test that the power button turns the power on and starts the fan."""
    await setup_integration()

    await remote.press(Button.POWER)

    assert len(switch_calls) == 1
    assert transmitter.buttons == [Button.LIGHT, Button.POWER]
    assert state(hass, LIGHT).state == STATE_OFF
    assert state(hass, FAN).state == STATE_ON


@pytest.mark.parametrize(
    "button",
    [
        Button.INCREASE,
        Button.DECREASE,
        Button.DIRECTION,
        Button.SLEEP,
        Button.TIMER,
    ],
)
async def test_other_presses_while_unpowered(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    switch_calls: list[ServiceCall],
    transmitter: Transmitter,
    remote: Remote,
    button: Button,
) -> None:
    """Test that other buttons do nothing without power, but are reported."""
    await setup_integration()

    await remote.press(button)

    assert switch_calls == []
    assert transmitter.buttons == []
    assert state(hass, FAN).state == STATE_OFF
    assert state(hass, REMOTE).attributes["event_type"] == button


@pytest.mark.parametrize("switch_state", [STATE_UNAVAILABLE, STATE_UNKNOWN])
async def test_press_without_a_power_switch_to_reach(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    switch_calls: list[ServiceCall],
    transmitter: Transmitter,
    remote: Remote,
    switch_state: str,
) -> None:
    """Test that nothing is done while the switch can't be turned on."""
    await setup_integration()
    hass.states.async_set(SWITCH, switch_state)
    await hass.async_block_till_done()

    await remote.press(Button.LIGHT)
    await remote.press(Button.POWER)

    assert switch_calls == []
    assert transmitter.buttons == []
    # Nor is either taken as done once the switch is back
    hass.states.async_set(SWITCH, "on")
    await hass.async_block_till_done()
    assert state(hass, LIGHT).state == STATE_ON
    assert state(hass, FAN).state == STATE_OFF


@pytest.mark.parametrize(
    ("button", "entity_id", "sent"),
    [(Button.LIGHT, LIGHT, []), (Button.POWER, FAN, [Button.POWER])],
)
async def test_press_while_the_fan_starts(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    remote: Remote,
    button: Button,
    entity_id: str,
    sent: list[Button],
) -> None:
    """Test that Home Assistant does what a press asked of a starting fan."""
    await setup_integration()
    hass.states.async_set(SWITCH, "on")
    await hass.async_block_till_done()

    await remote.press(button, after=0.5)

    assert transmitter.buttons == sent
    assert state(hass, entity_id).state == STATE_ON

    # Once it has started, the fan takes the presses again
    await remote.press(button)
    assert state(hass, entity_id).state == STATE_OFF


async def test_press_as_a_starting_switch_drops_out(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    switch_calls: list[ServiceCall],
    transmitter: Transmitter,
    remote: Remote,
) -> None:
    """Test that an unavailable switch isn't asked to turn on."""
    await setup_integration()
    hass.states.async_set(SWITCH, "on")
    hass.states.async_set(SWITCH, STATE_UNAVAILABLE)
    await hass.async_block_till_done()

    await remote.press(Button.LIGHT, after=0.2)
    await remote.press(Button.POWER, after=0.2)

    assert switch_calls == []
    assert transmitter.buttons == []


async def test_press_right_after_the_power_went_off_again(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    switch_calls: list[ServiceCall],
    remote: Remote,
) -> None:
    """Test that a fan that lost power isn't still taken as starting."""
    await setup_integration()
    hass.states.async_set(SWITCH, "on")
    hass.states.async_set(SWITCH, "off")
    await hass.async_block_till_done()

    await remote.press(Button.LIGHT, after=0.2)

    assert len(switch_calls) == 1


async def test_press_again_before_the_first_is_done(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    switch_calls: list[ServiceCall],
    transmitter: Transmitter,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    remote: Remote,
) -> None:
    """Test a second power press while the fan starts for the first."""
    await setup_integration()

    async def turn_on(call: ServiceCall) -> None:
        switch_calls.append(call)

    # A switch that reports on a while after it was asked
    hass.services.async_register("switch", "turn_on", turn_on)
    rf_receiver._handle_received_signal(signal(Button.POWER))
    await hass.async_block_till_done()
    remote.wait(2)
    hass.states.async_set(SWITCH, "on")

    await remote.press(Button.POWER, after=0.5)

    assert transmitter.buttons == [Button.LIGHT, Button.POWER]
    assert state(hass, FAN).state == STATE_ON
    assert state(hass, LIGHT).state == STATE_OFF


async def test_own_press_heard_after_the_power_went_off(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    switch_calls: list[ServiceCall],
    transmitter: Transmitter,
    remote: Remote,
) -> None:
    """Test that an echo of what was sent doesn't turn the power on."""
    await setup_integration()
    hass.states.async_set(SWITCH, "on")
    await hass.async_block_till_done()
    await call(hass, LIGHT, "turn_off")
    hass.states.async_set(SWITCH, "off")
    await hass.async_block_till_done()

    await remote.press(Button.LIGHT, after=1)

    assert switch_calls == []
    assert transmitter.buttons == [Button.LIGHT]


async def test_power_switch_that_does_not_come_on(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    remote: Remote,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test that a press that can't be followed through is logged."""
    await setup_integration()

    async def ignore(_: ServiceCall) -> None:
        pass

    hass.services.async_register("switch", "turn_on", ignore)
    monkeypatch.setattr("custom_components.arno_fan.controller.POWER_TIMEOUT", 0.01)

    await remote.press(Button.LIGHT)

    assert "Could not do what the remote asked" in caplog.text


async def test_receiver_unavailable(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    rf_receiver: MockRadioFrequencyReceiverEntity,
) -> None:
    """Test that only the remote depends on the receiver."""
    await setup_integration()

    rf_receiver._attr_available = False
    rf_receiver.async_write_ha_state()
    await hass.async_block_till_done()

    assert state(hass, REMOTE).state == STATE_UNAVAILABLE
    assert state(hass, FAN).state == STATE_OFF


async def set_fan(hass: HomeAssistant, service: str, **data: Any) -> None:
    """Call a service of the fan."""
    await hass.services.async_call(
        "fan", service, {"entity_id": FAN, **data}, blocking=True
    )


async def test_a_press_heard_while_sending_it(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    rf_entity: MockRadioFrequencyEntity,
    rf_receiver: MockRadioFrequencyReceiverEntity,
) -> None:
    """Test that a press the receiver hears during the send counts once."""
    await setup_integration()
    await set_fan(hass, "turn_on")
    send = rf_entity.async_send_command

    heard: list[Button] = []

    async def send_and_hear(command: ArnoFanCommand) -> None:
        # Once, so that counting it twice fails instead of chasing the speed
        if not heard:
            heard.append(command.button)
            rf_receiver._handle_received_signal(signal(command.button))
        await send(command)

    rf_entity.async_send_command = send_and_hear  # type: ignore[method-assign]
    await set_fan(hass, "decrease_speed")

    assert state(hass, FAN).attributes["percentage"] == 83
    assert state(hass, REMOTE).state == STATE_UNKNOWN


async def test_waits_after_the_remote_turned_the_fan_on(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    remote: Remote,
    clock: FakeClock,
) -> None:
    """Test that the fan gets three seconds after the remote turned it on."""
    await setup_integration()
    await remote.press(Button.POWER)
    on_at = clock.now

    await set_fan(hass, "set_percentage", percentage=83)

    assert transmitter.presses == [(on_at + 3, Button.DECREASE)]


@pytest.mark.parametrize(
    "turn_off_after",
    [
        pytest.param(False, id="direction"),
        pytest.param(True, id="direction_then_off"),
    ],
)
async def test_direction_on_the_remote_blocks_commands(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    remote: Remote,
    clock: FakeClock,
    turn_off_after: bool,
) -> None:
    """Test that the light waits for the direction, even if the fan goes off."""
    await setup_integration()
    await remote.press(Button.POWER)
    await remote.press(Button.DIRECTION)
    changed_at = clock.now
    if turn_off_after:
        await remote.press(Button.POWER)
    clock.now = changed_at + 10

    await hass.services.async_call(
        "light", "turn_on", {"entity_id": LIGHT}, blocking=True
    )

    assert transmitter.presses == [(changed_at + 25, Button.LIGHT)]


async def test_sleep_and_timer_presses(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    remote: Remote,
) -> None:
    """Test that the sleep and timer buttons are followed while the fan is on."""
    await setup_integration()

    # Neither does anything while the fan is off
    await remote.press(Button.SLEEP)
    await remote.press(Button.TIMER)
    assert state(hass, FAN).attributes["preset_mode"] is None
    assert state(hass, TIMER).state == "off"

    await remote.press(Button.POWER)
    await remote.press(Button.SLEEP)
    assert state(hass, FAN).attributes["preset_mode"] == "sleep"
    assert state(hass, REMOTE).attributes["event_type"] == "sleep"
    # It doesn't toggle
    await remote.press(Button.SLEEP)
    assert state(hass, FAN).attributes["preset_mode"] == "sleep"

    for option in ("2h", "4h", "6h", "8h", "off"):
        await remote.press(Button.TIMER)
        assert state(hass, TIMER).state == option
    assert state(hass, REMOTE).attributes["event_type"] == "timer"
    assert transmitter.buttons == []


async def test_speed_down_at_the_first_speed(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    remote: Remote,
) -> None:
    """Test that speed down doesn't go from the first speed to the sleep mode."""
    await setup_integration()
    await remote.press(Button.POWER)
    for _ in range(7):
        await remote.press(Button.DECREASE)

    attributes = state(hass, FAN).attributes
    assert (attributes["preset_mode"], attributes["percentage"]) == (None, 16)


async def test_sleep_heard_while_sending(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    rf_entity: MockRadioFrequencyEntity,
    rf_receiver: MockRadioFrequencyReceiverEntity,
) -> None:
    """Test that the speeds are counted from a sleep heard during a speed press."""
    await setup_integration()
    await set_fan(hass, "turn_on")
    send = rf_entity.async_send_command
    pending = [Button.SLEEP]

    async def send_and_hear(command: ArnoFanCommand) -> None:
        if command.button is Button.DECREASE and pending:
            rf_receiver._handle_received_signal(signal(pending.pop()))
        await send(command)

    rf_entity.async_send_command = send_and_hear  # type: ignore[method-assign]
    await set_fan(hass, "set_percentage", percentage=83)

    # Five speeds up from the sleep mode reach the one asked for
    assert (
        transmitter.buttons == [Button.POWER, Button.DECREASE] + [Button.INCREASE] * 5
    )
    assert state(hass, FAN).attributes["percentage"] == 83


@pytest.mark.parametrize(
    ("button", "preset", "percentage"),
    [
        pytest.param(Button.INCREASE, None, 16, id="up"),
        pytest.param(Button.DECREASE, "sleep", None, id="down"),
        pytest.param(Button.DIRECTION, None, 16, id="direction"),
    ],
)
async def test_presses_in_sleep(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    remote: Remote,
    button: Button,
    preset: str | None,
    percentage: int | None,
) -> None:
    """Test what the speed and direction buttons do in the sleep mode."""
    await setup_integration()
    await remote.press(Button.POWER)
    await remote.press(Button.SLEEP)

    await remote.press(button)

    attributes = state(hass, FAN).attributes
    assert attributes["preset_mode"] == preset
    assert attributes["percentage"] == percentage


async def test_sleep_press_while_exhausting(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    remote: Remote,
    clock: FakeClock,
) -> None:
    """Test that the sleep button turns an exhausting fan forward and to sleep."""
    await setup_integration()
    await remote.press(Button.POWER)
    await remote.press(Button.DIRECTION)

    await remote.press(Button.SLEEP, after=30)
    slept_at = clock.now

    attributes = state(hass, FAN).attributes
    assert (attributes["direction"], attributes["preset_mode"]) == ("forward", "sleep")

    await set_fan(hass, "increase_speed")

    assert transmitter.presses == [(slept_at + 25, Button.INCREASE)]


def hear_during_a_wait(
    monkeypatch: pytest.MonkeyPatch,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    clock: FakeClock,
    *buttons: Button,
    when: Callable[[], bool] = lambda: True,
) -> None:
    """Hear the remote once, while the integration waits."""
    pending = list(buttons)

    async def sleep(delay: float) -> None:
        while pending and when():
            rf_receiver._handle_received_signal(signal(pending.pop(0)))
        await clock.sleep(delay)

    monkeypatch.setattr("custom_components.arno_fan.controller._sleep", sleep)


@pytest.mark.parametrize(
    ("service", "data", "percentage"),
    [
        pytest.param("set_percentage", {"percentage": 66}, 66, id="speed"),
        pytest.param("set_direction", {"direction": "reverse"}, 16, id="direction"),
    ],
)
async def test_sleep_heard_before_a_press_that_ends_it(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    rf_receiver: MockRadioFrequencyReceiverEntity,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
    service: str,
    data: dict[str, Any],
    percentage: int,
) -> None:
    """Test that our speed or direction press ends the sleep the remote started."""
    await setup_integration()
    await set_fan(hass, "turn_on")
    hear_during_a_wait(monkeypatch, rf_receiver, clock, Button.SLEEP)

    await set_fan(hass, service, **data)

    assert state(hass, FAN).attributes["preset_mode"] is None
    assert state(hass, FAN).attributes["percentage"] == percentage


@pytest.mark.parametrize(
    ("entity_id", "service", "data", "button"),
    [
        pytest.param(
            FAN, "set_preset_mode", {"preset_mode": "sleep"}, Button.SLEEP, id="sleep"
        ),
        pytest.param(
            TIMER, "select_option", {"option": "4h"}, Button.TIMER, id="timer"
        ),
    ],
)
async def test_off_heard_while_sending(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    rf_entity: MockRadioFrequencyEntity,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    entity_id: str,
    service: str,
    data: dict[str, Any],
    button: Button,
) -> None:
    """Test that nothing is recorded on a fan the remote turned off meanwhile."""
    await setup_integration()
    send = rf_entity.async_send_command

    async def send_and_hear(command: ArnoFanCommand) -> None:
        if command.button is button:
            rf_receiver._handle_received_signal(signal(Button.POWER))
        await send(command)

    rf_entity.async_send_command = send_and_hear  # type: ignore[method-assign]
    await call(hass, entity_id, service, **data)

    assert transmitter.buttons == [Button.POWER, button]
    assert state(hass, FAN).state == STATE_OFF
    assert state(hass, FAN).attributes["preset_mode"] is None
    assert state(hass, TIMER).state == "off"


async def test_off_heard_between_timer_presses(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that the timer button isn't pressed on a stopped fan."""
    await setup_integration()
    hear_during_a_wait(
        monkeypatch,
        rf_receiver,
        clock,
        Button.POWER,
        when=lambda: Button.TIMER in transmitter.buttons,
    )

    await call(hass, TIMER, "select_option", option="6h")

    assert transmitter.buttons == [Button.POWER, Button.TIMER]
    assert state(hass, TIMER).state == "off"


async def test_reversed_before_the_sleep_press(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    transmitter: Transmitter,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    clock: FakeClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that sleep turns forward a fan the remote reversed meanwhile."""
    await setup_integration()
    hear_during_a_wait(monkeypatch, rf_receiver, clock, Button.DIRECTION)

    await set_fan(hass, "set_preset_mode", preset_mode="sleep")

    assert transmitter.buttons == [Button.POWER, Button.SLEEP]
    attributes = state(hass, FAN).attributes
    assert (attributes["direction"], attributes["preset_mode"]) == ("forward", "sleep")
