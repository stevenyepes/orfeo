"""Notes as markdown files in the user's vault (D-200): YAML frontmatter, then the body
as said. Files only: no git, no Obsidian, no process of any kind, since the user commits
and pushes the vault."""

import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from typing import cast

import yaml

from orfeo.application.ports import Failure, WrittenNote
from orfeo.domain.notes import FoundNote, Note, NotesFound, NotesSettings, score

MAX_NOTE_BYTES = 256 * 1024
"""Larger files are skipped by a search: a note is short, and a vault may hold dumps."""
_COLLISIONS = 100
_FRONTMATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


@dataclass(frozen=True, slots=True)
class _Read:
    title: str
    description: str
    body: str
    tags: tuple[str, ...]
    timestamp: datetime | None


class _UnreadableError(Exception):
    pass


class MarkdownVault:
    """The vault `[notes]` names. Writes only under its `folder`, never through a link
    that leads out of the vault; reads only under its `search` folders."""

    def __init__(self, settings: NotesSettings) -> None:
        self.settings: NotesSettings = settings

    def write(self, note: Note) -> WrittenNote | Failure:
        folder = self._folder()
        if isinstance(folder, Failure):
            return folder
        content = render(note).encode()
        for n in range(1, _COLLISIONS + 1):
            name = f"{note.slug}.md" if n == 1 else f"{note.slug}-{n}.md"
            try:
                # "x" is O_CREAT | O_EXCL: it never replaces a file and never follows a
                # link in the file's own place.
                with (folder / name).open("xb") as file:
                    _ = file.write(content)
            except FileExistsError:
                continue
            except OSError as error:
                return Failure(f"cannot write the note: {_reason(error)}")
            path = PurePosixPath(self.settings.folder) / name
            return WrittenNote(str(path), hashlib.sha256(content).hexdigest())
        return Failure(f"cannot write the note: {_COLLISIONS} notes already have its name")

    def remove(self, written: WrittenNote) -> Failure | None:
        path = self._written(written)
        if isinstance(path, Failure):
            return path
        try:
            content = path.read_bytes()
        except FileNotFoundError:
            return Failure("the note is gone already")
        except OSError as error:
            return Failure(f"cannot read the note: {_reason(error)}")
        if hashlib.sha256(content).hexdigest() != written.digest:
            return Failure("the note was changed since, so it stays")
        try:
            path.unlink()
        except OSError as error:
            return Failure(f"cannot delete the note: {_reason(error)}")
        return None

    def _folder(self) -> Path | Failure:
        """The folder notes land in, created if missing, checked before and after: a
        link anywhere on the way may not lead out of the vault."""
        root = self._root()
        if isinstance(root, Failure):
            return root
        folder = root / self.settings.folder
        outside = Failure(f"notes.folder {self.settings.folder!r} leads out of the vault")
        if not _inside(folder, root):
            return outside
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            return Failure(f"cannot create the notes folder: {_reason(error)}")
        return folder if _inside(folder, root) else outside

    def _written(self, written: WrittenNote) -> Path | Failure:
        """Where `written` is, if it can be a note this vault wrote: a plain file right
        in the notes folder."""
        root = self._root()
        if isinstance(root, Failure):
            return root
        relative = PurePosixPath(written.path)
        path = root / relative
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or relative.parent != PurePosixPath(self.settings.folder)
            or not _inside(path, (root / self.settings.folder).resolve())
        ):
            return Failure("not a note Orfeo wrote")
        return path

    def search(self, query: str, limit: int) -> NotesFound | Failure:
        root = self._root()
        if isinstance(root, Failure):
            return root
        found: list[FoundNote] = []
        skipped = 0
        for path in self._files(root):
            try:
                read = _read(path)
            except _UnreadableError:
                skipped += 1
                continue
            points = score(
                query,
                title=read.title,
                description=read.description,
                body=read.body,
                tags=read.tags,
            )
            if points:
                found.append(
                    FoundNote(
                        title=read.title,
                        description=read.description,
                        path=path.relative_to(root).as_posix(),
                        score=points,
                        timestamp=read.timestamp,
                    )
                )
        oldest = datetime.min.replace(tzinfo=UTC)
        found.sort(key=lambda note: (note.score, note.timestamp or oldest), reverse=True)
        return NotesFound(tuple(found[: max(limit, 0)]), len(found), skipped)

    def _root(self) -> Path | Failure:
        try:
            root = Path(self.settings.vault).resolve(strict=True)
        except OSError as error:
            return Failure(f"no notes vault: {_reason(error)}")
        if not root.is_dir():
            return Failure("the notes vault is not a directory")
        return root

    def _files(self, root: Path) -> Iterator[Path]:
        seen: set[Path] = set()
        for folder in self.settings.search:
            base = root / folder
            if not base.is_dir() or not _inside(base, root):
                continue
            for path in sorted(base.rglob("*.md")):
                real = path.resolve()
                if real in seen or not _inside(path, root) or not path.is_file():
                    continue
                seen.add(real)
                yield path


def render(note: Note) -> str:
    """The file a note is: its frontmatter, then its body as said."""
    frontmatter = yaml.safe_dump(
        note.frontmatter, allow_unicode=True, sort_keys=False, width=10_000
    )
    return f"---\n{frontmatter}---\n\n{note.body}\n"


def _read(path: Path) -> _Read:
    try:
        if path.stat().st_size > MAX_NOTE_BYTES:
            raise _UnreadableError
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise _UnreadableError from error
    meta: dict[object, object] = {}
    body = text
    if match := _FRONTMATTER.match(text):
        try:
            raw: object = yaml.safe_load(match.group(1))  # pyright: ignore[reportAny]
        except yaml.YAMLError as error:
            raise _UnreadableError from error
        if isinstance(raw, dict):
            meta = cast("dict[object, object]", raw)
        body = text[match.end() :]
    return _Read(
        title=_text(meta.get("title")) or path.stem.replace("-", " "),
        description=_text(meta.get("description")),
        body=body,
        tags=_tags(meta.get("tags")),
        timestamp=_timestamp(meta.get("timestamp")) or _modified(path),
    )


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _tags(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list):
        return tuple(tag for tag in cast("list[object]", value) if isinstance(tag, str))
    return ()


def _timestamp(value: object) -> datetime | None:
    match value:
        case datetime():
            return value if value.tzinfo else value.replace(tzinfo=UTC)
        case date():
            return datetime(value.year, value.month, value.day, tzinfo=UTC)
        case str():
            try:
                return _timestamp(datetime.fromisoformat(value))
            except ValueError:
                return None
        case _:
            return None


def _modified(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, UTC)
    except OSError:
        return None


def _inside(path: Path, root: Path) -> bool:
    """Whether `path`, every link in it followed, is `root` or under it."""
    return path.resolve().is_relative_to(root)


def _reason(error: OSError) -> str:
    return error.strerror or type(error).__name__
