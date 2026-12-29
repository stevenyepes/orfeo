"""Latched dictation: a double-tap of the dictation trigger keeps dictating, hands free,
until a tap, an end phrase, a pause or the hard cap ends it.

Pure: every event carries its time, in seconds of microphone stream, like `domain.wake`.
The stream is cut into segments by `domain.endpoint`; this decides when the latch ends.
"""

import math
from dataclasses import dataclass, replace
from enum import StrEnum

from orfeo.domain.audio import Span
from orfeo.domain.endpoint import Capped, Ended, Endpoint
from orfeo.domain.transcript import folded

TAP_SECONDS = 0.3
"""A dictation press let go sooner than this is a tap: too short to have said anything."""
DOUBLE_TAP_SECONDS = 0.4
"""A dictation press this soon after a tap was let go latches dictation."""
IDLE_SECONDS = 8.0
"""The default of `dictation.latch_idle_seconds`: this long without speech ends it."""
LIMIT_SECONDS = 300.0
"""A latch never lasts longer than this, so one left on by mistake ends by itself."""

_END_PHRASES = frozenset(
    {"fin del dictado", "termina el dictado", "end dictation", "stop dictation"}
)


class Reason(StrEnum):
    """Why a latch ended."""

    TAP = "tap"
    CANCEL = "cancel"
    PHRASE = "phrase"
    IDLE = "idle"
    LIMIT = "limit"
    COMMAND = "command"
    ERROR = "error"

    @property
    def keeps_speech(self) -> bool:
        """Whether speech not yet cut into a segment is still typed. A cancel drops it;
        after an end phrase, or a failure, nothing more is meant to be typed."""
        return self not in {Reason.CANCEL, Reason.PHRASE, Reason.ERROR}


def is_tap(down: float, up: float, *, tap: float = TAP_SECONDS) -> bool:
    return up - down < tap


def is_double_tap(tapped: float | None, down: float, *, gap: float = DOUBLE_TAP_SECONDS) -> bool:
    """Whether a dictation press at `down` is the second of a double-tap whose first tap
    was let go at `tapped` (None: no tap)."""
    return tapped is not None and 0 <= down - tapped <= gap


def ends_latch(text: str) -> bool:
    """Whether a whole segment is an end phrase, which ends the latch and is not typed.
    Case, accents and punctuation are ignored, as for spoken edits."""
    return folded(text) in _END_PHRASES


@dataclass(frozen=True, slots=True)
class Off:
    pass


@dataclass(frozen=True, slots=True)
class On:
    """Latched at `since`; speech was last heard at `voiced`, or never since `since`."""

    since: float
    voiced: float


type Phase = Off | On


@dataclass(frozen=True, slots=True)
class Start:
    at: float


@dataclass(frozen=True, slots=True)
class Tick:
    at: float


@dataclass(frozen=True, slots=True)
class Checked:
    """What endpointing made of the current segment, and when speech was last heard in
    it, if at all."""

    at: float
    endpoint: Endpoint
    voiced: float | None


@dataclass(frozen=True, slots=True)
class Stop:
    """Something outside the stream ended it: a tap, a cancel, a command press, an end
    phrase."""

    at: float
    reason: Reason


type Event = Start | Tick | Checked | Stop


@dataclass(frozen=True, slots=True)
class Cut:
    """A segment ends: its `window` is to be heard and typed."""

    window: Span


@dataclass(frozen=True, slots=True)
class Unlatch:
    reason: Reason


type Effect = Cut | Unlatch


@dataclass(frozen=True, slots=True, kw_only=True)
class Latch:
    """The latch's state machine. `step` never mutates: it returns the next state."""

    idle: float = IDLE_SECONDS
    limit: float = LIMIT_SECONDS
    phase: Phase = Off()

    def __post_init__(self) -> None:
        problems = [
            f"{name} must be > 0 and finite, got {value}"
            for name, value in (("idle", self.idle), ("limit", self.limit))
            if not 0 < value < math.inf
        ]
        if problems:
            raise ValueError("; ".join(problems))

    @property
    def on(self) -> bool:
        return isinstance(self.phase, On)

    def step(self, event: Event) -> tuple[Latch, Effect | None]:
        phase = self.phase
        match event:
            case Start(at) if phase == Off():
                return replace(self, phase=On(at, at)), None
            case _ if not isinstance(phase, On):
                return self, None
            case Tick(at):
                return self._tick(phase, at)
            case Checked(_, decision, voiced):
                heard = phase if voiced is None else On(phase.since, max(phase.voiced, voiced))
                return replace(self, phase=heard), _cut(decision)
            case Stop(_, reason):
                return self._off(), Unlatch(reason)
            case _:
                return self, None

    def _tick(self, phase: On, at: float) -> tuple[Latch, Effect | None]:
        if at - phase.since >= self.limit:
            return self._off(), Unlatch(Reason.LIMIT)
        if at - phase.voiced >= self.idle:
            return self._off(), Unlatch(Reason.IDLE)
        return self, None

    def _off(self) -> Latch:
        return replace(self, phase=Off())


def _cut(decision: Endpoint) -> Cut | None:
    match decision:
        case Ended(window) | Capped(window) if window is not None:
            return Cut(window)
        case _:
            return None
