"""Print what captured signals of a fan's remote say.

    uv run python -m script.decode CAPTURE [CAPTURE ...]

A capture is a Broadlink code, with or without "b64:" in front, or the durations
of a raw dump in microseconds, separated by commas. The lines of an ESPHome log
can be pasted as they are, in quotes.
"""

import base64
from collections import Counter
import re
import sys

from custom_components.arno_fan.command import decode_words
from custom_components.arno_fan.models import ULTIMATE_VX10

# Microseconds in a unit of a Broadlink code
_TICK = 8192 / 269


def broadlink_timings(code: str) -> list[int]:
    """Return a Broadlink code as signed microseconds."""
    packet = base64.b64decode(code.removeprefix("b64:"))
    # 0xb1 packets carry the carrier before the pulses
    index = 8 if packet[0] == 0xB1 else 4
    end = 4 + int.from_bytes(packet[2:4], "little")
    timings: list[int] = []
    while index < end:
        value = packet[index]
        index += 1
        if value == 0:
            value = int.from_bytes(packet[index : index + 2], "big")
            index += 2
        duration = round(value * _TICK)
        timings.append(-duration if len(timings) % 2 else duration)
    # In a learned code, byte 1 says how often the pulses are sent again. It may
    # hold a single frame that starts in the middle, so read the pulses twice
    if packet[0] != 0xB1 and packet[1]:
        timings *= 2
    return timings


def describe(word: int) -> str:
    """Return what the 16 bits of a frame say."""
    remote_id, code = word >> 8, word & 0xFF
    button = next(
        (name for name, value in ULTIMATE_VX10.buttons.items() if value == code),
        "unknown",
    )
    if remote_id >> 4 == ULTIMATE_VX10.remote_id_prefix:
        up = ", ".join(map(str, ULTIMATE_VX10.levers_up(remote_id))) or "none"
        levers = f"levers up: {up}"
    else:
        levers = "not a setting of the levers"
    return f"ID 0x{remote_id:02X} ({levers}), button 0x{code:02X} ({button})"


def main(captures: list[str]) -> None:
    """Print the frames of each capture."""
    for number, capture in enumerate(captures, 1):
        if "," in capture:
            # Without the colors and the "[time][level][tag]" of a log
            dump = re.sub(r"\x1b\[[\d;]*m|\[[^\]]*\]", " ", capture)
            timings = [int(value) for value in re.findall(r"-?\d+", dump)]
        else:
            timings = broadlink_timings(capture)
        words = Counter(decode_words(timings))
        if not words:
            print(f"{number}: no frame of this protocol")
        for word, frames in words.most_common():
            print(f"{number}: {describe(word)}, {frames} frames")


if __name__ == "__main__":
    main(sys.argv[1:])
