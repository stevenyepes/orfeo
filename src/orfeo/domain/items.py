"""A handler's result items (D-178): things a reply lists (threads, features) that a
later step of a plan may act on, each an id for the handler and a label for people.

The model never sees an id: a plan shows it the labels, numbered, and a `ref` slot
names an item by that number, which Orfeo maps back to the id.

Each item has a kind naming what it is and where it came from (D-182):
`mail.thread@mailspring`. A manifest says the bare kind; loading a plugin's intents adds
the plugin, so a ref slot picks only items of its kind listed by its own plugin. With
two mail plugins, a thread never reaches the other's tool."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from orfeo.domain.repeats import Recurrence

ITEMS_LIMIT = 50
"""Items one reply may carry."""
ITEMS_SHOWN = 20
"""Items of a step's result the model reads back and a ref slot may pick (D-178): with
each label cut to the agent's `ITEM_LABEL_SHOWN`, the list stays within `LOOK_LIMIT`.
A listing numbers as many for a voice or a button to act on (D-201)."""
ITEM_ID_LIMIT = 200
"""Characters of an item's id: a thread or feature id, never a document."""
ITEM_LABEL_LIMIT = 120
"""Characters of an item's label: what the confirmation names, in full."""
ITEM_PLACEHOLDER = "{item}"
"""Where an offer's phrase names its item (D-194)."""
ITEM_VERSION_LIMIT = 64
"""Characters of an item's version: a timestamp or a revision, never text."""


class Need(StrEnum):
    """What an item asks of the user (D-182): which offers suit it."""

    RESPOND = "respond"
    DECIDE = "decide"
    DO = "do"
    ATTEND = "attend"
    READ = "read"
    NONE = "none"


ASKS = frozenset({Need.RESPOND, Need.DECIDE, Need.DO, Need.ATTEND})
"""The needs that ask something of the user; `read` and `none` are notices."""


class Role(StrEnum):
    """What an intent does to an item of its kind (D-182): lists them, or acts on one."""

    LIST = "list"
    READ = "read"
    REFRESH = "refresh"
    EXPLAIN = "explain"
    MARK_READ = "mark_read"
    STAR = "star"
    ARCHIVE = "archive"
    TRASH = "trash"
    REPLY_DRAFT = "reply_draft"
    LATER = "later"
    DONE = "done"
    RETRY = "retry"
    REWORK = "rework"
    START = "start"


@dataclass(frozen=True, slots=True)
class Item:
    """One item of a reply: `id` goes back to a handler, `label` is shown. `kind` is
    the qualified kind a ref slot must name to pick it; `important` puts it first.
    `need` is what it asks of the user, None when nothing said, and `due` by when,
    as the reader answers it (D-182). `version` changes when the item does (a thread's
    latest message), so a need read of it is read again; empty when the data says
    none. `due_at` is a to-do's due time to the minute (D-200). `glance` is what the
    reader read its need from, for a UI to show and nothing else: kept in memory with
    that need alone, never logged, written or put to a model again (D-201). `origin`
    is the bare kind of what a to-do was kept from (`mail.thread`), empty for anything
    else. `repeat` is how often a to-do comes back, None when it does not (D-208)."""

    id: str
    label: str
    kind: str = ""
    important: bool = False
    need: Need | None = None
    version: str = ""
    due: date | None = None
    due_at: datetime | None = None
    glance: str = ""
    origin: str = ""
    repeat: Recurrence | None = None


_NAME = r"[a-z][a-z0-9_]*"
_KIND = re.compile(rf"{_NAME}(\.{_NAME})*")
_QUALIFIED = re.compile(rf"{_NAME}(\.{_NAME})*@{_NAME}")


def kind_problem(kind: str) -> str | None:
    """What makes `kind` no bare kind as a manifest says it (`mail.thread`), if
    anything: the plugin is added on load, never written."""
    if not _KIND.fullmatch(kind):
        return f"{kind!r} is not a kind: dotted lowercase names, such as 'mail.thread'"
    return None


def qualified(kind: str, plugin: str) -> str:
    """`kind` as listed by `plugin`: `mail.thread@mailspring`."""
    return f"{kind}@{plugin}"


def is_qualified(kind: str) -> bool:
    return _QUALIFIED.fullmatch(kind) is not None


def bare(kind: str) -> str:
    """`kind` without its plugin, as a model reads it: `mail.thread`."""
    return kind.partition("@")[0]


def item_id_problem(value: str) -> str | None:
    """What makes `value` no item id, if anything."""
    if not value.strip():
        return "must not be empty"
    if len(value) > ITEM_ID_LIMIT:
        return f"longer than {ITEM_ID_LIMIT} characters"
    if any(not char.isprintable() for char in value):
        return "must not hold control characters"
    return None


def items_problems(items: Sequence[Item], where: str = "items") -> list[str]:
    """Every problem with a reply's items, each under `where` and its index: how many,
    each id and label, and an id given twice, which a number could not tell apart."""
    problems: list[str] = []
    if len(items) > ITEMS_LIMIT:
        problems.append(f"{where}: more than {ITEMS_LIMIT}")
    first: dict[str, int] = {}
    for n, item in enumerate(items):
        if (problem := item_id_problem(item.id)) is not None:
            problems.append(f"{where}.{n}.id: {problem}")
        elif item.id in first:
            problems.append(f"{where}.{n}.id: repeats the id of item {first[item.id]}")
        else:
            first[item.id] = n
        label = " ".join(item.label.split())
        if not label:
            problems.append(f"{where}.{n}.label: must not be empty")
        elif len(item.label) > ITEM_LABEL_LIMIT:
            problems.append(f"{where}.{n}.label: longer than {ITEM_LABEL_LIMIT} characters")
        elif any(not char.isprintable() for char in label):
            problems.append(f"{where}.{n}.label: must not hold control characters")
        if len(item.version) > ITEM_VERSION_LIMIT:
            problems.append(f"{where}.{n}.version: longer than {ITEM_VERSION_LIMIT} characters")
        elif any(not char.isprintable() for char in item.version):
            problems.append(f"{where}.{n}.version: must not hold control characters")
    return problems
