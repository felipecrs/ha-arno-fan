"""What can differ from one model of fan to another.

Only models that somebody tried on a fan are here. The shape of the radio
frames is in command.py, shared by all of them.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from homeassistant.components.fan import DIRECTION_FORWARD, DIRECTION_REVERSE


class ArnoFanButton(StrEnum):
    """A button of the remote."""

    LIGHT = "light"
    POWER = "power"
    INCREASE = "increase"
    DECREASE = "decrease"
    DIRECTION = "direction"
    SLEEP = "sleep"
    TIMER = "timer"


@dataclass(frozen=True, kw_only=True)
class FanModel:
    """A model of fan and its remote."""

    # What the device page shows after the manufacturer
    name: str
    # The second byte that a press of each button sends
    buttons: Mapping[ArnoFanButton, int]
    # The first byte is these 4 bits, then one bit for each lever of the remote
    remote_id_prefix: int
    speed_count: int
    # What the presses of the timer button go through, in hours. Zero is off
    timer_hours: tuple[int, ...]

    # Seconds the fan needs before it takes the next press
    power_on_delay: float
    command_delay: float
    turn_on_delay: float
    # A fan that is turned off coasts for coast_time. It takes being turned on
    # again for stop_grace, then not until it has stopped
    stop_grace: float
    coast_time: float
    # A fan turned on while it coasts takes only power until it runs again
    restart_delay: float
    # Nothing is sent while the direction inverts
    direction_block: float

    # Through its power alone, as for a lost remote. A cut of reset_time starts
    # over, with the light lit and the motor stopped. Then each burst of cuts,
    # flick_time off and as long on, moves a step on
    reset_time: float
    first_burst_delay: float
    flick_time: float
    burst_flicks: int
    burst_gap: float
    # The light and the direction the motor runs with after 1, 2, ... bursts
    burst_states: tuple[tuple[bool, str], ...]

    def remote_id(self, levers_up: Iterable[int] = ()) -> int:
        """Return the ID of a remote from the numbers of its levers that are up."""
        # Lever 1 is the highest bit, and a lever that is up sends a 0
        cleared = sum(8 >> (lever - 1) for lever in set(levers_up))
        return self.remote_id_prefix << 4 | (0x0F & ~cleared)

    def levers_up(self, remote_id: int) -> list[int]:
        """Return the levers that are up on the remote with an ID.

        Empty for an ID that no setting of the levers sends.
        """
        if remote_id >> 4 != self.remote_id_prefix:
            return []
        return [lever for lever in range(1, 5) if not remote_id & 8 >> (lever - 1)]


ULTIMATE_VX10: Final = FanModel(
    name="Ultimate VX10",
    buttons={
        ArnoFanButton.LIGHT: 0x55,
        ArnoFanButton.POWER: 0xAA,
        ArnoFanButton.INCREASE: 0x0F,
        ArnoFanButton.DECREASE: 0xF0,
        ArnoFanButton.DIRECTION: 0x33,
        ArnoFanButton.SLEEP: 0x66,
        ArnoFanButton.TIMER: 0xCC,
    },
    remote_id_prefix=0xE,
    speed_count=6,
    timer_hours=(0, 2, 4, 6, 8),
    power_on_delay=1,
    command_delay=1,
    turn_on_delay=3,
    stop_grace=8,
    coast_time=25,
    # An estimate, not a measured time
    restart_delay=10,
    direction_block=25,
    reset_time=3,
    first_burst_delay=1.5,
    flick_time=0.6,
    burst_flicks=3,
    # Not measured: the fan was only seen to take bursts tens of seconds apart
    burst_gap=10,
    burst_states=(
        (True, DIRECTION_FORWARD),
        (False, DIRECTION_FORWARD),
        (False, DIRECTION_REVERSE),
        (True, DIRECTION_REVERSE),
    ),
)
