"""Constants for the Arno Fan integration."""

from typing import Final

from rf_protocols import ModulationType

DOMAIN: Final = "arno_fan"

CONF_LEVERS: Final = "levers"
CONF_POWER_SWITCH: Final = "power_switch"
CONF_RECEIVER: Final = "receiver"
CONF_REMOTE_ID: Final = "remote_id"
CONF_TRANSMITTER: Final = "transmitter"

FREQUENCY: Final = 433_920_000
MODULATION: Final = ModulationType.OOK

PRESET_SLEEP: Final = "sleep"
