"""Push-to-talk (D-051): the always-on microphone buffer, and a released press to text."""

import threading
from collections.abc import Callable
from dataclasses import dataclass

from orfeo.application.ports import (
    AudioSource,
    Clipboard,
    ClipboardStore,
    Failure,
    FocusedWindow,
    Selection,
    SpeechDetector,
    TextTyper,
    Transcriber,
)
from orfeo.domain.audio import SAMPLE_RATE, SAMPLE_WIDTH
from orfeo.domain.clip import (
    MAX_CLIP_BYTES,
    PRE_ROLL_BYTES,
    byte_count,
    cut,
    front_cut,
    speech_window,
    whole_samples,
)

WARM_UP_SECONDS = 0.5
TOAST_CHARS = 120


@dataclass(frozen=True, slots=True, kw_only=True)
class Speech:
    """Everything audio needs. Building it loads models, so the daemon does it in the
    background; without it the daemon serves only transcripts sent to it."""

    source: AudioSource
    detector: SpeechDetector
    transcriber: Transcriber
    typer: TextTyper
    clipboard: Clipboard
    windows: FocusedWindow | None = None
    """The focused window, which decides whether a dictation is tidied (D-090)."""
    selection: Selection | None = None
    """The selection `dictate_edit` types its rewrite over (D-092): the primary
    selection, in a window where typing replaces it (D-125)."""
    primary: Selection | None = None
    """The primary selection, which `dictate_edit` rewrites to the clipboard (D-125)."""
    store: ClipboardStore | None = None
    """Keeps the clipboard such a rewrite replaces, for "deshaz" (D-125)."""


type SpeechFactory = Callable[[], Speech]


class Recorder:
    """The microphone's last moments and, during a press, everything since.

    `feed` is the `AudioSource` sink and runs on its thread; the rest runs on the
    daemon's. Idle, it keeps only the last `pre_roll` bytes, so a press starts that far
    back. Pressed, the clip grows to `limit` bytes and later audio is dropped. Audio
    lives only here, in memory.
    """

    def __init__(self, pre_roll: int = PRE_ROLL_BYTES, limit: int = MAX_CLIP_BYTES) -> None:
        self._pre_roll: int = pre_roll
        self._limit: int = limit
        self._lock: threading.Lock = threading.Lock()
        self._buffer: bytearray = bytearray()
        self._offset: int = 0
        """Where `_buffer` starts in the stream."""
        self._received: int = 0
        self._pressed: bool = False

    @property
    def pressed(self) -> bool:
        with self._lock:
            return self._pressed

    @property
    def seconds(self) -> float:
        """How much of the stream has been received: the time a press is measured in."""
        with self._lock:
            return self._received // SAMPLE_WIDTH / SAMPLE_RATE

    def feed(self, chunk: bytes) -> None:
        with self._lock:
            self._received += len(chunk)
            if self._pressed:
                room = max(0, self._limit - len(self._buffer))
                self._buffer += chunk[:room]
                return
            self._buffer += chunk
            drop = front_cut(len(self._buffer), self._offset, self._pre_roll)
            del self._buffer[:drop]
            self._offset += drop

    def press(self) -> None:
        """Start a clip with the pre-roll already buffered."""
        with self._lock:
            self._pressed = True

    def release(self) -> bytes:
        """End the press; return its clip, whole samples only."""
        with self._lock:
            clip = whole_samples(bytes(self._buffer))
            self._pressed = False
            self._buffer = bytearray()
            self._offset = self._received
        return clip


@dataclass(frozen=True, slots=True)
class Heard:
    text: str


@dataclass(frozen=True, slots=True)
class Silence:
    pass


type Hearing = Heard | Silence | Failure


def hear(clip: bytes, detector: SpeechDetector, transcriber: Transcriber) -> Hearing:
    """The words in a released clip. Only the stretch with speech is transcribed: a clip
    VAD finds no speech in never reaches the transcriber, which would invent words."""
    window = speech_window(detector.speech(clip), len(clip) // SAMPLE_WIDTH)
    if window is None:
        return Silence()
    result = transcriber.transcribe(cut(clip, window))
    if isinstance(result, Failure):
        return result
    text = result.strip()
    return Heard(text) if text else Silence()


def warm_up(speech: Speech) -> None:
    """Run each model once, on silence, so the first press is not the slow one."""
    silence = bytes(byte_count(WARM_UP_SECONDS))
    _ = speech.detector.speech(silence)
    _ = speech.transcriber.transcribe(silence)


def not_understood(text: str) -> tuple[str, str]:
    """The toast for a command press that matched nothing: what was heard, so a
    mis-transcription is visible."""
    shown = text if len(text) <= TOAST_CHARS else f"{text[: TOAST_CHARS - 1]}…"
    return "No entendí", f"«{shown}»"
