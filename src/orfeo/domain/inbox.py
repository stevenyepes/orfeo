"""What is held for the user, each by an id a UI's `confirm` or `cancel` names (D-212).

Orfeo's open question (a red action or a plan's step held for «confirmo», a choice of
two readings, or a plan's of which control), the voice sessions' tool calls held for
«confirmo», the one asked and those queued behind it, and the MCP plugins that need a
sign-in; an option picked by a click, and what was decided today (D-216). Pure: time is
passed in.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from orfeo.domain.conversation import Approving
from orfeo.domain.intent import OPTION_SLOT
from orfeo.domain.session import (
    Approve,
    Choose,
    Choosing,
    Confirm,
    Deny,
    Interrupt,
    Picked,
    Proceed,
    Question,
    Reject,
    Response,
    Selected,
    Selecting,
    Session,
    Withdraw,
)

CLICK_GRACE = timedelta(milliseconds=500)
"""A click confirms an item held at least this long (D-212): a double click that opened
its card cannot confirm it."""


class Source(StrEnum):
    """Who holds the item."""

    ORFEO = "orfeo"
    SESSION = "session"
    MCP = "mcp"


class Unanswered(StrEnum):
    """Why a `confirm` or `cancel` naming an item did nothing (D-212)."""

    GONE = "nothing held with that id"
    TOO_SOON = "too soon"
    CHOICE = "a choice is answered by its number, not confirmed"
    OPTIONS = "a question with options is answered by its number, not confirmed"
    SIGN_IN = "a sign-in is not confirmed: it is done with orfeo mcp login"


@dataclass(frozen=True, slots=True)
class HeldQuestion:
    """Orfeo's open question: a red match held for «confirmo», a choice, or a plan's."""

    question: Question

    @property
    def id(self) -> str:
        # The deadline is set once, when it is asked, and a held step asked anew gets its
        # own: so it names this question and no later one.
        return f"{Source.ORFEO}:{self.question.deadline.isoformat(timespec='microseconds')}"


@dataclass(frozen=True, slots=True)
class HeldCall:
    """A voice session's tool call held for «confirmo», asked or queued (D-169)."""

    approving: Approving

    @property
    def id(self) -> str:
        return f"{Source.SESSION}:{self.approving.call}"


@dataclass(frozen=True, slots=True)
class SignIn:
    """An MCP plugin that needs the user to sign in (D-204): told, never confirmed."""

    plugin: str

    @property
    def id(self) -> str:
        return f"{Source.MCP}:{self.plugin}"


type Held = HeldQuestion | HeldCall | SignIn


def held(session: Session, signed_out: Iterable[str], now: datetime) -> tuple[Held, ...]:
    """Everything held for the user now, in the order said aloud answers it: Orfeo's
    question, then the tool calls, the one asked first, then the sign-ins by name.
    A question or a call whose time has run out is no longer held."""
    items: list[Held] = []
    question = session.question
    if question is not None and not question.expired(now):
        items.append(HeldQuestion(question))
    items.extend(HeldCall(call) for call in session.approvals if not call.expired(now))
    items.extend(SignIn(plugin) for plugin in sorted(set(signed_out)))
    return tuple(items)


def find(items: Sequence[Held], held_id: str) -> Held | None:
    """The item of that id, compared whole: an id is never a prefix of another's."""
    return next((item for item in items if item.id == held_id), None)


def source(item: Held) -> Source:
    match item:
        case HeldQuestion():
            return Source.ORFEO
        case HeldCall():
            return Source.SESSION
        case SignIn():
            return Source.MCP


def confirmable(item: Held, now: datetime, *, click: bool) -> Unanswered | None:
    """Why `confirm` naming `item` must do nothing, or None: a choice and an agent's
    question are answered by a number, a sign-in is not answered here, and a click comes
    `CLICK_GRACE` after the item was held or confirms nothing. The rule is the daemon's,
    never the UI's (D-212): an item whose hold time is unknown is too soon."""
    if isinstance(item, SignIn):
        return Unanswered.SIGN_IN
    if isinstance(item, HeldQuestion):
        if isinstance(item.question, Choosing | Selecting):
            return Unanswered.CHOICE
        asked = item.question.asked
    else:
        if item.approving.asking is not None:
            return Unanswered.OPTIONS
        asked = item.approving.asked
    if click and (asked is None or now - asked < CLICK_GRACE):
        return Unanswered.TOO_SOON
    return None


# --- an option by click, and what was decided today (D-216) ------------------------


class Unpicked(StrEnum):
    """Why a `confirm` naming an item and an `option` did nothing (D-216)."""

    NO_OPTIONS = "it has no options: it is confirmed or cancelled"
    NO_SUCH_OPTION = "no such option"
    QUEUED = "a queued question is answered once it is asked"


def answerable(  # noqa: PLR0911 - one return per reason a click is refused
    item: Held, option: int, now: datetime, *, asked: bool
) -> Unanswered | Unpicked | None:
    """Why a click on `option` (1-based) of `item` must do nothing, or None (D-216): only
    a choice, a plan's question and the agent's asked now have options, the number must name one,
    and the click comes `CLICK_GRACE` after the item was held, as a confirm's does.
    `asked` says the item is the tool call asked, not one queued behind it: the number
    said aloud answers that one, and a click answers as the number would."""
    if isinstance(item, SignIn):
        return Unanswered.SIGN_IN
    if isinstance(item, HeldQuestion):
        question = item.question
        match question:
            case Choosing(choice=choice):
                count, held_at = len(choice.options), question.at
            case Selecting(names=names):
                count, held_at = len(names), question.at
            case _:
                return Unpicked.NO_OPTIONS
    else:
        asking = item.approving.asking
        if asking is None:
            return Unpicked.NO_OPTIONS
        if not asked:
            return Unpicked.QUEUED
        count, held_at = len(asking.options), item.approving.asked
    if not 1 <= option <= count:
        return Unpicked.NO_SUCH_OPTION
    if held_at is None or now - held_at < CLICK_GRACE:
        return Unanswered.TOO_SOON
    return None


class Decision(StrEnum):
    """What came of a held item (D-216)."""

    CONFIRMED = "confirmed"
    DENIED = "denied"
    ANSWERED = "answered"
    """An option picked: of a choice, or of the agent's question."""
    EXPIRED = "expired"
    DROPPED = "dropped"
    """Gone unanswered before its time: the agent stopped waiting, its session closed, or
    another question of Orfeo's took its place."""


class DecidedVia(StrEnum):
    """How the user decided it (D-216)."""

    VOICE = "voice"
    TYPED = "typed"
    CLICK = "click"
    REQUEST = "request"
    """A `confirm` or `cancel` without a click: a PTT tap, Esc, a script."""


@dataclass(frozen=True, slots=True)
class Ruling:
    """What a request or an utterance did to a held item, before it is gone: `option`
    the number picked."""

    decision: Decision
    via: DecidedVia | None = None
    option: int | None = None


def ruled(response: Response, via: DecidedVia) -> tuple[str, Ruling] | None:  # noqa: PLR0911 - one per answer
    """The held item an utterance answered, by id, and how; None when it answered none
    (D-216). A red match interrupted by other words is denied, as D-019 cancels it."""
    match response:
        case Confirm(pending=pending):
            return HeldQuestion(pending).id, Ruling(Decision.CONFIRMED, via)
        case Deny(pending=pending) | Interrupt(pending=pending):
            return HeldQuestion(pending).id, Ruling(Decision.DENIED, via)
        case Choose(choosing=choosing, heard=heard):
            option = _number(heard.slots.get(OPTION_SLOT))
            return HeldQuestion(choosing).id, Ruling(Decision.ANSWERED, via, option)
        case Selected(selecting=selecting, number=number):
            return HeldQuestion(selecting).id, Ruling(Decision.ANSWERED, via, number)
        case Withdraw(choosing=choosing):
            return HeldQuestion(choosing).id, Ruling(Decision.DENIED, via)
        case Approve(approving=approving):
            return HeldCall(approving).id, Ruling(Decision.CONFIRMED, via)
        case Reject(approving=approving):
            return HeldCall(approving).id, Ruling(Decision.DENIED, via)
        case Picked(approving=approving, heard=heard):
            option = _number(heard.slots.get(OPTION_SLOT))
            return HeldCall(approving).id, Ruling(Decision.ANSWERED, via, option)
        case Proceed():
            return None


def _number(value: object) -> int | None:
    return int(value) if isinstance(value, str) and value.isdigit() else None


def unruled(expires: datetime | None, now: datetime) -> Ruling:
    """What came of an item gone with no word on it: run out of time, else dropped."""
    if expires is not None and now >= expires:
        return Ruling(Decision.EXPIRED)
    return Ruling(Decision.DROPPED)


DECIDED_LIMIT = 100
"""Decided items kept for the day, the newest: an inbox, not a history."""


@dataclass(frozen=True, slots=True)
class Decided:
    """A held item as it was shown, and what came of it (D-216). Only what its card
    showed: the `detail` it held, never what ran after or what the agent was answered.
    `answer` is the option picked, as its card worded it."""

    id: str
    source: Source
    kind: str
    title: str
    detail: str
    ruling: Ruling
    at: datetime
    session: str | None = None
    answer: str | None = None


@dataclass(frozen=True, slots=True)
class DecidedToday:
    """Today's decided items, newest first, in memory only (D-216): `at` and `now` in
    the user's time, so "today" is the user's day."""

    items: tuple[Decided, ...] = ()

    def kept(self, decided: Iterable[Decided]) -> DecidedToday:
        """`decided` before the rest, those of an earlier day than the newest dropped,
        at most `DECIDED_LIMIT`."""
        items = (*sorted(decided, key=lambda one: one.at, reverse=True), *self.items)
        if not items:
            return self
        day = max(one.at for one in items).date()
        return DecidedToday(tuple(one for one in items if one.at.date() == day)[:DECIDED_LIMIT])

    def today(self, now: datetime) -> tuple[Decided, ...]:
        return tuple(one for one in self.items if one.at.date() == now.date())
