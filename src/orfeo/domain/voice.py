"""Answers said aloud (D-096): when Orfeo speaks, what a voice is, and when it must not
hear itself.

The engine that turns text into a voice is an adapter; nothing here knows which.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from orfeo.domain.errors import ConfigError
from orfeo.domain.language import Language
from orfeo.domain.providers import LayerSettings

HUSH_TAIL_SECONDS = 0.4
"""How long after its voice stops Orfeo still does not listen hands-free: pw-play's
buffer (100 ms by default) and the room's echo outlast the last sample written."""


class Speak(StrEnum):
    """`tts.when`: whether an answer is said while a feedback UI also shows it."""

    ALWAYS = "always"
    WITHOUT_UI = "without_ui"


class Engine(StrEnum):
    """Where a voice is made on this machine (D-099). `[tts] voices` names one before
    the voice, as `"phonon:Nico"`; a bare voice is the provider's, else Kokoro's."""

    KOKORO = "kokoro"
    PHONON = "phonon"


ENGINE_LANGUAGES: Mapping[Engine, frozenset[Language]] = {
    Engine.KOKORO: frozenset(Language),
    Engine.PHONON: frozenset({Language.ES}),
}
"""What each engine can say here: a Phonon checkpoint is one language, and only the
Spanish one is pulled."""


@dataclass(frozen=True, slots=True)
class Voice:
    """A voice of `[tts] voices`: its name, and the engine that makes it, or `None` for
    the default one (the provider `[tts]` names, else Kokoro)."""

    name: str
    engine: Engine | None = None

    def __str__(self) -> str:
        return self.name if self.engine is None else f"{self.engine}:{self.name}"


def voice_of(text: str) -> Voice:
    """`"phonon:Nico"` is Phonon's Nico, `"af_heart"` the default engine's. Raises
    `ValueError` saying what is wrong."""
    head, colon, tail = text.partition(":")
    if not colon:
        if not head.strip():
            msg = "needs a voice"
            raise ValueError(msg)
        return Voice(head.strip())
    engines = ", ".join(Engine)
    if head.strip() not in Engine:
        msg = f"no engine {head.strip()!r} in {text.strip()!r} (one of {engines})"
        raise ValueError(msg)
    engine = Engine(head.strip())
    if not tail.strip():
        msg = f"{text.strip()!r} names no voice after {engine}:"
        raise ValueError(msg)
    return Voice(tail.strip(), engine)


DEFAULT_VOICES: Mapping[Language, str] = {Language.ES: "ef_dora", Language.EN: "af_heart"}
"""Kokoro-82M's, Apache-2.0: Phonon's weights are non-commercial and gated, so its voices
are asked for by name (D-255). af_heart is Kokoro's best-graded one."""
TTS_TIMEOUT_SECONDS = 10.0
"""A remote voice is the whole answer's audio, a few hundred kilobytes."""


def _default_voices() -> Mapping[Language, str]:
    return dict(DEFAULT_VOICES)


def _remote() -> LayerSettings:
    return LayerSettings(timeout_seconds=TTS_TIMEOUT_SECONDS)


@dataclass(frozen=True, slots=True)
class TtsSettings:
    enabled: bool = False
    """Off until asked for: a voice is louder than any other feedback."""
    when: Speak = Speak.ALWAYS
    voices: Mapping[Language, str] = field(default_factory=_default_voices)
    """The voice each language is said in, by the engine's name for it, after the
    engine's own when it is not the default one: `"phonon:Nico"` (D-099)."""
    remote: LayerSettings = field(default_factory=_remote)
    """`[tts] provider` and `model`: an OpenAI-compatible `/audio/speech` instead of the
    local engine (D-097). Without a provider, the voice is made on this machine."""

    def __post_init__(self) -> None:
        problems: list[str] = []
        for language in Language:
            try:
                voice = voice_of(self.voices.get(language, ""))
            except ValueError as error:
                problems.append(f"voices.{language}: {error}")
                continue
            if voice.engine is not None and language not in ENGINE_LANGUAGES[voice.engine]:
                problems.append(f"voices.{language}: {voice.engine} has no {language} model")
        if problems:
            raise ConfigError(problems)

    def voice(self, language: Language) -> str:
        return self.voices[language]


@dataclass(frozen=True, slots=True)
class Sound:
    """Mono signed 16-bit little-endian samples, at `rate` Hz."""

    pcm: bytes
    rate: int

    def __post_init__(self) -> None:
        problems: list[str] = []
        if self.rate <= 0:
            problems.append(f"a sample rate is more than 0 Hz, got {self.rate}")
        if len(self.pcm) % 2:
            problems.append(f"16-bit samples take an even number of bytes, got {len(self.pcm)}")
        if problems:
            raise ValueError("; ".join(problems))

    @property
    def seconds(self) -> float:
        return len(self.pcm) / 2 / self.rate


def speaks(settings: TtsSettings, *, watched: bool) -> bool:
    """Whether an answer is said aloud, given whether a feedback UI shows it."""
    if not settings.enabled:
        return False
    return settings.when is Speak.ALWAYS or not watched


def hushed(
    *, speaking: bool, ended: float | None, now: float, tail: float = HUSH_TAIL_SECONDS
) -> bool:
    """Whether hands-free listening must not hear the microphone: while Orfeo speaks and
    for `tail` seconds after (`ended`, on the same clock as `now`), since no echo
    canceller stands between its voice and the wake word."""
    if speaking:
        return True
    return ended is not None and 0 <= now - ended < tail


_FENCE = re.compile(r"^[ \t]*(```|~~~).*?^[ \t]*\1[^\n]*$", re.MULTILINE | re.DOTALL)
_PARAGRAPH = re.compile(r"\n[ \t]*\n")
_NOT_PROSE = re.compile(r"[ \t]*(?:#|```|~~~|\|)")
_ONLY_CODE = re.compile(r"[ \t]*`[^`]*`[ \t]*")
_LINE_MARK = re.compile(r"^[ \t]*(?:[-*+][ \t]+|\d+[.)][ \t]+|>[ \t]*)")
_MARKUP = re.compile(r"\*\*|__|`")
_SPACE = re.compile(r"\s+")
_PAUSED = re.compile(r"[.!?…:;]$")
_DIGITS = str.maketrans("₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹", "01234567890123456789")


def aloud(answer: str, *, long: bool) -> str:
    """What is said of an answer. A short one is said whole. A long one (D-094, D-098)
    is said whole too, as prose: each paragraph and list item a sentence, so the voice
    pauses between them; headings, tables, code blocks and a line that is only code
    (a formula) are left out, since read out they are noise. Subscript digits are read
    as digits ("CO₂"). Nothing when it has no prose. A press cuts it off."""
    if not long:
        return answer
    said: list[str] = []
    for paragraph in _PARAGRAPH.split(_FENCE.sub("", answer)):
        run: list[str] = []
        for line in paragraph.splitlines():
            if not line.strip() or _NOT_PROSE.match(line) or _ONLY_CODE.fullmatch(line):
                continue
            if _LINE_MARK.match(line):
                said.extend(_sentence(run))
                run = []
                said.extend(_sentence([_LINE_MARK.sub("", line)]))
            else:
                run.append(line)
        said.extend(_sentence(run))
    return " ".join(said)


def _sentence(lines: list[str]) -> list[str]:
    text = _SPACE.sub(" ", _MARKUP.sub("", " ".join(lines))).strip().translate(_DIGITS)
    if not text:
        return []
    return [text if _PAUSED.search(text) else f"{text}."]


SHORTEST_SENTENCE = 24
"""A sentence shorter than this, in characters, is said with the one after it (or,
last, the one before): "Sí." alone would be a voice of its own, and a gap after it."""
_CLOSES = "\"'\u201d\u2019»)]"
_OPENS = "\"'\u201c\u2018«([¿¡"
_STOP = re.compile(f"[.!?…]+[{re.escape(_CLOSES)}]*\\s+")
_ABBREVIATION = re.compile(
    r"(?:^|[\s(])(?:\w|sr|sra|srta|dr|dra|dña|mr|mrs|ms|prof|st|sto|sta|ud|uds|vd|vds"
    + r"|vs|ej|aprox|pág|págs|núm|art|cap|fig|av|avda|gral|lic|ing|ee|uu|e\.g|i\.e)\.$",
    re.IGNORECASE,
)


def sentences(text: str) -> tuple[str, ...]:
    """`text` cut into what is said one piece at a time (D-102): a piece ends where a
    sentence does, at ".", "!", "?" or "…" and the space after them, when the next word
    starts one (a capital, a digit, "¿", "¡" or a quote). Not after an abbreviation or
    an initial ("p. ej.", "Sr.", "J. R. R."), and never inside a number ("3.5"), which
    has no space. A piece shorter than `SHORTEST_SENTENCE` joins its neighbour, so a
    short answer stays whole. Nothing for a text of only spaces."""
    said = _SPACE.sub(" ", text).strip()
    if not said:
        return ()
    pieces: list[str] = []
    start = 0
    for stop in _STOP.finditer(said):
        head = said[start : stop.end()].rstrip()
        if not _starts(said, stop.end()) or (
            stop.group().startswith(".") and _ABBREVIATION.search(head.rstrip(_CLOSES))
        ):
            continue
        pieces.append(head)
        start = stop.end()
    pieces.append(said[start:])
    joined: list[str] = []
    for piece in pieces:
        if joined and len(joined[-1]) < SHORTEST_SENTENCE:
            joined[-1] = f"{joined[-1]} {piece}"
        else:
            joined.append(piece)
    if len(joined) > 1 and len(joined[-1]) < SHORTEST_SENTENCE:
        last = joined.pop()
        joined[-1] = f"{joined[-1]} {last}"
    return tuple(joined)


def _starts(text: str, at: int) -> bool:
    first = text[at:].lstrip(_OPENS)[:1]
    return first.isupper() or first.isdigit()
