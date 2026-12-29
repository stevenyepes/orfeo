from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum

from orfeo.domain.catalog import Layer
from orfeo.domain.errors import OrfeoError
from orfeo.domain.intent import MetaKind
from orfeo.domain.language import Language
from orfeo.domain.slots import SlotValue
from orfeo.domain.transcript import says

KEPT_OUT = "…"
"""Stands for dictated words an entry leaves out (D-091)."""

OFFERED = "offered"
"""How the detail of an utterance offered as two readings (D-069) begins."""
VIA_AGENT = "via agent"
"""How the detail of a plan's step begins (D-116)."""
VIA_LOOK = "via agent, looked"
"""How the detail of a plan's step with a value a look read begins (D-123)."""
VIA_PICK = "via agent, picked"
"""How the detail of a plan's step that picked items of a result begins (D-178)."""
VIA_FOCUS = "via focus"
"""How the detail of an action on the focus item begins (D-182)."""
VIA_OFFER = "via offer"
"""How the detail of an offer taken begins (D-182)."""
CONFIRMED = "confirmed"
"""How the detail of a "sí" that ran a held match names it (D-019)."""
UNDO_OF = "undo of"
"""How the detail of an undo names the action it undid (D-048)."""
CANCELLED_PENDING = "cancelled pending"
"""How the detail of an utterance that cancelled a held match begins (D-019)."""


class HistoryEntryError(OrfeoError):
    """A history entry is internally inconsistent."""


class Outcome(StrEnum):
    RAN = "ran"
    REFUSED = "refused"
    FAILED = "failed"
    NO_MATCH = "no_match"
    PENDING = "pending"
    """A red intent was held for confirmation (D-019); a later entry says what came of it."""


class Entered(StrEnum):
    """How an utterance reached Orfeo when it was not said (D-212): typed in a UI, or a
    held item confirmed by a click there. A spoken one, or a button's phrase, has none."""

    TYPED = "typed"
    CLICK = "click"


@dataclass(frozen=True, slots=True, kw_only=True)
class HistoryEntry:
    """One heard utterance and what came of it.

    Self-contained (ids and values, no references to live objects) so it serialises as
    one record, and a later labelled-example log (D-019) can quote it whole.
    """

    at: datetime
    text: str
    outcome: Outcome
    intent_id: str | None = None
    language: Language | None = None
    slots: Mapping[str, SlotValue] = field(default_factory=dict[str, SlotValue])
    argv: tuple[str, ...] | None = None
    detail: str | None = None
    meta: MetaKind | None = None
    """Set when the utterance was about Orfeo itself; `repeat` and `misroute` skip it."""
    layer: Layer = Layer.TEMPLATE
    """The router layer that resolved it; the labelled examples need to know (D-019)."""
    via: Entered | None = None
    """Typed or clicked, not said (D-212); a click is recorded as the «confirmo» it
    stands for, so "otra vez" finds the action it confirmed as it does after the word."""

    def __post_init__(self) -> None:
        if problems := self._problems():
            raise HistoryEntryError("; ".join(problems))

    def _problems(self) -> list[str]:
        problems: list[str] = []
        if (utc := _utc_problem(self.at)) is not None:
            problems.append(utc)
        matched = self.intent_id is not None
        if self.outcome is Outcome.NO_MATCH and matched:
            problems.append("a no_match entry cannot name an intent")
        if self.outcome is not Outcome.NO_MATCH and not matched:
            problems.append(f"a {self.outcome} entry must name its intent")
        if self.outcome is Outcome.NO_MATCH and self.meta is not None:
            problems.append("a no_match entry cannot be a meta intent")
        if self.outcome is Outcome.NO_MATCH and self.layer is not Layer.TEMPLATE:
            problems.append("a no_match entry was resolved by no layer")
        return problems


class Unrepeatable(StrEnum):
    """Why the user's last command cannot be repeated (D-203)."""

    ABOUT_ORFEO = "it was about Orfeo itself"
    NOT_RUN = "it did not run"
    CANCELLED = "it was cancelled"


@dataclass(frozen=True, slots=True)
class NotRepeatable:
    """The user's last command, which `repeat` does not re-run, and why (D-203)."""

    entry: HistoryEntry
    why: Unrepeatable


def to_repeat(newest_first: Iterable[HistoryEntry]) -> HistoryEntry | NotRepeatable | None:
    """What `repeat` re-runs: the user's last command, never an older one (D-203).

    The last command is the newest entry that is neither a `repeat` (so "otra vez"
    twice repeats the same action twice) nor stray speech, with the steps of its plan
    (D-116); of those, the newest that is repeatable. A "sí" stands for the action it
    confirmed, the held entry just before it; a cancelled one is not repeated. `None`
    when nothing was said that could be.
    """
    entries = list(newest_first)
    at = next((i for i, entry in enumerate(entries) if not _passed_over(entry)), None)
    if at is None:
        return None
    last = entries[at]
    if _cancelled(last):
        return NotRepeatable(last, Unrepeatable.CANCELLED)
    end = at + 1
    while last.meta in _PLANS and end < len(entries) and entries[end].layer is Layer.AGENT:
        end += 1
    if (found := next((e for e in entries[at:end] if repeatable(e)), None)) is not None:
        return found
    if end == at + 1 and (action := _stood_for(last, entries[end:])) is not None:
        return action
    if last.outcome is not Outcome.RAN or last.meta is MetaKind.ACT:
        return NotRepeatable(last, Unrepeatable.NOT_RUN)
    return NotRepeatable(last, Unrepeatable.ABOUT_ORFEO)


def repeatable(entry: HistoryEntry) -> bool:
    """Whether `repeat` can re-run `entry`, the newest or one a request names (D-146)."""
    return entry.outcome is Outcome.RAN and _routed(entry)


def to_misroute(newest_first: Iterable[HistoryEntry]) -> HistoryEntry | None:
    """What `misroute` labels: the newest entry routed to a non-meta intent or to `act`,
    whatever came of it (ran, refused or failed). The agent's steps are not routing:
    "eso no" after a plan labels the utterance that asked for it (D-116)."""
    return next((e for e in newest_first if _misroutable(e)), None)


def was_offered(entry: HistoryEntry) -> bool:
    """Whether `entry` was offered as two readings (D-069): it is recorded under the
    first, which is no label, since the user may have picked the second."""
    return entry.outcome is Outcome.PENDING and (entry.detail or "").startswith(f"{OFFERED} ")


def was_looked(entry: HistoryEntry) -> bool:
    """Whether `entry` is a plan's step with a value a look read (D-123): "otra vez"
    under the wake word asks before it runs it again."""
    return entry.layer is Layer.AGENT and (entry.detail or "").startswith(VIA_LOOK)


def was_held(entry: HistoryEntry) -> bool:
    """Whether `entry` acted on an item the session held, the focus item or an offer's
    (D-193): "otra vez" acts on that item again while it is still held (D-203)."""
    return (entry.detail or "").startswith((VIA_FOCUS, VIA_OFFER))


_PLANS = frozenset({MetaKind.ACT, MetaKind.CONFIRM})
"""What a plan's steps are recorded before: its request, or the "sí" that went on with it."""


def _passed_over(entry: HistoryEntry) -> bool:
    if _cancelled(entry):
        return False
    return entry.outcome is Outcome.NO_MATCH or entry.meta is MetaKind.REPEAT


def _cancelled(entry: HistoryEntry) -> bool:
    """Whether `entry` cancelled a held match: "no", or anything else said meanwhile."""
    if entry.meta is MetaKind.CANCEL and entry.outcome is Outcome.RAN:
        return True
    return (entry.detail or "").startswith(CANCELLED_PENDING)


def _stood_for(last: HistoryEntry, older: list[HistoryEntry]) -> HistoryEntry | None:
    """The action a "sí" ran or an undo undid, which "otra vez" does again."""
    if (confirmed := _confirmed(last, older)) is not None:
        # The "sí" holds the argv and how the item was reached; the held entry the slots.
        return replace(confirmed, outcome=Outcome.RAN, argv=last.argv, detail=last.detail)
    return _undone(last, older)


def _confirmed(confirm: HistoryEntry, older: list[HistoryEntry]) -> HistoryEntry | None:
    """The match held for `confirm`, the "sí" that ran it (D-019): the held entry just
    before it, or, when that was a held `repeat`, what that repeat stood for."""
    if confirm.meta is not MetaKind.CONFIRM or confirm.outcome is not Outcome.RAN:
        return None
    held = older[0] if older else None
    if held is None or held.outcome is not Outcome.PENDING or was_offered(held):
        return None
    if held.meta is MetaKind.REPEAT:
        repeated = to_repeat(older[1:])
        held = repeated if isinstance(repeated, HistoryEntry) else None
    elif not _routed(held):
        return None
    return held if held is not None and _names(confirm, CONFIRMED, held) else None


def _undone(undo: HistoryEntry, older: list[HistoryEntry]) -> HistoryEntry | None:
    """The action `undo` undid, which "otra vez" does again (D-048): the command before
    it, when that is what it names."""
    if undo.meta is not MetaKind.UNDO or undo.outcome is not Outcome.RAN:
        return None
    action = to_repeat(older)
    if not isinstance(action, HistoryEntry):
        return None
    return action if _names(undo, UNDO_OF, action) else None


def _names(entry: HistoryEntry, verb: str, action: HistoryEntry) -> bool:
    return f"{verb} {action.intent_id}" in (entry.detail or "").split("; ")


def _routed(entry: HistoryEntry) -> bool:
    return entry.intent_id is not None and entry.meta is None


def _misroutable(entry: HistoryEntry) -> bool:
    if entry.layer is Layer.AGENT:
        return False
    return entry.intent_id is not None and entry.meta in {None, MetaKind.ACT}


def _utc_problem(at: datetime) -> str | None:
    if at.utcoffset() != timedelta(0):
        return f"time {at.isoformat()} is not timezone-aware UTC"
    return None


@dataclass(frozen=True, slots=True, kw_only=True)
class Misroute:
    """A labelled example (D-019): the user said `entry` went to the wrong intent.

    A negative label, "this text is not `entry.intent_id`", for the decision-model
    fine-tune. `at` is when the user said so; `entry.at` is when it was heard.
    """

    at: datetime
    entry: HistoryEntry

    def __post_init__(self) -> None:
        problems: list[str] = []
        if (utc := _utc_problem(self.at)) is not None:
            problems.append(utc)
        if self.entry.intent_id is None:
            problems.append("only an utterance that matched an intent can be misrouted")
        if self.entry.meta not in {None, MetaKind.ACT}:
            problems.append("a meta utterance is not a routing example")
        if self.entry.layer is Layer.AGENT:
            problems.append("a step of the agent's plan is not a routing example")
        if problems:
            raise HistoryEntryError("; ".join(problems))


@dataclass(frozen=True, slots=True, kw_only=True)
class Pick:
    """A labelled example (D-019, D-069): `text` was offered as two intents, and the
    user chose `chosen`. A positive label for it and a negative one for `rejected`.

    `chosen` is the utterance as it should have been routed, in the history's own
    shape; `at` is when the user chose, `chosen.at` when the text was heard.
    """

    at: datetime
    chosen: HistoryEntry
    rejected: str

    def __post_init__(self) -> None:
        problems: list[str] = []
        if (utc := _utc_problem(self.at)) is not None:
            problems.append(utc)
        if self.chosen.intent_id is None:
            problems.append("a pick names the intent chosen")
        if self.chosen.intent_id == self.rejected:
            problems.append(f"{self.rejected} cannot be both chosen and rejected")
        if problems:
            raise HistoryEntryError("; ".join(problems))


def kept_private(
    text: str, slots: Mapping[str, SlotValue], private: Collection[str]
) -> tuple[str, dict[str, SlotValue]]:
    """`text` and `slots` without what the user dictated (D-091): each private slot is
    dropped, and its words in `text` become "…". Words said in another form than the
    slot holds (other spacing, other accents) make the whole text "…": what was said
    to be typed never reaches the history or a label."""
    kept = {name: value for name, value in slots.items() if name not in private}
    for name in sorted(private):
        value = slots.get(name)
        if not isinstance(value, str) or not value:
            continue
        if value in text:
            text = text.replace(value, KEPT_OUT)
        elif says(text, value):
            text = KEPT_OUT
    return text, kept
