"""Hands-free listening: the wake word, the utterance after it, and the follow-up window.

Pure: every event carries its time, in seconds of microphone stream, so the follow-up
window and the refractory period are measured against the audio itself.
"""

import math
from dataclasses import dataclass, replace

from orfeo.domain.audio import Span
from orfeo.domain.endpoint import Capped, Continue, Ended, Endpoint

FRAME_SECONDS = 0.08
"""A wake word detector scores one frame of this length at a time (openWakeWord)."""
THRESHOLD = 0.5
FOLLOW_UP_SECONDS = 4.0
"""After a command, the next utterance this soon needs no wake word."""
REFRACTORY_SECONDS = 1.0
"""A detector scores several frames of one "Orfeo" over the threshold: after a wake, the
next is ignored for this long."""
WAKE_PRE_ROLL_SECONDS = 1.0
"""How far back a wake reaches: the detector fires once the wake word is over, and the
transcript must start with it."""
WAKE_TAIL_SECONDS = 0.25
"""Speech ending this soon after the wake is the wake word itself, not the command."""
HEARING_TIMEOUT_SECONDS = 30.0
"""An utterance whose outcome never comes back stops blocking the wake word after this."""


@dataclass(frozen=True, slots=True)
class Asleep:
    """Waiting for the wake word."""


@dataclass(frozen=True, slots=True)
class Listening:
    """Recording the utterance after a wake at `since`."""

    since: float


@dataclass(frozen=True, slots=True)
class Following:
    """Recording, from `since`, an utterance that needs no wake word if it starts by
    `until`."""

    since: float
    until: float


@dataclass(frozen=True, slots=True)
class Hearing:
    """An utterance was handed over at `since`; waiting to learn what came of it."""

    since: float


@dataclass(frozen=True, slots=True)
class Voicing:
    """An utterance handed over at `since` was addressed, and its answer is being said:
    the follow-up window opens when the voice ends (D-106)."""

    since: float


@dataclass(frozen=True, slots=True)
class Pressed:
    """Push-to-talk holds the microphone."""


type Phase = Asleep | Listening | Following | Hearing | Voicing | Pressed


@dataclass(frozen=True, slots=True)
class Score:
    """The detector's score for the frame ending at `at`."""

    at: float
    score: float


@dataclass(frozen=True, slots=True)
class Checked:
    """What endpointing made of the clip recorded so far."""

    at: float
    endpoint: Endpoint


@dataclass(frozen=True, slots=True)
class Outcome:
    """What came of a handed-over utterance. `addressed` is false for a transcript that
    was not meant for Orfeo (no wake phrase) or had no words; `voiced`, that Orfeo is
    saying (or about to say) something, which the follow-up window waits for."""

    at: float
    addressed: bool
    voiced: bool = False


@dataclass(frozen=True, slots=True)
class VoiceEnded:
    """Orfeo's voice ended: said whole, cut off, or failed."""

    at: float


@dataclass(frozen=True, slots=True)
class Invite:
    """Orfeo asked something unprompted that a word answers: a background session's
    tool call (D-171). Asleep, the follow-up window opens for it, once the voice that
    asks it ends when `voiced`."""

    at: float
    voiced: bool = False


@dataclass(frozen=True, slots=True)
class Tick:
    at: float


@dataclass(frozen=True, slots=True)
class Press:
    at: float


@dataclass(frozen=True, slots=True)
class Release:
    at: float


@dataclass(frozen=True, slots=True)
class Toggle:
    at: float
    enabled: bool


type Event = Score | Checked | Outcome | VoiceEnded | Invite | Tick | Press | Release | Toggle


@dataclass(frozen=True, slots=True)
class WakeUp:
    at: float


@dataclass(frozen=True, slots=True)
class Finish:
    """Hand over the `window` of the clip; it needs the wake phrase unless it came in the
    follow-up window."""

    window: Span
    needs_wake_phrase: bool


@dataclass(frozen=True, slots=True)
class GiveUp:
    """Woken, but nothing was said."""


@dataclass(frozen=True, slots=True)
class OpenFollowUp:
    until: float


@dataclass(frozen=True, slots=True)
class CloseFollowUp:
    pass


type Effect = WakeUp | Finish | GiveUp | OpenFollowUp | CloseFollowUp


@dataclass(frozen=True, slots=True, kw_only=True)
class Wake:
    """The wake word's state machine. `step` never mutates: it returns the next state."""

    threshold: float = THRESHOLD
    follow_up: float = FOLLOW_UP_SECONDS
    refractory: float = REFRACTORY_SECONDS
    hearing_timeout: float = HEARING_TIMEOUT_SECONDS
    pre_roll: float = WAKE_PRE_ROLL_SECONDS
    wake_tail: float = WAKE_TAIL_SECONDS
    enabled: bool = True
    phase: Phase = Asleep()
    quiet_until: float = -math.inf
    """Scores before this are ignored (the refractory period)."""

    def __post_init__(self) -> None:
        problems = [
            f"{name} must be {rule}, got {value}"
            for name, value, rule, ok in (
                ("threshold", self.threshold, "in (0, 1]", 0 < self.threshold <= 1),
                ("follow_up", self.follow_up, ">= 0", self.follow_up >= 0),
                ("refractory", self.refractory, ">= 0", self.refractory >= 0),
                ("hearing_timeout", self.hearing_timeout, "> 0", self.hearing_timeout > 0),
                ("pre_roll", self.pre_roll, ">= 0", self.pre_roll >= 0),
                ("wake_tail", self.wake_tail, ">= 0", self.wake_tail >= 0),
            )
            if not ok
        ]
        if problems:
            raise ValueError("; ".join(problems))

    def step(self, event: Event) -> tuple[Wake, Effect | None]:
        match event:
            case Score():
                return self._score(event)
            case Checked():
                return self._checked(event)
            case Outcome():
                return self._outcome(event)
            case VoiceEnded():
                return self._voice_ended(event)
            case Invite():
                return self._invite(event)
            case Tick() | Press() | Release() | Toggle():
                return self._control(event), None

    def _control(self, event: Tick | Press | Release | Toggle) -> Wake:
        match event:
            case Tick(at) if (
                isinstance(self.phase, Hearing | Voicing)
                and at - self.phase.since >= self.hearing_timeout
            ):
                return self._to(Asleep())
            case Press():
                return self._to(Pressed())
            case Release() if self.phase == Pressed():
                return self._to(Asleep())
            case Toggle(_, enabled):
                phase = self.phase if self.phase == Pressed() else Asleep()
                return replace(self, enabled=enabled, phase=phase)
            case _:
                return self

    def _score(self, event: Score) -> tuple[Wake, Effect | None]:
        if (
            not self.enabled
            or self.phase != Asleep()
            or event.score < self.threshold
            or event.at < self.quiet_until
        ):
            return self, None
        woken = replace(self, phase=Listening(event.at), quiet_until=event.at + self.refractory)
        return woken, WakeUp(event.at)

    def _checked(self, event: Checked) -> tuple[Wake, Effect | None]:
        phase = self.phase
        if not isinstance(phase, Listening | Following):
            return self, None
        needs_wake_phrase = isinstance(phase, Listening)
        match event.endpoint:
            case Continue():
                return self, None
            case Ended(window) | Capped(window) if window is not None:
                return self._to(Hearing(event.at)), Finish(window, needs_wake_phrase)
            case _:
                return self._to(Asleep()), GiveUp() if needs_wake_phrase else CloseFollowUp()

    def _outcome(self, event: Outcome) -> tuple[Wake, Effect | None]:
        if not isinstance(self.phase, Hearing):
            return self, None
        if not event.addressed or self.follow_up == 0:
            return self._to(Asleep()), None
        if event.voiced:
            return self._to(Voicing(event.at)), None
        return self._open(event.at)

    def _voice_ended(self, event: VoiceEnded) -> tuple[Wake, Effect | None]:
        """Only an answer's voice opens the window: one ending in any other phase (a
        press cut it off, a timer rang in an open window) leaves the phase as it is."""
        if not isinstance(self.phase, Voicing):
            return self, None
        return self._open(event.at)

    def _invite(self, event: Invite) -> tuple[Wake, Effect | None]:
        """Only a wake word asleep is invited: one recording or hearing is busy with the
        user, and a press holds the microphone."""
        if not self.enabled or self.phase != Asleep() or self.follow_up == 0:
            return self, None
        if event.voiced:
            return self._to(Voicing(event.at)), None
        return self._open(event.at)

    def _open(self, at: float) -> tuple[Wake, Effect | None]:
        until = at + self.follow_up
        return self._to(Following(at, until)), OpenFollowUp(until)

    def _to(self, phase: Phase) -> Wake:
        return replace(self, phase=phase)
