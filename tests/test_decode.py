"""Test the script that reads captures for a contributor."""

import base64

import pytest
from pytest_homeassistant.common import load_json_object_fixture

from custom_components.arno_fan.command import ArnoFanCommand
from custom_components.arno_fan.const import DOMAIN
from custom_components.arno_fan.models import ULTIMATE_VX10, ArnoFanButton
from script.decode import main

_TIMINGS = ArnoFanCommand(
    model=ULTIMATE_VX10, remote_id=0xEB, button=ArnoFanButton.LIGHT
).get_raw_timings()
_LIGHT = "ID 0xEB (levers up: 2), button 0x55 (light)"


def test_one_frame_broadlink_code(capsys: pytest.CaptureFixture[str]) -> None:
    """Test a learned code that holds one frame, starting inside it."""
    frame = _TIMINGS[1:49]
    pulses = b"".join(
        b"\x00" + units.to_bytes(2, "big") if units > 255 else bytes([units])
        for units in (round(abs(t) * 269 / 8192) for t in frame[20:] + frame[:20])
    )
    # RF 433 MHz, sent 6 more times
    packet = bytes([0xB2, 6]) + len(pulses).to_bytes(2, "little") + pulses

    main(["b64:" + base64.b64encode(packet).decode()])

    assert capsys.readouterr().out == f"1: {_LIGHT}, 1 frames\n"


def test_captured_code(capsys: pytest.CaptureFixture[str]) -> None:
    """Test a capture that has the carrier before its pulses."""
    main([load_json_object_fixture("learned_codes.json", DOMAIN)["power"]])

    assert capsys.readouterr().out == (
        "1: ID 0xEF (levers up: none), button 0xAA (power), 7 frames\n"
    )


def test_esphome_log(capsys: pytest.CaptureFixture[str]) -> None:
    """Test a raw dump pasted with the prefixes of an ESPHome log."""
    lines = [
        "[12:34:56][I][remote.raw:028]:   "
        + ", ".join(map(str, _TIMINGS[start : start + 41]))
        + ","
        for start in range(0, len(_TIMINGS), 41)
    ]
    lines[0] = lines[0].replace("  ", " Received Raw:", 1)
    colored = "\n".join(f"\x1b[0;32m{line}\x1b[0m" for line in lines)

    main([colored, "100, -100", str(_TIMINGS)])

    assert capsys.readouterr().out == (
        f"1: {_LIGHT}, 6 frames\n2: no frame of this protocol\n3: {_LIGHT}, 6 frames\n"
    )
