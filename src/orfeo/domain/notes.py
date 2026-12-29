"""Notes written into the user's vault (D-200): `[notes]`, what a note holds, and how
one is found again. The vault is an OKF bundle that is pushed to a remote, so a note
holds only what the user dictated, and nothing in it names a filesystem path."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from orfeo.domain.errors import ConfigError, OrfeoError
from orfeo.domain.language import Language
from orfeo.domain.transcript import folded, only_points

NOTE_TYPE = "Note"
"""The OKF `type` this vault gives an atomic idea."""
DEFAULT_FOLDER = "notes/inbox"
DEFAULT_SEARCH = ("notes",)
DEFAULT_TAGS = ("voice",)
NOTE_LIMIT = 1000
NOTE_TEXT_SLOT = "text"
"""`note_add` takes what to note, as dictated, in this text slot."""
NOTE_QUERY_SLOT = "query"
"""`note_search` takes what to look for in this text slot."""
QUERY_LIMIT = 100
"""Characters of what a note search looks for: a few words said."""
"""Characters a dictated note may have."""
TITLE_LIMIT = 60
DESCRIPTION_LIMIT = 160
SLUG_LIMIT = 60
_SHOWN = 3
"""Notes a search names aloud."""
_TAG = re.compile(r"[\w-]{1,32}")
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s")
# A path as text says it: absolute, home or dot relative, a file URL, a drive letter. "y/o"
# and "km/h" are words, and a URL's own slashes are not a path on this machine.
_PATH = re.compile(
    r"(?<![\w:/.~])(?:~|\.{1,2})?/[\w.-]+|\$HOME\b|\bfile:/|\b[A-Za-z]:\\",
    re.IGNORECASE,
)
_STOP = frozenset(
    (
        "de del la las el los lo un una unos unas y o en que por para con sin al mi mis sobre"
        + " algo acerca the a an of and or in on to for with about my what something"
    ).split()
)
"""Words a search does not look for."""


def _folder_problems(key: str, folder: str, *, root: bool) -> list[str]:
    parts = [part for part in folder.split("/") if part not in {"", "."}]
    if not folder.strip():
        return [f"{key}: must not be empty"]
    if folder.startswith(("/", "~")):
        return [f"{key}: {folder!r} must be relative to the vault"]
    if ".." in parts:
        return [f"{key}: {folder!r} must not leave the vault ('..')"]
    if not root and not parts:
        return [f"{key}: must be a folder inside the vault, not its root"]
    return []


@dataclass(frozen=True, slots=True, kw_only=True)
class NotesSettings:
    """`[notes]`: the vault notes are written into, `vault` absolute; the folder they
    land in and the folders a search reads, both relative to it; the tags every note is
    given. Every profile shares it. Raises `ConfigError` with every problem."""

    vault: str
    folder: str = DEFAULT_FOLDER
    search: tuple[str, ...] = DEFAULT_SEARCH
    tags: tuple[str, ...] = DEFAULT_TAGS

    def __post_init__(self) -> None:
        problems: list[str] = []
        if not self.vault.strip():
            problems.append("vault: must not be empty")
        elif not self.vault.startswith("/"):
            problems.append(f"vault: {self.vault!r} is not absolute")
        problems.extend(_folder_problems("folder", self.folder, root=False))
        if not self.search:
            problems.append("search: must name at least one folder")
        for n, folder in enumerate(self.search):
            problems.extend(_folder_problems(f"search.{n}", folder, root=True))
        problems.extend(
            f"tags.{n}: {tag!r} is not a tag: letters, digits, '-' and '_', up to 32"
            for n, tag in enumerate(self.tags)
            if not _TAG.fullmatch(tag)
        )
        if problems:
            raise ConfigError(problems)


class Refusal(StrEnum):
    EMPTY = "empty"
    POINTS = "points"
    """Only a pointer at the selection or the screen: a note holds what was said, never
    what was on the screen."""
    PATH = "path"
    """It names a filesystem path, which the bundle must never hold."""
    TOO_LONG = "too_long"


class NoteError(OrfeoError):
    """What was said cannot be a note. Never quotes it."""

    def __init__(self, refusal: Refusal) -> None:
        super().__init__(f"not a note: {refusal}")
        self.refusal: Refusal = refusal


@dataclass(frozen=True, slots=True, kw_only=True)
class Note:
    """A note as dictated: `body` as said, `title` and `description` its first words."""

    title: str
    description: str
    body: str
    tags: tuple[str, ...]
    timestamp: datetime
    language: Language

    def __post_init__(self) -> None:
        if self.timestamp.tzinfo is None:
            raise ValueError("a note's timestamp must be aware")

    @property
    def slug(self) -> str:
        """Its file name without `.md`: the title in kebab-case ASCII, no date (the
        bundle's own convention)."""
        return slug(self.title)

    @property
    def frontmatter(self) -> dict[str, str | list[str]]:
        """Its OKF frontmatter, never a `resource`: a note describes no asset."""
        return {
            "type": NOTE_TYPE,
            "title": self.title,
            "description": self.description,
            "tags": list(self.tags),
            "timestamp": self.timestamp.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }


def note_from(
    text: str, now: datetime, language: Language, tags: Sequence[str] = DEFAULT_TAGS
) -> Note:
    """The note `text` dictates; raises `NoteError` when it is empty, only points at the
    selection or the screen, names a filesystem path, or is past `NOTE_LIMIT`."""
    body = "\n".join(" ".join(line.split()) for line in text.strip().splitlines()).strip()
    if not folded(body):
        raise NoteError(Refusal.EMPTY)
    if len(body) > NOTE_LIMIT:
        raise NoteError(Refusal.TOO_LONG)
    if only_points(body):
        raise NoteError(Refusal.POINTS)
    if _PATH.search(body):
        raise NoteError(Refusal.PATH)
    line = " ".join(body.split())
    first = _SENTENCE_END.split(line, maxsplit=1)[0]
    title = _words_up_to(first.rstrip(".!?…:;, "), TITLE_LIMIT)
    return Note(
        title=title[:1].upper() + title[1:],
        description=_words_up_to(first, DESCRIPTION_LIMIT),
        body=body,
        tags=tuple(tags),
        timestamp=now,
        language=language,
    )


def _words_up_to(text: str, limit: int) -> str:
    """`text` cut at a word to at most `limit` characters, "…" marking a cut."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0] if " " in text[: limit - 1] else text[: limit - 1]
    return cut.rstrip(" ,;:") + "…"


def slug(title: str) -> str:
    """`title` in kebab-case ASCII, at most `SLUG_LIMIT` characters, cut at a word;
    "note" when nothing is left."""
    ascii_text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    words = re.sub(r"[^a-z0-9]+", " ", ascii_text.casefold()).split()
    kept: list[str] = []
    for word in words:
        if len("-".join([*kept, word])) > SLUG_LIMIT:
            break
        kept.append(word)
    if not kept and words:
        kept = [words[0][:SLUG_LIMIT]]
    return "-".join(kept) or "note"


def _query_words(query: str) -> list[str]:
    return list(dict.fromkeys(w for w in folded(query).split() if w not in _STOP))


def _matches(word: str, words: frozenset[str]) -> bool:
    if word in words:
        return True
    return any(
        (min(len(word), len(other)) >= 4 and (other.startswith(word) or word.startswith(other)))
        for other in words
    )


def score(query: str, *, title: str, description: str, body: str, tags: Sequence[str]) -> int:
    """How well a note answers `query`: each of its words, past the small ones, counts 3
    in the title, 2 in the tags, 1 elsewhere, its best place only; a word and its plural
    are one. Zero is no match."""
    fields = (
        (3, frozenset(folded(title).split())),
        (2, frozenset(w for tag in tags for w in folded(tag).split())),
        (1, frozenset(folded(f"{description} {body}").split())),
    )
    return sum(
        max((weight for weight, words in fields if _matches(word, words)), default=0)
        for word in _query_words(query)
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class FoundNote:
    """A note a search found: its title and description as the file has them (any
    author's text, quoted as data), where it is in the vault, and how well it matched."""

    title: str
    description: str
    path: str
    """Relative to the vault, with '/'."""
    score: int
    timestamp: datetime | None = None


@dataclass(frozen=True, slots=True)
class NotesFound:
    """The best notes for a query, best first; `total` counts every match, `skipped`
    the files that could not be read (too large, unreadable, broken frontmatter)."""

    notes: tuple[FoundNote, ...] = ()
    total: int = 0
    skipped: int = 0


def _one_line(text: str, limit: int) -> str:
    line = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return _words_up_to(line.replace("«", '"').replace("»", '"'), limit)


def found_text(found: NotesFound, query: str, language: Language) -> str:
    """What a search for `query` found, said aloud: the best note's description, then
    the titles of the next ones, each quoted as data."""
    asked = _one_line(query, TITLE_LIMIT)
    es = language is Language.ES
    if not found.notes:
        return f"No encontré notas sobre «{asked}»." if es else f"I found no notes about «{asked}»."
    best = found.notes[0]
    said = _one_line(best.description or best.title, DESCRIPTION_LIMIT)
    if found.total == 1:
        return (
            f"Una nota sobre «{asked}»: «{said}»." if es else f"One note about «{asked}»: «{said}»."
        )
    others = [f"«{_one_line(n.title, TITLE_LIMIT)}»" for n in found.notes[1:_SHOWN]]
    more = found.total - 1 - len(others)
    if more > 0:
        others.append(f"{more} más" if es else f"{more} more")
    joined = _joined(others, "y" if es else "and")
    if es:
        return f"{found.total} notas sobre «{asked}». La primera: «{said}»; también {joined}."
    return f"{found.total} notes about «{asked}». The first: «{said}»; also {joined}."


def _joined(parts: Sequence[str], conjunction: str) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return f"{', '.join(parts[:-1])} {conjunction} {parts[-1]}"


_REFUSED: dict[Refusal, tuple[str, str]] = {
    Refusal.EMPTY: ("No oí qué apuntar.", "I didn't hear what to note."),
    Refusal.POINTS: (
        "Dime qué apuntar: no apunto lo que hay en pantalla.",
        "Tell me what to note: I don't note what's on the screen.",
    ),
    Refusal.PATH: (
        "No apunto rutas de archivos: las notas se publican.",
        "I don't note file paths: notes get published.",
    ),
    Refusal.TOO_LONG: (
        f"Es demasiado para una nota: hasta {NOTE_LIMIT} caracteres.",
        f"That's too long for a note: up to {NOTE_LIMIT} characters.",
    ),
}


def noted_text(note: Note, language: Language) -> str:
    """What is said back once a note is written: its title, quoted."""
    title = _one_line(note.title, TITLE_LIMIT)
    return f"Apuntado: «{title}»." if language is Language.ES else f"Noted: «{title}»."


def refused_text(error: NoteError, language: Language) -> str:
    """Why what was said is not a note, said aloud; never what was said."""
    es, en = _REFUSED[error.refusal]
    return es if language is Language.ES else en
