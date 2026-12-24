"""Coordinator for Arno Ultimate fan – manages state, command queue, and IR."""

import asyncio
import logging
from typing import Any

from homeassistant.const import STATE_ON, STATE_OFF, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback, Event, EventStateChangedData
from homeassistant.helpers.event import async_track_state_change_event

from .const import (
    CMD_DECREASE,
    CMD_DIRECTION,
    CMD_INCREASE,
    CMD_LIGHT,
    CMD_ON_OFF,
    DEFAULT_COMMAND_COOLDOWN,
    DEFAULT_DIRECTION_BLOCKED_PERIOD,
    DEFAULT_POWER_SENSOR_FAN_THRESHOLD,
    DEFAULT_POWER_SENSOR_LIGHT_THRESHOLD,
    DEFAULT_SPEED_COUNT,
    DEFAULT_STARTUP_COOLDOWN,
    DEFAULT_STOP_BLOCKED_PERIOD,
    DEFAULT_STOP_GRACE_PERIOD,
    TIMING_COMMAND_COOLDOWN,
    TIMING_DIRECTION_BLOCKED_PERIOD,
    TIMING_STARTUP_COOLDOWN,
    TIMING_STOP_BLOCKED_PERIOD,
    TIMING_STOP_GRACE_PERIOD,
)

_LOGGER = logging.getLogger(__name__)


class ArnoUltimateDevice:
    """Manages state and command queue for one Arno Ultimate fan/light device."""

    def __init__(
        self,
        hass: HomeAssistant,
        name: str,
        remote_entity: str,
        device_name: str | None,
        commands: dict[str, Any],
        speed_count: int = DEFAULT_SPEED_COUNT,
        power_switch: str | None = None,
        power_sensor: str | None = None,
        power_sensor_fan_threshold: float = DEFAULT_POWER_SENSOR_FAN_THRESHOLD,
        power_sensor_light_threshold: float = DEFAULT_POWER_SENSOR_LIGHT_THRESHOLD,
        timings: dict[str, float] | None = None,
    ) -> None:
        self.hass = hass
        self.name = name
        self._remote_entity = remote_entity
        self._device_name = device_name
        self._commands = commands
        self._speed_count = speed_count
        self._power_switch = power_switch
        self._power_sensor = power_sensor
        self._power_sensor_fan_threshold = power_sensor_fan_threshold
        self._power_sensor_light_threshold = power_sensor_light_threshold

        timings = timings or {}
        self._command_cooldown: float = timings.get(
            TIMING_COMMAND_COOLDOWN, DEFAULT_COMMAND_COOLDOWN
        )
        self._startup_cooldown: float = timings.get(
            TIMING_STARTUP_COOLDOWN, DEFAULT_STARTUP_COOLDOWN
        )
        self._stop_grace_period: float = timings.get(
            TIMING_STOP_GRACE_PERIOD, DEFAULT_STOP_GRACE_PERIOD
        )
        self._stop_blocked_period: float = timings.get(
            TIMING_STOP_BLOCKED_PERIOD, DEFAULT_STOP_BLOCKED_PERIOD
        )
        self._direction_blocked_period: float = timings.get(
            TIMING_DIRECTION_BLOCKED_PERIOD, DEFAULT_DIRECTION_BLOCKED_PERIOD
        )

        # Internal state
        self._fan_on: bool = False
        self._light_on: bool = False
        self._speed: float = 100.0  # percentage (resets to 100 on power cycle)
        self._direction: str = "forward"

        # Command queue
        self._queue: asyncio.Queue[tuple[str, asyncio.Future]] = asyncio.Queue()
        self._blocked: bool = False
        self._worker_task: asyncio.Task | None = None
        self._stop_task: asyncio.Task | None = None

        # Listeners
        self._listeners: list[callback] = []
        self._unsub_trackers: list[Any] = []

    @property
    def fan_is_on(self) -> bool:
        return self._fan_on

    @property
    def light_is_on(self) -> bool:
        return self._light_on

    @property
    def speed_percentage(self) -> float:
        return self._speed

    @property
    def speed_count(self) -> int:
        return self._speed_count

    @property
    def speed_step(self) -> float:
        return 100.0 / self._speed_count

    @property
    def direction(self) -> str:
        return self._direction

    @property
    def available(self) -> bool:
        """Device is available when power switch and remote are available."""
        if self._power_switch:
            state = self.hass.states.get(self._power_switch)
            if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                return False
        state = self.hass.states.get(self._remote_entity)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return False
        return True

    @property
    def power_switch_is_on(self) -> bool:
        """Return True if the power switch is on (or if there's no power switch)."""
        if not self._power_switch:
            return True
        state = self.hass.states.get(self._power_switch)
        return state is not None and state.state == STATE_ON

    def register_listener(self, listener: callback) -> None:
        """Register a callback to be called when state changes."""
        self._listeners.append(listener)

    def _notify_listeners(self) -> None:
        for listener in self._listeners:
            listener()

    async def async_start(self) -> None:
        """Start the command worker and set up state tracking."""
        # async_create_background_task is excluded from HA bootstrap tracking,
        # so this infinite-loop worker won't block startup.
        self._worker_task = self.hass.async_create_background_task(
            self._command_worker(), f"arno_ultimate_{self.name}_worker"
        )

        tracked_entities = [self._remote_entity]
        if self._power_switch:
            tracked_entities.append(self._power_switch)
        if self._power_sensor:
            tracked_entities.append(self._power_sensor)

        self._unsub_trackers.append(
            async_track_state_change_event(
                self.hass, tracked_entities, self._handle_state_change
            )
        )

        # Infer initial state from power switch & power sensor
        if self._power_switch:
            if not self.power_switch_is_on:
                self._reset_state()
            elif self._power_sensor:
                self._infer_state_from_power()

    async def async_stop(self) -> None:
        """Clean up."""
        if self._worker_task:
            self._worker_task.cancel()
        if self._stop_task:
            self._stop_task.cancel()
        for unsub in self._unsub_trackers:
            unsub()

    @callback
    def _handle_state_change(self, event: Event[EventStateChangedData]) -> None:
        """Handle state changes of tracked entities."""
        entity_id = event.data["entity_id"]
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")

        if entity_id == self._power_switch:
            if new_state and new_state.state in (STATE_OFF, STATE_UNAVAILABLE):
                self._reset_state()
                self._notify_listeners()
            elif (
                new_state
                and new_state.state == STATE_ON
                and old_state
                and old_state.state != STATE_ON
            ):
                # Power switch turned on — light comes on by default
                self._light_on = True
                self._notify_listeners()

        elif entity_id == self._power_sensor:
            self._infer_state_from_power()
            self._notify_listeners()

        elif entity_id == self._remote_entity:
            # Remote availability changed
            self._notify_listeners()

    def _infer_state_from_power(self) -> None:
        """Use power sensor reading to infer fan/light state."""
        if not self._power_sensor:
            return
        state = self.hass.states.get(self._power_sensor)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        try:
            watts = float(state.state)
        except (ValueError, TypeError):
            return

        self._fan_on = watts >= self._power_sensor_fan_threshold
        self._light_on = watts >= self._power_sensor_light_threshold

    def _reset_state(self) -> None:
        """Reset state to defaults (power off)."""
        self._fan_on = False
        self._light_on = False
        self._speed = 100.0
        self._direction = "forward"
        self._blocked = False
        if self._stop_task:
            self._stop_task.cancel()
            self._stop_task = None

    # ── Command queue ──────────────────────────────────────────────

    async def async_send_command(self, command: str) -> None:
        """Queue a command and wait for it to be executed."""
        future: asyncio.Future = self.hass.loop.create_future()
        await self._queue.put((command, future))
        await future

    async def _command_worker(self) -> None:
        """Process queued commands one at a time with cooldowns."""
        try:
            while True:
                command, future = await self._queue.get()

                # Wait until not blocked
                while self._blocked:
                    await asyncio.sleep(0.1)

                try:
                    was_on = self._fan_on
                    await self._send_ir(command)

                    cooldown = self._command_cooldown
                    if command == CMD_ON_OFF and not was_on:
                        cooldown = self._startup_cooldown

                    await asyncio.sleep(cooldown)
                    future.set_result(True)
                except Exception as err:  # noqa: BLE001
                    if not future.done():
                        future.set_exception(err)
        except asyncio.CancelledError:
            return

    async def _send_ir(self, command: str) -> None:
        """Send an IR command via the Broadlink remote."""
        _LOGGER.debug("Sending IR command '%s' to %s", command, self.name)

        if self._device_name:
            # Use Broadlink learned codes (stored in .storage) by name
            await self.hass.services.async_call(
                "remote",
                "send_command",
                {
                    "entity_id": self._remote_entity,
                    "device": self._device_name,
                    "command": command,
                },
                blocking=True,
            )
        else:
            # Send raw base64 code directly
            code = self._commands.get(command)
            if code is None:
                _LOGGER.error("Unknown command '%s' for %s", command, self.name)
                return
            raw_code = code[0] if isinstance(code, list) else code
            await self.hass.services.async_call(
                "remote",
                "send_command",
                {
                    "entity_id": self._remote_entity,
                    "command": [raw_code],
                },
                blocking=True,
            )

    # ── Blocking management (direction change / stop) ─────────────

    async def _run_blocked_period(self, *, inverting: bool) -> None:
        """Block commands during direction change or fan stop."""
        try:
            if not inverting:
                # Turning off: allow a grace period before blocking
                await asyncio.sleep(self._stop_grace_period)

            self._blocked = True
            period = (
                self._direction_blocked_period
                if inverting
                else self._stop_blocked_period
            )
            await asyncio.sleep(period)
        except asyncio.CancelledError:
            pass
        finally:
            self._blocked = False
            self._stop_task = None

    def _start_blocked_period(self, *, inverting: bool) -> None:
        """Start a blocked period (cancels any existing one)."""
        if self._stop_task is not None:
            self._stop_task.cancel()
        self._stop_task = self.hass.async_create_background_task(
            self._run_blocked_period(inverting=inverting),
            f"arno_ultimate_{self.name}_blocked",
        )

    # ── High-level actions ─────────────────────────────────────────

    async def async_ensure_power_switch_on(self) -> None:
        """Turn on the power switch if configured and off."""
        if not self._power_switch or self.power_switch_is_on:
            return
        await self.hass.services.async_call(
            "switch",
            "turn_on",
            {"entity_id": self._power_switch},
            blocking=True,
        )
        # Wait a moment for the device to boot
        await asyncio.sleep(1)

    async def async_turn_on_fan(self) -> None:
        """Turn on the fan."""
        await self.async_ensure_power_switch_on()

        # If light came on with power switch, turn it off
        if self._light_on and not self._fan_on:
            await self.async_send_command(CMD_LIGHT)
            self._light_on = False
            self._notify_listeners()

        if not self._fan_on:
            await self.async_send_command(CMD_ON_OFF)
            self._fan_on = True
            self._notify_listeners()

    async def async_turn_off_fan(self) -> None:
        """Turn off the fan."""
        if self._fan_on:
            await self.async_send_command(CMD_ON_OFF)
            self._fan_on = False
            self._start_blocked_period(inverting=False)
            self._notify_listeners()

    async def async_set_direction(self, direction: str) -> None:
        """Set fan direction (forward/reverse)."""
        if not self._fan_on:
            await self.async_turn_on_fan()

        if self._direction != direction:
            await self.async_send_command(CMD_DIRECTION)
            self._direction = direction
            if self._fan_on:
                self._start_blocked_period(inverting=True)
            self._notify_listeners()

    async def async_set_percentage(self, percentage: int) -> None:
        """Set fan speed to a given percentage."""
        if percentage == 0:
            await self.async_turn_off_fan()
            return

        if not self._fan_on:
            await self.async_turn_on_fan()

        step = self.speed_step
        target = round(percentage / step) * step
        target = max(step, min(100.0, target))  # clamp to [step, 100]
        steps_needed = round((target - self._speed) / step)

        if steps_needed == 0:
            return

        command = CMD_INCREASE if steps_needed > 0 else CMD_DECREASE
        for _ in range(abs(steps_needed)):
            await self.async_send_command(command)
            self._speed += step if steps_needed > 0 else -step

        self._speed = target  # ensure exact value
        self._notify_listeners()

    async def async_turn_on_light(self) -> None:
        """Turn on the light."""
        await self.async_ensure_power_switch_on()

        if not self._light_on:
            await self.async_send_command(CMD_LIGHT)
            self._light_on = True
            self._notify_listeners()

    async def async_turn_off_light(self) -> None:
        """Turn off the light."""
        if self._light_on:
            await self.async_send_command(CMD_LIGHT)
            self._light_on = False
            self._notify_listeners()
