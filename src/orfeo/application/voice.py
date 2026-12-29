"""Answers said aloud (D-096): one voice at a time, cut off by the user at will, and
heard by nobody but the user, never by Orfeo's own wake word."""

import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass

from orfeo.application.llm_matcher import LayerChoice, Log
from orfeo.application.ports import Failure, Playback, SoundOutput, Synthesizer
from orfeo.domain.language import Language
from orfeo.domain.voice import (
    HUSH_TAIL_SECONDS,
    Engine,
    Sound,
    Voice,
    hushed,
    sentences,
    voice_of,
)


def _quiet(_message: str) -> None:
    pass


@dataclass(frozen=True, slots=True)
class Said:
    """The whole text was said, in `seconds` of voice."""

    seconds: float


@dataclass(frozen=True, slots=True)
class Stopped:
    """Cut off, or never begun: the user pressed, asked it to stop, or a newer answer
    took its place."""


type Saying = Said | Stopped | Failure


class Narrator:
    """Says one text at a time, a sentence at a time (D-102): the first sentence plays as
    soon as it is made, and each next one is made while the one before plays. `say`
    blocks its (worker) thread through synthesis and playback; `stop` and `hushed` may
    be called from any thread. A newer `say` stops the one before it, so only the latest
    answer is heard."""

    def __init__(
        self,
        engine: Synthesizer,
        output: SoundOutput,
        *,
        clock: Callable[[], float] = time.monotonic,
        tail: float = HUSH_TAIL_SECONDS,
    ) -> None:
        self._engine: Synthesizer = engine
        self._output: SoundOutput = output
        self._clock: Callable[[], float] = clock
        self._tail: float = tail
        self._ahead: ThreadPoolExecutor = ThreadPoolExecutor(1, thread_name_prefix="orfeo-voice")
        """Makes the next sentence while one plays; one at a time, as the engines run."""
        self._lock: threading.Lock = threading.Lock()
        self._turn: int = 0
        """Bumped by every `say` and `stop`: a turn that is no longer the latest is over."""
        self._playing: Playback | None = None
        self._voiced: int | None = None
        """The turn heard from its first sentence to its last, the gaps between them too."""
        self._ended: float | None = None

    def say(self, text: str, language: Language, voice: str) -> Saying:
        with self._lock:
            turn, before = self._cut()
        if before is not None:
            before.stop()
        parts = sentences(text)
        seconds = 0.0
        ahead: Future[Sound | Failure] | None = None
        for index, part in enumerate(parts):
            sound = (
                self._engine.synthesize(part, language, voice) if ahead is None else ahead.result()
            )
            with self._lock:
                if turn != self._turn:
                    return Stopped()
                if isinstance(sound, Failure):
                    self._end(turn)
                    return sound
                started = self._output.start(sound)
                if isinstance(started, Failure):
                    self._end(turn)
                    return started
                self._playing, self._voiced = started, turn
            if index + 1 < len(parts):
                ahead = self._ahead.submit(
                    self._engine.synthesize, parts[index + 1], language, voice
                )
            failure = started.wait()
            with self._lock:
                if self._playing is started:
                    self._playing = None
                if turn != self._turn:
                    return Stopped()
                if failure is not None:
                    self._end(turn)
                    return failure
            seconds += sound.seconds
        with self._lock:
            self._end(turn)
        return Said(seconds)

    def stop(self) -> bool:
        """Stop whatever is being said or about to be; return whether a voice was heard."""
        with self._lock:
            heard = self._voiced is not None
            _, playing = self._cut()
        if playing is not None:
            playing.stop()
        return heard

    def _cut(self) -> tuple[int, Playback | None]:
        """End the turn in force, under the lock: the new turn, and the sound to stop."""
        self._end(self._turn)
        self._turn += 1
        playing, self._playing = self._playing, None
        return self._turn, playing

    def _end(self, turn: int) -> None:
        if self._voiced == turn:
            self._voiced = None
            self._ended = self._clock()

    def warm(self) -> Failure | None:
        """Load the engine now, off the answer's path."""
        return self._engine.load()

    @property
    def speaking(self) -> bool:
        with self._lock:
            return self._voiced is not None

    def hushed(self) -> bool:
        """Whether hands-free listening must skip the microphone now."""
        with self._lock:
            return hushed(
                speaking=self._voiced is not None,
                ended=self._ended,
                now=self._clock(),
                tail=self._tail,
            )


class Voices:
    """A `Synthesizer` that is the engine of each voice in force (D-097, D-099): the
    one a voice names (`"phonon:Nico"`), else the provider `[tts]` names, else Kokoro.
    A provider's engine is built once per settings and provider, as `LayerModels`
    does, and one that cannot be built (a key not in the keyring) says why once. A
    local engine is built when first needed and kept; until it can be (its model not
    pulled yet), each use says why.

    Thread-safe: answers are said from worker threads."""

    def __init__(
        self,
        choice: Callable[[], LayerChoice],
        voices: Callable[[], Iterable[str]],
        local: Callable[[Engine], Synthesizer | Failure],
        remote: Callable[[LayerChoice], Synthesizer | Failure],
        *,
        log: Log = _quiet,
    ) -> None:
        self._choice: Callable[[], LayerChoice] = choice
        self._voices: Callable[[], Iterable[str]] = voices
        """The voices in force, which `load` gets ready."""
        self._local: Callable[[Engine], Synthesizer | Failure] = local
        self._remote: Callable[[LayerChoice], Synthesizer | Failure] = remote
        self._log: Log = log
        self._built: dict[LayerChoice, Synthesizer | Failure] = {}
        self._here: dict[Engine, Synthesizer] = {}
        self._lock: threading.Lock = threading.Lock()

    def engine(self, voice: Voice) -> Synthesizer | Failure:
        """The engine that makes `voice` under the settings in force."""
        return self._engine(voice, self._choice())

    def _engine(self, voice: Voice, choice: LayerChoice) -> Synthesizer | Failure:
        with self._lock:
            engine = voice.engine
            if engine is None and choice.settings.active:
                built = self._built.get(choice)
                if built is None:
                    built = self._built[choice] = self._remote(choice)
                    if isinstance(built, Failure):
                        self._log(f"remote voice off: {built}")
                return built
            engine = engine or Engine.KOKORO
            if (here := self._here.get(engine)) is None:
                built = self._local(engine)
                if isinstance(built, Failure):
                    return built
                here = self._here[engine] = built
            return here

    def synthesize(self, text: str, language: Language, voice: str) -> Sound | Failure:
        try:
            chosen = voice_of(voice)
        except ValueError as error:
            return Failure(f"voice {voice!r}: {error}")
        engine = self.engine(chosen)
        if isinstance(engine, Failure):
            return engine
        return engine.synthesize(text, language, chosen.name)

    def load(self) -> Failure | None:
        """Get every engine the voices in force use ready, each once; say every one
        that is not."""
        choice = self._choice()
        engines: list[Synthesizer] = []
        failures: list[str] = []
        for voice in dict.fromkeys(self._voices()):
            try:
                engine = self._engine(voice_of(voice), choice)
            except ValueError as error:
                failures.append(f"voice {voice!r}: {error}")
                continue
            if isinstance(engine, Failure):
                failures.append(str(engine))
            elif all(engine is not seen for seen in engines):
                engines.append(engine)
        failures.extend(str(f) for e in engines if (f := e.load()) is not None)
        return Failure("; ".join(dict.fromkeys(failures))) if failures else None
