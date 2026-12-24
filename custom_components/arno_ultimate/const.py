"""Constants for the Arno Ultimate integration."""

from typing import Final

from rf_protocols import ModulationType

DOMAIN: Final = "arno_ultimate"

CONF_POWER_SWITCH: Final = "power_switch"
CONF_RECEIVER: Final = "receiver"
CONF_REMOTE_ID: Final = "remote_id"
CONF_TRANSMITTER: Final = "transmitter"

# The ID the remote of the Ultimate Eco Energy sends
DEFAULT_REMOTE_ID: Final = 0xEF

FREQUENCY: Final = 433_920_000
MODULATION: Final = ModulationType.OOK

SPEED_COUNT: Final = 6

PRESET_SLEEP: Final = "sleep"
# What the presses of the timer button go through, in hours. Zero is off
TIMER_HOURS: Final = (0, 2, 4, 6, 8)
