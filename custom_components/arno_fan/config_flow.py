"""Config flow for the Arno Fan integration."""

import asyncio
from typing import Any, override

import probatio

from homeassistant.components.radio_frequency import (
    RadioFrequencyReceivedSignal,
    async_get_receivers,
    async_get_transmitters,
    async_send_command,
    async_subscribe_receiver,
)
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_ON,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, selector

from .command import ArnoFanCommand, decode_remote_id
from .const import (
    CONF_LEVERS,
    CONF_POWER_SWITCH,
    CONF_RECEIVER,
    CONF_REMOTE_ID,
    CONF_TRANSMITTER,
    DOMAIN,
    FREQUENCY,
    MODULATION,
)
from .controller import ECHO_WINDOW
from .models import ULTIMATE_VX10, ArnoFanButton

# Seconds between the two presses of the test
TEST_GAP = 1.5
# Seconds the fan needs after the power switch turns on
TEST_POWER_ON_DELAY = 2
# Seconds to wait for a press of the remote
LEARN_TIMEOUT = 60


def _parse_remote_id(value: str) -> int:
    """Return a remote ID written in hex, such as EF or 0xEF."""
    remote_id = int(value.strip(), 16)
    if not 0 <= remote_id <= 0xFF:
        raise ValueError
    return remote_id


class ArnoFanConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Arno Fan."""

    def __init__(self) -> None:
        """Initialize the flow."""
        self._model = ULTIMATE_VX10
        self._data: dict[str, Any] = {}
        self._transmitter_id = ""
        # What the forms of the remote start from: all levers down
        self._remote_id = self._model.remote_id()
        self._learn_task: asyncio.Task[int | None] | None = None

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the entities of a new fan."""
        return await self._async_step_picker("user", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the entities of a fan."""
        if not self._data:
            self._data = dict(self._get_reconfigure_entry().data)
            self._remote_id = self._data[CONF_REMOTE_ID]
        return await self._async_step_picker("reconfigure", user_input)

    async def _async_step_picker(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        try:
            transmitters = async_get_transmitters(self.hass, FREQUENCY, MODULATION)
        except HomeAssistantError:
            return self.async_abort(reason="no_transmitters")
        if not transmitters:
            return self.async_abort(
                reason="no_compatible_transmitters",
                description_placeholders={
                    "frequency": f"{FREQUENCY / 1_000_000} MHz",
                    "modulation": MODULATION.name,
                },
            )
        try:
            receivers = async_get_receivers(self.hass, FREQUENCY, MODULATION)
        except HomeAssistantError:
            receivers = []
        # Keep the chosen receiver while its integration isn't loaded
        if (current := self._data.get(CONF_RECEIVER)) and current not in receivers:
            receivers = [*receivers, current]

        if user_input is not None:
            entity_entry = er.async_get(self.hass).async_get(
                user_input[CONF_TRANSMITTER]
            )
            assert entity_entry is not None
            self._data = {**user_input, CONF_TRANSMITTER: entity_entry.entity_id}
            self._transmitter_id = entity_entry.id
            return await self.async_step_remote()

        schema: dict[probatio.Marker, Any] = {
            probatio.Required(CONF_TRANSMITTER): selector.EntitySelector(
                selector.EntitySelectorConfig(include_entities=transmitters)
            ),
        }
        if receivers:
            schema[probatio.Optional(CONF_RECEIVER)] = selector.EntitySelector(
                selector.EntitySelectorConfig(include_entities=receivers)
            )
        schema[probatio.Optional(CONF_POWER_SWITCH)] = selector.EntitySelector(
            selector.EntitySelectorConfig(domain=SWITCH_DOMAIN)
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema(schema), self._data
            ),
        )

    async def async_step_remote(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the ways to set the ID of the remote, the easiest first."""
        menu_options = ["levers", "manual"]
        if CONF_RECEIVER in self._data:
            menu_options.insert(0, "learn")
        if self.source == SOURCE_RECONFIGURE:
            menu_options.insert(0, "keep")
        return self.async_show_menu(step_id="remote", menu_options=menu_options)

    async def async_step_keep(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Leave the ID of the remote as it is."""
        return await self._async_use_remote_id(
            self._get_reconfigure_entry().data[CONF_REMOTE_ID]
        )

    async def async_step_levers(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Take the ID from how the levers of the remote are set."""
        if user_input is not None:
            return await self._async_use_remote_id(
                self._model.remote_id(int(lever) for lever in user_input[CONF_LEVERS])
            )
        levers = selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=["1", "2", "3", "4"],
                multiple=True,
                mode=selector.SelectSelectorMode.LIST,
                translation_key=CONF_LEVERS,
            )
        )
        return self.async_show_form(
            step_id="levers",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema({probatio.Optional(CONF_LEVERS, default=[]): levers}),
                {
                    CONF_LEVERS: [
                        str(lever) for lever in self._model.levers_up(self._remote_id)
                    ]
                },
            ),
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Take the ID as typed, for a remote the other ways don't cover."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                remote_id = _parse_remote_id(user_input[CONF_REMOTE_ID])
            except ValueError:
                errors[CONF_REMOTE_ID] = "invalid_remote_id"
            else:
                return await self._async_use_remote_id(remote_id)
        return self.async_show_form(
            step_id="manual",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema(
                    {probatio.Required(CONF_REMOTE_ID): selector.TextSelector()}
                ),
                user_input or {CONF_REMOTE_ID: f"0x{self._remote_id:02X}"},
            ),
            errors=errors,
        )

    async def _async_use_remote_id(self, remote_id: int) -> ConfigFlowResult:
        """Abort if another entry is this fan, else test the ID on it."""
        self._remote_id = self._data[CONF_REMOTE_ID] = remote_id
        unique_id = f"{self._transmitter_id}_{remote_id:02x}"
        await self.async_set_unique_id(unique_id)
        if self.source != SOURCE_RECONFIGURE:
            self._abort_if_unique_id_configured()
        else:
            existing = self.hass.config_entries.async_entry_for_domain_unique_id(
                DOMAIN, unique_id
            )
            if existing and existing.entry_id != self._get_reconfigure_entry().entry_id:
                raise AbortFlow("already_configured")
        return await self.async_step_test()

    async def async_step_test(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Toggle the light twice and ask whether it did."""
        try:
            await self._async_toggle_light_twice()
        except HomeAssistantError:
            return await self.async_step_test_failed()
        return self.async_show_menu(
            step_id="test",
            menu_options=["finish", "retry"],
            description_placeholders={
                "remote_id": f"0x{self._data[CONF_REMOTE_ID]:02X}"
            },
        )

    async def async_step_test_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer to pick the entities again."""
        return self.async_show_menu(step_id="test_failed", menu_options=["retry"])

    async def _async_toggle_light_twice(self) -> None:
        """Toggle the light and back, powering the fan up for it if needed."""
        power_switch = self._data.get(CONF_POWER_SWITCH)
        power_up = power_switch is not None and not self.hass.states.is_state(
            power_switch, STATE_ON
        )
        if power_up:
            await self._async_call_switch(SERVICE_TURN_ON)
            await asyncio.sleep(TEST_POWER_ON_DELAY)
        command = ArnoFanCommand(
            model=self._model,
            remote_id=self._data[CONF_REMOTE_ID],
            button=ArnoFanButton.LIGHT,
        )
        try:
            await async_send_command(self.hass, self._data[CONF_TRANSMITTER], command)
            await asyncio.sleep(TEST_GAP)
            await async_send_command(self.hass, self._data[CONF_TRANSMITTER], command)
        finally:
            # Powering up lit the light, which the integration wouldn't know
            if power_up:
                # A receiver that hears the test only once the power is off
                # takes it for the remote, and turns the power on again
                await asyncio.sleep(ECHO_WINDOW)
                await self._async_call_switch(SERVICE_TURN_OFF)

    async def _async_call_switch(self, service: str) -> None:
        await self.hass.services.async_call(
            SWITCH_DOMAIN,
            service,
            {ATTR_ENTITY_ID: self._data[CONF_POWER_SWITCH]},
            blocking=True,
        )

    async def async_step_learn(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Wait for a press of the remote and take its ID."""
        if self._learn_task is None:
            self._learn_task = self.hass.async_create_task(
                self._async_learn_remote_id(), eager_start=False
            )
        if not self._learn_task.done():
            return self.async_show_progress(
                step_id="learn",
                progress_action="learn",
                progress_task=self._learn_task,
            )
        remote_id = self._learn_task.result()
        self._learn_task = None
        if remote_id is None:
            return self.async_show_progress_done(next_step_id="learn_failed")
        self._remote_id = remote_id
        return self.async_show_progress_done(next_step_id="learned")

    async def _async_learn_remote_id(self) -> int | None:
        remote_id: asyncio.Future[int] = self.hass.loop.create_future()

        @callback
        def handle_signal(signal: RadioFrequencyReceivedSignal) -> None:
            learned = decode_remote_id(signal.timings, self._model)
            if learned is not None and not remote_id.done():
                remote_id.set_result(learned)

        try:
            unsubscribe = async_subscribe_receiver(
                self.hass, self._data[CONF_RECEIVER], handle_signal
            )
        except HomeAssistantError:
            return None
        try:
            async with asyncio.timeout(LEARN_TIMEOUT):
                return await remote_id
        except TimeoutError:
            return None
        finally:
            unsubscribe()

    async def async_step_learned(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Test the fan with the learned ID."""
        return await self._async_use_remote_id(self._remote_id)

    async def async_step_learn_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer to wait for the remote again, or to do without it."""
        return self.async_show_menu(
            step_id="learn_failed", menu_options=["learn", "levers", "retry"]
        )

    async def async_step_retry(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Go back to picking the entities."""
        if self.source == SOURCE_RECONFIGURE:
            return await self.async_step_reconfigure()
        return await self.async_step_user()

    async def async_step_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create or update the config entry."""
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(),
                data=self._data,
                unique_id=self.unique_id,
            )
        return self.async_create_entry(title="Arno Fan", data=self._data)
