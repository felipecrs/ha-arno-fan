"""Test the Arno Fan config flow."""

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

from custom_components.arno_fan.command import ArnoFanCommand
from custom_components.arno_fan.const import (
    CONF_LEVERS,
    CONF_POWER_SWITCH,
    CONF_RECEIVER,
    CONF_REMOTE_ID,
    CONF_TRANSMITTER,
    DOMAIN,
)
from custom_components.arno_fan.models import ArnoFanButton as Button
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
        patch("custom_components.arno_fan.config_flow.TEST_GAP", 0),
        patch("custom_components.arno_fan.config_flow.TEST_POWER_ON_DELAY", 0),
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


async def pick(hass: HomeAssistant, result: Any, **data: str) -> Any:
    """Pick the entities, up to the ways to set the remote's ID."""
    result = await configure(hass, result, {CONF_TRANSMITTER: TRANSMITTER, **data})
    assert result["step_id"] == "remote"
    return result


async def set_levers(hass: HomeAssistant, result: Any, *levers: str) -> Any:
    """Set the remote's ID by its levers."""
    result = await choose(hass, result, "levers")
    return await configure(hass, result, {CONF_LEVERS: list(levers)})


async def type_id(hass: HomeAssistant, result: Any, value: str) -> Any:
    """Set the remote's ID by typing it."""
    result = await choose(hass, result, "manual")
    return await configure(hass, result, {CONF_REMOTE_ID: value})


def suggested(result: Any) -> dict[str, Any]:
    """Return what a form is filled in with."""
    return {
        str(marker): (marker.description or {}).get("suggested_value")
        for marker in result["data_schema"].schema
    }


async def test_create_entry(
    hass: HomeAssistant,
    rf_entity: MockRadioFrequencyEntity,
    transmitter: Transmitter,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test picking a transmitter, testing it and finishing."""
    result = await start(hass)
    assert result["type"] is FlowResultType.FORM
    assert CONF_REMOTE_ID not in result["data_schema"].schema

    result = await pick(hass, result)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["levers", "manual"]
    result = await choose(hass, result, "levers")
    assert result["type"] is FlowResultType.FORM
    assert suggested(result) == {CONF_LEVERS: []}

    # No lever checked sends no key at all
    result = await configure(hass, result, {})
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "test"
    assert result["menu_options"] == ["finish", "retry"]
    assert transmitter.buttons == [Button.LIGHT, Button.LIGHT]

    result = await choose(hass, result, "finish")
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Arno Fan"
    assert result["data"] == {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: 0xEF}
    entry = entity_registry.async_get(TRANSMITTER)
    assert entry is not None
    assert result["result"].unique_id == f"{entry.id}_ef"


@pytest.mark.parametrize(
    ("levers", "remote_id"),
    [
        ([], "0xEF"),
        (["1"], "0xE7"),
        (["2"], "0xEB"),
        (["3"], "0xED"),
        (["4"], "0xEE"),
        (["1", "3"], "0xE5"),
        (["1", "2", "3", "4"], "0xE0"),
    ],
)
async def test_levers(
    hass: HomeAssistant,
    rf_entity: MockRadioFrequencyEntity,
    transmitter: Transmitter,
    levers: list[str],
    remote_id: str,
) -> None:
    """Test the ID that each setting of the levers gives."""
    result = await set_levers(hass, await pick(hass, await start(hass)), *levers)

    assert result["description_placeholders"] == {"remote_id": remote_id}


async def test_power_switch_is_turned_on_for_the_test(
    hass: HomeAssistant,
    rf_entity: MockRadioFrequencyEntity,
    transmitter: Transmitter,
    switch_calls: list[ServiceCall],
) -> None:
    """Test that the light is tested with the fan powered."""
    result = await pick(hass, await start(hass), **{CONF_POWER_SWITCH: SWITCH})
    assert not switch_calls

    result = await set_levers(hass, result)

    assert result["step_id"] == "test"
    assert len(switch_calls) == 1
    assert transmitter.buttons == [Button.LIGHT, Button.LIGHT]
    # Off again, so that the integration starts out knowing the fan's state
    state = hass.states.get(SWITCH)
    assert state is not None
    assert state.state == "off"


@pytest.mark.parametrize(
    ("entities", "turned_on"),
    [
        pytest.param({CONF_POWER_SWITCH: SWITCH}, 1, id="switch_kept"),
        pytest.param({}, 0, id="switch_removed"),
    ],
)
@pytest.mark.usefixtures("with_switch", "with_receiver")
async def test_a_late_echo_of_the_test_leaves_the_power_off(
    hass: HomeAssistant,
    setup_integration: Callable[[], Any],
    rf_entity: MockRadioFrequencyEntity,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    switch_calls: list[ServiceCall],
    entities: dict[str, str],
    turned_on: int,
) -> None:
    """Test that hearing the test late doesn't turn the power on."""
    entry = await setup_integration()
    send = rf_entity.async_send_command

    async def send_and_hear_late(command: ArnoFanCommand) -> None:
        await send(command)
        hass.loop.call_later(
            0.05, rf_receiver._handle_received_signal, signal(Button.LIGHT)
        )

    rf_entity.async_send_command = send_and_hear_late  # type: ignore[method-assign]
    result = await entry.start_reconfigure_flow(hass)
    await set_levers(hass, await pick(hass, result, **entities))
    await asyncio.sleep(0.1)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert len(switch_calls) == turned_on
    state = hass.states.get(SWITCH)
    assert state is not None
    assert state.state == "off"


async def test_typed_id(
    hass: HomeAssistant, rf_entity: MockRadioFrequencyEntity, transmitter: Transmitter
) -> None:
    """Test typing the ID, which must be one byte of hex."""
    result = await choose(hass, await pick(hass, await start(hass)), "manual")
    assert suggested(result) == {CONF_REMOTE_ID: "0xEF"}

    for value in ("zz", "0x100"):
        result = await configure(hass, result, {CONF_REMOTE_ID: value})
        assert result["errors"] == {CONF_REMOTE_ID: "invalid_remote_id"}
        assert suggested(result) == {CONF_REMOTE_ID: value}

    result = await configure(hass, result, {CONF_REMOTE_ID: "12"})
    result = await choose(hass, result, "finish")

    assert result["data"][CONF_REMOTE_ID] == 0x12


async def test_retry_keeps_the_levers(
    hass: HomeAssistant, rf_entity: MockRadioFrequencyEntity, transmitter: Transmitter
) -> None:
    """Test that going back shows the levers as they were tried."""
    result = await set_levers(hass, await pick(hass, await start(hass)), "2")

    result = await choose(hass, result, "retry")
    result = await choose(hass, await pick(hass, result), "levers")

    assert suggested(result) == {CONF_LEVERS: ["2"]}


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
    result = await set_levers(hass, await pick(hass, await start(hass)))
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

    result = await set_levers(hass, await pick(hass, await start(hass)))

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert not transmitter.buttons


async def test_learn_remote_id(
    hass: HomeAssistant,
    rf_entity: MockRadioFrequencyEntity,
    rf_receiver: MockRadioFrequencyReceiverEntity,
    transmitter: Transmitter,
) -> None:
    """Test taking the remote ID from the remote."""
    result = await pick(hass, await start(hass), **{CONF_RECEIVER: RECEIVER})
    assert result["menu_options"] == ["learn", "levers", "manual"]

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
    result = await pick(hass, await start(hass), **{CONF_RECEIVER: RECEIVER})

    with patch("custom_components.arno_fan.config_flow.LEARN_TIMEOUT", 0.01):
        result = await choose(hass, result, "learn")
        await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["step_id"] == "learn_failed"
    assert result["menu_options"] == ["learn", "levers", "retry"]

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

    result = await pick(hass, result)
    assert result["menu_options"] == ["keep", "levers", "manual"]
    result = await type_id(hass, result, "0x12")
    result = await choose(hass, result, "finish")
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {CONF_TRANSMITTER: TRANSMITTER, CONF_REMOTE_ID: 0x12}
    transmitter_entry = entity_registry.async_get(TRANSMITTER)
    assert transmitter_entry is not None
    assert entry.unique_id == f"{transmitter_entry.id}_12"
    assert entity_registry.async_get(REMOTE) is None


async def test_reconfigure_keeps_the_id(
    hass: HomeAssistant,
    entry_data: dict[str, Any],
    switch_calls: list[ServiceCall],
    setup_integration: Callable[[], Any],
) -> None:
    """Test changing the entities of a fan with an ID no lever setting sends."""
    entry_data[CONF_REMOTE_ID] = 0x12
    entry = await setup_integration()

    result = await entry.start_reconfigure_flow(hass)
    result = await pick(hass, result, **{CONF_POWER_SWITCH: SWITCH})
    # What was tried before going back is not what "keep" keeps
    result = await set_levers(hass, result)
    result = await choose(hass, result, "retry")
    result = await pick(hass, result, **{CONF_POWER_SWITCH: SWITCH})
    result = await choose(hass, result, "keep")
    result = await choose(hass, result, "finish")
    await hass.async_block_till_done()

    assert entry.data == {
        CONF_TRANSMITTER: TRANSMITTER,
        CONF_POWER_SWITCH: SWITCH,
        CONF_REMOTE_ID: 0x12,
    }


@pytest.mark.parametrize(
    ("remote_id", "levers"),
    [(0xEF, []), (0xE5, ["1", "3"]), (0x12, [])],
)
async def test_reconfigure_shows_the_levers(
    hass: HomeAssistant,
    entry_data: dict[str, Any],
    setup_integration: Callable[[], Any],
    remote_id: int,
    levers: list[str],
) -> None:
    """Test that the levers start as the current ID has them."""
    entry_data[CONF_REMOTE_ID] = remote_id
    entry = await setup_integration()

    result = await entry.start_reconfigure_flow(hass)
    result = await choose(hass, await pick(hass, result), "levers")

    assert suggested(result) == {CONF_LEVERS: levers}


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
    result = await pick(hass, result, **{CONF_RECEIVER: RECEIVER})
    result = await choose(hass, result, "keep")
    result = await choose(hass, result, "retry")
    assert result["step_id"] == "reconfigure"
    result = await pick(hass, result, **{CONF_RECEIVER: RECEIVER})
    result = await choose(hass, result, "keep")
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
    result = await type_id(hass, await pick(hass, result), "12")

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
    result = await pick(hass, await start(hass), **{CONF_RECEIVER: RECEIVER})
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
    result = await pick(hass, await start(hass), **{CONF_RECEIVER: RECEIVER})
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
    """Test that going back doesn't restore a field the user removed."""
    entry = await setup_integration()
    result = await entry.start_reconfigure_flow(hass)

    result = await choose(hass, await pick(hass, result), "keep")
    result = await choose(hass, result, "retry")

    assert suggested(result)[CONF_POWER_SWITCH] is None
