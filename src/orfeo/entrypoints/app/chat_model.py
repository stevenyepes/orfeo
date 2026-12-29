"""The chat's thread, without a widget (D-215): the turns of today, voice and typed
alike, each with the cards the daemon's events make of it, and what each turn reached.

A `heard` event opens a turn; the outcome that follows closes it. What comes with no
utterance (a click's confirmation, a timer, a dictation) goes to the turn it belongs
to, or to a turn of its own. Answers live here only: the history keeps the words and
what ran, never what was answered, so a thread seeded from it says so."""

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum

from orfeo.entrypoints.app.answers import Answer, flag, items, table, text, texts
from orfeo.entrypoints.app.inbox_model import wake_in
from orfeo.entrypoints.app.strings import Strings

CLOSING = frozenset(
    {
        "ran",
        "handled",
        "failed",
        "refused",
        "no_match",
        "pending",
        "answered",
        "confirmed",
        "cancelled",
        "undone",
        "plan_done",
        "choice",
        "turned",
        "allowed",
        "denied",
    }
)
"""The events that end the turn an utterance opened."""
ANSWERING_SAID = frozenset({"confirmed", "cancelled"})
"""What answers the open question after «confirmo» or «no» was said."""
ANSWERING_ALONE = frozenset({"confirmed", "cancelled", "ran", "handled", "failed", "refused"})
"""What answers it with nothing said: a click, a tap, the confirmed action's outcome."""


class Via(StrEnum):
    VOICE = "voice"
    TYPED = "typed"
    BUTTON = "button"
    """A phrase one of the app's own buttons sent (deshacer, a link, a listed item)."""
    CLICK = "click"
    SYSTEM = "system"
    """Nothing was said: a timer, a dictation."""


class Asked(StrEnum):
    OPEN = "open"
    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    ANSWERED = "answered"
    """A choice that something said or clicked after it settled."""


@dataclass(slots=True)
class Done:
    """An action that ran, was handled or undone: what the card says, and whether
    «deshaz» would undo it now."""

    outcome: str
    label: str | None
    lang: str | None
    undo: bool = False
    item: str | None = None
    argv: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Source:
    url: str
    title: str


@dataclass(slots=True)
class Said:
    """An answer: shown for this session of the app only."""

    intent: str
    question: str
    answer: str
    lang: str | None
    long: bool = False
    sources: tuple[Source, ...] = ()
    trust: str | None = None
    layer: str | None = None
    """The event's `layer`: `llm` when the slot LLM routed it."""


@dataclass(frozen=True, slots=True)
class ListedAction:
    label: str
    take: str
    risk: str
    suggested: bool


@dataclass(frozen=True, slots=True)
class Listed:
    n: int
    label: str
    pick: str
    due: str | None
    section: str
    acted: str | None
    actions: tuple[ListedAction, ...]


@dataclass(slots=True)
class Listing:
    id: int
    intent: str
    lang: str | None
    count: int
    panel: str
    sections: dict[str, str]
    items: tuple[Listed, ...]


@dataclass(slots=True)
class Question:
    """A red action held for «confirmo»: what will run, the seconds it is held, and the
    id `inbox` gave it, which `confirm` and `cancel` name."""

    intent: str
    label: str | None
    detail: str | None
    argv: tuple[str, ...]
    ask: str | None
    lang: str | None
    until: float
    """When it runs out, on the app's monotonic clock."""
    held: str | None = None
    state: Asked = Asked.OPEN
    error: str | None = None
    """The daemon's refusal of the last click, shown on the card that stays."""
    shown: float = 0.0
    """When its card first showed, on the same clock: its buttons wake after."""

    def seconds_left(self, now: float) -> int:
        return max(0, round(self.until - now))

    def wake(self, now: float) -> float:
        return wake_in(self.shown, now)


@dataclass(slots=True)
class Choice:
    """Two readings held for «uno» or «dos» (D-069), each a button that sends `confirm`
    with its number and the id `inbox` gave the choice (D-216)."""

    options: tuple[str, ...]
    lang: str | None
    shown: float
    held: str | None = None
    state: Asked = Asked.OPEN
    picked: int | None = None
    """The option a click here picked, once the daemon took it."""
    error: str | None = None

    def wake(self, now: float) -> float:
        return wake_in(self.shown, now)

    def outcome(self, strings: Strings) -> str:
        """What came of it, once no longer open: the option picked here, else how it
        ended."""
        picked = self.picked
        if self.state is Asked.ANSWERED and picked is not None and picked <= len(self.options):
            return strings.get("chat.choice.picked", n=picked, label=self.options[picked - 1])
        if self.state is Asked.ANSWERED:
            return strings.get("chat.choice.answered")
        return strings.get(f"chat.question.{self.state.value}")


@dataclass(slots=True)
class Step:
    index: int
    kind: str
    outcome: str
    label: str | None
    target: str | None


@dataclass(slots=True)
class Plan:
    steps: list[Step] = field(default_factory=list[Step])
    reason: str | None = None
    say: str | None = None


class NoteKind(StrEnum):
    FAILED = "failed"
    REFUSED = "refused"
    NO_MATCH = "no_match"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    TURNED = "turned"
    DICTATION = "dictation"
    TIMER = "timer"
    UNSTORED = "unstored"
    """A turn from the history whose answer was never stored."""
    PENDING = "pending"
    """A turn from the history that was held for «confirmo»."""
    UNSENT = "unsent"
    """A typed line the daemon did not take."""


@dataclass(slots=True)
class Note:
    kind: NoteKind
    text: str | None = None
    """What the daemon said for the user (`say`), a timer's words, an error; never a
    dictation's text."""


type Card = Done | Said | Listing | Question | Choice | Plan | Note


@dataclass(frozen=True, slots=True)
class Thought:
    """A model layer, the search or a voice session at work on a turn (`thinking`)."""

    layer: str
    trust: str | None


@dataclass(slots=True)
class Turn:
    id: int
    at: datetime
    text: str | None
    via: Via
    cards: list[Card] = field(default_factory=list[Card])
    thoughts: list[Thought] = field(default_factory=list[Thought])
    intents: list[str] = field(default_factory=list[str])
    routed: bool = False
    """The slot LLM resolved it (`layer: llm`)."""
    trust: str | None = None
    """The farthest trust its outcome named."""
    closed: bool = False
    awaiting: bool = False
    """Typed here and sent; its `heard` not seen yet."""
    early: bool = False
    """Filled from its response, no event expected; events that come all the same (the
    stream was up before the app knew it) take it again."""

    def question(self) -> Question | None:
        return next((card for card in self.cards if isinstance(card, Question)), None)

    def choice(self) -> Choice | None:
        return next((card for card in self.cards if isinstance(card, Choice)), None)


def _norm(said: str) -> str:
    return " ".join(said.split()).casefold()


class Thread:
    def __init__(self) -> None:
        self.turns: list[Turn] = []
        self._ids: int = 0
        self._buttons: list[str] = []
        self._thoughts: list[Thought] = []
        """`thinking` with no turn open: the dictation it comes before takes them."""

    def _new(self, at: datetime, said: str | None, via: Via) -> Turn:
        self._ids += 1
        turn = Turn(self._ids, at, said, via)
        self.turns.append(turn)
        return turn

    # --- what the app sends ------------------------------------------------------

    def expect(self, said: str, at: datetime) -> Turn:
        """A line typed here, shown at once; its `heard` takes this turn."""
        turn = self._new(at, said, Via.TYPED)
        turn.awaiting = True
        return turn

    def expect_button(self, said: str) -> None:
        """A button's phrase is about to be sent: its `heard` is the button's."""
        self._buttons.append(_norm(said))

    def unsent(self, turn: Turn, error: str) -> None:
        turn.awaiting = False
        turn.closed = True
        turn.cards.append(Note(NoteKind.UNSENT, error))

    def answered(self, turn: Turn, response: Answer, at: datetime, now: float) -> None:
        """A typed line's response, when no event will come for it (the stream is
        down): its outcome as the event would have said it, without what only events
        carry (the label, «deshaz»)."""
        if not turn.awaiting:
            return
        turn.awaiting = False
        turn.early = True
        self.turns.remove(turn)
        self.turns.append(turn)
        outcome = text(response.get("outcome")) or ""
        if outcome in CLOSING:
            self._closing(outcome, response, at, now)

    # --- the history -------------------------------------------------------------

    def seed(self, entries: list[object], today: date) -> None:
        """Today's entries, oldest first, before anything heard since; a line typed here
        before the history was read is already a turn, and its entry is left out."""
        seeded: list[Turn] = []
        shown = [_norm(t.text or "") for t in self.turns if t.via is Via.TYPED]
        for raw in reversed([raw for raw in entries if not _typed_here(table(raw), shown)]):
            entry = table(raw)
            when = _when(text(entry.get("at")))
            if when is None or when.date() != today:
                continue
            self._ids += 1
            turn = Turn(self._ids, when, text(entry.get("text")), _entry_via(entry), closed=True)
            card = _entry_card(entry)
            if card is not None:
                turn.cards.append(card)
            if (intent := text(entry.get("intent"))) is not None:
                turn.intents.append(intent)
            turn.routed = entry.get("layer") == "llm"
            seeded.append(turn)
        self.turns[:0] = seeded

    # --- the daemon's events -----------------------------------------------------

    def open_turn(self) -> Turn | None:
        last = self.turns[-1] if self.turns else None
        return last if last is not None and not last.closed and not last.awaiting else None

    def question(self) -> Question | None:
        """The open red question, the newest."""
        for turn in reversed(self.turns):
            found = turn.question()
            if found is not None and found.state is Asked.OPEN:
                return found
        return None

    def choice(self) -> Choice | None:
        """The open choice, the newest."""
        for turn in reversed(self.turns):
            found = turn.choice()
            if found is not None and found.state is Asked.OPEN:
                return found
        return None

    def asking(self) -> Question | Choice | None:
        """What Orfeo holds open: a red question or a choice, the newest."""
        return self.question() or self.choice()

    def event(self, body: Answer, at: datetime, now: float) -> bool:  # noqa: PLR0912 - one branch per event
        """Take one event; whether the thread changed."""
        name = text(body.get("event")) or ""
        match name:
            case "heard":
                self._heard(body, at)
            case "thinking":
                thought = Thought(text(body.get("layer")) or "", text(body.get("trust")))
                turn = self.open_turn()
                if turn is None:
                    self._thoughts.append(thought)
                elif thought not in turn.thoughts:
                    turn.thoughts.append(thought)
            case "listing":
                return self._relisted(table(body.get("listing")))
            case "expired":
                question = self.asking()
                if question is None:
                    return False
                question.state = Asked.EXPIRED
                self._owner(question).cards.append(Note(NoteKind.EXPIRED))
            case "timer_fired":
                turn = self._new(at, None, Via.SYSTEM)
                turn.closed = True
                words = " · ".join(
                    t for t in (text(body.get("title")), text(body.get("text"))) if t
                )
                turn.cards.append(Note(NoteKind.TIMER, words or None))
            case "typed":
                turn = self._new(at, None, Via.SYSTEM)
                turn.closed = True
                turn.thoughts, self._thoughts = self._thoughts, []
                turn.cards.append(Note(NoteKind.DICTATION, text(body.get("outcome"))))
            case "planning" | "step":
                turn = self._target_turn()
                if turn is None:
                    return False
                plan = _plan_of(turn)
                if name == "step":
                    plan.steps.append(_step(body))
                    self._reached(turn, body)
            case _ if name in CLOSING:
                self._closing(name, body, at, now)
            case _:
                return False
        return True

    def _heard(self, body: Answer, at: datetime) -> None:
        said = text(body.get("text")) or ""
        typed = flag(body.get("typed"))
        if typed:
            waiting = next(
                (t for t in self.turns if t.awaiting and _norm(t.text or "") == _norm(said)), None
            )
            if waiting is None:
                waiting = next(
                    (t for t in self.turns if t.early and _norm(t.text or "") == _norm(said)), None
                )
                if waiting is not None:
                    waiting.cards.clear()
                    waiting.closed = waiting.early = False
            if waiting is not None:
                waiting.awaiting = False
                self.turns.remove(waiting)
                self.turns.append(waiting)
                waiting.at = at
                return
        via = Via.TYPED if typed else Via.CLICK if flag(body.get("click")) else Via.VOICE
        if via is Via.VOICE and _norm(said) in self._buttons:
            self._buttons.remove(_norm(said))
            via = Via.BUTTON
        turn = self._new(at, said, via)
        turn.thoughts, self._thoughts = self._thoughts, []

    def _target_turn(self) -> Turn | None:
        return self.open_turn() or (self.turns[-1] if self.turns else None)

    def _owner(self, question: Question | Choice) -> Turn:
        return next(t for t in self.turns if question in t.cards)

    def _closing(self, name: str, body: Answer, at: datetime, now: float) -> None:
        held = self.question()
        turn = self.open_turn()
        choosing = self.choice()
        if choosing is not None:
            # Whatever comes next settles a choice: a number said or clicked, «no», or
            # anything else said, which drops it.
            choosing.state = Asked.CANCELLED if name == "cancelled" else Asked.ANSWERED
            choosing.error = None
            if turn is None and name == "cancelled":
                return
        answering = held is not None and name in (
            ANSWERING_ALONE if turn is None else ANSWERING_SAID
        )
        if turn is None:
            # With nothing said, an outcome is a click's or a tap's answer to the question.
            turn = (
                self._owner(held)
                if held is not None and answering
                else self._new(at, None, Via.SYSTEM)
            )
        turn.closed = True
        self._reached(turn, body)
        _plan_ended(turn, name, body)
        if held is not None and answering:
            held.state = Asked.CANCELLED if name == "cancelled" else Asked.CONFIRMED
            held.error = None
            if name == "cancelled" and held in turn.cards:
                return
        if name == "undone":
            for earlier in self.turns:
                for card in earlier.cards:
                    if isinstance(card, Done):
                        card.undo = False
        card = _card(name, body, now)
        if card is not None:
            turn.cards.append(card)
        if name == "answered" and (listing := _listing(table(body.get("listing")))) is not None:
            turn.cards.append(listing)

    def _reached(self, turn: Turn, body: Answer) -> None:
        if (intent := text(body.get("intent"))) is not None and intent not in turn.intents:
            turn.intents.append(intent)
        if body.get("layer") == "llm":
            turn.routed = True
        if (trust := text(body.get("trust"))) is not None:
            turn.trust = trust
        if body.get("kind") == "look" and (target := text(body.get("target"))) is not None:
            thought = Thought(f"look:{target}", trust)
            if thought not in turn.thoughts:
                turn.thoughts.append(thought)

    def _relisted(self, raw: dict[str, object]) -> bool:
        fresh = _listing(raw)
        if fresh is None:
            return False
        for turn in reversed(self.turns):
            for index, card in enumerate(turn.cards):
                if isinstance(card, Listing):
                    turn.cards[index] = fresh
                    return True
        return False


def _card(name: str, body: Answer, now: float) -> Card | None:  # noqa: PLR0911 - one card per event
    lang = text(body.get("lang"))
    match name:
        case "ran" | "handled" | "confirmed" | "undone":
            label = text(body.get("say"))
            if name != "undone":
                label = text(body.get("label")) or label
            argv = tuple(texts(body.get("argv")))
            return Done(name, label, lang, flag(body.get("undo")), text(body.get("item")), argv)
        case "answered":
            return Said(
                text(body.get("intent")) or "",
                text(body.get("question")) or "",
                text(body.get("answer")) or "",
                lang,
                flag(body.get("long")),
                _sources(body.get("sources")),
                text(body.get("trust")),
                text(body.get("layer")),
            )
        case "pending":
            seconds = body.get("seconds_left")
            left = float(seconds) if isinstance(seconds, int | float) else 0.0
            return Question(
                text(body.get("intent")) or "",
                text(body.get("label")),
                None if flag(body.get("detail_is_argv")) else text(body.get("detail")),
                tuple(texts(body.get("argv"))),
                text(body.get("ask")),
                lang,
                now + left,
                shown=now,
            )
        case "failed":
            return Note(NoteKind.FAILED, text(body.get("say")))
        case "refused":
            return Note(NoteKind.REFUSED)
        case "no_match":
            return Note(NoteKind.NO_MATCH, text(body.get("text")))
        case "choice":
            return Choice(tuple(texts(body.get("options"))), lang, now)
        case "cancelled":
            return Note(NoteKind.CANCELLED)
        case "turned":
            return Note(NoteKind.TURNED)
        case "plan_done":
            return None
        case _:
            return None


def _plan_ended(turn: Turn, name: str, body: Answer) -> None:
    """Keep on its card how a plan ended, and what it said."""
    plan = next((card for card in turn.cards if isinstance(card, Plan)), None)
    if name == "plan_done" and plan is not None:
        plan.reason, plan.say = text(body.get("reason")), text(body.get("say"))


def _plan_of(turn: Turn) -> Plan:
    found = next((card for card in turn.cards if isinstance(card, Plan)), None)
    if found is None:
        found = Plan()
        turn.cards.append(found)
    return found


def _step(body: Answer) -> Step:
    index = body.get("index")
    return Step(
        index if isinstance(index, int) else 0,
        text(body.get("kind")) or "action",
        text(body.get("outcome")) or "",
        text(body.get("label")),
        text(body.get("target")),
    )


def _sources(value: object) -> tuple[Source, ...]:
    found: list[Source] = []
    for raw in items(value):
        source = table(raw)
        url = text(source.get("url"))
        if url:
            found.append(Source(url, text(source.get("title")) or ""))
    return tuple(found)


def _listing(raw: dict[str, object]) -> Listing | None:
    listing_id = raw.get("id")
    if not isinstance(listing_id, int):
        return None
    sections = {
        key: label
        for section in map(table, items(raw.get("sections")))
        if (key := text(section.get("key"))) is not None
        and (label := text(section.get("label"))) is not None
    }
    listed: list[Listed] = []
    for item in map(table, items(raw.get("items"))):
        n = item.get("n")
        if not isinstance(n, int):
            continue
        actions = tuple(
            ListedAction(
                text(action.get("label")) or "",
                text(action.get("take")) or "",
                text(action.get("risk")) or "green",
                flag(action.get("suggested")),
            )
            for action in map(table, items(item.get("actions")))
        )
        listed.append(
            Listed(
                n,
                text(item.get("label")) or "",
                text(item.get("pick")) or "",
                text(item.get("due")),
                text(item.get("section")) or "",
                text(item.get("acted")),
                actions,
            )
        )
    count = raw.get("count")
    return Listing(
        listing_id,
        text(raw.get("intent")) or "",
        text(raw.get("lang")),
        count if isinstance(count, int) else len(listed),
        text(raw.get("panel")) or "",
        sections,
        tuple(listed),
    )


def _when(stamp: str | None) -> datetime | None:
    if stamp is None:
        return None
    try:
        return datetime.fromisoformat(stamp).astimezone()
    except ValueError:
        return None


def _typed_here(entry: dict[str, object], shown: list[str]) -> bool:
    """Whether a history entry, newest first, is a typed turn already in the thread,
    each turn taking one entry."""
    said = _norm(text(entry.get("text")) or "")
    if entry.get("via") != "typed" or said not in shown:
        return False
    shown.remove(said)
    return True


def _entry_via(entry: dict[str, object]) -> Via:
    match entry.get("via"):
        case "typed":
            return Via.TYPED
        case "click":
            return Via.CLICK
        case _:
            return Via.VOICE


ANSWERING = frozenset(
    {"ask_general", "ask_detail", "ask_more", "ask_selection", "ask_screen", "ask_web"}
)


def _entry_card(entry: dict[str, object]) -> Card | None:  # noqa: PLR0911 - one per outcome
    outcome = text(entry.get("outcome"))
    label = text(entry.get("label"))
    if entry.get("meta") in ANSWERING:
        return Note(NoteKind.UNSTORED)
    match outcome:
        case "ran":
            return Done("ran", label, None)
        case "failed":
            return Note(NoteKind.FAILED)
        case "refused":
            return Note(NoteKind.REFUSED)
        case "no_match":
            return Note(NoteKind.NO_MATCH, text(entry.get("text")))
        case "pending":
            return Note(NoteKind.PENDING, label)
        case _:
            return None
