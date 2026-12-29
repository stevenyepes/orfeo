"""Latched dictation (D-064): the microphone cut into segments while latched.

The policy is `domain.latch` and `domain.endpoint`; this drives them from the microphone.
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass

from orfeo.application.ports import SpeechDetector
from orfeo.domain.audio import SAMPLE_RATE, SAMPLE_WIDTH, Span
from orfeo.domain.clip import cut, speech_window, whole_samples
from orfeo.domain.endpoint import ENDPOINTING, Endpointing, endpoint, splice
from orfeo.domain.latch import (
    LIMIT_SECONDS,
    Checked,
    Cut,
    Effect,
    Event,
    Latch,
    Reason,
    Start,
    Stop,
    Tick,
    Unlatch,
)


@dataclass(frozen=True, slots=True)
class Segment:
    """One stretch of speech of latch `session`, to be heard and typed in order."""

    session: int
    pcm: bytes


@dataclass(frozen=True, slots=True)
class Unlatched:
    """The stream ended latch `session` by itself: a pause, or the hard cap."""

    session: int
    reason: Reason


type LatchEvent = Segment | Unlatched


@dataclass(frozen=True, slots=True)
class Stopped:
    """What `stop` ended: the session, and its speech not yet cut, if it is kept."""

    session: int
    rest: bytes | None


class LatchedDictation:
    """Cuts the microphone into segments while latched.

    `feed` is the `AudioSource` sink and runs on its thread, where VAD runs too; `start`
    and `stop` run on the daemon's. What the stream itself causes goes to `sink`, called
    on the microphone's thread while a lock is held: it must return at once and never
    call back in. What `stop` ends it returns instead, so the caller can order its own
    events around it. Time is the microphone stream's, so nothing here reads a clock.
    """

    def __init__(
        self,
        vad: SpeechDetector,
        sink: Callable[[LatchEvent], None],
        *,
        rules: Endpointing = ENDPOINTING,
        limit: float = LIMIT_SECONDS,
    ) -> None:
        self._vad: SpeechDetector = vad
        self._sink: Callable[[LatchEvent], None] = sink
        self._rules: Endpointing = rules
        self._limit: float = limit
        self._lock: threading.Lock = threading.Lock()
        self._latch: Latch = Latch(limit=limit)
        self._session: int = 0
        self._received: int = 0
        self._skip: int = 0
        """Bytes still to drop so the segment starts on a sample."""
        self._clip: bytearray = bytearray()
        self._clip_start: int = 0
        """Where `_clip` starts in the stream, in samples."""
        self._spans: list[Span] = []
        self._unchecked: int = 0

    @property
    def active(self) -> bool:
        with self._lock:
            return self._latch.on

    def start(self, *, idle: float) -> int | None:
        """Latch, ending after `idle` seconds without speech; the new session, or None
        if already latched."""
        with self._lock:
            if self._latch.on:
                return None
            self._session += 1
            self._skip = self._received % SAMPLE_WIDTH
            self._reset((self._received + self._skip) // SAMPLE_WIDTH)
            latch = Latch(idle=idle, limit=self._limit)
            self._latch, _ = latch.step(Start(self._now()))
            return self._session

    def stop(self, reason: Reason) -> Stopped | None:
        """End the latch; None if it was not on."""
        with self._lock:
            if not self._latch.on:
                return None
            self._latch, _ = self._latch.step(Stop(self._now(), reason))
            return Stopped(self._session, self._rest(reason))

    def feed(self, chunk: bytes) -> None:
        with self._lock:
            self._received += len(chunk)
            if not self._latch.on:
                return
            skip = min(self._skip, len(chunk))
            self._skip -= skip
            self._clip += chunk[skip:]
            self._unchecked += len(chunk) - skip
            now = self._now()
            if isinstance(self._apply(Tick(now)), Unlatch):
                return
            if self._unchecked >= self._rules.every * SAMPLE_WIDTH:
                self._check(now)

    def _now(self) -> float:
        return self._received // SAMPLE_WIDTH / SAMPLE_RATE

    def _check(self, now: float) -> None:
        samples = len(self._clip) // SAMPLE_WIDTH
        start = max(0, samples - self._rules.tail)
        tail = bytes(self._clip[start * SAMPLE_WIDTH : samples * SAMPLE_WIDTH])
        self._spans = splice(self._spans, self._vad.speech(tail), start)
        self._unchecked = 0
        decision = endpoint(self._spans, samples, rules=self._rules)
        voiced = (
            (self._clip_start + max(s.end for s in self._spans)) / SAMPLE_RATE
            if self._spans
            else None
        )
        if self._apply(Checked(now, decision, voiced)) is None and not self._spans:
            # Silence only: keep what the next check looks at again, nothing older.
            self._drop(max(0, samples - self._rules.tail))

    def _apply(self, event: Event) -> Effect | None:
        self._latch, effect = self._latch.step(event)
        match effect:
            case Cut(window):
                pcm = cut(whole_samples(bytes(self._clip)), window)
                self._drop(window.end)
                self._spans = []
                self._sink(Segment(self._session, pcm))
            case Unlatch(reason):
                rest = self._rest(reason)
                self._sink(Unlatched(self._session, reason))
                if rest is not None:
                    self._sink(Segment(self._session, rest))
            case None:
                pass
        return effect

    def _rest(self, reason: Reason) -> bytes | None:
        """The speech heard since the last segment, through to the end of the stream,
        if `reason` keeps it; the segment is then over."""
        window = speech_window(self._spans, len(self._clip) // SAMPLE_WIDTH, self._rules.pad)
        rest = whole_samples(bytes(self._clip))
        self._reset(self._clip_start)
        if window is None or not reason.keeps_speech:
            return None
        return rest[window.start * SAMPLE_WIDTH :]

    def _drop(self, samples: int) -> None:
        del self._clip[: samples * SAMPLE_WIDTH]
        self._clip_start += samples

    def _reset(self, clip_start: int) -> None:
        self._clip = bytearray()
        self._clip_start = clip_start
        self._spans = []
        self._unchecked = 0
