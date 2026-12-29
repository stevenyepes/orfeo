"""What a running daemon remembers between utterances (D-048).

Pure: time is always passed in, never read here.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum

from orfeo.domain.agent import Course, option_named
from orfeo.domain.answer import Exchange, Shown
from orfeo.domain.apps import App
from orfeo.domain.catalog import Choice, Match
from orfeo.domain.controls import Pressable
from orfeo.domain.conversation import APPROVE_WINDOW, Approving, Conversation, ToolRequest
from orfeo.domain.errors import OrfeoError
from orfeo.domain.focus import FocusItem, HeldAction
from orfeo.domain.forms import HeldForm, OfferedFields
from orfeo.domain.intent import OPTION_SLOT, Command, Meta, MetaKind
from orfeo.domain.language import Language
from orfeo.domain.listing import Listing
from orfeo.domain.mcp import Json
from orfeo.domain.offers import OFFER_WINDOW, OfferSet
from orfeo.domain.pressing import MAX_CHOICES, ChoiceKind
from orfeo.domain.todos import ToDo

# D-019: a red action waits this long for "sí"; then it is dropped.
CONFIRM_WINDOW = timedelta(seconds=5)
# D-069: two options take longer to read than one question.
CHOICE_WINDOW = timedelta(seconds=8)
# D-249: a plan waits on the answer, and up to five names are read on another window.
SELECT_WINDOW = timedelta(seconds=60)
# D-201: a to-do typed in the list panel is taken back by a button there, for as long as
# an offer's button can be pressed.
TYPED_UNDO_WINDOW = OFFER_WINDOW


class SessionError(OrfeoError):
    """A session would hold two questions at once, or a timer without its match."""


@dataclass(frozen=True, slots=True)
class Pending:
    """A red match held until the user confirms it, or not.

    A handler's red match is resolved when it is held, so the question can state what
    it does (D-110): `steps` are the argv it resolved to, run as they are once
    confirmed, and `summary` says it in words. A declarative `run` holds neither.

    `plan` is the agent's plan the match is a step of (D-116), to go on with once it
    is confirmed, or to end when it is not. `looked` names the step's values a look
    read, in full (D-123), and `picked` the items it picked, by label (D-178). A plan
    whose look waits (`plan.waiting`) holds its `act` match: nothing but the look runs
    once confirmed.

    `text` is the utterance a held tool call was heard in, which an `answer: model`
    result answers once confirmed (D-181). `pressing` is the control a held
    `press_control` presses then (D-223)."""

    match: Match
    deadline: datetime
    steps: tuple[tuple[str, ...], ...] = ()
    summary: str | None = None
    plan: Course | None = None
    looked: str | None = None
    picked: str | None = None
    text: str | None = None
    asked: datetime | None = field(default=None, compare=False)
    """When it was held (D-212): a click sooner after than `CLICK_GRACE` confirms
    nothing. Not part of what is asked, so two holds of one match are equal."""
    pressing: Pressable | None = None
    opens: App | None = None
    """The app whose new window `steps` focus, if they open one (D-256)."""

    def expired(self, now: datetime) -> bool:
        return now >= self.deadline

    def left(self, now: datetime) -> timedelta:
        return max(self.deadline - now, timedelta(0))


@dataclass(frozen=True, slots=True)
class Choosing:
    """Two readings of `text` held until the user picks one, or says something else."""

    choice: Choice
    text: str
    """What was heard, kept for the labelled example the pick makes (D-019)."""
    at: datetime
    """When it was heard."""
    deadline: datetime

    def expired(self, now: datetime) -> bool:
        return now >= self.deadline

    def left(self, now: datetime) -> timedelta:
        return max(self.deadline - now, timedelta(0))


@dataclass(frozen=True, slots=True)
class Selecting:
    """A plan's question of which control to press (D-249), the user's to answer by
    number or by name; anything else drops it, and `plan` ends there."""

    match: Match
    """The press it is asked for, with no target yet."""
    plan: Course
    kind: ChoiceKind
    controls: tuple[int, ...]
    """What it offers, in order, by their numbers in the plan's page."""
    names: tuple[str, ...] = field(repr=False)
    at: datetime
    deadline: datetime

    def __post_init__(self) -> None:
        if not 1 <= len(self.names) <= MAX_CHOICES or len(self.names) != len(self.controls):
            raise SessionError(f"a question offers 1 to {MAX_CHOICES} controls, each by its name")

    def named(self, text: str) -> int | None:
        """The option `text` names, from 1, if it names one."""
        return option_named(text, self.names)

    def expired(self, now: datetime) -> bool:
        return now >= self.deadline

    def left(self, now: datetime) -> timedelta:
        return max(self.deadline - now, timedelta(0))


type Question = Pending | Choosing | Selecting


@dataclass(frozen=True, slots=True)
class Added:
    """A to-do just added (D-200): undoing it forgets it."""

    todo: int


@dataclass(frozen=True, slots=True)
class Completed:
    """A to-do just marked done: undoing it opens it again."""

    todo: int


@dataclass(frozen=True, slots=True)
class Postponed:
    """A to-do just put off: undoing it puts its due time back."""

    todo: int


@dataclass(frozen=True, slots=True)
class Advanced:
    """This time of a to-do that repeats just done, the to-do moved to its next time
    (D-208): undoing it puts its due time back."""

    todo: int


@dataclass(frozen=True, slots=True)
class Stopped:
    """A to-do that repeats just stopped, so closed (D-208): undoing it opens it again,
    still repeating."""

    todo: int


@dataclass(frozen=True, slots=True)
class Noted:
    """A note just written into the vault (D-200), where and what: undoing it deletes
    the file, only if nobody changed it since."""

    path: str
    digest: str


@dataclass(frozen=True, slots=True)
class TypedToDo:
    """A to-do just typed in the list panel (D-201), which the panel's «Deshacer»
    forgets until `deadline`. Never "deshaz"'s: it was never heard."""

    todo: int
    due: datetime | None
    """The due time it was typed with (D-205): any other means it was put off since."""
    deadline: datetime

    def expired(self, now: datetime) -> bool:
        return now >= self.deadline


@dataclass(frozen=True, slots=True)
class Reverse:
    """An MCP action's undo, rendered when the action ran (D-206): the call to make on
    its plugin's server, held in memory only, which "deshaz" makes once."""

    plugin: str
    tool: str
    arguments: Mapping[str, Json]


@dataclass(frozen=True, slots=True)
class Refill:
    """A field just filled (D-226): undoing it puts back the text it held before, which
    is the user's content and stays in memory only."""

    target: Pressable
    before: str = field(repr=False)
    unsaid: bool = False
    """A plan picked the field from the page by a name the user never said, so no record
    of undoing it names it (D-246)."""


type ToDoKept = Added | Completed | Postponed | Advanced | Stopped
"""A change to a to-do that "deshaz" takes back."""
type Kept = ToDoKept | Noted | Reverse | Refill
"""A change Orfeo made to what it keeps for the user, or through a plugin's server,
which "deshaz" takes back."""


@dataclass(frozen=True, slots=True)
class Proceed:
    """Nothing is pending, or a choice gave way to a new utterance: it is planned as usual."""

    match: Match | Choice | None


@dataclass(frozen=True, slots=True)
class Confirm:
    """The user said "sí": run the held match."""

    pending: Pending


@dataclass(frozen=True, slots=True)
class Deny:
    """The user said "no": drop the held match, or the plan's question."""

    pending: Pending | Selecting


@dataclass(frozen=True, slots=True)
class Interrupt:
    """Anything else while a match was held, or a plan asked which control: drop it, and
    run nothing (D-019, D-249)."""

    pending: Pending | Selecting


@dataclass(frozen=True, slots=True)
class Choose:
    """The user said "uno" or "dos": `heard` is that utterance, naming the option."""

    choosing: Choosing
    heard: Match


@dataclass(frozen=True, slots=True)
class Selected:
    """The user answered a plan's question (D-249) with its option `number`, from 1."""

    selecting: Selecting
    heard: Match
    number: int


@dataclass(frozen=True, slots=True)
class Withdraw:
    """The user said "cancela" to a choice: drop it."""

    choosing: Choosing
    heard: Match


@dataclass(frozen=True, slots=True)
class Approve:
    """The user said "confirmo" to the agent's tool call (D-137): let it run."""

    approving: Approving
    heard: Match


@dataclass(frozen=True, slots=True)
class Reject:
    """Anything but "confirmo" to the agent's tool call: deny it (D-137). `heard` is the
    utterance's match, if it had one; what it said is not carried out, as a red
    confirmation's interruption is not (D-019)."""

    approving: Approving
    heard: Match | None


@dataclass(frozen=True, slots=True)
class Picked:
    """An option of the agent's question named by its number (D-168): `label` is its
    label, the answer the agent is given."""

    approving: Approving
    heard: Match
    label: str


type Response = (
    Proceed | Confirm | Deny | Interrupt | Choose | Selected | Withdraw | Approve | Reject | Picked
)


@dataclass(frozen=True, slots=True)
class Unheard:
    """A background session's answer, not said aloud (D-169): `answer` whole, and `said`,
    the one line its toast showed."""

    answer: str
    said: str
    at: datetime


class RunState(StrEnum):
    """What a running voice session is doing, as "¿qué sesiones hay?" says it (D-170)."""

    WORKING = "working"
    """A turn was sent and its answer has not come."""
    IDLE = "idle"
    WAITING = "waiting"
    """A tool call of its own is held for "confirmo"."""
    UNREAD = "unread"
    """Its newest answer came in the background and has not been heard."""


@dataclass(frozen=True, slots=True)
class Running:
    """A voice session whose agent runs (D-169): `language` is that of its last turn,
    or the one it was opened or resumed in, which its answers and toasts are in;
    `unheard`, its newest answer while it ran in the background; `busy`, a turn was
    sent and is not answered yet (D-170)."""

    conversation: Conversation
    language: Language
    unheard: Unheard | None = None
    busy: bool = False


@dataclass(frozen=True, slots=True)
class Session:
    """State a daemon carries from one utterance to the next.

        `pending` is the red match awaiting confirmation, `choosing` the choice awaiting a
        pick, `selecting` a plan's question of which control (D-249); at most one question is
        open. `undoable` is the newest non-meta action that
        ran, when its manifest declares an `undo`; an action without one clears it, so
        "deshaz" never reaches past the last thing that happened. A timer just set is
        undoable too (D-085): `timer` is its id, and undoing it cancels it. So is text the
        text model wrote (D-091): `rewrote` says the undoable match typed it, and undoing it
        takes it back. So is a change to the to-dos or the notes (D-200): `kept` says what,
    and undoing it reverses it. `exchange` is the agent's last answer, which "cuéntame más" expands
        (D-094); it outlives other utterances, and only its age ends it. `shown` is the last
        answer shown, of any kind, which "léela en voz alta" says again (D-145); it too
        outlives other utterances. `panel` is the last answer that went to the answer panel,
        which the panel's «Leer en voz alta» says, and `web` the last web answer, whose
        sources "muestra las fuentes" opens there (D-147). `halted` says the agent's plan
        was stopped by the utterance heard next (D-116), so a "cancela" that stopped it has
        done its job.

        `running` are the voice sessions with the coding agent whose agents run (D-169),
        and `focus` the id of the one every utterance goes to (D-137), None outside session
        mode. `approvals` are their tool calls held for "confirmo", oldest first: only the
        first is asked, a question too, but of an agent's, so it holds no match and is kept
        apart from `question`.

        `focus_item` is the item last read or picked, which "léeme ese correo" acts on
        (D-182), and `offers` the newest listing's offers, each taken by its item's number
        and verb (D-201). Offers are no question: a button takes one too (D-149). Asking a
        choice drops them. `listing` is the newest listing's numbered items, which "la
        tres" picks and "la tres hecha" acts on (D-201): no question either, so a choice
        open takes the number first, and it outlives other utterances until a newer
        listing replaces it or its window passes. `held_action` is the last action
        carried out on a held item by an utterance recorded in its place, which keeps no
        item: "otra vez" repeats it on that item (D-203). `typed` is the to-do last typed
        in the list panel, which only the panel's own undo takes back, within its window.
        `form` is the form of the window last filled or pressed in, which "asunto
        prueba" fills and "envíalo" sends (D-226, F1b): no question either, it outlives
        other utterances until a submit, another app, or its window passes. `fields` are
        the fields a fill's name fitted, which "uno" / "dos" fills: the very next
        utterance takes them or drops them.
    """

    pending: Pending | None = None
    undoable: Match | None = None
    choosing: Choosing | None = None
    selecting: Selecting | None = None
    timer: int | None = None
    rewrote: bool = False
    kept: Kept | None = None
    exchange: Exchange | None = None
    shown: Shown | None = None
    panel: Shown | None = None
    web: Shown | None = None
    halted: bool = False
    running: tuple[Running, ...] = ()
    focus: str | None = None
    approvals: tuple[Approving, ...] = ()
    focus_item: FocusItem | None = None
    offers: OfferSet | None = None
    listing: Listing | None = None
    held_action: HeldAction | None = None
    typed: TypedToDo | None = None
    form: HeldForm | None = None
    fields: OfferedFields | None = None

    def __post_init__(self) -> None:
        questions = (self.pending, self.choosing, self.selecting, self.approving)
        if sum(asked is not None for asked in questions) > 1:
            raise SessionError("a session holds one question at a time")
        ids = [one.conversation.id for one in self.running]
        if len(set(ids)) != len(ids):
            raise SessionError("a conversation runs once")
        if self.focus is not None and self.focus not in ids:
            raise SessionError("the focus needs a running conversation")
        if any(call.conversation.id not in ids for call in self.approvals):
            raise SessionError("a tool call to approve needs the conversation that asked")
        if self.approvals and (
            self.approvals[0].deadline is None
            or any(call.deadline is not None for call in self.approvals[1:])
        ):
            raise SessionError("only the first tool call held is asked")
        if self.timer is not None and self.undoable is None:
            raise SessionError("a timer to undo needs the match that set it")
        if self.rewrote and self.undoable is None:
            raise SessionError("text to take back needs the match that typed it")
        if self.kept is not None and self.undoable is None:
            raise SessionError("a change to undo needs the match that made it")
        if sum((self.rewrote, self.timer is not None, self.kept is not None)) > 1:
            raise SessionError("one undo at a time: a timer, typed text or a kept change")
        if self.offers is not None and (self.choosing or self.selecting) is not None:
            raise SessionError("a number names a choice's reading or an offer, not both")

    @property
    def question(self) -> Question | None:
        """The open question, whichever it is."""
        return self.pending or self.choosing or self.selecting

    @property
    def approving(self) -> Approving | None:
        """The tool call asked now: the first held."""
        return self.approvals[0] if self.approvals else None

    @property
    def conversing(self) -> Conversation | None:
        """The conversation every utterance goes to (D-137), None outside session mode."""
        focused = self.of(self.focus) if self.focus is not None else None
        return None if focused is None else focused.conversation

    @property
    def conversing_language(self) -> Language | None:
        """The language the focused conversation's answers are said in."""
        focused = self.of(self.focus) if self.focus is not None else None
        return None if focused is None else focused.language

    def of(self, conversation_id: str) -> Running | None:
        """The running conversation of that id, if it runs."""
        return next((one for one in self.running if one.conversation.id == conversation_id), None)

    def ask(  # noqa: PLR0913 - the question, and what it holds
        self,
        match: Match,
        now: datetime,
        window: timedelta = CONFIRM_WINDOW,
        *,
        steps: tuple[tuple[str, ...], ...] = (),
        summary: str | None = None,
        plan: Course | None = None,
        looked: str | None = None,
        picked: str | None = None,
        text: str | None = None,
        pressing: Pressable | None = None,
        opens: App | None = None,
    ) -> Session:
        pending = Pending(
            match, now + window, steps, summary, plan, looked, picked, text, now, pressing, opens
        )
        return replace(self.settled(), pending=pending, approvals=(), offers=None)

    def offer(
        self, choice: Choice, text: str, now: datetime, window: timedelta = CHOICE_WINDOW
    ) -> Session:
        choosing = Choosing(choice, text, now, now + window)
        return replace(self.settled(), choosing=choosing, approvals=(), offers=None)

    def select(self, selecting: Selecting) -> Session:
        """Hold a plan's question (D-249)."""
        return replace(self.settled(), selecting=selecting, approvals=(), offers=None)

    def settled(self) -> Session:
        """Without the open question; the tool calls held wait on, since each is answered
        by itself."""
        return replace(self, pending=None, choosing=None, selecting=None)

    def still_asking(self, before: Session) -> Session:
        """After a button (D-149): `before`'s open question, unless this session asks one
        of its own. Held tool calls need no restoring: only an answer, a closed session or
        a question of Orfeo's drops them. A choice restored drops the offers made since,
        as asking it would have."""
        if self.question is not None or self.approvals:
            return self
        offers = None if (before.choosing or before.selecting) is not None else self.offers
        return replace(
            self,
            pending=before.pending,
            choosing=before.choosing,
            selecting=before.selecting,
            offers=offers,
        )

    def converse(self, conversation: Conversation, language: Language) -> Session:
        """Send every utterance to `conversation` from now on (D-137): it runs, focused,
        in `language`; the others run on in the background (D-169). One already running
        keeps its turn under way, unless it changed, which starts its agent again (D-167)."""
        found = self.of(conversation.id)
        unheard = None if found is None else found.unheard
        busy = found is not None and found.conversation == conversation and found.busy
        joined = Running(conversation, language, unheard, busy)
        if found is None:
            running = (*self.running, joined)
        else:
            running = tuple(joined if one is found else one for one in self.running)
        return replace(self, running=running, focus=conversation.id)

    def adopted(self, conversations: Iterable[Conversation], language: Language) -> Session:
        """`conversations`, whose agents outlived the daemon (D-174), running again in the
        background in `language`, none focused; one already running, or in a project that
        already runs one, is left out."""
        running = list(self.running)
        for conversation in conversations:
            if any(
                one.conversation.id == conversation.id
                or (conversation.project and one.conversation.project == conversation.project)
                for one in running
            ):
                continue
            running.append(Running(conversation, language))
        return replace(self, running=tuple(running))

    def heard_in(self, language: Language, conversation_id: str | None = None) -> Session:
        """Say the next answer of `conversation_id`, the focused conversation by default,
        in `language`, the one its turn was in."""
        asked = self.focus if conversation_id is None else conversation_id
        found = self.of(asked) if asked is not None else None
        if found is None:
            raise SessionError("a language to answer in needs a conversation")
        return self._changed(found, replace(found, language=language))

    def working(self, conversation_id: str, *, busy: bool = True) -> Session:
        """`conversation_id` was sent a turn, or its turn ended: answered or interrupted
        (D-170). A conversation that no longer runs changes nothing."""
        found = self.of(conversation_id)
        return self if found is None else self._changed(found, replace(found, busy=busy))

    def state(self, conversation_id: str) -> RunState | None:
        """What the running conversation is doing, None if it does not run: waiting for
        "confirmo" first, then at work, then with an answer unheard."""
        found = self.of(conversation_id)
        if found is None:
            return None
        if any(call.conversation.id == conversation_id for call in self.approvals):
            return RunState.WAITING
        if found.busy:
            return RunState.WORKING
        return RunState.IDLE if found.unheard is None else RunState.UNREAD

    def _changed(self, found: Running, changed: Running) -> Session:
        running = tuple(changed if one is found else one for one in self.running)
        return replace(self, running=running)

    def left(self) -> Session:
        """Stop sending utterances to the focused conversation; every agent runs on, and
        their tool calls are still asked (D-169)."""
        return replace(self, focus=None)

    def closed(
        self, conversation_id: str, now: datetime, window: timedelta = APPROVE_WINDOW
    ) -> Session:
        """`conversation_id`'s agent stopped (D-169): it runs no more, is no longer
        focused, and its held tool calls are dropped, the next one asked if the first
        was."""
        running = tuple(one for one in self.running if one.conversation.id != conversation_id)
        focus = None if self.focus == conversation_id else self.focus
        kept = tuple(c for c in self.approvals if c.conversation.id != conversation_id)
        if kept and self.approvals and kept[0] is not self.approvals[0]:
            kept = (replace(kept[0], deadline=now + window, asked=now), *kept[1:])
        return replace(self, running=running, focus=focus, approvals=kept)

    def unheard(self, conversation_id: str, answer: Unheard | None) -> Session:
        """Keep `answer` as the background conversation's unheard answer; None marks it
        heard."""
        running = tuple(
            replace(one, unheard=answer) if one.conversation.id == conversation_id else one
            for one in self.running
        )
        return replace(self, running=running)

    def approve(
        self,
        request: ToolRequest,
        call: str,
        now: datetime,
        window: timedelta = APPROVE_WINDOW,
        *,
        asker: str | None = None,
    ) -> Session:
        """Hold the agent's tool call for "confirmo" (D-137): asked at once when none is
        held, else queued behind those that are (D-169). `asker` is the id of the
        conversation that asks, the focused one by default; it must run."""
        asking = self.focus if asker is None else asker
        found = self.of(asking) if asking is not None else None
        if found is None:
            raise SessionError("a tool call to approve needs a conversation")
        deadline = None if self.approvals else now + window
        approving = Approving(request, call, found.conversation, deadline, asked=now)
        return replace(self.settled(), approvals=(*self.approvals, approving))

    def picked(self, approving: Approving, label: str, now: datetime, window: timedelta) -> Session:
        """Hold the agent's call for its next question, `label` kept as the last one's
        answer, with a fresh deadline (D-168)."""
        answers = (*approving.answers, label)
        held = replace(approving, answers=answers, deadline=now + window, asked=now)
        return replace(self.settled(), approvals=(held, *self.approvals[1:]))

    def ruled(self, now: datetime, window: timedelta = APPROVE_WINDOW) -> Session:
        """The tool call asked was answered: drop it, and ask the next held, with a window
        of its own from `now` (D-169)."""
        rest = self.approvals[1:]
        if rest:
            rest = (replace(rest[0], deadline=now + window, asked=now), *rest[1:])
        return replace(self, approvals=rest)

    def abandoned(self, call: str, now: datetime, window: timedelta = APPROVE_WINDOW) -> Session:
        """Drop the held tool call `call`, whose asker no longer waits for its answer, or
        which a UI answered by its id (D-212); the next is asked from `now` if it was the
        one asked."""
        if self.approving is not None and self.approving.call == call:
            return self.ruled(now, window)
        return replace(self, approvals=tuple(c for c in self.approvals if c.call != call))

    def expire_approval(
        self, now: datetime, window: timedelta = APPROVE_WINDOW
    ) -> tuple[Session, Approving | None]:
        """Drop the tool call asked if its deadline has passed, and return it: denied. The
        next held is asked from `now`."""
        approving = self.approving
        if approving is None or not approving.expired(now):
            return self, None
        return self.ruled(now, window), approving

    def halt(self, *, halted: bool = True) -> Session:
        """Remember that a plan was just stopped (D-116), or, once the next utterance
        was heard, forget it."""
        return replace(self, halted=halted)

    def expire(self, now: datetime) -> tuple[Session, Question | None]:
        """Drop the open question if its deadline has passed, and return it."""
        question = self.question
        if question is None or not question.expired(now):
            return self, None
        return self.settled(), question

    def respond(self, match: Match | Choice | None, now: datetime) -> Response:  # noqa: PLR0911 - one return per question
        """What an utterance means, given the open question.

        To a red confirmation, unclear means cancel (D-019). A choice holds nothing
        risky, so anything but a pick or "cancela" sets it aside and is heard as usual.
        To the agent's tool call, only "confirmo" allows it (D-137). To a plan's question,
        anything but one of its options cancels, as for a confirmation (D-249).
        """
        approving = self.approving
        if approving is not None and not approving.expired(now):
            return _to_approval(approving, match)
        choosing = self.choosing
        if choosing is not None and not choosing.expired(now):
            return _to_choice(choosing, match)
        selecting = self.selecting
        if selecting is not None and not selecting.expired(now):
            return _to_selection(selecting, match)
        pending = self.pending
        if pending is None or pending.expired(now):
            return Proceed(match)
        match _meta_kind(match if isinstance(match, Match) else None):
            case MetaKind.CONFIRM:
                return Confirm(pending)
            case MetaKind.CANCEL:
                return Deny(pending)
            case _:
                return Interrupt(pending)

    def ran(self, match: Match) -> Session:
        """Remember `match` as the action to undo; a meta intent changes nothing."""
        if isinstance(match.intent.action, Meta):
            return self
        undoable = match if match.intent.undo is not None else None
        return replace(self, undoable=undoable, timer=None, rewrote=False, kept=None)

    def timed(self, match: Match, timer: int) -> Session:
        """Remember the timer `match` set as the action to undo (D-085)."""
        return replace(self, undoable=match, timer=timer, rewrote=False, kept=None)

    def rewritten(self, match: Match) -> Session:
        """Remember the text `match` typed as the action to undo (D-091)."""
        return replace(self, undoable=match, timer=None, rewrote=True, kept=None)

    def keep(self, match: Match, kept: Kept) -> Session:
        """Remember the change `match` made to the to-dos or notes as the action to undo
        (D-200)."""
        return replace(self, undoable=match, timer=None, rewrote=False, kept=kept)

    def answered(self, exchange: Exchange | None) -> Session:
        """Remember the agent's newest answer for a follow-up, in place of the last; None
        forgets the last, for an answer no follow-up may expand (D-111)."""
        return replace(self, exchange=exchange)

    def follows_up(self, now: datetime) -> Exchange | None:
        """The answer a follow-up said now would expand: the last, if recent enough."""
        exchange = self.exchange
        return exchange if exchange is not None and exchange.current(now) else None

    def showed(self, shown: Shown | None) -> Session:
        """Remember the newest answer shown, in place of the last; None forgets the last,
        for an answer that must not be said aloud (D-096). A long one went to the panel
        (D-094), and is the panel's answer too (D-147)."""
        if shown is not None and shown.long:
            return replace(self, shown=shown, panel=shown)
        return replace(self, shown=shown)

    def to_read(self, now: datetime, *, panel: bool = False) -> Shown | None:
        """The answer "léela en voz alta" said now would say: the last, if recent enough;
        with `panel`, the last that went to the panel, which its button says (D-147)."""
        shown = self.panel if panel else self.shown
        return shown if shown is not None and shown.current(now) else None

    def cited(self, web: Shown | None) -> Session:
        """Remember the newest web answer, whose sources "muestra las fuentes" opens
        (D-147); None forgets the last, for a web answer that named none."""
        return replace(self, web=web if web is not None and web.sources else None)

    def to_cite(self, now: datetime) -> Shown | None:
        """The web answer "muestra las fuentes" said now would open: the last, if recent
        enough."""
        web = self.web
        return web if web is not None and web.current(now) else None

    def opened(self, web: Shown) -> Session:
        """`web` is now in the panel (D-147): the last answer shown, and the panel's."""
        return replace(self, shown=web, panel=web)

    def focused_on(self, focus_item: FocusItem | None) -> Session:
        """Make `focus_item` the item "ese correo" means; None forgets it."""
        return replace(self, focus_item=focus_item)

    def in_focus(self, now: datetime) -> FocusItem | None:
        """The focus item, if recent enough."""
        focus_item = self.focus_item
        return focus_item if focus_item is not None and focus_item.current(now) else None

    def holding(self, kind: str, item_id: str, now: datetime) -> FocusItem | None:
        """The item of `kind` and `item_id`, if still held now: the focus item, or one the
        open listing numbers, with how far the reply that listed it went (D-203). Found by
        its identity, never by the number it had."""
        focused = self.in_focus(now)
        if focused is not None and (focused.item.kind, focused.item.id) == (kind, item_id):
            return focused
        listing = self.open_listing(now)
        listed = (
            None
            if listing is None
            else next(
                (
                    one.item
                    for one in listing.items
                    if (one.item.kind, one.item.id) == (kind, item_id)
                ),
                None,
            )
        )
        if listing is None or listed is None:
            return None
        return FocusItem(listed, now, listing.trust)

    def acted_held(self, action: HeldAction) -> Session:
        """Keep `action` in place of the last action on a held item (D-203)."""
        return replace(self, held_action=action)

    def offered(self, offers: OfferSet | None) -> Session:
        """Keep the newest listing's offers in place of the last; None drops them."""
        return replace(self, offers=offers)

    def held_form(self, now: datetime) -> HeldForm | None:
        """The form an utterance may fill or send now: the last held, if recent enough."""
        form = self.form
        return form if form is not None and form.current(now) else None

    def formed(self, form: HeldForm | None) -> Session:
        """Hold `form` in place of the last; None drops it."""
        return replace(self, form=form)

    def offered_fields(self, now: datetime) -> OfferedFields | None:
        """The fields "uno" / "dos" picks among now: the last offered, if recent enough."""
        offered = self.fields
        return offered if offered is not None and offered.current(now) else None

    def fields_offered(self, offered: OfferedFields | None) -> Session:
        """Offer `offered` in place of the last; None drops it."""
        return replace(self, fields=offered)

    def listed(self, listing: Listing) -> Session:
        """Keep `listing` in place of the last, numbered after it for a UI to tell them
        apart (D-201)."""
        last = 0 if self.listing is None else self.listing.id
        return replace(self, listing=replace(listing, id=last + 1))

    def open_listing(self, now: datetime) -> Listing | None:
        """The listing whose numbers can be said now: the last, if recent enough."""
        listing = self.listing
        return listing if listing is not None and listing.current(now) else None

    def remarked(self, listing: Listing) -> Session:
        """Keep `listing`, the last changed in place, under the id it had (D-201)."""
        return replace(self, listing=listing)

    def open_offers(self, now: datetime) -> OfferSet | None:
        """The offers a number said now would take: the last, if recent enough."""
        offers = self.offers
        return offers if offers is not None and offers.current(now) else None

    def typed_in(self, todo: ToDo, now: datetime, window: timedelta = TYPED_UNDO_WINDOW) -> Session:
        """Remember the to-do just typed in the list panel, for its undo (D-201)."""
        return replace(self, typed=TypedToDo(todo.id, todo.due, now + window))

    def untyped(self) -> Session:
        return replace(self, typed=None)

    def undone(self) -> Session:
        return replace(self, undoable=None, timer=None, rewrote=False, kept=None)


def undo_argv(match: Match) -> tuple[str, ...] | None:
    """The undo command of `match`, rendered with the slot values it ran with; None
    when it has none, or a handler's undo, which only the application can resolve."""
    undo = match.intent.undo
    return undo.render(match.slots) if isinstance(undo, Command) else None


def _to_approval(approving: Approving, match: Match | Choice | None) -> Response:
    heard = match if isinstance(match, Match) else None
    asking = approving.asking
    if asking is not None:
        # A question is answered by an option's number; anything else, "confirmo" too,
        # picks none, and the agent is told what was said instead (D-168).
        if heard is not None and _meta_kind(heard) is MetaKind.CHOOSE_OPTION:
            number = heard.slots.get(OPTION_SLOT)
            if (
                isinstance(number, str)
                and number.isdigit()
                and 1 <= int(number) <= len(asking.options)
            ):
                return Picked(approving, heard, asking.options[int(number) - 1])
        return Reject(approving, heard)
    if heard is not None and _meta_kind(heard) is MetaKind.CONFIRM:
        return Approve(approving, heard)
    return Reject(approving, heard)


def _to_choice(choosing: Choosing, match: Match | Choice | None) -> Response:
    if isinstance(match, Match):
        match _meta_kind(match):
            case MetaKind.CHOOSE_OPTION:
                return Choose(choosing, match)
            case MetaKind.CANCEL:
                return Withdraw(choosing, match)
            case _:
                pass
    return Proceed(match)


def _to_selection(selecting: Selecting, match: Match | Choice | None) -> Response:
    if isinstance(match, Match):
        match _meta_kind(match):
            case MetaKind.CHOOSE_OPTION:
                number = match.slots.get(OPTION_SLOT)
                if (
                    isinstance(number, str)
                    and number.isdigit()
                    and 1 <= int(number) <= len(selecting.names)
                ):
                    return Selected(selecting, match, int(number))
            case MetaKind.CANCEL:
                return Deny(selecting)
            case _:
                pass
    return Interrupt(selecting)


def _meta_kind(match: Match | None) -> MetaKind | None:
    if match is None:
        return None
    action = match.intent.action
    return action.kind if isinstance(action, Meta) else None
