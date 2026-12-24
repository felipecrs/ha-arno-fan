"""Arno Ultimate Fan integration for Home Assistant.

Configured via configuration.yaml under the ``arno_ultimate`` domain.
Creates a fan entity and a light entity for each configured device.

Example minimal configuration (uses Broadlink learned codes by device name):

  arno_ultimate:
    devices:
      - name: Ventilador do escritório
        remote_entity: remote.controle_do_escritorio
        device_name: ventilador_do_escritorio

Example minimal configuration (uses built-in default IR codes):

  arno_ultimate:
    devices:
      - name: Ventilador do escritório
        remote_entity: remote.controle_do_escritorio

Example full configuration:

  arno_ultimate:
    devices:
      - name: Ventilador do escritório
        remote_entity: remote.controle_do_escritorio
        device_name: ventilador_do_escritorio
        unique_id: my_fan
        speed_count: 6
        power_switch: switch.mini_do_escritorio
        power_sensor: sensor.some_power_sensor
        power_sensor_fan_threshold: 5
        power_sensor_light_threshold: 20
        commands:
          light: "base64..."
          on_off: "base64..."
          increase: "base64..."
          decrease: "base64..."
          direction: "base64..."
        timings:
          command_cooldown: 1
          startup_cooldown: 3
          stop_grace_period: 8
          stop_blocked_period: 17
          direction_blocked_period: 25
"""

import logging

import voluptuous as vol
from homeassistant.const import CONF_DEVICES, CONF_NAME, CONF_UNIQUE_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.discovery import async_load_platform
from homeassistant.helpers.typing import ConfigType

from .const import (
    CMD_DECREASE,
    CMD_DIRECTION,
    CMD_INCREASE,
    CMD_LIGHT,
    CMD_ON_OFF,
    CONF_COMMANDS,
    CONF_DEVICE_NAME,
    CONF_POWER_SENSOR,
    CONF_POWER_SENSOR_FAN_THRESHOLD,
    CONF_POWER_SENSOR_LIGHT_THRESHOLD,
    CONF_POWER_SWITCH,
    CONF_REMOTE_ENTITY,
    CONF_SPEED_COUNT,
    CONF_TIMINGS,
    DEFAULT_COMMAND_COOLDOWN,
    DEFAULT_COMMANDS,
    DEFAULT_DIRECTION_BLOCKED_PERIOD,
    DEFAULT_POWER_SENSOR_FAN_THRESHOLD,
    DEFAULT_POWER_SENSOR_LIGHT_THRESHOLD,
    DEFAULT_SPEED_COUNT,
    DEFAULT_STARTUP_COOLDOWN,
    DEFAULT_STOP_BLOCKED_PERIOD,
    DEFAULT_STOP_GRACE_PERIOD,
    DOMAIN,
    TIMING_COMMAND_COOLDOWN,
    TIMING_DIRECTION_BLOCKED_PERIOD,
    TIMING_STARTUP_COOLDOWN,
    TIMING_STOP_BLOCKED_PERIOD,
    TIMING_STOP_GRACE_PERIOD,
)
from .coordinator import ArnoUltimateDevice

_LOGGER = logging.getLogger(__name__)

COMMANDS_SCHEMA = vol.Schema(
    {
        vol.Optional(CMD_LIGHT): vol.Any(cv.string, [cv.string]),
        vol.Optional(CMD_ON_OFF): vol.Any(cv.string, [cv.string]),
        vol.Optional(CMD_INCREASE): vol.Any(cv.string, [cv.string]),
        vol.Optional(CMD_DECREASE): vol.Any(cv.string, [cv.string]),
        vol.Optional(CMD_DIRECTION): vol.Any(cv.string, [cv.string]),
    }
)

TIMINGS_SCHEMA = vol.Schema(
    {
        vol.Optional(
            TIMING_COMMAND_COOLDOWN, default=DEFAULT_COMMAND_COOLDOWN
        ): vol.Coerce(float),
        vol.Optional(
            TIMING_STARTUP_COOLDOWN, default=DEFAULT_STARTUP_COOLDOWN
        ): vol.Coerce(float),
        vol.Optional(
            TIMING_STOP_GRACE_PERIOD, default=DEFAULT_STOP_GRACE_PERIOD
        ): vol.Coerce(float),
        vol.Optional(
            TIMING_STOP_BLOCKED_PERIOD, default=DEFAULT_STOP_BLOCKED_PERIOD
        ): vol.Coerce(float),
        vol.Optional(
            TIMING_DIRECTION_BLOCKED_PERIOD, default=DEFAULT_DIRECTION_BLOCKED_PERIOD
        ): vol.Coerce(float),
    }
)

DEVICE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): cv.string,
        vol.Required(CONF_REMOTE_ENTITY): cv.entity_id,
        vol.Optional(CONF_DEVICE_NAME): cv.string,
        vol.Optional(CONF_UNIQUE_ID): cv.string,
        vol.Optional(CONF_SPEED_COUNT, default=DEFAULT_SPEED_COUNT): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=20)
        ),
        vol.Optional(CONF_POWER_SWITCH): cv.entity_id,
        vol.Optional(CONF_POWER_SENSOR): cv.entity_id,
        vol.Optional(
            CONF_POWER_SENSOR_FAN_THRESHOLD,
            default=DEFAULT_POWER_SENSOR_FAN_THRESHOLD,
        ): vol.Coerce(float),
        vol.Optional(
            CONF_POWER_SENSOR_LIGHT_THRESHOLD,
            default=DEFAULT_POWER_SENSOR_LIGHT_THRESHOLD,
        ): vol.Coerce(float),
        vol.Optional(CONF_COMMANDS, default={}): COMMANDS_SCHEMA,
        vol.Optional(CONF_TIMINGS, default={}): TIMINGS_SCHEMA,
    }
)

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required(CONF_DEVICES): vol.All(
                    cv.ensure_list, [DEVICE_SCHEMA]
                ),
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Arno Ultimate integration from configuration.yaml."""
    hass.data.setdefault(DOMAIN, {})

    domain_config = config.get(DOMAIN)
    if domain_config is None:
        return True

    for device_conf in domain_config[CONF_DEVICES]:
        name = device_conf[CONF_NAME]
        commands = {**DEFAULT_COMMANDS, **device_conf.get(CONF_COMMANDS, {})}
        timings = device_conf.get(CONF_TIMINGS, {})

        device = ArnoUltimateDevice(
            hass=hass,
            name=name,
            remote_entity=device_conf[CONF_REMOTE_ENTITY],
            device_name=device_conf.get(CONF_DEVICE_NAME),
            commands=commands,
            speed_count=device_conf[CONF_SPEED_COUNT],
            power_switch=device_conf.get(CONF_POWER_SWITCH),
            power_sensor=device_conf.get(CONF_POWER_SENSOR),
            power_sensor_fan_threshold=device_conf[CONF_POWER_SENSOR_FAN_THRESHOLD],
            power_sensor_light_threshold=device_conf[CONF_POWER_SENSOR_LIGHT_THRESHOLD],
            timings=timings,
        )

        hass.data[DOMAIN][name] = device
        await device.async_start()

        discovery_info = {
            "name": name,
            "unique_id": device_conf.get(CONF_UNIQUE_ID),
        }

        hass.async_create_task(
            async_load_platform(hass, "fan", DOMAIN, discovery_info, config)
        )
        hass.async_create_task(
            async_load_platform(hass, "light", DOMAIN, discovery_info, config)
        )

    return True
