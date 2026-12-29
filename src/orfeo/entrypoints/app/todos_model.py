"""The to-dos as the app shows them, without a widget (D-214): the daemon's listing
(D-201) read as it sent it, its rows numbered as a voice says them, filtered without
renumbering, and every phrase a press sends taken from it. The app composes no phrase."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from orfeo.application.ports import Failure
from orfeo.entrypoints.app.answers import Answer, flag, items, table, text
from orfeo.entrypoints.app.strings import Strings

TODO_LIST = "todo_list"
"""The intent whose listings are the to-dos."""
TODAY = frozenset({"over", "today"})
"""The sections «Para hoy» shows: what is overdue and what is due today."""
FROM_MAIL = "mail.thread"


class Segment(StrEnum):
    PENDING = "pending"
    RECURRING = "recurring"


@dataclass(frozen=True, slots=True)
class RowAction:
    role: str
    label: str
    say: str
    take: str
    risk: str
    suggested: bool


@dataclass(frozen=True, slots=True)
class ToDoRow:
    n: int
    label: str
    section: str
    due: str | None
    repeat: str | None
    origin: str | None
    acted: str | None
    pick: str | None
    important: bool
    actions: tuple[RowAction, ...]

    def action(self, role: str) -> RowAction | None:
        return next((action for action in self.actions if action.role == role), None)

    @property
    def done(self) -> bool:
        return self.acted == "done"

    @property
    def from_mail(self) -> bool:
        return self.origin == FROM_MAIL


@dataclass(frozen=True, slots=True)
class Group:
    key: str
    label: str
    rows: tuple[ToDoRow, ...]


@dataclass(frozen=True, slots=True)
class ToDoListing:
    id: int
    """0 when the daemon did not keep it: another listing is open to the voice, and a
    press must ask for the to-dos again first."""
    lang: str
    count: int
    sections: tuple[tuple[str, str], ...]
    rows: tuple[ToDoRow, ...]

    @property
    def kept(self) -> bool:
        return self.id > 0

    def row(self, n: int) -> ToDoRow | None:
        return next((row for row in self.rows if row.n == n), None)

    def shown(self, segment: Segment) -> tuple[ToDoRow, ...]:
        """The rows of a segment, each keeping its number: "la tres" names the same to-do
        whatever is filtered (D-201's tabs)."""
        if segment is Segment.RECURRING:
            return tuple(row for row in self.rows if row.repeat is not None)
        return self.rows

    def groups(self, segment: Segment) -> tuple[Group, ...]:
        """The daemon's sections in its order, each with its rows of the segment."""
        rows = self.shown(segment)
        found = (
            Group(key, label, tuple(row for row in rows if row.section == key))
            for key, label in self.sections
        )
        return tuple(group for group in found if group.rows)

    @property
    def today(self) -> tuple[ToDoRow, ...]:
        return tuple(row for row in self.rows if row.section in TODAY)

    @property
    def more(self) -> int:
        """How many to-dos the daemon found past the ones it numbered."""
        return max(0, self.count - len(self.rows))


def listing_of(body: object) -> ToDoListing | None:
    """A listing body as the daemon sends it (D-201), when it is one of to-dos."""
    found = table(body)
    if found.get("intent") != TODO_LIST:
        return None
    raw_id = found.get("id")
    count = found.get("count")
    sections = tuple(
        (key, label)
        for section in items(found.get("sections"))
        if (key := text(table(section).get("key"))) is not None
        and (label := text(table(section).get("label"))) is not None
    )
    return ToDoListing(
        id=raw_id if isinstance(raw_id, int) and not isinstance(raw_id, bool) else 0,
        lang=text(found.get("lang")) or "es",
        count=count if isinstance(count, int) and not isinstance(count, bool) else 0,
        sections=sections,
        rows=tuple(row for raw in items(found.get("items")) if (row := _row(raw)) is not None),
    )


def listing_answer(answer: Answer | Failure) -> ToDoListing | Failure:
    """The `todos` request's answer (D-214)."""
    if isinstance(answer, Failure):
        return answer
    if answer.get("ok") is not True:
        return Failure(text(answer.get("error")) or "the daemon refused the request")
    found = listing_of(answer.get("listing"))
    return Failure("the daemon sent no to-dos") if found is None else found


def _row(raw: object) -> ToDoRow | None:
    found = table(raw)
    n = found.get("n")
    label = text(found.get("label"))
    if not isinstance(n, int) or isinstance(n, bool) or label is None:
        return None
    return ToDoRow(
        n=n,
        label=label,
        section=text(found.get("section")) or "all",
        due=text(found.get("due")),
        repeat=text(found.get("repeat")),
        origin=text(found.get("origin")),
        acted=text(found.get("acted")),
        pick=text(found.get("pick")),
        important=flag(found.get("important")),
        actions=tuple(
            action for one in items(found.get("actions")) if (action := _action(one)) is not None
        ),
    )


def _action(raw: object) -> RowAction | None:
    found = table(raw)
    role, take = text(found.get("role")), text(found.get("take"))
    if role is None or take is None:
        return None
    return RowAction(
        role=role,
        label=text(found.get("label")) or role,
        say=text(found.get("say")) or role,
        take=take,
        risk=text(found.get("risk")) or "green",
        suggested=flag(found.get("suggested")),
    )


# --- the detail pane -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Detail:
    """What the pane says of one to-do, line by line, and the buttons it has: each an
    action the daemon listed for it, said as its phrase."""

    title: str
    lines: tuple[tuple[str, str], ...]
    """(what, value) pairs: due, repeats, kept from, language."""
    buttons: tuple[RowAction, ...]
    voice: tuple[str, ...]
    """The phrases that do the same by voice, as the daemon built them."""
    stop_said: bool
    """A to-do that repeats is stopped by voice only (D-208)."""


BUTTON_ROLES = ("done", "later", "read")
"""The actions the pane offers as buttons, in its order: «Hecho», «Mañana», «Abrir
correo». Any other role the daemon lists follows them."""


def detail(row: ToDoRow, listing: ToDoListing, strings: Strings) -> Detail:
    lines: list[tuple[str, str]] = [
        (strings.get("todos.detail.due"), row.due or strings.get("todos.detail.undated"))
    ]
    if row.repeat is not None:
        lines.append((strings.get("todos.detail.repeat"), row.repeat))
    if row.from_mail:
        lines.append((strings.get("todos.detail.origin"), strings.get("todos.detail.mail")))
    lines.append((strings.get("todos.detail.lang"), strings.get(f"todos.lang.{listing.lang}")))
    ordered = sorted(
        row.actions,
        key=lambda action: (
            BUTTON_ROLES.index(action.role) if action.role in BUTTON_ROLES else len(BUTTON_ROLES)
        ),
    )
    buttons = tuple(action for action in ordered if not (row.done and action.role == "done"))
    voice = tuple(action.take for action in buttons if action.role in {"done", "later"})
    return Detail(
        title=row.label,
        lines=tuple(lines),
        buttons=buttons,
        voice=voice,
        stop_said=row.repeat is not None,
    )


def button_label(action: RowAction, row: ToDoRow, strings: Strings) -> str:
    """«Abrir correo» for a to-do kept from a mail; else the daemon's own word."""
    if action.role == "read" and row.from_mail:
        return strings.get("todos.open_mail")
    return action.label


def voice_hint(rows: Sequence[ToDoRow], strings: Strings) -> str | None:
    """ "Por voz: «la uno hecha» · «la uno para mañana»", from the first row's own
    phrases: the daemon builds every phrase, the app only quotes them."""
    for row in rows:
        takes = [
            action.take for role in ("done", "later") if (action := row.action(role)) is not None
        ]
        if takes:
            return strings.get("todos.voice", phrases=" · ".join(f"«{take}»" for take in takes))
    return None
