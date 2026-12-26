"""The RF protocol of an Arno fan's remote.

433.92 MHz OOK. A press is a sync mark followed by the same frame repeated. A
frame is 8 preamble pairs and then 16 bits, the first byte being the ID of the
remote and the second the button. Preamble pairs and bits are a space followed
by a mark: a long space and a short mark is a one, a short space and a long mark
is a zero. The sync mark of the next frame is part of the mark of the last bit.
"""

from collections import Counter
from typing import Final, override

from rf_protocols import RadioFrequencyCommand

from .const import FREQUENCY, MODULATION
from .models import ArnoFanButton, FanModel

# Durations in microseconds, as a Broadlink RM4 Pro learned them from the remote
_PREAMBLE_PAIRS: Final = 8
_PREAMBLE: Final = (-914, 1035)
_ONE: Final = (-1370, 548)
_ZERO: Final = (-365, 1553)
_SYNC: Final = 3807
_BITS: Final = 16
# The remote sends 4 to 9 frames for a short press, and the fan counts a long one
# once. More frames only give the fan more chances to catch a weak signal
_FRAMES: Final = 12


# TODO: use the encoder of rf-protocols and remove this one once
# https://github.com/home-assistant-libs/rf-protocols/pull/27 is merged and
# released, and Home Assistant ships that release. Raise the minimum Home
# Assistant version in hacs.json then
class ArnoFanCommand(RadioFrequencyCommand):
    """One press of a button of the remote."""

    def __init__(
        self, *, model: FanModel, remote_id: int, button: ArnoFanButton
    ) -> None:
        """Initialize the command."""
        super().__init__(frequency=FREQUENCY, modulation=MODULATION)
        self.model = model
        self.remote_id = remote_id
        self.button = button

    @override
    def get_raw_timings(self) -> list[int]:
        """Return all the frames of the press, so no transmitter adds a gap."""
        word = self.remote_id << 8 | self.model.buttons[self.button]
        frame = [*_PREAMBLE * _PREAMBLE_PAIRS]
        for shift in reversed(range(_BITS)):
            frame += _ONE if word >> shift & 1 else _ZERO
        frame[-1] += _SYNC
        return [_SYNC, *frame * _FRAMES]


def decode_button(
    timings: list[int], model: FanModel, remote_id: int
) -> ArnoFanButton | None:
    """Return the button a received signal is a press of, for one remote."""
    buttons = {code: button for button, code in model.buttons.items()}
    found = Counter(
        buttons[word & 0xFF]
        for word in decode_words(timings)
        if word >> 8 == remote_id and word & 0xFF in buttons
    )
    return found.most_common(1)[0][0] if found else None


def decode_remote_id(timings: list[int], model: FanModel) -> int | None:
    """Return the ID of the remote a received signal is from."""
    codes = set(model.buttons.values())
    remote_ids = Counter(
        word >> 8 for word in decode_words(timings) if word & 0xFF in codes
    )
    return remote_ids.most_common(1)[0][0] if remote_ids else None


def decode_words(timings: list[int]) -> list[int]:
    """Return the 16 bits of every whole frame in a received signal.

    A receiver may start or stop listening in the middle of a frame, and may
    report either polarity, so only the durations are read.
    """
    durations = [abs(timing) for timing in timings]
    words: list[int] = []
    preamble = 0
    index = 0
    while index < len(durations):
        if 700 <= durations[index] <= 1250:
            preamble += 1
            index += 1
            continue
        # Durations, not pairs: half a preamble is enough to find a frame
        if (
            preamble >= _PREAMBLE_PAIRS
            and (word := _decode_word(durations[index : index + 2 * _BITS])) is not None
        ):
            words.append(word)
            index += 2 * _BITS
        else:
            index += 1
        preamble = 0
    return words


def _decode_word(durations: list[int]) -> int | None:
    """Return the bits of a frame, from the space of its first bit on."""
    # The mark of the last bit carries the sync, so it says nothing
    if len(durations) < 2 * _BITS - 1:
        return None
    word = 0
    for position in range(_BITS):
        space = durations[2 * position]
        if not 200 <= space <= 1700:
            return None
        bit = space > 900
        if position < _BITS - 1:
            mark = durations[2 * position + 1]
            if not 300 <= mark <= 1900 or (mark > 900) == bit:
                return None
        word = word << 1 | bit
    return word
