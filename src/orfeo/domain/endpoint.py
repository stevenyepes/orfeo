"""Where an utterance in a growing stream of audio ends, by voice activity alone.

Hands-free listening (the wake word) has no key release, and latched dictation cuts a
long stream into pieces: both ask the same question of the clip recorded so far.
Everything is in samples from the clip's start, like `Span`.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from orfeo.domain.audio import Span
from orfeo.domain.clip import MAX_PRESS_SECONDS, SPEECH_PAD, sample_count, speech_window

END_SILENCE_SECONDS = 0.7
"""Silence after speech that ends the utterance: longer than a pause between words."""
NO_SPEECH_SECONDS = 3.0
"""How long to wait for the first word before giving up."""
VAD_EVERY_SECONDS = 0.1
"""How often a growing clip is checked."""
VAD_TAIL_SECONDS = 1.0
"""How much of the clip's end each check looks at again: VAD over the whole clip at
every check would grow with its length, and a second of context is enough for it."""

END_SILENCE = sample_count(END_SILENCE_SECONDS)
NO_SPEECH = sample_count(NO_SPEECH_SECONDS)
MAX_UTTERANCE = sample_count(MAX_PRESS_SECONDS)
VAD_EVERY = sample_count(VAD_EVERY_SECONDS)
VAD_TAIL = sample_count(VAD_TAIL_SECONDS)


@dataclass(frozen=True, slots=True)
class Continue:
    pass


@dataclass(frozen=True, slots=True)
class Ended:
    """Speech, then enough silence: `window` is the part worth transcribing."""

    window: Span


@dataclass(frozen=True, slots=True)
class NoSpeech:
    pass


@dataclass(frozen=True, slots=True)
class Capped:
    """The utterance reached the length limit; `window` is its speech, if any."""

    window: Span | None


type Endpoint = Continue | Ended | NoSpeech | Capped


@dataclass(frozen=True, slots=True, kw_only=True)
class Endpointing:
    """How a growing clip is cut, in samples. `every` and `tail` say how often and how
    much of it the caller runs VAD over again."""

    end_silence: int = END_SILENCE
    no_speech: int = NO_SPEECH
    limit: int = MAX_UTTERANCE
    pad: int = SPEECH_PAD
    every: int = VAD_EVERY
    tail: int = VAD_TAIL

    def __post_init__(self) -> None:
        problems = [
            f"{name} must be > 0, got {value}"
            for name, value in (
                ("end_silence", self.end_silence),
                ("no_speech", self.no_speech),
                ("limit", self.limit),
                ("every", self.every),
                ("tail", self.tail),
            )
            if value <= 0
        ]
        if self.pad < 0:
            problems.append(f"pad must be >= 0, got {self.pad}")
        if problems:
            raise ValueError("; ".join(problems))


ENDPOINTING = Endpointing()


def endpoint(
    spans: Sequence[Span], samples: int, *, since: int = 0, rules: Endpointing = ENDPOINTING
) -> Endpoint:
    """Whether the utterance in a `samples`-long clip has ended.

    Only speech ending after `since` belongs to the utterance: before it is lead-in (the
    wake word, a pre-roll), which the window keeps but which neither starts the wait for
    silence nor counts as the first word. The waits and the limit run from `since`.
    """
    heard = [s for s in spans if since < s.end <= samples]
    window = speech_window(spans, samples, rules.pad)
    if heard and window is not None and samples - max(s.end for s in heard) >= rules.end_silence:
        return Ended(window)
    if samples - since >= rules.limit:
        return Capped(window if heard else None)
    if not heard and samples - since >= rules.no_speech:
        return NoSpeech()
    return Continue()


def splice(known: Sequence[Span], fresh: Sequence[Span], at: int) -> list[Span]:
    """The speech of a clip once its end from `at` on was analysed again: `known` up to
    `at`, then `fresh`, whose samples count from `at`."""
    kept = [Span(s.start, min(s.end, at)) for s in known if s.start < at]
    return [*kept, *(Span(s.start + at, s.end + at) for s in fresh)]
