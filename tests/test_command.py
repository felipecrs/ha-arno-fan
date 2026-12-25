"""Test the RF protocol against codes learned from the fan's remote."""

from dataclasses import replace

import pytest
from pytest_homeassistant.common import load_json_object_fixture

from custom_components.arno_fan.command import (
    ArnoFanCommand,
    decode_button,
    decode_remote_id,
)
from custom_components.arno_fan.const import DOMAIN
from custom_components.arno_fan.models import ULTIMATE_VX10, ArnoFanButton
from script.decode import broadlink_timings

_FRAME = 48  # durations of one frame: 8 preamble pairs and 16 bits


def forged(code: int) -> ArnoFanCommand:
    """Return a press that sends a byte no button of the remote has."""
    model = replace(
        ULTIMATE_VX10,
        buttons={**ULTIMATE_VX10.buttons, ArnoFanButton.LIGHT: code},
    )
    return ArnoFanCommand(model=model, remote_id=0xEF, button=ArnoFanButton.LIGHT)


def learned(name: str) -> list[int]:
    """Return a learned Broadlink code as signed microseconds."""
    return broadlink_timings(
        load_json_object_fixture("learned_codes.json", DOMAIN)[name]
    )


BUTTONS = [
    pytest.param(name, button, id=name)
    for name, button in (
        ("light", ArnoFanButton.LIGHT),
        ("power", ArnoFanButton.POWER),
        ("increase", ArnoFanButton.INCREASE),
        ("decrease", ArnoFanButton.DECREASE),
        ("direction", ArnoFanButton.DIRECTION),
    )
]


@pytest.mark.parametrize(
    ("name", "levers_up"),
    [("none", []), ("1", [1]), ("2", [2]), ("3", [3]), ("4", [4])],
)
def test_lever_order(name: str, levers_up: list[int]) -> None:
    """Test the levers against captures of a VX10 remote with one of them up."""
    code = load_json_object_fixture("lever_codes.json", DOMAIN)[name]

    remote_id = decode_remote_id(broadlink_timings(code), ULTIMATE_VX10)

    assert remote_id == ULTIMATE_VX10.remote_id(levers_up)


@pytest.mark.parametrize(("name", "button"), BUTTONS)
def test_decode_learned_code(name: str, button: ArnoFanButton) -> None:
    """Test that what a receiver hears is decoded."""
    timings = learned(name)

    assert decode_button(timings, ULTIMATE_VX10, 0xEF) is button
    assert decode_remote_id(timings, ULTIMATE_VX10) == 0xEF
    # A receiver may report the other polarity
    assert decode_button([-timing for timing in timings], ULTIMATE_VX10, 0xEF) is button
    assert decode_button(timings, ULTIMATE_VX10, 0xEE) is None


@pytest.mark.parametrize(("name", "button"), BUTTONS)
def test_encoder_matches_learned_code(name: str, button: ArnoFanButton) -> None:
    """Test that a frame matches the learned one, in duration and polarity."""
    timings = learned(name)
    command = ArnoFanCommand(model=ULTIMATE_VX10, remote_id=0xEF, button=button)
    # The second frame follows a whole sync mark, like the learned ones
    encoded = command.get_raw_timings()[1 + _FRAME : 1 + 2 * _FRAME]

    # A whole learned frame is between two sync marks
    start = next(
        index + 1
        for index, timing in enumerate(timings[:-_FRAME])
        if 3000 < timing < 6000 and 3000 < timings[index + _FRAME] < 6000
    )
    for expected, actual in zip(timings[start : start + _FRAME], encoded, strict=True):
        assert (actual > 0) == (expected > 0)
        assert abs(actual - expected) <= 100


def test_command() -> None:
    """Test the shape of a press."""
    command = ArnoFanCommand(
        model=ULTIMATE_VX10, remote_id=0xEF, button=ArnoFanButton.LIGHT
    )
    timings = command.get_raw_timings()

    assert command.frequency == 433_920_000
    assert command.repeat_count == 0
    assert len(timings) == 1 + 12 * _FRAME
    # Marks and spaces alternate, starting with a mark
    assert all((timing > 0) == (index % 2 == 0) for index, timing in enumerate(timings))


@pytest.mark.parametrize("button", list(ArnoFanButton))
def test_decode_partial_signal(button: ArnoFanButton) -> None:
    """Test that a signal caught midway still decodes."""
    timings = ArnoFanCommand(
        model=ULTIMATE_VX10, remote_id=0x12, button=button
    ).get_raw_timings()

    assert decode_button(timings[20:110], ULTIMATE_VX10, 0x12) is button
    assert decode_remote_id(timings[20:110], ULTIMATE_VX10) == 0x12


@pytest.mark.parametrize(
    "timings",
    [
        pytest.param([], id="empty"),
        pytest.param([1000, -900] * 40, id="preamble_only"),
        pytest.param([350, -1050] * 40, id="other_protocol"),
        pytest.param([1035, -914] * 8 + [-365, 1553] * 4, id="short_frame"),
        pytest.param([1035, -914] * 8 + [-1370, 1553] * 16, id="bad_bits"),
    ],
)
def test_decode_noise(timings: list[int]) -> None:
    """Test that signals of other devices are ignored."""
    assert decode_button(timings, ULTIMATE_VX10, 0xEF) is None
    assert decode_remote_id(timings, ULTIMATE_VX10) is None


def test_decode_unknown_button() -> None:
    """Test that a frame with another command isn't a press."""
    timings = forged(0x01).get_raw_timings()

    assert decode_button(timings, ULTIMATE_VX10, 0xEF) is None


def test_decode_press_with_a_bad_frame() -> None:
    """Test that one odd frame among the good ones doesn't spoil a press."""
    timings = ArnoFanCommand(
        model=ULTIMATE_VX10, remote_id=0xEF, button=ArnoFanButton.LIGHT
    ).get_raw_timings()
    odd = forged(0x54)
    between = 1 + _FRAME

    mixed = timings[:between] + odd.get_raw_timings()[1:between] + timings[between:]

    assert decode_button(mixed, ULTIMATE_VX10, 0xEF) is ArnoFanButton.LIGHT
