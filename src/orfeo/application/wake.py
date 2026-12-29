"""Hands-free listening: the wake word, the utterance after it, and the follow-up window.

The policy is `domain.wake` and `domain.endpoint`; this drives them from the microphone.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass, replace

from orfeo.application.ports import SpeechDetector, WakeWordDetector
from orfeo.domain.audio import SAMPLE_RATE, SAMPLE_WIDTH, Span
from orfeo.domain.clip import (
    PRE_ROLL_BYTES,
    byte_count,
    cut,
    front_cut,
    sample_count,
    whole_samples,
)
from orfeo.domain.endpoint import ENDPOINTING, Endpointing, endpoint, splice
from orfeo.domain.wake import (
    FRAME_SECONDS,
    Asleep,
    Checked,
    CloseFollowUp,
    Effect,
    Event,
    Finish,
    Following,
    GiveUp,
    Invite,
    Listening,
    OpenFollowUp,
    Outcome,
    Phase,
    Press,
    Release,
    Score,
    Tick,
    Toggle,
    VoiceEnded,
    Wake,
    WakeUp,
)


@dataclass(frozen=True, slots=True)
class Woke:
    """The wake word was heard; the utterance after it is being recorded."""


@dataclass(frozen=True, slots=True)
class Utterance:
    """An utterance to transcribe and route (`domain.transcript.wake_route`), trimmed to
    its speech. Report what came of it with `WakeListener.heard`."""

    pcm: bytes
    needs_wake_phrase: bool


@dataclass(frozen=True, slots=True)
class GaveUp:
    """Woken, but nothing was said."""


@dataclass(frozen=True, slots=True)
class FollowUp:
    """The next `seconds` of speech need no wake word."""

    seconds: float


@dataclass(frozen=True, slots=True)
class FollowUpEnded:
    """The follow-up window passed without speech."""


type WakeEvent = Woke | Utterance | GaveUp | FollowUp | FollowUpEnded

WAKE = Wake()


@dataclass(slots=True, kw_only=True)
class Recording:
    clip: bytearray
    since: int
    """Samples into the clip where the utterance starts; before is lead-in."""
    rules: Endpointing
    spans: list[Span]
    unchecked: int = 0


class WakeListener:
    """Listens for the wake word and records what is said after it.

    `feed` is the `AudioSource` sink and runs on its thread, where the detector and VAD
    run too; the rest runs on the daemon's. Outcomes go to `sink`, called on whichever
    thread caused them while a lock is held: it must return at once and never call back
    into the listener (the daemon hands them to its event loop). Time is the microphone
    stream's, so nothing here reads a clock.
    """

    def __init__(
        self,
        detector: WakeWordDetector,
        vad: SpeechDetector,
        sink: Callable[[WakeEvent], None],
        *,
        wake: Wake = WAKE,
        rules: Endpointing = ENDPOINTING,
    ) -> None:
        self._detector: WakeWordDetector = detector
        self._vad: SpeechDetector = vad
        self._sink: Callable[[WakeEvent], None] = sink
        self._wake: Wake = wake
        self._rules: Endpointing = rules
        self._pre_roll: int = byte_count(wake.pre_roll)
        self._lock: threading.Lock = threading.Lock()
        self._ring: bytearray = bytearray()
        self._ring_offset: int = 0
        """Where `_ring` starts in the stream, in bytes."""
        self._received: int = 0
        self._recording: Recording | None = None
        self._detecting: bool = False
        """Whether the detector was fed the stream's last chunk."""

    @property
    def phase(self) -> Phase:
        with self._lock:
            return self._wake.phase

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._wake.enabled

    def feed(self, chunk: bytes) -> None:
        with self._lock:
            self._received += len(chunk)
            self._ring += chunk
            drop = front_cut(len(self._ring), self._ring_offset, self._pre_roll)
            del self._ring[:drop]
            self._ring_offset += drop
            if self._recording is not None:
                self._recording.clip += chunk
                self._recording.unchecked += len(chunk)
            now = self._now()
            self._apply(Tick(now))
            detecting = self._wake.enabled and self._wake.phase == Asleep()
            if detecting and not self._detecting:
                self._detector.reset()
            self._detecting = detecting
            if detecting:
                self._score(chunk, now)
            elif (
                self._recording is not None
                and self._recording.unchecked >= self._rules.every * SAMPLE_WIDTH
            ):
                self._check(self._recording, now)

    def skip(self) -> None:
        """A chunk of the stream was not fed (Orfeo was speaking, D-096): the detector
        starts over on the next chunk it scores, rather than join audio either side of
        the gap. Stream time stands still, so a follow-up window outlasts the voice."""
        with self._lock:
            self._detecting = False

    def press(self) -> None:
        """Push-to-talk took the microphone: drop anything being recorded."""
        with self._lock:
            self._apply(Press(self._now()))

    def release(self) -> None:
        with self._lock:
            self._apply(Release(self._now()))

    def enable(self) -> None:
        with self._lock:
            self._apply(Toggle(self._now(), enabled=True))

    def disable(self) -> None:
        """Stop listening for the wake word, dropping anything being recorded."""
        with self._lock:
            self._apply(Toggle(self._now(), enabled=False))

    def heard(self, *, addressed: bool, voiced: bool = False) -> None:
        """What came of the last `Utterance`: `addressed` opens the follow-up window, or,
        when Orfeo is `voiced` (saying an answer), has it wait for `voice_ended`; a
        transcript with no wake phrase, or no words, puts the listener back to sleep."""
        with self._lock:
            self._apply(Outcome(self._now(), addressed, voiced))

    def invite(self, *, voiced: bool = False) -> None:
        """Orfeo asked something a word answers, unprompted (D-171): open the follow-up
        window, after the voice that asks it when `voiced`."""
        with self._lock:
            self._apply(Invite(self._now(), voiced))

    def voice_ended(self) -> None:
        """Orfeo stopped speaking: a follow-up window waiting for it opens now (D-106)."""
        with self._lock:
            self._apply(VoiceEnded(self._now()))

    def _now(self) -> float:
        return self._received // SAMPLE_WIDTH / SAMPLE_RATE

    def _score(self, chunk: bytes, now: float) -> None:
        scores = self._detector.feed(chunk)
        for index, score in enumerate(scores):
            at = now - (len(scores) - 1 - index) * FRAME_SECONDS
            if isinstance(self._apply(Score(at, score)), WakeUp):
                return

    def _check(self, recording: Recording, now: float) -> None:
        samples = len(recording.clip) // SAMPLE_WIDTH
        start = max(0, samples - self._rules.tail)
        tail = bytes(recording.clip[start * SAMPLE_WIDTH : samples * SAMPLE_WIDTH])
        recording.spans = splice(recording.spans, self._vad.speech(tail), start)
        recording.unchecked = 0
        decision = endpoint(recording.spans, samples, since=recording.since, rules=recording.rules)
        _ = self._apply(Checked(now, decision))

    def _apply(self, event: Event) -> Effect | None:
        before = self._wake.phase
        self._wake, effect = self._wake.step(event)
        outcome = self._outcome(effect)
        after = self._wake.phase
        if after != before:
            self._recording = self._record(after)
        if outcome is not None:
            self._sink(outcome)
        return effect

    def _outcome(self, effect: Effect | None) -> WakeEvent | None:
        match effect:
            case WakeUp():
                return Woke()
            case Finish(window, needs_wake_phrase) if self._recording is not None:
                pcm = cut(whole_samples(bytes(self._recording.clip)), window)
                return Utterance(pcm, needs_wake_phrase)
            case GiveUp():
                return GaveUp()
            case OpenFollowUp():
                return FollowUp(self._wake.follow_up)
            case CloseFollowUp():
                return FollowUpEnded()
            case _:
                return None

    def _record(self, phase: Phase) -> Recording | None:
        """A fresh recording for a phase that records. After a wake it reaches back over
        the wake word; a follow-up reaches back only as far as a press does, since the
        last utterance may have ended just before."""
        whole = len(self._ring) - len(self._ring) % SAMPLE_WIDTH
        match phase:
            case Listening(since):
                keep_from, lead_in = 0, sample_count(self._wake.wake_tail)
                rules = self._rules
            case Following(since, until):
                keep_from, lead_in = max(0, whole - PRE_ROLL_BYTES), 0
                rules = replace(self._rules, no_speech=max(1, sample_count(until - since)))
            case _:
                return None
        clip_start = (self._ring_offset + keep_from) // SAMPLE_WIDTH
        start = round(since * SAMPLE_RATE) - clip_start + lead_in
        return Recording(
            clip=bytearray(self._ring[keep_from:]), since=max(0, start), rules=rules, spans=[]
        )
