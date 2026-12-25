"""The state of one fan, and the presses that change it.

The remote only has toggles and steps, apart from the sleep button, and the fan
reports nothing back. The integration keeps what the fan should be doing and
sends the presses that take it there, one at a time and no faster than the fan
accepts them. While the transmitter is unavailable, it switches the fan's power
instead.
"""

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager, nullcontext
from datetime import datetime, timedelta
import logging
import math
import time
from typing import Any

from rf_protocols import RadioFrequencyCommand

from homeassistant.components.fan import DIRECTION_FORWARD, DIRECTION_REVERSE
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.event import (
    async_call_later,
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.util import dt as dt_util

from .command import ArnoFanCommand
from .const import DOMAIN
from .models import ArnoFanButton, FanModel

_LOGGER = logging.getLogger(__name__)

# The sleep mode is a step of its own, below speed 1
SLEEP_LEVEL = 0

# How long to wait for the power switch to report what it was asked
POWER_TIMEOUT = 10
# A switch unavailable for this long counts as a power cut
UNAVAILABLE_GRACE = 3
# A receiver hears our own presses too
ECHO_WINDOW = 2
# Signals closer than this are one press of the remote
REPEAT_WINDOW = 1

type SendCommand = Callable[[RadioFrequencyCommand], Awaitable[None]]


def _now() -> float:
    return time.monotonic()


async def _sleep(delay: float) -> None:
    await asyncio.sleep(delay)


class ArnoFanController:
    """Keep the state of a fan and serialize what is sent to it."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        *,
        model: FanModel,
        remote_id: int,
        transmitter: str,
        power_switch: str | None,
    ) -> None:
        """Initialize the controller."""
        self.hass = hass
        self.config_entry = config_entry
        self.model = model
        self.remote_id = remote_id
        self.transmitter = transmitter
        self.power_switch = power_switch

        # None while the power switch hasn't reported a state yet
        self.powered: bool | None = None if power_switch else True
        self.light_on = False
        self.fan_on = False
        self.level = model.speed_count
        self.direction = DIRECTION_FORWARD
        self.timer_hours = 0
        self.timer_ends: datetime | None = None
        self._cancel_timer: CALLBACK_TYPE | None = None

        # Held while a command sends
        self._lock = asyncio.Lock()
        # Keeps fan commands in order while they wait without the lock
        self._fan_lock = asyncio.Lock()
        self._ready_at = 0.0
        # Until when a fan that was just given power is starting
        self._booted_at = 0.0
        self._inverting_until = 0.0
        self._starting_until = 0.0
        self._off_at = -math.inf
        self._sent_at: dict[ArnoFanButton, float] = {}
        self._heard_at: dict[ArnoFanButton, float] = {}
        # Restored state is stale once the power switch changed something
        self._restorable = True
        self._power_cuts = 0
        self._stopped = False
        self._powered_event = asyncio.Event()
        # When the power switch last turned off
        self._off_since = -math.inf
        # Set while the integration switches the power to control the fan, with
        # the states the switch is still to report for it
        self._switching = False
        self._expected: deque[str] = deque()
        # Times someone else switched the power in the middle of that
        self._interruptions = 0
        self._cancel_unavailable: CALLBACK_TYPE | None = None
        self._listeners: list[CALLBACK_TYPE] = []

    @property
    def sleep(self) -> bool:
        """Return whether the fan is in its sleep mode."""
        return self.level == SLEEP_LEVEL

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Follow the power switch. Return a callback that stops the controller."""
        unsubscribe: CALLBACK_TYPE | None = None
        if self.power_switch is not None:
            if self.hass.states.is_state(self.power_switch, STATE_OFF):
                self._async_unpowered()
                self._off_since = _now()
            elif self.hass.states.is_state(self.power_switch, STATE_ON):
                self.powered = True
            unsubscribe = async_track_state_change_event(
                self.hass, [self.power_switch], self._async_switch_changed
            )

        @callback
        def stop() -> None:
            # Commands still waiting must not reach the fan
            self._stopped = True
            if unsubscribe:
                unsubscribe()
            self._async_cancel_unavailable()
            if self._cancel_timer:
                self._cancel_timer()

        return stop

    @callback
    def async_add_listener(self, listener: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """Call a listener when the state changes."""
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            self._listeners.remove(listener)

        return remove

    @callback
    def _async_notify(self) -> None:
        for listener in self._listeners:
            listener()

    @callback
    def async_restore_light(self, *, is_on: bool) -> None:
        """Restore the state of the light from before a restart."""
        if self._restorable:
            self.light_on = is_on

    @callback
    def async_restore_fan(
        self,
        *,
        is_on: bool,
        level: int,
        direction: str,
        timer_hours: int = 0,
        timer_ends: str | None = None,
    ) -> None:
        """Restore the state of the fan from before a restart."""
        if not self._restorable:
            return
        self.fan_on = is_on
        self.level = level
        self.direction = direction
        if timer_ends and (ends := dt_util.parse_datetime(timer_ends)):
            if ends > dt_util.utcnow():
                self._async_set_timer(timer_hours, ends)
            else:
                # The timer turned the fan off while Home Assistant was down,
                # and it may still be coasting
                self.fan_on = False
                self._off_at = _now() - (dt_util.utcnow() - ends).total_seconds()
        self._async_notify()

    # Timer

    @callback
    def _async_set_timer(self, hours: int, ends: datetime | None = None) -> None:
        """Start, replace or drop the countdown of the fan's timer."""
        if self._cancel_timer:
            self._cancel_timer()
            self._cancel_timer = None
        self.timer_hours = hours
        self.timer_ends = None
        if hours:
            self.timer_ends = ends or dt_util.utcnow() + timedelta(hours=hours)
            self._cancel_timer = async_track_point_in_utc_time(
                self.hass, self._async_timer_ran_out, self.timer_ends
            )

    @callback
    def _async_advance_timer(self) -> None:
        """Follow a press of the timer button."""
        hours = self.model.timer_hours
        index = hours.index(self.timer_hours) + 1
        self._async_set_timer(hours[index % len(hours)])

    @callback
    def _async_timer_ran_out(self, _: datetime) -> None:
        self._cancel_timer = None
        self._async_set_fan_on(on=False)
        self._async_notify()

    # Power switch

    @callback
    def _async_switch_changed(self, event: Event[EventStateChangedData]) -> None:
        old_state = event.data["old_state"]
        new_state = event.data["new_state"]
        was = old_state.state if old_state else None
        state = new_state.state if new_state else None
        if state == STATE_OFF and was != state:
            self._off_since = _now()
        if self._switching and state in (STATE_ON, STATE_OFF):
            ours = bool(self._expected) and state == self._expected[0] and was != state
            # An attribute that changed, or a switch that comes back, switched nothing
            if ours or was in (state, STATE_UNAVAILABLE):
                if ours:
                    self._expected.popleft()
                    # Power that comes back after the reset lights the fan
                    if state == STATE_ON:
                        self._async_powered()
                self._async_cancel_unavailable()
                self._async_notify()
                return
            # Someone else switched the power: that ends the switching, and
            # drops the commands that wait for it
            self._switching = False
            self._interruptions += 1
            self._async_unpowered()
        match state:
            case "on":
                self._async_cancel_unavailable()
                self._async_powered()
            case "off":
                self._async_cancel_unavailable()
                self._async_unpowered()
            # Only a switch that was on can cut the power: it is also
            # unavailable while Home Assistant starts
            case _ if self.powered and not self._cancel_unavailable:
                self._cancel_unavailable = async_call_later(
                    self.hass, UNAVAILABLE_GRACE, self._async_unavailable_timeout
                )
        self._async_notify()

    @callback
    def _async_unavailable_timeout(self, _: object) -> None:
        self._cancel_unavailable = None
        self._async_unpowered()
        self._async_notify()

    @callback
    def _async_cancel_unavailable(self) -> None:
        if self._cancel_unavailable:
            self._cancel_unavailable()
            self._cancel_unavailable = None

    @callback
    def _async_powered(self) -> None:
        if self.powered is False:
            # The fan comes on with the light lit and the motor stopped
            self.light_on = True
            self._ready_at = self._booted_at = _now() + self.model.power_on_delay
        self.powered = True
        self._powered_event.set()

    @callback
    def _async_unpowered(self, *, cut: bool = True) -> None:
        # A cut from outside drops the commands that wait, our own don't
        if cut:
            self._power_cuts += 1
        self.powered = False
        self.light_on = False
        self.fan_on = False
        self.level = self.model.speed_count
        self.direction = DIRECTION_FORWARD
        self._async_set_timer(0)
        self._restorable = False
        self._booted_at = self._inverting_until = self._starting_until = 0.0
        self._off_at = -math.inf
        self._powered_event.clear()

    async def _async_power_on(self, context: Context | None) -> bool:
        """Turn the power switch on. Return whether that powered the fan up."""
        if self.power_switch is None or self.hass.states.is_state(
            self.power_switch, STATE_ON
        ):
            return False
        was_off = self.powered is False
        self._powered_event.clear()
        await self.hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: self.power_switch},
            blocking=True,
            context=context,
        )
        try:
            async with asyncio.timeout(POWER_TIMEOUT):
                await self._powered_event.wait()
        except TimeoutError as err:
            raise self._error("power_switch_not_on", self.power_switch) from err
        return was_off

    def _error(
        self,
        key: str,
        entity_id: str | None,
        error: type[HomeAssistantError] = HomeAssistantError,
    ) -> HomeAssistantError:
        """Return an error about an entity the fan is controlled with."""
        return error(
            translation_domain=DOMAIN,
            translation_key=key,
            translation_placeholders={"entity_id": str(entity_id)},
        )

    def _needs_transmitter(self) -> HomeAssistantError:
        return self._error(
            "needs_transmitter", self.transmitter, ServiceValidationError
        )

    # Through the power switch alone

    @property
    def _by_power(self) -> bool:
        """Return whether the fan is to be controlled through its power switch."""
        # A transmitter that doesn't exist is a wrong setting, not one to work around
        return self.power_switch is not None and self.hass.states.is_state(
            self.transmitter, STATE_UNAVAILABLE
        )

    async def _async_by_power(
        self,
        context: Context | None,
        *,
        light: bool | None = None,
        fan: bool | None = None,
        direction: str | None = None,
    ) -> None:
        """Take the fan to a state by switching its power, at full speed.

        What isn't given stays as it is.
        """
        light = self.light_on if light is None else light
        fan = self.fan_on if fan is None else fan
        direction = direction or self.direction
        states = self.model.burst_states
        sequence = self.hass.async_create_task(
            self._async_switch_power(
                context,
                end_on=light or fan,
                steps=states[: states.index((light, direction)) + 1] if fan else (),
            ),
            f"{DOMAIN} power switching",
        )
        try:
            await asyncio.shield(sequence)
        except asyncio.CancelledError:
            # Stopping halfway could leave the fan without power or in a state
            # nothing knows, so what has started is carried out
            await asyncio.wait([sequence])
            raise

    async def _async_switch_power(
        self,
        context: Context | None,
        *,
        end_on: bool,
        steps: tuple[tuple[bool, str], ...],
    ) -> None:
        """Cut the power, and then reset the fan and move it on a step at a time.

        A long cut resets the fan, and each burst of short cuts after that moves
        it a step on.
        """
        model = self.model
        switch = str(self.power_switch)
        self._switching = True
        self._expected.clear()
        finished = False
        try:
            await self._async_switch(switch, on=False, context=context)
            await self._async_reported(switch)
            self._async_unpowered(cut=False)
            self._async_notify()
            if end_on:
                await self._async_pause(self._off_since + model.reset_time - _now())
                await self._async_switch(switch, on=True, context=context)
                await self._async_reported(switch)
                pause = model.first_burst_delay
                for light, direction in steps:
                    await self._async_pause(pause)
                    # Off and on in turn, the same time apart
                    for index in range(2 * model.burst_flicks):
                        if index:
                            await self._async_pause(model.flick_time)
                        await self._async_switch(
                            switch, on=bool(index % 2), context=context
                        )
                    self._async_took_burst(light, direction)
                    pause = model.burst_gap
                await self._async_reported(switch)
            finished = True
        finally:
            # Switching that someone else ended is left as they set it
            abandoned = self._switching and not finished and end_on
            self._switching = False
            if abandoned:
                await self._async_restore_power(switch, context)

    async def _async_switch(
        self, switch: str, *, on: bool, context: Context | None
    ) -> None:
        """Turn the power switch on or off, if it isn't going to be already."""
        self._async_check_switching()
        state = STATE_ON if on else STATE_OFF
        # It may not have reported what was asked of it last
        if (
            self._expected[-1] == state
            if self._expected
            else self.hass.states.is_state(switch, state)
        ):
            return
        self._expected.append(state)
        await self.hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON if on else SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: switch},
            blocking=True,
            context=context,
        )
        self._async_check_switching()

    async def _async_pause(self, seconds: float) -> None:
        """Wait while switching the power, unless something ends that."""
        until = _now() + seconds
        while True:
            self._async_check_switching()
            if (delay := until - _now()) <= 0:
                return
            await _sleep(min(delay, 1))

    @callback
    def _async_check_switching(self) -> None:
        if (
            not self._switching
            or self._stopped
            or self.hass.states.is_state(str(self.power_switch), STATE_UNAVAILABLE)
        ):
            raise self._error("power_switch_changed", self.power_switch)

    async def _async_reported(self, switch: str) -> None:
        """Wait for the power switch to report all that was asked of it."""
        until = _now() + POWER_TIMEOUT
        while self._expected:
            if _now() >= until:
                raise self._error("power_switch_silent", switch)
            await self._async_pause(0.1)

    @callback
    def _async_took_burst(self, light: bool, direction: str) -> None:
        """Record what a burst of cuts left the fan doing."""
        self.light_on, self.fan_on, self.direction = light, True, direction
        self._ready_at = _now() + self.model.turn_on_delay
        if direction == DIRECTION_REVERSE:
            self._inverting_until = _now() + self.model.direction_block
        self._async_notify()

    async def _async_restore_power(self, switch: str, context: Context | None) -> None:
        """Turn the power back on after switching that stopped halfway."""
        # A cut made long enough to start the fan over. A switch that dropped out
        # may have come back meanwhile, on or off
        await _sleep(self.model.reset_time)
        if self.hass.states.is_state(switch, STATE_OFF):
            self._async_unpowered(cut=False)
            self._async_notify()
        elif STATE_OFF not in self._expected:
            return
        await self.hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: switch},
            blocking=True,
            context=context,
        )

    # Sending

    def _coast_hold(self) -> float:
        """Return until when a coasting fan doesn't take being turned on."""
        # Judged at when the press could go out, which may be later than now
        sends_at = max(_now(), self._ready_at, self._inverting_until)
        model = self.model
        if model.stop_grace <= sends_at - self._off_at < model.coast_time:
            return self._off_at + model.coast_time
        return 0.0

    def _ready_time(self, button: ArnoFanButton) -> float:
        """Return when the fan takes a press of a button."""
        until = max(self._ready_at, self._inverting_until)
        if button is ArnoFanButton.POWER:
            return max(until, self._coast_hold())
        return max(until, self._starting_until)

    async def _async_wait(self, until: Callable[[], float]) -> None:
        # In short steps, so that a power cycle or an unload ends the wait
        while self._can_send and (delay := until() - _now()) > 0:
            await _sleep(min(delay, 1))

    @asynccontextmanager
    async def _async_turn(
        self, *, fan: bool = False, turns_on: bool = False
    ) -> AsyncIterator[bool]:
        """Take the lock for a command, once it is its turn.

        A command that turns the fan on waits for a coasting one without the
        lock, so that the light doesn't wait with it.

        Yield False if the command is to be dropped: the entry was unloaded,
        power was cut since it was given, and it must not turn it back on, or
        someone switched the power while the integration did.
        """
        power_cuts = self._power_cuts
        interruptions = self._interruptions
        async with self._fan_lock if fan else nullcontext():
            while True:
                async with self._lock:
                    dropped = (
                        self._stopped
                        or interruptions != self._interruptions
                        or (self.powered is False and power_cuts != self._power_cuts)
                    )
                    if dropped or not (turns_on and self._coast_hold()):
                        yield not dropped
                        return
                await self._async_wait(self._coast_hold)

    @property
    def _can_send(self) -> bool:
        return not self._stopped and self.powered is not False

    async def _async_press(
        self,
        button: ArnoFanButton,
        send: SendCommand,
        needed: Callable[[], bool],
    ) -> bool:
        """Send a press once the fan takes it. Return whether it counts.

        Most buttons toggle or step, and the remote can change the state during
        the wait, so whether the press is still needed is checked after it.
        """
        if not needed():
            return False
        await self._async_wait(lambda: self._ready_time(button))
        if not self._can_send or not needed():
            return False
        power_cuts = self._power_cuts
        self._sent_at[button] = _now()
        await send(
            ArnoFanCommand(model=self.model, remote_id=self.remote_id, button=button)
        )
        now = _now()
        self._sent_at[button] = now
        turning_on = button is ArnoFanButton.POWER and not self.fan_on
        self._ready_at = now + (
            self.model.turn_on_delay if turning_on else self.model.command_delay
        )
        # A power cut during the send reset the state, so the press is moot
        return power_cuts == self._power_cuts

    @callback
    def _async_set_fan_on(self, *, on: bool) -> None:
        """Record that a press of the power button started or stopped the fan."""
        now = _now()
        self.fan_on = on
        if not on:
            self._off_at = now
            self._starting_until = 0.0
            self._async_set_timer(0)
            return
        # Turned on while it coasts, the fan takes a while to run again
        if now - self._off_at < self.model.coast_time:
            self._starting_until = now + self.model.restart_delay
        self._off_at = -math.inf

    @callback
    def _async_set_sleep(self) -> None:
        """Record that a press of the sleep button put a running fan to sleep."""
        if self.direction == DIRECTION_REVERSE:
            # The fan stops and turns forward again before it sleeps
            self.direction = DIRECTION_FORWARD
            self._inverting_until = _now() + self.model.direction_block
        self.level = SLEEP_LEVEL

    # What the entities ask for

    async def async_turn_light_on(
        self, send: SendCommand, context: Context | None
    ) -> None:
        """Turn the light on."""
        async with self._async_turn() as go:
            if not go:
                return
            if self._by_power:
                if not self.light_on:
                    await self._async_by_power(context, light=True)
            # Powering the fan up lights it
            elif not await self._async_power_on(context):
                await self._async_set_light(send, on=True)

    async def async_turn_light_off(
        self, send: SendCommand, context: Context | None
    ) -> None:
        """Turn the light off."""
        async with self._async_turn() as go:
            if not go:
                return
            if not self._by_power:
                await self._async_set_light(send, on=False)
            elif self.light_on:
                await self._async_by_power(context, light=False)

    async def async_turn_fan_on(
        self, send: SendCommand, context: Context | None, level: int | None = None
    ) -> None:
        """Turn the fan on, at a speed level if one is given."""
        async with self._async_turn(fan=True, turns_on=True) as go:
            if go:
                await self._async_run(send, context, level)

    async def async_adjust_fan_speed(
        self,
        send: SendCommand,
        context: Context | None,
        new_level: Callable[[int], int],
    ) -> None:
        """Change the speed from the one the fan has when this call gets its turn.

        A level below the first turns the fan off.
        """
        turns_on = new_level(self.level) >= 1
        async with self._async_turn(fan=True, turns_on=turns_on) as go:
            if not go:
                return
            level = new_level(self.level)
            if level < 1:
                await self._async_stop(send, context)
            else:
                await self._async_run(send, context, min(level, self.model.speed_count))

    async def async_turn_fan_off(
        self, send: SendCommand, context: Context | None
    ) -> None:
        """Turn the fan off."""
        async with self._async_turn(fan=True) as go:
            if go:
                await self._async_stop(send, context)

    async def _async_run(
        self, send: SendCommand, context: Context | None, level: int | None
    ) -> None:
        if not self._by_power:
            await self._async_run_fan(send, context, level)
            return
        if level is not None and level < self.model.speed_count:
            raise self._needs_transmitter()
        if not self.fan_on or level not in (None, self.level):
            await self._async_by_power(context, fan=True)

    async def _async_stop(self, send: SendCommand, context: Context | None) -> None:
        if not self._by_power:
            await self._async_stop_fan(send)
        elif self.fan_on:
            await self._async_by_power(context, fan=False)

    async def _async_run_fan(
        self, send: SendCommand, context: Context | None, level: int | None
    ) -> None:
        if not await self._async_ensure_fan_on(send, context) or level is None:
            return
        while self._can_send and self.fan_on and self.level != level:
            await self._async_step_speed(level, send)

    async def _async_stop_fan(self, send: SendCommand) -> None:
        if await self._async_press(ArnoFanButton.POWER, send, lambda: self.fan_on):
            self._async_set_fan_on(on=False)
            self._async_notify()

    async def async_set_direction(
        self, direction: str, send: SendCommand, context: Context | None
    ) -> None:
        """Set the direction, turning the fan on first."""
        async with self._async_turn(fan=True, turns_on=True) as go:
            if not go:
                return
            if self._by_power:
                if not self.fan_on or self.direction != direction:
                    await self._async_by_power(context, fan=True, direction=direction)
                return
            if not await self._async_ensure_fan_on(send, context):
                return
            if await self._async_press(
                ArnoFanButton.DIRECTION,
                send,
                lambda: self.fan_on and self.direction != direction,
            ):
                self.direction = direction
                # The sleep mode ends at the first speed
                self.level = max(self.level, 1)
                self._inverting_until = _now() + self.model.direction_block
                self._async_notify()

    async def async_start_sleep(
        self, send: SendCommand, context: Context | None
    ) -> None:
        """Turn the fan on in its sleep mode."""
        async with self._async_turn(fan=True, turns_on=True) as go:
            if not go:
                return
            if self._by_power:
                raise self._needs_transmitter()
            if await self._async_ensure_fan_on(send, context):
                await self._async_start_sleep(send)

    async def async_set_timer(
        self, hours: int, send: SendCommand, context: Context | None
    ) -> None:
        """Press the timer button until the fan's timer is at a number of hours."""
        async with self._async_turn(fan=True, turns_on=bool(hours)) as go:
            if not go:
                return
            if self._by_power:
                if hours != self.timer_hours:
                    raise self._needs_transmitter()
                return
            # Dropping the timer doesn't turn a stopped fan on
            if hours and not await self._async_ensure_fan_on(send, context):
                return
            while self._can_send and self.fan_on and self.timer_hours != hours:
                if (
                    await self._async_press(
                        ArnoFanButton.TIMER,
                        send,
                        lambda: self.fan_on and self.timer_hours != hours,
                    )
                    # The remote may have turned the fan off during the send
                    and self.fan_on
                ):
                    self._async_advance_timer()
                    self._async_notify()

    async def _async_step_speed(self, level: int, send: SendCommand) -> None:
        step = 1 if level > self.level else -1
        button = ArnoFanButton.INCREASE if step > 0 else ArnoFanButton.DECREASE
        if await self._async_press(
            button, send, lambda: self.fan_on and (level - self.level) * step > 0
        ):
            # A sleep press heard during the send leaves nothing lower to step to
            if step > 0 or self.level > 1:
                self.level += step
            self._async_notify()

    async def _async_start_sleep(self, send: SendCommand) -> None:
        # The one button that neither toggles nor steps, so it is pressed even if
        # the fan is expected to be in the sleep mode already
        if (
            await self._async_press(ArnoFanButton.SLEEP, send, lambda: self.fan_on)
            # The remote may have turned the fan off during the send
            and self.fan_on
        ):
            self._async_set_sleep()
            self._async_notify()

    async def _async_set_light(self, send: SendCommand, *, on: bool) -> None:
        if await self._async_press(
            ArnoFanButton.LIGHT, send, lambda: self.light_on != on
        ):
            self.light_on = on
            self._async_notify()

    async def _async_ensure_fan_on(
        self, send: SendCommand, context: Context | None
    ) -> bool:
        if await self._async_power_on(context):
            # Only the fan was asked for
            await self._async_set_light(send, on=False)
        if await self._async_press(ArnoFanButton.POWER, send, lambda: not self.fan_on):
            self._async_set_fan_on(on=True)
            self._async_notify()
        return self.fan_on

    # What the remote did

    @callback
    def async_handle_press(self, button: ArnoFanButton, send: SendCommand) -> bool:
        """Follow a press of the remote. Return False if it wasn't one."""
        now = _now()
        if now - self._sent_at.get(button, -ECHO_WINDOW) < ECHO_WINDOW:
            return False
        heard_at = self._heard_at.get(button, -REPEAT_WINDOW)
        self._heard_at[button] = now
        if now - heard_at < REPEAT_WINDOW:
            return False
        # A fan without power, or still starting, doesn't take the press
        booting = now < self._booted_at
        if booting or self.powered is False:
            # A switch that is unavailable can't be turned on. The test of a
            # reconfiguration sends presses the receiver takes for the remote's
            if (
                self.power_switch
                and self.hass.states.is_state(
                    self.power_switch, STATE_ON if booting else STATE_OFF
                )
                and not any(
                    self.config_entry.async_get_active_flows(
                        self.hass, {SOURCE_RECONFIGURE}
                    )
                )
            ):
                self._async_do_for_fan(button, send)
            return True

        match button:
            case ArnoFanButton.LIGHT:
                self.light_on = not self.light_on
            case ArnoFanButton.POWER:
                self._async_set_fan_on(on=not self.fan_on)
                if self.fan_on:
                    self._ready_at = max(self._ready_at, now + self.model.turn_on_delay)
            case ArnoFanButton.INCREASE if self.fan_on:
                self.level = min(self.model.speed_count, self.level + 1)
            # Neither speed 1 nor the sleep mode below it goes lower
            case ArnoFanButton.DECREASE if self.fan_on and self.level > 1:
                self.level -= 1
            case ArnoFanButton.SLEEP if self.fan_on:
                self._async_set_sleep()
            case ArnoFanButton.TIMER if self.fan_on:
                self._async_advance_timer()
            case ArnoFanButton.DIRECTION if self.fan_on:
                # The sleep mode ends at the first speed
                self.level = max(self.level, 1)
                self.direction = (
                    DIRECTION_REVERSE
                    if self.direction == DIRECTION_FORWARD
                    else DIRECTION_FORWARD
                )
                self._inverting_until = now + self.model.direction_block
        self._async_notify()
        return True

    @callback
    def _async_do_for_fan(self, button: ArnoFanButton, send: SendCommand) -> None:
        """Do what a press asked of a fan that didn't take it.

        The light and power buttons only ask for something that is off to come
        on, so that is what is done, turning the power switch on first.
        """
        match button:
            case ArnoFanButton.LIGHT:
                command = self.async_turn_light_on(send, None)
            case ArnoFanButton.POWER:
                command = self.async_turn_fan_on(send, None)
            case _:
                return
        self.config_entry.async_create_background_task(
            self.hass, self._async_log_failure(command), f"{DOMAIN} {button} press"
        )

    async def _async_log_failure(self, command: Coroutine[Any, Any, None]) -> None:
        """Run a command nobody waits for, and log why it failed."""
        try:
            await command
        except HomeAssistantError as err:
            _LOGGER.warning("Could not do what the remote asked: %s", err)
