"""To-dos Orfeo keeps itself (D-200): a title, maybe a due time that rings like a
reminder, maybe a link back to the mail it came from, maybe how often it comes back
(D-208). Done and postponed ones are kept as history.

Pure: time is always passed in, and keeping them is an adapter's job. A title may be
someone else's text (a mail's subject): it is said back quoted, as data, and never
appears in an error.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from orfeo.domain.due import due_text
from orfeo.domain.errors import OrfeoError
from orfeo.domain.items import ITEM_ID_LIMIT, ITEM_LABEL_LIMIT, Item, Need, kind_problem, qualified
from orfeo.domain.language import Language
from orfeo.domain.plugins import RESERVED
from orfeo.domain.repeats import Recurrence, repeat_text

TODO_KIND = "todo.item"
"""The bare kind of a to-do as an item, as a manifest says it."""
BUILTIN = RESERVED
"""What qualifies a built-in intent's kinds: no plugin may take the name (D-119)."""
TODO_ITEM_KIND = qualified(TODO_KIND, BUILTIN)
"""A to-do as a listed item: `todo.item@orfeo`."""
TODO_TITLE_SLOT = "title"
"""`todo_add` takes its title, what the user said, in this text slot."""
TITLE_LIMIT = ITEM_LABEL_LIMIT
"""Characters of a title: it is a listed item's label, said in full."""
MESSAGE_ID_LIMIT = 998
"""RFC 5322's longest line, so the longest a Message-ID can be."""
LISTED = 5
"""To-dos said in a list; the rest are counted."""

_APP = re.compile(r"[a-z][a-z0-9_]*")
_ELLIPSIS = "…"


class ToDoError(OrfeoError):
    """A to-do that breaks its invariants. Its message never quotes the title."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems: tuple[str, ...] = tuple(problems)


class Status(StrEnum):
    OPEN = "open"
    DONE = "done"


@dataclass(frozen=True, slots=True)
class ToDoLink:
    """Where a to-do came from, to find it again: for a mail, its RFC 5322 Message-ID
    (Mailspring's `headerMessageId`), which outlives any app; `app` the plugin that
    listed it and `hint` that app's id for it, a shortcut never relied on alone."""

    kind: str
    """The bare kind of the item it came from: `mail.thread`."""
    app: str
    message_id: str
    hint: str = ""

    def __post_init__(self) -> None:
        if problems := self.problems():
            raise ToDoError(problems)

    def problems(self) -> list[str]:
        problems: list[str] = []
        if (problem := kind_problem(self.kind)) is not None:
            problems.append(f"link.kind: {problem}")
        if not _APP.fullmatch(self.app):
            problems.append("link.app: not a plugin's name")
        message_id = self.message_id
        if not message_id or len(message_id) > MESSAGE_ID_LIMIT:
            problems.append(f"link.message_id: must be 1 to {MESSAGE_ID_LIMIT} characters")
        elif not message_id.isascii() or not all(
            c.isprintable() and not c.isspace() for c in message_id
        ):
            problems.append("link.message_id: must be printable ascii without spaces")
        if len(self.hint) > ITEM_ID_LIMIT:
            problems.append(f"link.hint: longer than {ITEM_ID_LIMIT} characters")
        elif any(not c.isprintable() for c in self.hint):
            problems.append("link.hint: must not hold control characters")
        return problems


@dataclass(frozen=True, slots=True)
class ToDo:
    """One to-do, open or done. `rung` says its due time has rung, so it never rings
    twice; postponing it sets a new due time and rings again. `postponed` counts how
    often it was put off, history for the decision model (D-182).

    A to-do with a `repeat` is always due: "hecho" moves it to its next time rather
    than closing it, and `stopped` marks one closed by stopping its repeat (D-208)."""

    id: int
    title: str
    created: datetime
    language: Language
    """The language it was made in, which it rings in."""
    due: datetime | None = None
    rung: bool = False
    link: ToDoLink | None = None
    status: Status = Status.OPEN
    done_at: datetime | None = None
    postponed: int = 0
    repeat: Recurrence | None = None
    stopped: bool = False

    def __post_init__(self) -> None:
        problems: list[str] = []
        if self.id < 1:
            problems.append(f"id must be positive, got {self.id}")
        problems.extend(f"title: {problem}" for problem in title_problems(self.title))
        problems.extend(
            f"{name}: must be timezone-aware"
            for name, at in (
                ("created", self.created),
                ("due", self.due),
                ("done_at", self.done_at),
            )
            if at is not None and at.utcoffset() is None
        )
        if self.rung and self.due is None:
            problems.append("rung: only a to-do with a due time rings")
        if (self.status is Status.DONE) != (self.done_at is not None):
            problems.append("done_at: set when, and only when, it is done")
        if self.postponed < 0:
            problems.append(f"postponed: must not be negative, got {self.postponed}")
        if self.repeat is not None and self.due is None:
            problems.append("repeat: a to-do that comes back is always due")
        if self.stopped and (self.repeat is None or self.status is not Status.DONE):
            problems.append("stopped: only a to-do that repeated is closed by stopping it")
        if problems:
            raise ToDoError(problems)

    @property
    def external(self) -> bool:
        """Its title is someone else's text, a mail's subject: said as data, quoted."""
        return self.link is not None

    @property
    def open(self) -> bool:
        return self.status is Status.OPEN

    def overdue(self, now: datetime) -> bool:
        return self.open and self.due is not None and self.due <= now

    def rings(self, now: datetime) -> bool:
        """Whether it is due and has yet to ring."""
        return self.overdue(now) and not self.rung

    def item(self, now: datetime) -> Item:
        """It as a listed item: offers act on it by its id (D-194), the overdue first."""
        return Item(
            str(self.id),
            self.title,
            TODO_ITEM_KIND,
            important=self.overdue(now),
            need=Need.DO,
            due=None if self.due is None else self.due.astimezone(now.tzinfo).date(),
            due_at=self.due,
            origin="" if self.link is None else self.link.kind,
            repeat=self.repeat,
        )


def title_problems(title: str) -> list[str]:
    """What makes `title` no to-do's title; never quoting it."""
    if not title.strip():
        return ["must not be empty"]
    problems: list[str] = []
    if len(title) > TITLE_LIMIT:
        problems.append(f"longer than {TITLE_LIMIT} characters")
    if any(not c.isprintable() for c in title):
        problems.append("must be one line without control characters")
    if title != title.strip():
        problems.append("must not start or end with spaces")
    return problems


def todo_title(text: str) -> str:
    """`text` as a title: one line, control characters and runs of spaces made one
    space, cut to `TITLE_LIMIT` with an ellipsis. A mail's subject may be any length.
    Raises `ToDoError` when nothing is left."""
    words = "".join(c if c.isprintable() else " " for c in text).split()
    title = " ".join(words)
    if not title:
        raise ToDoError(["title: must not be empty"])
    if len(title) > TITLE_LIMIT:
        title = title[: TITLE_LIMIT - 1].rstrip() + _ELLIPSIS
    return title


def listed(todos: Iterable[ToDo]) -> list[ToDo]:
    """Soonest due first, then the undated in the order they were made."""
    return sorted(todos, key=lambda t: (t.due is None, t.due or t.created, t.id))


# --- what is said ------------------------------------------------------------------------


def _quoted(todo: ToDo, language: Language) -> str:
    title = f"«{todo.title}»" if language is Language.ES else f"“{todo.title}”"
    if not todo.external:
        return title
    return f"el correo {title}" if language is Language.ES else f"the mail {title}"


def _when(todo: ToDo, now: datetime, language: Language) -> str:
    if todo.due is None:
        return ""
    if todo.repeat is not None:
        often = repeat_text(todo.repeat, language, hour=False)
        return f" ({due_text(todo.due, now, language)}, {often})"
    return f" ({due_text(todo.due, now, language)})"


def added_text(todo: ToDo, now: datetime, language: Language) -> str:
    title = _quoted(todo, language)
    if todo.repeat is not None and todo.due is not None:
        often = repeat_text(todo.repeat, language)
        first = due_text(todo.due, now, language)
        if language is Language.ES:
            return f"Añadido a pendientes: {title}, {often}; la primera vez, {first}"
        return f"Added to your to-dos: {title}, {often}; first due {first}"
    if language is Language.ES:
        due = "" if todo.due is None else f", para {due_text(todo.due, now, language)}"
        return f"Añadido a pendientes: {title}{due}"
    due = "" if todo.due is None else f", due {due_text(todo.due, now, language)}"
    return f"Added to your to-dos: {title}{due}"


def done_text(todo: ToDo, language: Language) -> str:
    title = _quoted(todo, language)
    return f"Hecho: {title}" if language is Language.ES else f"Done: {title}"


def advanced_text(todo: ToDo, now: datetime, language: Language) -> str:
    """A to-do that comes back, done this time: when its next time is (D-208)."""
    title = _quoted(todo, language)
    when = "" if todo.due is None else due_text(todo.due, now, language)
    if language is Language.ES:
        return f"Hecho: {title}. La próxima vez, {when}"
    return f"Done: {title}. Next time: {when}"


def stopped_text(todo: ToDo, language: Language) -> str:
    """A to-do whose repeat was stopped, closed (D-208)."""
    title = _quoted(todo, language)
    if language is Language.ES:
        return f"Ya no se repite: {title}"
    return f"No longer repeats: {title}"


def postponed_text(todo: ToDo, now: datetime, language: Language) -> str:
    title = _quoted(todo, language)
    if todo.due is None:
        return f"Pospuesto: {title}" if language is Language.ES else f"Put off: {title}"
    when = due_text(todo.due, now, language)
    if language is Language.ES:
        return f"Pospuesto para {when}: {title}"
    return f"Put off until {when}: {title}"


def list_text(todos: Iterable[ToDo], now: datetime, language: Language) -> str:
    """The open to-dos, soonest due first, up to `LISTED`, the rest counted."""
    pending = listed(t for t in todos if t.open)
    es = language is Language.ES
    if not pending:
        return "No tienes pendientes." if es else "Nothing on your to-do list."
    shown = [_quoted(t, language) + _when(t, now, language) for t in pending[:LISTED]]
    if more := len(pending) - len(shown):
        shown.append(f"y {more} más" if es else f"and {more} more")
    if len(pending) == 1:
        head = "Tienes un pendiente" if es else "You have one to-do"
    else:
        head = f"Tienes {len(pending)} pendientes" if es else f"You have {len(pending)} to-dos"
    return f"{head}: {'; '.join(shown)}."


def fired_text(todo: ToDo) -> tuple[str, str]:
    """The title and the text of a to-do whose due time came, in its language."""
    if todo.language is Language.ES:
        return "Pendiente", _quoted(todo, todo.language)
    return "To-do", _quoted(todo, todo.language)


def missed_text(todo: ToDo, now: datetime) -> tuple[str, str]:
    """The title and the text of a to-do that fell due while the daemon was down: when
    it was due, however long ago (a to-do is not dropped as a stale timer is)."""
    language = todo.language
    title = _quoted(todo, language)
    when = "" if todo.due is None else due_text(todo.due, now, language)
    if language is Language.ES:
        return "Pendiente vencido", f"{title} (era {when})"
    return "Overdue to-do", f"{title} (due {when})"


def missed_many_text(count: int, language: Language) -> tuple[str, str]:
    """The title and the text of several to-dos that fell due while the daemon was
    down, rung once."""
    if language is Language.ES:
        return "Pendientes vencidos", f"{count} pendientes vencieron mientras Orfeo estaba apagado."
    return "Overdue to-dos", f"{count} to-dos fell due while Orfeo was off."
