"""Test following the physical remote through a receiver."""

from collections.abc import Callable
from typing import Any

import pytest
from pytest_homeassistant.components.radio_frequency.common import (
    MockRadioFrequencyEntity,
    MockRadioFrequencyReceiverEntity,
)

from custom_components.arno_ultimate.command import (
    ArnoUltimateButton as Button,
    ArnoUltimateCommand,
)
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from .conftest import FAN, LIGHT, REMOTE, SWITCH, TIMER, FakeClock, Transmitter, signal

pytestmark = pytest.mark.usefixtures("init_radio_frequency", "with_receiver")


class Remote:
    """A remote whose presses the receiver hears."""

    def __init__(
        self, receiver: MockRadioFrequencyReceiverEntity, clock: FakeClock
    ) -> None:
        """Initialize the remote."""
        self._receiver = receiver
        self._clock = clock

    async def press(
        self, button: Button, *, after: float = 5, remote_id: int = 0xEF
    ) -> None:
        """Press a button some seconds after whatever happened last."""
        self._clock.now += after
        self._receiver._handle_received_signal(signal(button, remote_id))
        await self._receiver.hass.async_block_till_done()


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
        "custom_components.arno_ultimate.controller._sleep", press_while_waiting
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


async def test_press_while_unpowered(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
    remote: Remote,
) -> None:
    """Test that an unpowered fan ignores the remote, which is still reported."""
    await setup_integration()
    assert hass.states.get(SWITCH)

    await remote.press(Button.LIGHT)

    assert state(hass, LIGHT).state == STATE_OFF
    assert state(hass, REMOTE).attributes["event_type"] == "light"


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

    async def send_and_hear(command: ArnoUltimateCommand) -> None:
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
    await remote.press(Button.SLEEP)
    assert state(hass, FAN).attributes["preset_mode"] is None

    for option in ("2h", "4h", "6h", "8h", "off"):
        await remote.press(Button.TIMER)
        assert state(hass, TIMER).state == option
    assert state(hass, REMOTE).attributes["event_type"] == "timer"
    assert transmitter.buttons == []


@pytest.mark.parametrize("button", [Button.INCREASE, Button.DECREASE, Button.DIRECTION])
async def test_presses_that_end_sleep(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    remote: Remote,
    button: Button,
) -> None:
    """Test that the speed and direction buttons leave the sleep mode."""
    await setup_integration()
    await remote.press(Button.POWER)
    await remote.press(Button.SLEEP)

    await remote.press(button)

    assert state(hass, FAN).attributes["preset_mode"] is None


async def test_no_sleep_press_while_exhausting(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    remote: Remote,
) -> None:
    """Test that the sleep button does nothing while exhausting."""
    await setup_integration()
    await remote.press(Button.POWER)
    await remote.press(Button.DIRECTION)

    await remote.press(Button.SLEEP)

    assert state(hass, FAN).attributes["preset_mode"] is None
