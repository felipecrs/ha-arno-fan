"""Test the Arno Ultimate config flow."""

import asyncio
from collections.abc import Callable, Generator
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.radio_frequency.common import (
    MockRadioFrequencyEntity,
    MockRadioFrequencyReceiverEntity,
)

from custom_components.arno_ultimate.command import ArnoUltimateButton as Button
from custom_components.arno_ultimate.const import (
    CONF_POWER_SWITCH,
    CONF_RECEIVER,
    CONF_REMOTE_ID,
    CONF_TRANSMITTER,
    DOMAIN,
)
from homeassistant.components.radio_frequency import DATA_COMPONENT
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .conftest import RECEIVER, REMOTE, SWITCH, TRANSMITTER, Transmitter, signal

pytestmark = pytest.mark.usefixtures("init_radio_frequency")


@pytest.fixture(autouse=True)
def no_delays() -> Generator[None]:
    """Skip the waits of the test step."""
    with (
        patch("custom_components.arno_ultimate.config_flow.TEST_GAP", 0),
        patch("custom_components.arno_ultimate.config_flow.TEST_POWER_ON_DELAY", 0),
    ):
        yield


async def start(hass: HomeAssistant) -> Any:
    """Start a user flow."""
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def configure(hass: HomeAssistant, result: Any, data: dict[str, Any]) -> Any:
    """Answer a form."""
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


async def choose(hass: HomeAssistant, result: Any, option: str) -> Any:
    """Pick a menu option."""
    return await configure(hass, result, {"next_step_id": option})


async def test_create_entry(
    hass: HomeAssistant,
    rf_entity: MockRadioFrequencyEntity,
    transmitter: Transmitter,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test picking a transmitter, testing it and finishing."""
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {}

    result = await configure(
        hass, result, {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: "0xEF"}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "test"
    assert result["menu_options"] == ["finish", "retry"]
    assert transmitter.buttons == [Button.LIGHT, Button.LIGHT]

    result = await choose(hass, result, "finish")
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Arno Ultimate"
    assert result["data"] == {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: 0xEF}
    entry = entity_registry.async_get(TRANSMITTER)
    assert entry is not None
    assert result["result"].unique_id == f"{entry.id}_ef"


async def test_power_switch_is_turned_on_for_the_test(
    hass: HomeAssistant,
    rf_entity: MockRadioFrequencyEntity,
    transmitter: Transmitter,
    switch_calls: list[ServiceCall],
) -> None:
    """Test that the light is tested with the fan powered."""
    result = await start(hass)

    result = await configure(
        hass,
        result,
        {
            CONF_TRANSMITTER: TRANSMITTER,
            CONF_POWER_SWITCH: SWITCH,
            CONF_REMOTE_ID: "ef",
        },
    )

    assert result["step_id"] == "test"
    assert len(switch_calls) == 1
    assert transmitter.buttons == [Button.LIGHT, Button.LIGHT]
    # Off again, so that the integration starts out knowing the fan's state
    state = hass.states.get(SWITCH)
    assert state is not None
    assert state.state == "off"


async def test_invalid_remote_id(
    hass: HomeAssistant, rf_entity: MockRadioFrequencyEntity, transmitter: Transmitter
) -> None:
    """Test that the remote ID must be one byte of hex."""
    result = await start(hass)

    for value in ("zz", "0x100"):
        result = await configure(
            hass, result, {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: value}
        )
        assert result["errors"] == {CONF_REMOTE_ID: "invalid_remote_id"}

    result = await configure(
        hass, result, {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: "12"}
    )
    assert result["step_id"] == "test"


async def test_no_transmitters(hass: HomeAssistant) -> None:
    """Test that a transmitter is required."""
    result = await start(hass)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_transmitters"


async def test_no_compatible_transmitters(hass: HomeAssistant) -> None:
    """Test that the transmitter must reach 433.92 MHz."""
    await hass.data[DATA_COMPONENT].async_add_entities(
        [MockRadioFrequencyEntity("low", [(314_000_000, 316_000_000)])]
    )

    result = await start(hass)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_compatible_transmitters"


async def test_failed_test_can_be_retried(
    hass: HomeAssistant, rf_entity: MockRadioFrequencyEntity
) -> None:
    """Test a transmitter that fails to send."""

    async def fail(command: Any) -> None:
        raise HomeAssistantError("Offline")

    rf_entity.async_send_command = fail  # type: ignore[method-assign]
    result = await start(hass)
    result = await configure(
        hass, result, {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: "EF"}
    )
    assert result["step_id"] == "test_failed"

    result = await choose(hass, result, "retry")

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"


async def test_already_configured(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    transmitter: Transmitter,
) -> None:
    """Test that a fan is added once."""
    mock_config_entry.add_to_hass(hass)
    result = await start(hass)

    result = await configure(
        hass, result, {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: "EF"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_learn_remote_id(
    hass: HomeAssistant,
    rf_entity: MockRadioFrequencyEntity,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    transmitter: Transmitter,
) -> None:
    """Test taking the remote ID from the remote."""
    result = await start(hass)
    result = await configure(
        hass,
        result,
        {
            CONF_TRANSMITTER: TRANSMITTER,
            CONF_RECEIVER: RECEIVER,
            CONF_REMOTE_ID: "EF",
        },
    )
    assert result["menu_options"] == ["finish", "learn", "retry"]

    result = await choose(hass, result, "learn")
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    await asyncio.sleep(0)
    rf_receiver._handle_received_signal(signal(Button.LIGHT, 0x5A))
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["step_id"] == "test"
    assert result["description_placeholders"] == {"remote_id": "0x5A"}

    result = await choose(hass, result, "finish")
    await hass.async_block_till_done()

    assert result["data"][CONF_REMOTE_ID] == 0x5A
    assert result["data"][CONF_RECEIVER] == RECEIVER


async def test_learn_times_out(
    hass: HomeAssistant,
    rf_entity: MockRadioFrequencyEntity,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    transmitter: Transmitter,
) -> None:
    """Test a remote that is never heard."""
    result = await start(hass)
    result = await configure(
        hass,
        result,
        {
            CONF_TRANSMITTER: TRANSMITTER,
            CONF_RECEIVER: RECEIVER,
            CONF_REMOTE_ID: "EF",
        },
    )

    with patch("custom_components.arno_ultimate.config_flow.LEARN_TIMEOUT", 0.01):
        result = await choose(hass, result, "learn")
        await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["step_id"] == "learn_failed"

    result = await choose(hass, result, "retry")
    assert result["step_id"] == "user"


async def test_reconfigure(
    hass: HomeAssistant,
    with_receiver: None,
    setup_integration: Callable[[], Any],
    entity_registry: er.EntityRegistry,
) -> None:
    """Test dropping the receiver, which removes the remote."""
    entry = await setup_integration()
    assert entity_registry.async_get(REMOTE)

    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    result = await configure(
        hass, result, {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: "0x12"}
    )
    result = await choose(hass, result, "finish")
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: 0x12}
    transmitter_entry = entity_registry.async_get(TRANSMITTER)
    assert transmitter_entry is not None
    assert entry.unique_id == f"{transmitter_entry.id}_12"
    assert entity_registry.async_get(REMOTE) is None


async def test_reconfigure_keeps_a_receiver_that_is_not_loaded(
    hass: HomeAssistant,
    entry_data: dict[str, Any],
    setup_integration: Callable[[], Any],
) -> None:
    """Test that reconfiguring doesn't drop a receiver that is missing."""
    entry_data[CONF_RECEIVER] = RECEIVER
    entry = await setup_integration()

    result = await entry.start_reconfigure_flow(hass)
    assert CONF_RECEIVER in result["data_schema"].schema
    result = await configure(
        hass,
        result,
        {
            CONF_TRANSMITTER: TRANSMITTER,
            CONF_RECEIVER: RECEIVER,
            CONF_REMOTE_ID: "EF",
        },
    )
    result = await choose(hass, result, "retry")
    assert result["step_id"] == "reconfigure"
    result = await configure(
        hass,
        result,
        {
            CONF_TRANSMITTER: TRANSMITTER,
            CONF_RECEIVER: RECEIVER,
            CONF_REMOTE_ID: "EF",
        },
    )
    result = await choose(hass, result, "finish")
    await hass.async_block_till_done()

    assert entry.data[CONF_RECEIVER] == RECEIVER


async def test_reconfigure_to_a_fan_that_is_already_added(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that two entries can't end up as the same fan."""
    entry = await setup_integration()
    transmitter_entry = entity_registry.async_get(TRANSMITTER)
    assert transmitter_entry is not None
    MockConfigEntry(domain=DOMAIN, unique_id=f"{transmitter_entry.id}_12").add_to_hass(
        hass
    )

    result = await entry.start_reconfigure_flow(hass)
    result = await configure(
        hass, result, {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: "12"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_learned_fan_is_already_added(
    hass: HomeAssistant,
    rf_entity: MockRadioFrequencyEntity,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    transmitter: Transmitter,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test learning the ID of a fan that is already added."""
    transmitter_entry = entity_registry.async_get(TRANSMITTER)
    assert transmitter_entry is not None
    MockConfigEntry(domain=DOMAIN, unique_id=f"{transmitter_entry.id}_5a").add_to_hass(
        hass
    )
    result = await start(hass)
    result = await configure(
        hass,
        result,
        {
            CONF_TRANSMITTER: TRANSMITTER,
            CONF_RECEIVER: RECEIVER,
            CONF_REMOTE_ID: "EF",
        },
    )
    result = await choose(hass, result, "learn")
    await asyncio.sleep(0)
    rf_receiver._handle_received_signal(signal(Button.LIGHT, 0x5A))
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_learn_with_a_receiver_that_disappeared(
    hass: HomeAssistant,
    rf_entity: MockRadioFrequencyEntity,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    transmitter: Transmitter,
) -> None:
    """Test a receiver that is gone by the time of learning."""
    result = await start(hass)
    result = await configure(
        hass,
        result,
        {
            CONF_TRANSMITTER: TRANSMITTER,
            CONF_RECEIVER: RECEIVER,
            CONF_REMOTE_ID: "EF",
        },
    )
    await rf_receiver.async_remove()

    result = await choose(hass, result, "learn")
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])

    assert result["step_id"] == "learn_failed"


async def test_a_cleared_field_stays_cleared(
    hass: HomeAssistant,
    with_switch: None,
    setup_integration: Callable[[], Any],
) -> None:
    """Test that an error doesn't bring back a field the user removed."""
    entry = await setup_integration()
    result = await entry.start_reconfigure_flow(hass)

    result = await configure(
        hass, result, {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: "zz"}
    )

    suggested = {
        str(marker): (marker.description or {}).get("suggested_value")
        for marker in result["data_schema"].schema
    }
    assert suggested[CONF_POWER_SWITCH] is None
    assert suggested[CONF_REMOTE_ID] == "zz"
