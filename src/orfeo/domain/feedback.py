"""Earcons (D-055): which sound an event makes, and each sound as samples.

Sounds are the feedback that still works over a fullscreen game, so every transition
the user acts on has one. `heard` and `reloaded` have none: a result follows `heard` at
once, and a reload is not something said. `silence` has none either: the release tone
already marked the end of the press, and an empty press is usually a stray tap.
"""

import math
import struct
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum

EARCON_RATE = 48_000
"""PipeWire's usual graph rate, so pw-play does not resample."""
PEAK = 0.2
"""Of full scale: audible over a game, not startling next to it."""
ATTACK = 0.006
"""Seconds of fade-in per note; without it a note starts with a click."""


class Earcon(StrEnum):
    LISTEN = "listen"
    RELEASE = "release"
    SUCCESS = "success"
    TROUBLE = "trouble"
    QUESTION = "question"
    DROP = "drop"
    WAKE = "wake"
    LATCH = "latch"
    UNLATCH = "unlatch"
    ALARM = "alarm"
    NOTICE = "notice"


@dataclass(frozen=True, slots=True)
class Note:
    hz: float
    """0 is a rest."""
    seconds: float

    def __post_init__(self) -> None:
        if self.seconds <= 0:
            msg = f"a note lasts more than 0 s, got {self.seconds}"
            raise ValueError(msg)
        if not 0 <= self.hz < EARCON_RATE / 2:
            msg = f"a note's pitch must be in [0, {EARCON_RATE // 2}) Hz, got {self.hz}"
            raise ValueError(msg)


# Rising for "go", falling for "done listening", a major third up for success, a low
# falling step for trouble, two equal pings for a question, one low note for a drop,
# a brighter three-note arpeggio for the wake word, which comes unannounced, and for
# latched dictation the listen tone with its top held, undone by a fall below it.
# A timer going off (D-085) comes unannounced, maybe from across the room: the
# success interval rung three times, close to a second, where every other tone is a
# blip. A voice session's answer that came in the background (D-171) is a soft high
# fall with a gap, unlike any reply to something just said.
TONES: Mapping[Earcon, tuple[Note, ...]] = {
    Earcon.LISTEN: (Note(660, 0.05), Note(880, 0.07)),
    Earcon.RELEASE: (Note(880, 0.05), Note(660, 0.06)),
    Earcon.SUCCESS: (Note(784, 0.07), Note(988, 0.11)),
    Earcon.TROUBLE: (Note(370, 0.08), Note(311, 0.12)),
    Earcon.QUESTION: (Note(740, 0.07), Note(0, 0.03), Note(740, 0.09)),
    Earcon.DROP: (Note(440, 0.13),),
    Earcon.WAKE: (Note(587, 0.04), Note(880, 0.04), Note(1175, 0.07)),
    Earcon.LATCH: (Note(660, 0.04), Note(880, 0.04), Note(0, 0.02), Note(880, 0.09)),
    Earcon.UNLATCH: (Note(880, 0.05), Note(660, 0.05), Note(523, 0.09)),
    Earcon.ALARM: (
        *(Note(784, 0.09), Note(988, 0.14), Note(0, 0.1)) * 2,
        Note(784, 0.09),
        Note(988, 0.22),
    ),
    Earcon.NOTICE: (Note(1175, 0.05), Note(0, 0.04), Note(988, 0.1)),
}

_BY_EVENT: Mapping[str, Earcon] = {
    "listening": Earcon.LISTEN,
    "transcribing": Earcon.RELEASE,
    "ran": Earcon.SUCCESS,
    "handled": Earcon.SUCCESS,
    "confirmed": Earcon.SUCCESS,
    "undone": Earcon.SUCCESS,
    "answered": Earcon.SUCCESS,
    "no_match": Earcon.TROUBLE,
    "failed": Earcon.TROUBLE,
    "refused": Earcon.TROUBLE,
    "unheard": Earcon.TROUBLE,
    "error": Earcon.TROUBLE,
    "pending": Earcon.QUESTION,
    "choice": Earcon.QUESTION,
    "cancelled": Earcon.DROP,
    "expired": Earcon.DROP,
    "discarded": Earcon.DROP,
    "wake": Earcon.WAKE,
    "gave_up": Earcon.DROP,
    "latched": Earcon.LATCH,
    "unlatched": Earcon.UNLATCH,
    "timer_fired": Earcon.ALARM,
}

# How the agent's plan ended (D-116); its steps along the way make no sound.
_PLAN_DONE: Mapping[str, Earcon] = {
    "done": Earcon.SUCCESS,
    "limit": Earcon.SUCCESS,
    "cannot": Earcon.TROUBLE,
    "failed": Earcon.TROUBLE,
    "stuck": Earcon.TROUBLE,
    "refused": Earcon.TROUBLE,
    "budget": Earcon.TROUBLE,
    "cancelled": Earcon.DROP,
    "denied": Earcon.DROP,
}
# A dictation that ended on the clipboard was not typed: the user has to act on it.
_TYPED: Mapping[str, Earcon] = {
    "typed": Earcon.SUCCESS,
    "copied": Earcon.TROUBLE,
    "failed": Earcon.TROUBLE,
    "nothing_to_erase": Earcon.TROUBLE,
    "nothing_to_type": Earcon.TROUBLE,
}


LATCHED = "latched"
"""The `mode` of a segment of latched dictation."""


def earcon_for(
    event: str, outcome: str | None = None, mode: str | None = None, *, background: bool = False
) -> Earcon | None:
    """The sound for an event, or None. `outcome` is the `typed` event's outcome or the
    `audio`, `wake_word` or `voice` event's state, or the `plan_done` event's reason; `mode` the
    event's mode; `background`, that the event is a voice session's not focused (D-171).
    A latched dictation
    sounds only when it starts, ends or goes wrong: a release and a success for every
    sentence would be noise."""
    match event:
        case "transcribing" if mode == LATCHED:
            return None
        case "typed":
            earcon = None if outcome is None else _TYPED.get(outcome)
            return None if mode == LATCHED and earcon is Earcon.SUCCESS else earcon
        case "plan_done":
            return None if outcome is None else _PLAN_DONE.get(outcome)
        case "answered" if background:
            return Earcon.NOTICE
        case "audio" | "wake_word" | "voice":
            return Earcon.TROUBLE if outcome == "failed" else None
        case _:
            return _BY_EVENT.get(event)


def seconds(notes: Iterable[Note]) -> float:
    return sum(note.seconds for note in notes)


def render(notes: Iterable[Note]) -> bytes:
    """Mono signed 16-bit little-endian samples at `EARCON_RATE`."""
    samples: list[int] = []
    for note in notes:
        samples.extend(_note(note))
    return struct.pack(f"<{len(samples)}h", *samples)


def _note(note: Note) -> list[int]:
    count = round(note.seconds * EARCON_RATE)
    if note.hz == 0:
        return [0] * count
    attack = min(round(ATTACK * EARCON_RATE), count // 2)
    decay = count - attack
    step = 2 * math.pi * note.hz / EARCON_RATE
    out: list[int] = []
    for i in range(count):
        if i < attack:
            envelope = 0.5 - 0.5 * math.cos(math.pi * i / attack)
        else:
            # Fades over the whole rest of the note: a soft pluck, no hard stop.
            envelope = 0.5 + 0.5 * math.cos(math.pi * (i - attack) / decay)
        # A quiet octave above makes it rounder than a bare sine.
        wave = (math.sin(step * i) + 0.25 * math.sin(2 * step * i)) / 1.25
        out.append(round(32767 * PEAK * envelope * wave))
    return out
