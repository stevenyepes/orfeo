import re
import shlex
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import partial, reduce

from orfeo.application.cheatsheet import cheat_sheet, format_cheat_sheet_toast, said_as
from orfeo.application.controls import FIELD as FIELD_SLOT
from orfeo.application.controls import FILL_HANDLER, PRESS_HANDLER, listed_fill, listed_press
from orfeo.application.controls import TARGET as TARGET_SLOT
from orfeo.application.controls import VALUE as VALUE_SLOT
from orfeo.application.converse import Conversations
from orfeo.application.desktop import NewWindows
from orfeo.application.interpret import NO_HANDLERS
from orfeo.application.mcp import Called, McpServers
from orfeo.application.ports import (
    Answer,
    Clock,
    CommandRunner,
    ControlPresser,
    Controls,
    Failure,
    FieldWriter,
    Fill,
    FocusedWindow,
    HistoryLog,
    IntentHandler,
    IntentMatcher,
    Looker,
    LookReport,
    MemoryStore,
    MisrouteLog,
    Missed,
    NoteStore,
    Notifier,
    OfferLog,
    PageReader,
    PickLog,
    PlanAsk,
    PlanDesktop,
    PlanDone,
    PlanEvents,
    PlanHandler,
    PlanLook,
    Planner,
    PlanStep,
    PlanUnusable,
    Press,
    Progress,
    QuestionAnswerer,
    ReadAloud,
    Reply,
    ResultAnswerer,
    Scenes,
    ScreenAnswerer,
    ScreenControls,
    SlotMatcher,
    StepReport,
    Steps,
    Timers,
    ToDos,
    WebAnswerer,
    WindowLister,
    Working,
    Writing,
    WrittenNote,
)
from orfeo.application.reader import ItemReader
from orfeo.domain.agent import (
    LOOK_LIMIT,
    PAGE_SEEN,
    Course,
    EpisodeStep,
    Look,
    PlanEnd,
    Seen,
    StepOutcome,
    Target,
    already_pressed_words,
    focus_lost_words,
    launches,
    look_observation,
    look_question,
    look_sources,
    looked_text,
    lookup_observation,
    lookup_refused,
    moves_focus,
    must_choose_words,
    needs_voice,
    never_a_tool,
    observation,
    page_change,
    picked_text,
    plan_context,
    pointer,
    pointer_refusal,
    pointer_refused,
    shown_items,
    stuck_words,
    tool_observation,
    which_question,
)
from orfeo.domain.answer import Exchange, Shown, glance
from orfeo.domain.apps import App, Window, window_focus_argv
from orfeo.domain.catalog import Catalog, Choice, Layer, Match
from orfeo.domain.controls import (
    ControlRole,
    Pointed,
    Pressable,
    field_said,
    filled_detail,
    filled_text,
    gone_text,
    kept_as,
    press_held,
    press_question,
    press_summary,
    pressed_detail,
    pressed_text,
    submits,
)
from orfeo.domain.controls import (
    Seen as OnScreen,
)
from orfeo.domain.conversation import (
    APPROVE_WINDOW,
    Address,
    Approving,
    Conversation,
    ToolRequest,
    addressed,
    first_sentence,
    named,
    pet,
    question_shown,
)
from orfeo.domain.dates import trailing_date
from orfeo.domain.desktop import Desktop
from orfeo.domain.due import WHEN_SLOT, DueError, due_from, repeat_from, tomorrow
from orfeo.domain.errors import SlotValueError
from orfeo.domain.execution import Ask, Call, Handle, Plan, Refusal, Refuse, Resolve, Run, plan
from orfeo.domain.focus import (
    FOCUS_ITEM_WINDOW,
    FocusItem,
    HeldAction,
    acted_on,
    fill_ref,
    ref_slot,
    said_back,
)
from orfeo.domain.forms import HeldForm, OfferedFields, filled_names_text, no_form_text, submit_word
from orfeo.domain.history import (
    CANCELLED_PENDING,
    CONFIRMED,
    KEPT_OUT,
    OFFERED,
    UNDO_OF,
    VIA_AGENT,
    VIA_FOCUS,
    VIA_LOOK,
    VIA_OFFER,
    VIA_PICK,
    Entered,
    HistoryEntry,
    Misroute,
    NotRepeatable,
    Outcome,
    Pick,
    Unrepeatable,
    kept_private,
    repeatable,
    to_misroute,
    to_repeat,
    was_held,
    was_looked,
)
from orfeo.domain.inbox import (
    DecidedVia,
    Decision,
    HeldCall,
    HeldQuestion,
    Ruling,
    Unanswered,
    Unpicked,
    answerable,
    confirmable,
    find,
    held,
    ruled,
)
from orfeo.domain.intent import (
    EDIT_DESTINATION_SLOT,
    ITEM_NUMBER_SLOT,
    ITEM_ROLE_SLOT,
    OPTION_SLOT,
    PROFILE_SLOT,
    PROJECT_SLOT,
    SCENE_SLOT,
    TITLE_SLOT,
    TO_CLIPBOARD,
    TRANSLATE_LANGUAGE_SLOT,
    TRANSLATE_TEXT_SLOT,
    Command,
    Handler,
    Intent,
    Meta,
    MetaKind,
    Risk,
    ask_text,
    clipboard_tails,
    glances,
)
from orfeo.domain.items import Item, Role, bare, is_qualified, qualified
from orfeo.domain.language import Language, spoken_language
from orfeo.domain.listing import (
    LISTING_WINDOW,
    Listing,
    acts,
    listing_for,
    listing_made,
    pick_said,
    taken_by_number,
)
from orfeo.domain.mcp import McpBinding, NeedReader, ResultMap, TodoMap, cut
from orfeo.domain.media import fault_text
from orfeo.domain.memory import action_step, episode, look_step
from orfeo.domain.needs import needs_reply
from orfeo.domain.notes import (
    DEFAULT_TAGS,
    NOTE_QUERY_SLOT,
    NOTE_TEXT_SLOT,
    NoteError,
    found_text,
    note_from,
    noted_text,
    refused_text,
)
from orfeo.domain.offers import (
    NeedsBy,
    OfferSet,
    Taken,
    Via,
    offer_text,
    offerable,
    offers_for,
    offers_made,
)
from orfeo.domain.page import (
    Page,
    PageRead,
    PlacedControl,
    name_shown,
    page_text,
    results_shown,
    role_shown,
)
from orfeo.domain.picker import named_in
from orfeo.domain.playing import asks_play, asks_search, owes_play, silent
from orfeo.domain.pressing import MAX_CHOICES, Hold, KeptChoice, plan_press, pressed_of
from orfeo.domain.providers import Trust, farthest
from orfeo.domain.repeats import Recurrence
from orfeo.domain.scenes import scene_matches
from orfeo.domain.search import Found, Source, result_sources
from orfeo.domain.session import (
    CHOICE_WINDOW,
    CONFIRM_WINDOW,
    SELECT_WINDOW,
    Added,
    Advanced,
    Approve,
    Choose,
    Choosing,
    Completed,
    Confirm,
    Deny,
    Interrupt,
    Kept,
    Noted,
    Pending,
    Picked,
    Postponed,
    Proceed,
    Question,
    Refill,
    Reject,
    Response,
    Reverse,
    Running,
    RunState,
    Selected,
    Selecting,
    Session,
    Stopped,
    ToDoKept,
    Withdraw,
    undo_argv,
)
from orfeo.domain.slots import DateSlot, RefSlot, SlotValue, TextSlot
from orfeo.domain.timers import (
    NOTE_SLOT,
    WHICH_SLOT,
    TimerError,
    Which,
    cancelled_text,
    says_clock_time,
    set_text,
    status_text,
    timer_length,
    to_cancel,
)
from orfeo.domain.todos import (
    TODO_ITEM_KIND,
    TODO_TITLE_SLOT,
    ToDo,
    ToDoError,
    ToDoLink,
    added_text,
    advanced_text,
    done_text,
    list_text,
    listed,
    postponed_text,
    stopped_text,
    todo_title,
)
from orfeo.domain.transcript import before_tail, command_text, folded, says
from orfeo.domain.trouble import ShortList, Trouble, Undid, trouble_said, undid_said
from orfeo.domain.voice import aloud
from orfeo.domain.window import window_fields

WEB_QUERY_SLOT = "query"
"""What `ask_web`'s templates leave to search for: "busca en internet {query}"."""

# How far back `repeat` and `misroute` look; past this, there is nothing to act on.
LOOKBACK = 100
# How far back a `repeat` request may name an entry (D-146): as far as `history` lists.
NAMED_LOOKBACK = 1000

_YOU_CAN_SAY = {Language.ES: "Puedes decir", Language.EN: "You can say"}
_NOTED = {Language.ES: "Anotado: no era", Language.EN: "Noted: it wasn't"}
_CONFIRM_ASK = {Language.ES: "¿Confirmas?", Language.EN: "Confirm?"}
# The toast names the longer word: STT hears a bare "sí" as "See" or "Sim", and anything
# unrecognised cancels. "sí" and "yes" still confirm.
_CONFIRM_HOW = {
    Language.ES: "Di «confirmo» en {s} s para hacerlo; cualquier otra cosa lo cancela.",
    Language.EN: "Say “confirm” within {s} s to do it; anything else cancels it.",
}
_WHICH = {Language.ES: "¿Cuál?", Language.EN: "Which one?"}
_SELECT_HOW = {
    Language.ES: "Di el número o el nombre en {s} s; cualquier otra cosa lo cancela.",
    Language.EN: "Say the number or the name within {s} s; anything else cancels it.",
}
_WHICH_HOW = {
    Language.ES: "Di «uno» o «dos» en {s} s; otra orden la deja.",
    Language.EN: "Say “one” or “two” within {s} s; another command sets it aside.",
}
_CANCELLED = {Language.ES: "Cancelado:", Language.EN: "Cancelled:"}
_EXPIRED = {Language.ES: "Sin confirmar:", Language.EN: "Not confirmed:"}
_UNCHOSEN = {Language.ES: "Sin elegir:", Language.EN: "Not chosen:"}
_JOINED = {Language.ES: "Sesión con Claude:", Language.EN: "Session with Claude:"}
_LEFT = {Language.ES: "Fuera de la sesión:", Language.EN: "Left the session:"}
_FOCUSED = {Language.ES: "Ahora en la sesión:", Language.EN: "Now in the session:"}
_CLOSED = {Language.ES: "Sesión cerrada:", Language.EN: "Session closed:"}
_NO_SESSIONS = {Language.ES: "No hay sesiones abiertas.", Language.EN: "No sessions are running."}
_SESSIONS = {Language.ES: "Sesiones:", Language.EN: "Sessions:"}
_FOCUS_MARK = {Language.ES: "la actual", Language.EN: "current"}
_STATES = {
    (Language.ES, RunState.WORKING): "trabajando",
    (Language.ES, RunState.IDLE): "en espera",
    (Language.ES, RunState.WAITING): "espera tu permiso",
    (Language.ES, RunState.UNREAD): "con una respuesta sin oír",
    (Language.EN, RunState.WORKING): "working",
    (Language.EN, RunState.IDLE): "idle",
    (Language.EN, RunState.WAITING): "waiting for you",
    (Language.EN, RunState.UNREAD): "with an unheard answer",
}
_MODE = {
    (Language.ES, True): "Claude en modo auto:",
    (Language.ES, False): "Claude en modo normal:",
    (Language.EN, True): "Claude in auto mode:",
    (Language.EN, False): "Claude in default mode:",
}
_WANTS = {Language.ES: "Claude quiere usar", Language.EN: "Claude wants to use"}
_QUESTIONS = {Language.ES: "Claude pregunta:", Language.EN: "Claude asks:"}
_WANTS_FROM = {Language.ES: "pide permiso para usar", Language.EN: "asks to use"}
_QUESTIONS_FROM = {Language.ES: "pregunta:", Language.EN: "asks:"}
_FINISHED = {Language.ES: "terminó:", Language.EN: "finished:"}
_ALLOWED = {Language.ES: "Permitido:", Language.EN: "Allowed:"}
_DENIED = {Language.ES: "Denegado:", Language.EN: "Denied:"}
_UNAPPROVED = {Language.ES: "Sin confirmar, denegado:", Language.EN: "Not confirmed, denied:"}
_SUMMARY = {
    Language.ES: (
        "Resume en una o dos frases cortas, para decirlas en voz alta, lo que este asistente"
        " de programación acaba de responder. No añadas nada que no diga:\n\n"
    ),
    Language.EN: (
        "Summarize in one or two short sentences, to be said aloud, what this coding"
        " assistant just answered. Add nothing it does not say:\n\n"
    ),
}
_STAYS = frozenset(
    {
        MetaKind.SESSION_OPEN,
        MetaKind.SESSION_END,
        MetaKind.SESSION_RESUME,
        MetaKind.SESSION_SHOW,
        MetaKind.SESSION_HIDE,
        MetaKind.SESSION_AUTO_ON,
        MetaKind.SESSION_AUTO_OFF,
        MetaKind.SESSION_SWITCH,
        MetaKind.SESSION_CLOSE,
        MetaKind.SESSION_LIST,
        MetaKind.SESSION_SAID,
        MetaKind.CANCEL,
        MetaKind.ANSWER_SAY,
        MetaKind.ANSWER_SAY_PANEL,
        MetaKind.ANSWER_SOURCES,
    }
)
"""What Orfeo always hears for itself in a session (D-137), reading its answer aloud and
showing a web answer's sources too (D-145, D-147), whatever slot or risk it has."""
_TURNS = frozenset(
    {
        MetaKind.CONFIRM,
        MetaKind.CHOOSE_OPTION,
        MetaKind.ASK_MORE,
        MetaKind.REPEAT,
        MetaKind.MISROUTE,
        MetaKind.UNDO,
    }
)
"""Words that, in a session with nothing open to answer, are the agent's (D-170): a "sí"
or "la dos" answers its question in prose, "cuéntame más" asks it for more; "otra vez",
"no era eso" and "revierte eso" are said of what it did, not of the desktop (D-173)."""

UNFOLD_READS = 3
"""How often the window is read for the field a folded label opened: Gmail draws its
recipients within one read of the tree, about 0.5 s (D-226)."""
_SENDING = re.compile(r"\b(?:envi|mand|send)")
"""The words that make "envíalo" a send, not a Return, while a form is held (D-226)."""

_GO_ON = frozenset({"continua", "reanuda", "sigue", "continue", "resume", "go on", "keep going"})
"""Said alone in session mode, the agent's: it stopped partway, the music did not (D-173)."""
_UNDONE = {Language.ES: "Deshecho:", Language.EN: "Undone:"}
_NOT_HELD = {
    Language.ES: "No lo repito: aquello sobre lo que actuó ya no está en la lista ni es lo"
    + " último que leíste o elegiste. Elígelo otra vez.",
    Language.EN: "Not repeated: what it acted on is no longer listed, nor the last thing"
    + " you read or picked. Pick it again.",
}
_CHANGED_SAID = {
    Language.ES: "La página cambió desde que te pregunté; no pulsé nada.",
    Language.EN: "The page changed since I asked you; I pressed nothing.",
}
_PLANNED_PRESS = {
    Language.ES: "No lo repito: eso lo pulsó un plan en una página. Pídelo entero otra vez.",
    Language.EN: "Not repeated: a plan pressed that in a page. Ask for all of it again.",
}
_CANNOT_REPEAT = {
    (Unrepeatable.ABOUT_ORFEO, Language.ES): "No puedo repetir eso: era algo para Orfeo.",
    (Unrepeatable.ABOUT_ORFEO, Language.EN): "I can't repeat that: it was for Orfeo itself.",
    (Unrepeatable.NOT_RUN, Language.ES): "No puedo repetir eso: no llegó a hacerse.",
    (Unrepeatable.NOT_RUN, Language.EN): "I can't repeat that: it was never done.",
    (Unrepeatable.CANCELLED, Language.ES): "No puedo repetir eso: se canceló.",
    (Unrepeatable.CANCELLED, Language.EN): "I can't repeat that: it was cancelled.",
}
_COPIED = {Language.ES: "Copiado al portapapeles:", Language.EN: "Copied to the clipboard:"}
_WAKE_WORD = {
    (Language.ES, True): "Palabra de activación activada",
    (Language.ES, False): "Palabra de activación desactivada",
    (Language.EN, True): "Wake word on",
    (Language.EN, False): "Wake word off",
}
_TOGGLED = {
    ("voice", Language.ES, True): "Voz activada",
    ("voice", Language.ES, False): "Voz desactivada",
    ("voice", Language.EN, True): "Voice on",
    ("voice", Language.EN, False): "Voice off",
    ("sounds", Language.ES, True): "Sonidos activados",
    ("sounds", Language.ES, False): "Sonidos desactivados",
    ("sounds", Language.EN, True): "Sounds on",
    ("sounds", Language.EN, False): "Sounds off",
}
_PROFILE = {Language.ES: "Perfil:", Language.EN: "Profile:"}
_SCENE = {Language.ES: "Escena:", Language.EN: "Scene:"}
# Without a UI, a long answer's toast holds only its start, as a short answer would.
_LONG_TOAST = {
    Language.ES: "(Respuesta de {n} caracteres: entera en el panel de Orfeo.)",
    Language.EN: "(A {n}-character answer: all of it in Orfeo's panel.)",
}
_NOTES_OFF = "notes are off: set [notes] vault in config.toml"
_FOUND_NOTES = 3
"""Notes a search says: the best one's description, then the titles of the next two."""
_CLOCK_TIME_REFUSED = "a timer counts a length, not a time of day: say how long (D-086)"
_NOTHING_OPEN = {
    MetaKind.CONFIRM: "nothing to confirm",
    MetaKind.CANCEL: "nothing to cancel",
    MetaKind.CHOOSE_OPTION: (
        "no choice is open, and no list was shown in the last"
        + f" {LISTING_WINDOW.total_seconds() / 60:g} minutes"
    ),
}
_NOTHING_OPEN_SAID = {
    MetaKind.CONFIRM: Trouble.NOTHING_TO_CONFIRM,
    MetaKind.CANCEL: Trouble.NOTHING_TO_CANCEL,
    MetaKind.CHOOSE_OPTION: Trouble.NO_LIST,
}
_VIA = {
    MetaKind.REPEAT: "repeat of",
    MetaKind.CONFIRM: CONFIRMED,
    MetaKind.UNDO: UNDO_OF,
    MetaKind.CHOOSE_OPTION: "chose",
}


@dataclass(frozen=True, slots=True)
class Ran:
    match: Match
    argv: tuple[str, ...]
    toast_failure: Failure | None = None
    """Set when a yellow intent ran but its toast could not be shown."""
    via: Match | None = None
    """The meta utterance that carried out `match` (a repeat, a "sí", an undo), if any."""
    before: tuple[tuple[str, ...], ...] = ()
    """Argv a handler's `Steps` ran ahead of `argv`, in order (D-087)."""
    note: str | None = None
    """The `Steps.note` of what ran: what was asked that it could not do (D-135)."""
    on: Item | None = None
    """The item it acted on, reached through the focus item or an offer (D-182)."""
    reached: str | None = None
    """How `on` was reached, which its history detail begins with: `VIA_FOCUS`, or
    `VIA_OFFER` (D-193)."""


@dataclass(frozen=True, slots=True)
class Handled:
    """A meta intent did its job without argv of its own (`help`, `misroute`, `cancel`)."""

    match: Match
    detail: str
    toast_failure: Failure | None = None
    timer: int | None = None
    """The timer it set (`timer_set`, `remind`), which "deshaz" cancels (D-085)."""
    rewrote: bool = False
    """It typed text the text model wrote, which "deshaz" takes back (D-091)."""
    kept: Kept | None = None
    """The change it made to the to-dos or the notes, which "deshaz" reverses (D-200)."""
    steps: tuple[Match, ...] = ()
    """The steps a scene ran, in order (D-112): "deshaz" follows them as if each was said."""
    joined: Conversation | None = None
    """The voice session it opened or resumed (D-137): every utterance goes there next."""
    language: Language | None = None
    """The language the session it joined answers in, until a turn says otherwise."""
    left: bool = False
    """It left the voice session (D-137)."""
    closed: Conversation | None = None
    """The voice session whose agent it stopped (D-170)."""
    interrupted: Conversation | None = None
    """The voice session whose turn it interrupted (D-137): no answer is awaited."""
    said: str | None = None
    """What is said of it aloud, in `language`: the answer a background session gave
    unheard, on switching to it (D-170)."""
    via: Match | None = None
    """The utterance that carried out a tool call (D-181): a "sí", a "dos", a repeat.
    A meta intent's is always None: it is the utterance itself."""
    on: Item | None = None
    """The item it acted on, reached through the focus item or an offer (D-182)."""
    reached: str | None = None
    """How `on` was reached, which its history detail begins with: `VIA_FOCUS`, or
    `VIA_OFFER` (D-193)."""
    listed: Listing | None = None
    """The to-dos as they are now, numbered anew in place of the open listing of them
    it showed, which had changed since (`list_panel`, D-201)."""
    told: str | None = None
    """What a card says it did in the utterance's language, where `detail` is only the
    daemon's note: what an undo took back (D-201)."""
    pressed: Pressable | None = None
    """The control on screen it pressed (D-223), which holds its form (D-226)."""


@dataclass(frozen=True, slots=True)
class Refused:
    match: Match
    reason: Refusal
    via: Match | None = None


@dataclass(frozen=True, slots=True)
class Failed:
    match: Match
    argv: tuple[str, ...] | None
    """None when nothing got as far as argv (a handler or a meta intent failed)."""
    failure: Failure
    via: Match | None = None
    steps: tuple[Match, ...] = ()
    """The steps a scene ran before one failed (D-112), as `Handled.steps`."""
    on: Item | None = None
    """The item it acted on, reached through the focus item or an offer (D-182)."""
    reached: str | None = None
    """How `on` was reached, which its history detail begins with: `VIA_FOCUS`, or
    `VIA_OFFER` (D-193)."""

    @property
    def told(self) -> str:
        """The failure as the history and `detail` keep it: a player's refusal in the
        user's words (D-105), else the failure as it is. A card says `shown`."""
        fault, argv = self.failure.fault, self.argv
        if fault is None or argv is None:
            return str(self.failure)
        return fault_text(fault, argv, Language(self.match.language))

    @property
    def shown(self) -> str:
        """What a card says of it (D-201): what went wrong when the executor knew, a
        player's refusal, else only that it could not be done; never the detail."""
        language = Language((self.via or self.match).language)
        if self.failure.said:
            return self.failure.said
        if self.failure.told is not None:
            return trouble_said(self.failure.told, language)
        if self.failure.fault is not None and self.argv:
            return self.told
        return trouble_said(None, language)


@dataclass(frozen=True, slots=True)
class Asked:
    """A red match is held until the user confirms it (D-019); nothing ran."""

    match: Match
    argv: tuple[str, ...] | None
    """What will run once confirmed, when a declarative `run` says so in advance."""
    toast_failure: Failure | None = None
    """Set when the question could not be shown; the match is held regardless."""
    via: Match | None = None
    steps: tuple[tuple[str, ...], ...] = ()
    """What a handler resolved to when asked, run as it is once confirmed (D-110)."""
    summary: str | None = None
    """The handler's words for `steps`, which the question states."""
    plan: str | None = None
    """The plan it is a step of, in words, when the agent chose it (D-116)."""
    looked: str | None = None
    """The values a look read, in full, which the question names (D-123)."""
    picked: str | None = None
    """The items the step picked from an earlier result, by label, which the question
    names (D-178)."""
    look: Target | None = None
    """A look held in place of a step, in a plan the wake word started (D-123):
    `match` is then the `act` utterance's."""
    text: str | None = None
    """The utterance a held tool call was heard in, which an `answer: model` result
    answers once confirmed (D-181)."""
    ask: str | None = None
    """The question in words its manifest's `ask` gives, its item named by its label;
    None without one, or with its item unknown here."""
    pressing: Pressable | None = None
    """The control a held `press_control` presses once confirmed (D-223)."""
    opens: App | None = None
    """The app whose new window `steps` focus, if they open one (D-256)."""


@dataclass(frozen=True, slots=True)
class Cancelled:
    """An utterance that was neither "sí" nor "no" dropped a pending match, or no answer to
    a plan's question dropped it (D-249). It ran nothing, whatever it would have matched on
    its own."""

    pending: Pending | Selecting
    match: Match | None
    toast_failure: Failure | None = None


@dataclass(frozen=True, slots=True)
class Offered:
    """The transcript could mean either of two intents: both are offered for "uno" or
    "dos" (D-069); nothing ran."""

    choice: Choice
    text: str
    toast_failure: Failure | None = None

    @property
    def match(self) -> Match:
        """The router's first reading, which the history records the utterance under."""
        return self.choice.options[0]


@dataclass(frozen=True, slots=True)
class Answered:
    """A question answered by the agent model (D-070) or a handler's reply (D-073);
    nothing ran."""

    match: Match
    question: str
    answer: str
    toast_failure: Failure | None = None
    trust: Trust | None = None
    """The farthest provider the question went to, routing it or answering it (D-095),
    or the service a plugin's handler asked (D-134); None when no model saw it and no
    handler sent it past this machine."""
    long: bool = False
    """A long answer in Markdown, for the answer panel (D-094)."""
    exchange: Exchange | None = None
    """What a follow-up would expand: set for the agent's answers, never for a handler's
    reply, which may hold the clipboard (D-079)."""
    private: bool = False
    """The answer must not be said aloud (`Reply.private`, D-096)."""
    sources: tuple[Source, ...] = ()
    """The search results a web answer came from, link and title (D-127, D-144), or
    those a plugin's reply named (D-154)."""
    items: tuple[Item, ...] = ()
    """What a handler's reply listed for a plan's later step to pick (D-178)."""
    spoken: str | None = None
    """What is said in place of `answer`, where the two differ: the voice sessions'
    list, whose pets are only shown (D-170)."""
    tool: str | None = None
    """The MCP tool whose result it is, `mcp <plugin>:<tool>` (D-181): the history
    names it."""
    data: str | None = None
    """A tool's result as text, which a plan's model reads as data in place of an
    answer the agent layer would give from it (`answer: model`, D-181)."""
    read: tuple[str, ...] = ()
    """What a later step's value may be copied from, a third party having written it
    (`external`, D-181): such a value is said back first, as a look's (D-123)."""
    via: Match | None = None
    """The utterance that carried out the tool call it answers (D-181), as `Handled.via`."""
    on: Item | None = None
    """The item it acted on, reached through the focus item or an offer (D-182)."""
    reached: str | None = None
    """How `on` was reached, which its history detail begins with: `VIA_FOCUS`, or
    `VIA_OFFER` (D-193)."""
    offers: OfferSet | None = None
    """What may be done next to the items it listed, by number (D-182)."""
    listing: Listing | None = None
    """The items it listed, numbered, each with what may act on it (D-201)."""
    pointed: Pointed | None = None
    """The boxes on screen a handler's reply points at (`point_at`, D-220)."""
    fills: tuple[Fill, ...] = ()
    """The fields a fill's name fitted, which "uno" / "dos" fills next (D-226)."""


@dataclass(frozen=True, slots=True)
class Acted:
    """The agent's plan for an `act` utterance (D-116), or what a confirmation of one
    of its steps let it go on to: each step carried out as if it was said alone, under
    its own risk.

    `end` is None while a step waits for a confirmation: `held`, which the session
    holds with `course`, the plan to go on with; or while the plan waits to be told which
    control to press: `selecting`."""

    match: Match
    """The `act` utterance's match."""
    steps: tuple[Execution, ...]
    """What came of each step carried out here, in order."""
    end: PlanEnd | None
    say: str = ""
    """The agent's last words to the user, or why Orfeo ended the plan where the user
    must hear it (D-132): shown, said, never logged."""
    failure: Failure | None = None
    """Why the model could not go on, when it could not."""
    held: Asked | None = None
    selecting: Selecting | None = None
    """The question of which control to press the plan waits on, in place of `held`
    (D-249)."""
    course: Course | None = None
    trust: Trust | None = None
    """The farthest provider any turn of the plan went to (D-095)."""
    via: Match | None = None
    """The "confirmo" that let the plan go on, if it was one."""
    toast_failure: Failure | None = None
    unrecorded: Failure | None = None
    """Why a step's history entry could not be written."""
    looks: int = 0
    """Looks the plan has taken so far (D-123), web lookups among them."""
    lookups: int = 0
    """Web lookups the plan has taken so far (D-127)."""


@dataclass(frozen=True, slots=True)
class Turned:
    """An utterance sent to the voice session as its next turn (D-137); the answer comes
    later, through the agent's Stop hook. `match` is what the templates also heard in
    it, which the history keeps; it was not carried out."""

    conversation: Conversation
    text: str
    failure: Failure | None = None
    match: Match | None = None


@dataclass(frozen=True, slots=True)
class Ruled:
    """The user's word on the agent's held tool call (D-137): only "confirmo" allows it.
    `match` is the utterance's reading, None when it had none or when the call ran out
    of time unanswered."""

    approving: Approving
    allowed: bool
    match: Match | None = None
    toast_failure: Failure | None = None
    reason: str | None = None
    """What the agent reads of a denial, past "denied by the user": what was said in
    place of an option (D-168)."""
    further: Approving | None = None
    """The call held again for its next question, an option having been picked for this
    one (D-168): nothing is ruled yet."""
    next_toast: Failure | None = None
    """Why the toast of the call asked next, held behind this one (D-169), failed."""

    @property
    def answers(self) -> dict[str, str]:
        """Each question's text, mapped to the label picked for it (D-168)."""
        questions = self.approving.request.questions
        return {q.text: label for q, label in zip(questions, self.approving.answers, strict=False)}


@dataclass(frozen=True, slots=True)
class Gate:
    """What the agent's hook is told of a tool call at once (D-137): `allowed`, or None
    while it is held for "confirmo"; `reason` says why it was denied."""

    allowed: bool | None
    reason: str | None = None
    toast_failure: Failure | None = None


@dataclass(frozen=True, slots=True)
class TurnSummary:
    """What of the agent's answer is said, in `language`, and why the agent layer did not
    shorten it or the index could not note it."""

    said: str
    language: Language
    failure: Failure | None = None


@dataclass(frozen=True, slots=True)
class TurnAnswer:
    """The agent's answer to a turn (D-137): whole for the panel, `said` aloud. `current`
    says it is the focused session's; `conversation` is the session's while it runs,
    and a running one not focused is in the background (D-169): its answer is toasted,
    not said. One from a session that no longer runs is only shown."""

    answer: str
    said: str
    language: Language
    current: bool
    conversation: Conversation | None
    summary_failure: Failure | None = None
    """Why the agent layer did not shorten it (`said` is then its first sentence), or why
    the index could not note it."""
    toast_failure: Failure | None = None

    @property
    def background(self) -> bool:
        """It came from a running session not focused (D-169)."""
        return self.conversation is not None and not self.current


type Execution = (
    Ran
    | Handled
    | Refused
    | Failed
    | Asked
    | Cancelled
    | Offered
    | Answered
    | Acted
    | Turned
    | Ruled
)


@dataclass(frozen=True, slots=True)
class Dropped:
    """An open question that ended without an answer: cancelled or expired."""

    pending: Question
    toast_failure: Failure | None = None


@dataclass(frozen=True, slots=True)
class Report:
    execution: Execution | None
    """None when the transcript matched no intent."""
    unrecorded: Failure | None = None
    """Why the history could not record the utterance. The outcome stands regardless."""
    missed: Failure | None = None
    """Why nothing matched, when a model was asked and failed: no match, said so."""
    session: Session = field(default_factory=Session)
    """What the next utterance will be heard against."""
    relisted: Listing | None = None
    """The open listing, changed by what was done to an item of it (D-201): listed
    again, or the item marked; a UI shows it in place of the one it holds."""
    ruled: tuple[str, Ruling] | None = None
    """The held item the utterance answered, by id, and how (D-216)."""


@dataclass(frozen=True, slots=True)
class Settled:
    """What a `confirm` or `cancel` request came to (D-212): the confirmed execution or
    the ruled tool call, or the question dropped, or why nothing was done; and the
    session after. `unrecorded` says why a click's entry was not written."""

    session: Session
    execution: Execution | None = None
    dropped: Dropped | None = None
    refused: Unanswered | None = None
    unrecorded: Failure | None = None
    ruled: tuple[str, Ruling] | None = None
    """The held item answered, by id, and how (D-216)."""


@dataclass(frozen=True, slots=True)
class Repetition:
    """An entry a `repeat` request named (D-146), heard as `repeat` in `text`: the
    intent's first phrase in the entry's language, the words its button stands for."""

    entry: HistoryEntry
    heard: Match
    text: str


@dataclass(frozen=True, slots=True)
class Typed:
    """A to-do typed in a UI and kept (D-201), and the session after it: the open
    listing of to-dos listed again with it, if there was one, in `relisted`."""

    todo: ToDo
    session: Session
    relisted: Listing | None = None


@dataclass(frozen=True, slots=True)
class Untyped:
    """A to-do typed in a UI and taken back from there (D-201), and the session after
    it: the open listing of to-dos listed again without it, if there was one."""

    todo: int
    session: Session
    relisted: Listing | None = None


@dataclass(frozen=True, slots=True)
class ToDosListed:
    """The open to-dos as a UI shows them with no word said (D-214), and the session
    after it. `listing.id` is 0 when it is not kept: another listing is still open to
    the voice, whose numbers it would take away. `relisted` when it replaced the
    session's last listing, which UIs are told."""

    listing: Listing
    session: Session
    relisted: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class Executor:
    """Resolve a transcript, perform what the risk policy allows, and record it.

    A handler's argv takes the same path as a declarative command (D-037), so the
    manifest's risk and the argv-only runner govern both. Meta intents are carried
    out here (D-040); `repeat` sends an earlier match down that same path again.

    Stateless: what survives between utterances is a `Session` passed in and handed
    back in the `Report`. With `confirms`, a red intent is held in it for "sí" (D-048);
    without, as for a one-shot `orfeo run`, it is refused.
    """

    catalog: Catalog
    matcher: IntentMatcher
    runner: CommandRunner
    notifier: Notifier
    history: HistoryLog
    misroutes: MisrouteLog
    picks: PickLog
    clock: Clock
    handlers: Mapping[str, IntentHandler] = NO_HANDLERS
    reaches: Mapping[str, Trust] = field(default_factory=dict[str, Trust])
    """How far a plugin handler sends data, when past this machine (D-134): the trust
    its reply carries, as a provider's answer does."""
    plan_handlers: Mapping[str, PlanHandler] = field(default_factory=dict[str, PlanHandler])
    """Handlers that, in a plan, also read what its earlier steps opened (D-133)."""
    confirms: bool = False
    confirm_window: timedelta = CONFIRM_WINDOW
    choice_window: timedelta = CHOICE_WINDOW
    select_window: timedelta = SELECT_WINDOW
    controls: Controls | None = None
    """What the profile and wake-word meta intents change; only the daemon has it."""
    answers: QuestionAnswerer | None = None
    """What answers `ask_general`; None when no agent model is configured."""
    timers: Timers | None = None
    """The timers and reminders (D-085); only the daemon keeps them."""
    todos: ToDos | None = None
    """The to-dos (D-200): the daemon's ring when due, `orfeo run`'s only change the
    store; None where none are kept."""
    notes: NoteStore | None = None
    """The vault notes are written into and searched in (D-200); None while `[notes]`
    names no vault."""
    note_tags: tuple[str, ...] = DEFAULT_TAGS
    """The tags every note is written with, `[notes] tags`."""
    writing: Writing | None = None
    """What types the text model's text where dictation goes (D-091); only the daemon
    has it."""
    screen: ScreenAnswerer | None = None
    """What answers `ask_screen` from a screenshot (D-111); None without a vision model."""
    web: WebAnswerer | None = None
    """What answers `ask_web` from a web search (D-127); None where nothing is looked up."""
    scenes: Scenes | None = None
    """The scenes `scene_set` starts (D-112); only the daemon has them, with `controls`."""
    planner: Planner | None = None
    """What chooses the steps of `act` (D-116); None without an agent model."""
    desktop: PlanDesktop | None = None
    """What a plan sees of the desktop between its steps (D-241); None where nothing can
    be read."""
    pages: PageReader | None = None
    """What reads the controls of the window in focus for a plan (D-246); None where
    nothing can, and then a look at them is refused."""
    plans: PlanEvents | None = None
    """Where a plan's steps are shown and its stop is asked for; only the daemon has it."""
    conversations: Conversations | None = None
    """The voice sessions with the coding agent (D-137); only the daemon has them."""
    templates: IntentMatcher | None = None
    """The templates alone, which hear an utterance in a voice session: what they miss
    is a turn, and never goes to the slot LLM first."""
    approve_window: timedelta = APPROVE_WINDOW
    looker: Looker | None = None
    """What a plan's looks read (D-123); None where nothing can be read."""
    presser: ControlPresser | None = None
    """What presses a control on screen (D-220, G1); None where nothing can."""
    filler: FieldWriter | None = None
    """What types into the field `orfeo.screen:fill` finds (D-226)."""
    fields: ScreenControls | None = None
    """What reads the focused window's fields, for an utterance a held form may take
    (D-226, F1b); None where nothing can, and then no form is ever held."""
    hands_free: bool = False
    """The utterance came through the wake word: a plan confirms its yellow steps too,
    and it is never a voice session's turn (D-171)."""
    slot: SlotMatcher | None = None
    """The slot LLM, asked for what `matcher` misses (D-007); kept apart so `progress`
    hears that it is asked."""
    progress: Progress | None = None
    """Told before each wait on a model, the web search or the voice session (D-143);
    only the daemon has it."""
    voice: ReadAloud | None = None
    """What says the last answer again on request (D-145); only the daemon has it."""
    focus: FocusedWindow | None = None
    """The window focused now, compared with `target` (D-166)."""
    windows: WindowLister | None = None
    """The open windows, to tell whether `target` is still one (D-166)."""
    new_windows: NewWindows | None = None
    """Sees the window a link opens in, to focus it (D-256); None where nothing can."""
    mcp: McpServers | None = None
    """The MCP servers whose tools an intent calls (D-181)."""
    results: ResultAnswerer | None = None
    """What answers from a tool's result (`answer: model`, D-181); None without an
    agent model."""
    offer_log: OfferLog | None = None
    """The offers made after a listing and those taken (D-194); None where nothing is
    offered, as for `orfeo run`, which keeps no session to take one in."""
    reader: ItemReader | None = None
    """What reads each unread item's need where the data states none (D-196); only the
    daemon has it, which outlives this executor."""
    memory: MemoryStore | None = None
    """Where each plan is kept as an episode once it ends (D-230), and the user's answer
    to which profile, account or address a site's page is opened with (D-249)."""
    log: Callable[[str], None] | None = None
    """What a log may say of a plan: the row of the rule that held a press, never what the
    press was (D-249)."""

    repeating: HistoryEntry | None = None
    """The entry a `repeat` request named (D-146), which `repeat` re-runs in place of
    the newest."""
    button: bool = False
    """The utterance stands for a button, not words (D-148): a voice session never takes
    it as a turn, and it is matched as if none were open."""
    shown: int | None = None
    """The id of the listing a button's phrase was built from (D-201): its numbers are
    that listing's, so the phrase acts only while that listing is the last, though its
    window has passed, and fails once another has replaced it, as one listed again
    after a to-do was done. None for words said, which reach only an open listing."""
    address: Address | None = None
    """The running session the utterance named first (D-170): what follows the name is
    that session's turn, and the name alone focuses it."""
    target: Window | None = None
    """The window focused as the utterance began (D-166): a `this_window` intent heard
    in it acts there, wherever the focus is by then. None where it is not known."""
    typed: bool = False
    """The utterance was typed in a UI, not said (D-212): heard exactly as words are,
    and its entries, a plan's steps too, record that it was typed."""
    clicked: bool = False
    """The utterance stands for an option clicked in a UI (D-216): its entry records the
    click."""

    def run(self, text: str, session: Session | None = None) -> Report:
        session = Session() if session is None else session
        spoken = command_text(text)
        asked = session.selecting
        if asked is not None and not self.button and not asked.expired(self.clock.now()):
            return self._hear(self._answer_to(asked, spoken), text, session)
        if session.running and self.templates is not None and not self.spoken_to_orfeo:
            # With sessions running, the templates hear first (D-170): what they match
            # strictly is Orfeo's, a running session's name sends the rest there, and
            # in session mode anything else is the focused session's turn, never the
            # slot LLM's.
            found = self._sent(
                self._unless_unfocused(self.templates.match(spoken), session), spoken, session
            )
            conversing = session.conversing is not None
            if found is not None and not (conversing and _for_agent(found, spoken)):
                return self._hear(found, text, session)
            if (address := self._addressed(spoken, session)) is not None:
                return replace(self, address=address)._hear(found, text, session)
            if conversing:
                return self._hear(found, text, session)
        found = self._match(spoken, session)
        if isinstance(found, Failure):
            return self._hear(None, text, session, missed=found)
        return self._hear(found, text, session)

    def _answer_to(self, selecting: Selecting, text: str) -> Match | Choice | None:
        """What `text` answers a plan's question (D-249): its number or "cancela" as the
        templates hear them, else the option it names, as if its number had been said. No
        model is asked: anything else drops the question."""
        found = self.matcher.match(text)
        if isinstance(found, Match) and _meta_kind(found) in {
            MetaKind.CHOOSE_OPTION,
            MetaKind.CANCEL,
        }:
            return found
        number, choose = selecting.named(text), self._meta_intent(MetaKind.CHOOSE_OPTION)
        if number is None or choose is None:
            return found
        return Match(choose, {OPTION_SLOT: str(number)}, selecting.match.language)

    @property
    def spoken_to_orfeo(self) -> bool:
        """Whether the utterance is never a voice session's turn: a button's phrase
        (D-148), or words that came through the wake word, whose turns stay on the
        command key (D-171). It is heard as it would be with no session open; a
        session's own phrases and an answer to a held tool call still reach it."""
        return self.button or self.hands_free

    def _addressed(self, text: str, session: Session) -> Address | None:
        """The running session `text` starts by naming, by its project (D-170)."""
        if self.conversations is None:
            return None
        address = addressed(text, self.conversations.phrases)
        if address is None or _in_project(session, address.project) is None:
            return None
        return address

    def repetition(self, at: datetime) -> Repetition | Failure:
        """The entry heard at `at`, if `repeat` could re-run it (D-146).

        Two entries are heard at the same instant only if the clock stepped back, so
        more than one repeatable entry there is refused, never guessed between.
        """
        entries = self._recent(NAMED_LOOKBACK)
        if isinstance(entries, Failure):
            return entries
        named = [entry for entry in entries if entry.at == at]
        match [entry for entry in named if repeatable(entry)]:
            case [entry]:
                pass
            case []:
                if not named:
                    return Failure(f"no history entry at {at.isoformat()}")
                return Failure(
                    f"cannot repeat the entry at {at.isoformat()}: "
                    + "only one that ran and was not about Orfeo can be"
                )
            case found:
                return Failure(f"{len(found)} entries at {at.isoformat()}: cannot tell which")
        intent = next((i for i in self.catalog if i.action == Meta(MetaKind.REPEAT)), None)
        if intent is None:
            return Failure("cannot repeat: the catalog has no repeat intent")
        language = entry.language or Language.ES
        sheet = cheat_sheet(self.catalog, language)
        text = next((e.phrases[0] for e in sheet if e.intent_id == intent.id), intent.id)
        return Repetition(entry, Match(intent=intent, slots={}, language=language.value), text)

    def repeat(self, repetition: Repetition, session: Session) -> Report:
        """Hear `repeat` for the entry a request named, as if "otra vez" had been said
        right after it (D-146): an open question answers to it as to the words, and a
        voice session hears it as the button it is (D-148)."""
        repeating = replace(self, repeating=repetition.entry, button=True)
        return repeating._hear(repetition.heard, repetition.text, session)

    def _hear(
        self,
        found: Match | Choice | None,
        text: str,
        session: Session,
        *,
        missed: Failure | None = None,
    ) -> Report:
        # Only an open question makes the time matter before the entry is written. A
        # button answers none (D-149): it acts, and the question waits on.
        asked = session.question is not None or session.approving is not None
        if asked and not self.button:
            response = session.respond(found, self.clock.now())
        else:
            response = Proceed(found)
        before = session
        execution, session = self._turn(response, found, session.settled(), text)
        if self.button:
            session = session.still_asking(before)
        # Another window in focus stops a plan too (D-249), and says so: no utterance did.
        stopped = (
            isinstance(execution, Acted)
            and execution.end is PlanEnd.CANCELLED
            and not execution.say
        )
        session = session.halt(halted=stopped)
        now = self.clock.now()
        problems: list[str] = []
        if isinstance(execution, Acted) and execution.unrecorded is not None:
            problems.append(str(execution.unrecorded))
        via = (
            DecidedVia.CLICK
            if self.clicked
            else DecidedVia.TYPED
            if self.typed
            else DecidedVia.VOICE
        )
        answered = ruled(response, via)
        if isinstance(response, Choose):
            try:
                self._label(response, execution, now)
            except OSError as error:
                problems.append(f"choice not recorded: {_reason(error)}")
        offers = before.open_offers(now) if isinstance(response, Proceed) else None
        shown = self._numbers_of(before, now) if isinstance(response, Proceed) else None
        listing = shown if isinstance(shown, Listing) else None
        session = self._log_offers(
            (offers, listing), found, execution, session, now=now, problems=problems
        )
        session, relisted = self._relist(execution, session, now, before)
        try:
            # A turn is the agent's to keep, in its transcript (D-137): recorded here it
            # would become a "none" example for the decision model.
            if not isinstance(execution, Turned):
                entry = self._entered(history_entry(text, execution, at=now))
                if missed is not None and execution is None:
                    entry = replace(entry, detail=str(missed))
                self.history.append(entry)
        except OSError as error:
            problems.append(f"history not recorded: {_reason(error)}")
        unrecorded = Failure("; ".join(problems)) if problems else None
        missed = missed if execution is None else None
        return Report(
            execution,
            unrecorded,
            session=session,
            missed=missed,
            relisted=relisted,
            ruled=answered,
        )

    def _unless_unfocused(
        self, found: Match | Choice | None, session: Session
    ) -> Match | Choice | None:
        """`found`, unless it is a question pointing at the focus item with none in
        focus (D-203): then the templates missed, and the slot LLM hears it as before."""
        if (
            isinstance(found, Match)
            and _meta_kind(found) is MetaKind.FOCUS_READ
            and session.in_focus(self.clock.now()) is None
        ):
            return None
        return found

    def _sent(
        self, found: Match | Choice | None, text: str, session: Session
    ) -> Match | Choice | None:
        """`found`, unless it is "envíalo" said to press Return while a form is held
        (D-226, F1b): then it sends the form, since Return in a mail's body is a new
        line. "Pulsa enter" still presses Return."""
        if (
            not isinstance(found, Match)
            or _meta_kind(found) is not MetaKind.PRESS_ENTER
            or session.held_form(self.clock.now()) is None
            or not _SENDING.search(folded(text))
        ):
            return found
        submit = self._meta_intent(MetaKind.FORM_SUBMIT)
        return found if submit is None else Match(submit, {}, found.language, found.layer)

    def _seen(self, session: Session) -> OnScreen | None:
        """The focused window, read once for what the templates missed (D-226): for the
        held form's step and for the slot LLM. Not read with nothing to use it."""
        if self.fields is None or (
            self.slot is None
            and (session.form is None or session.held_form(self.clock.now()) is None)
        ):
            return None
        seen = self.fields.read()
        return None if isinstance(seen, Failure) else seen

    def _form_field(self, text: str, session: Session, seen: OnScreen | None) -> Match | None:
        """`text` as a held form's field named first, then its value, "asunto prueba"
        (D-226, F1b): tried after the templates and before the slot LLM, so a value said
        to a form never lands on another intent. The fields are read again: the form
        may have opened since it was held. None with no form held, its app no longer
        focused, or no field named first."""
        if session.form is None or seen is None:
            return None
        form = session.held_form(self.clock.now())
        fill = next((i for i in self.catalog if i.action == Handler(FILL_HANDLER)), None)
        if form is None or fill is None or seen.pid != form.pid:
            return None
        others = tuple(language for language in Language if language is not form.language)
        for language in (form.language, *others):
            said = field_said(text, language, seen.controls)
            if said is not None:
                slots: dict[str, SlotValue] = {FIELD_SLOT: said.field, VALUE_SLOT: said.value}
                return Match(fill, slots, language.value, Layer.FORM)
        return None

    def _match(self, text: str, session: Session) -> Match | Choice | Failure | None:
        found = self._sent(self._unless_unfocused(self.matcher.match(text), session), text, session)
        if found is not None or not text.strip():
            return found
        seen = self._seen(session)
        formed = self._form_field(text, session, seen)
        if formed is not None:
            return formed
        if self.slot is None:
            return found
        self._thinking(Working.SLOT)
        asked = self.slot.ask(text, None if seen is None else window_fields(seen))
        if isinstance(asked, Failure):
            return Failure(f"slot LLM: {asked}")
        return asked

    def _thinking(self, working: Working) -> None:
        if self.progress is not None:
            self.progress.thinking(working)

    def _label(self, response: Choose, execution: Execution | None, now: datetime) -> None:
        """Log the pick as a labelled example (D-019), whatever came of the action."""
        choosing = response.choosing
        chosen = _chosen(choosing, response.heard)
        if chosen is None:
            return
        outcome = history_entry(choosing.text, execution, at=now).outcome
        text = choosing.text
        for option in choosing.choice.options:
            text, _ = kept_private(text, option.slots, option.intent.private_slots)
        _, slots = kept_private(text, chosen.slots, chosen.intent.private_slots)
        entry = HistoryEntry(
            at=choosing.at,
            text=text,
            outcome=outcome,
            intent_id=chosen.intent.id,
            language=_language(chosen),
            slots=slots,
            meta=_meta_kind(chosen),
            layer=chosen.layer,
        )
        rejected = choosing.choice.other(chosen).intent.id
        self.picks.append(Pick(at=now, chosen=entry, rejected=rejected))

    def _log_offers(  # noqa: PLR0913 - what was open, heard and done, and where it goes
        self,
        open_: tuple[OfferSet | None, Listing | None],
        found: Match | Choice | None,
        execution: Execution | None,
        session: Session,
        *,
        now: datetime,
        problems: list[str],
    ) -> Session:
        """Log the action taken on an item of a listing, if one was, and the listing and
        offers made (D-194, D-201); a write that fails joins `problems` and the action
        stands. The offers end once an action is taken, unless it made offers of its
        own."""
        offers, listing = open_
        via = Via.BUTTON if self.button else Via.VOICE
        taken = _taken(offers, listing, found, execution, at=now, via=via)
        log = self.offer_log
        if log is None:
            return session
        if taken is not None:
            try:
                log.taken(taken)
            except OSError as error:
                problems.append(f"offer taken not recorded: {_reason(error)}")
            if offers is not None and session.offers == offers:
                session = session.offered(None)
        made = execution.listing if isinstance(execution, Answered) else None
        if isinstance(execution, Answered) and (
            execution.offers is not None or (made is not None and acts(made))
        ):
            try:
                if made is not None:
                    log.offered(listing_made(made, execution.offers))
                elif execution.offers is not None:
                    log.offered(offers_made(execution.offers))
            except OSError as error:
                problems.append(f"offers not recorded: {_reason(error)}")
        return session

    def _relist(
        self, execution: Execution | None, session: Session, now: datetime, before: Session
    ) -> tuple[Session, Listing | None]:
        """The open listing after `execution` (D-201): renewed by a pick of one of its
        items, an action on one, or its showing in the panel. The last listing, if of
        to-dos, is listed again, under a new id, once a to-do is added, done or put off,
        or that is undone (`before` holds what "deshaz" took back), even with none left,
        and when the panel shows it changed since; an item of another kind is marked in
        place, as it is, under the same id, since listing it again would ask its plugin.
        Also the listing a UI is sent again, if it changed."""
        if not isinstance(execution, Ran | Handled | Answered):
            return session, None
        listing = self._numbers_of(session, now)
        if _changed_todos(execution, before):
            relisted = self._todos_changed(session, renew=isinstance(listing, Listing))
            if relisted is not None:
                return relisted, relisted.listing
        if not isinstance(listing, Listing):
            return session, None
        return self._renewed(execution, session, listing, now)

    def _renewed(
        self, execution: Ran | Handled | Answered, session: Session, listing: Listing, now: datetime
    ) -> tuple[Session, Listing | None]:
        """The open `listing` after `execution`, which changed no to-do: shown in the
        panel, as it is now; or renewed by a pick, or marked in place by an action on
        one of its items."""
        kind = _meta_kind(execution.match)
        renewed = session.remarked(listing.renewed(now))
        if kind is MetaKind.LIST_PANEL:
            again = execution.listed if isinstance(execution, Handled) else None
            if again is None:
                return renewed, None
            session = session.listed(again)
            return session, session.listing
        item = execution.on
        n = None if item is None else listing.number_of(item)
        if item is None or n is None:
            return session, None
        role = execution.match.intent.role
        if kind is MetaKind.CHOOSE_OPTION or role is None:
            return renewed, None
        marked = listing.marked(n, role, now)
        return session.remarked(marked), marked

    def _todos_changed(self, session: Session, *, renew: bool) -> Session | None:
        """The session with its last listing, if of to-dos, listed again as the to-dos
        are now; None when it is not, or they cannot be read. Past its window too: a
        panel left open shows the last listing whatever its age, and would keep stale
        rows whose presses fail. Its window is renewed only when the utterance could
        reach it (`renew`: within its window, or a button naming it): past it, the
        listing keeps its age, so words never reach numbers a panel alone was shown."""
        last = session.listing
        if last is None or not self._lists_todos(last):
            return None
        again = self._todos_again(last)
        if again is None:
            return None
        if not renew:
            again = replace(again, seen=last.seen)
        return session.listed(again)

    def _lists_todos(self, listing: Listing) -> bool:
        of_todos = self._meta_intent(MetaKind.TODO_LIST)
        return of_todos is not None and listing.listing == of_todos.id

    def _todos_again(self, listing: Listing) -> Listing | None:
        """The open to-dos numbered again as `listing` numbered them, emptied when none
        is left; None when they cannot be read."""
        if self.todos is None:
            return None
        pending = self.todos.pending()
        if isinstance(pending, Failure):
            return None
        now = self.clock.now().astimezone()
        items = tuple(todo.item(now) for todo in listed(pending))
        if not items:
            return listing.emptied(self.clock.now())
        return self._numbered(
            listing.listing,
            items,
            listing.language,
            listing.trust,
            now=self.clock.now(),
            needs_by=listing.needs_by,
            taken=self._taken_counts(),
        )

    def todos_listed(self, language: Language, session: Session) -> ToDosListed | Failure:
        """The open to-dos numbered as `todo_list` numbers them, for the app's pages
        (D-214), nothing said or recorded. Kept as the session's last listing, so a
        button naming it acts on it, but out of reach of words, which reach only a
        listing they just heard: a to-do listing already last is listed again only when
        it changed, keeping its age; another listing still open to the voice is left in
        place, and the to-dos come back unkept (id 0)."""
        fresh = self._open_todos(language)
        if isinstance(fresh, Failure):
            return fresh
        now = fresh.made
        last = session.listing
        if last is not None and self._lists_todos(last):
            if last.language is language and last.lists_alike(fresh):
                return ToDosListed(last, session)
            return _kept_listing(session, replace(fresh, seen=last.seen))
        if last is not None and last.current(now):
            return ToDosListed(fresh, session)
        return _kept_listing(session, replace(fresh, seen=now - LISTING_WINDOW))

    def _open_todos(self, language: Language) -> Listing | Failure:
        """The open to-dos numbered as `todo_list` numbers them, made now; with none,
        an empty listing of to-dos."""
        todos = self.todos
        if todos is None:
            return Failure("no to-dos are kept here")
        of_todos = self._meta_intent(MetaKind.TODO_LIST)
        if of_todos is None:
            return Failure("no intent lists to-dos here")
        pending = todos.pending()
        if isinstance(pending, Failure):
            return pending
        now = self.clock.now()
        items = tuple(todo.item(now.astimezone()) for todo in listed(pending))
        found = self._numbered(
            of_todos.id, items, language, None, now=now, taken=self._taken_counts()
        )
        return found or Listing(
            listing=of_todos.id, items=(), count=0, language=language, made=now, seen=now
        )

    def timer_cancel_phrases(self, language: Language) -> dict[Which, str]:
        """What a button says to cancel the newest timer and every one (D-214):
        `timer_cancel`'s first template with each choice, as a voice would say it."""
        cancel = self._meta_intent(MetaKind.TIMER_CANCEL)
        if cancel is None:
            return {}
        phrases: dict[Which, str] = {}
        for which in Which:
            said = said_as(Match(cancel, {WHICH_SLOT: which.value}, language.value))
            if said is not None:
                phrases[which] = said
        return phrases

    def add_typed(
        self, title: str, language: Language | None, session: Session, shown: int | None = None
    ) -> Typed | Failure:
        """A to-do typed in the list panel (D-201). Typed text is never matched, so
        nothing it says is run: `todo_add`'s title slot checks it as it checks what was
        said, and it is kept verbatim, but for a date that ends it ("pagar la luz el
        15"), which is its due time when `todo_add` takes one and it is a time to come
        (D-205); else the to-do is undated. Its language is `language`, else the
        listing's: the one `shown` names while it is the last, the open one when none is
        named. That listing, if of to-dos, is listed again with it."""
        todos = self.todos
        if todos is None:
            return Failure("no to-dos are kept here")
        adding = self._meta_intent(MetaKind.TODO_ADD)
        slot = None if adding is None else adding.slots.get(TODO_TITLE_SLOT)
        if not isinstance(slot, TextSlot):
            return Failure("no intent adds a to-do here")
        now = self.clock.now()
        try:
            typed = slot.coerce(title)
            typed, due, repeat = _typed_due(typed, adding, now.astimezone())
            kept = todo_title(typed)
        except (SlotValueError, ToDoError) as error:
            return Failure(str(error))
        found = replace(self, shown=shown)._numbers_of(session, now)
        listing = found if isinstance(found, Listing) else None
        if language is None:
            language = Language.ES if listing is None else listing.language
        added = todos.add(kept, language, due, repeat=repeat)
        if isinstance(added, Failure):
            return added
        session = session.typed_in(added, self.clock.now())
        again = self._typed_listing_again(listing)
        if again is None:
            return Typed(added, session)
        session = session.listed(again)
        return Typed(added, session, session.listing)

    def undo_typed(
        self, todo_id: int, session: Session, shown: int | None = None
    ) -> Untyped | Failure:
        """Take back the to-do last typed in the list panel (D-201), by its id, within
        its window and only while it is as it was added: open, due as typed, never put off.
        Not "deshaz"'s: a to-do typed was never heard, so the session's undo stays the
        last thing said. The listing `shown` names, or the open one, is listed again."""
        now = self.clock.now()
        refused = self._forget_typed(todo_id, session, now)
        if refused is not None:
            return refused
        session = session.untyped()
        found = replace(self, shown=shown)._numbers_of(session, now)
        again = self._typed_listing_again(found if isinstance(found, Listing) else None)
        if again is None:
            return Untyped(todo_id, session)
        session = session.listed(again)
        return Untyped(todo_id, session, session.listing)

    def _forget_typed(self, todo_id: int, session: Session, now: datetime) -> Failure | None:
        todos = self.todos
        if todos is None:
            return Failure("no to-dos are kept here")
        typed = session.typed
        if typed is None or typed.todo != todo_id or typed.expired(now):
            return Failure(f"to-do {todo_id} is not the one just typed, or it is too late to undo")
        before = todos.get(todo_id)
        if isinstance(before, Failure):
            return before
        if before is None or not before.open or before.due != typed.due or before.postponed:
            return Failure(f"to-do {todo_id} has changed since")
        removed = todos.remove(todo_id)
        if isinstance(removed, Failure):
            return removed
        return None if removed else Failure(f"to-do {todo_id} has changed since")

    def _typed_listing_again(self, listing: Listing | None) -> Listing | None:
        if listing is None or not self._lists_todos(listing):
            return None
        return self._todos_again(listing)

    def confirm(self, session: Session) -> tuple[Execution | None, Session]:
        """Run the pending match without an utterance (a PTT tap, an IPC `confirm`).

        Not recorded in the history, which holds utterances; None when nothing is pending,
        an open choice included: a tap cannot say which option. A click is recorded
        (`confirm_held`, D-212).
        """
        settled = self.confirm_held(session)
        return settled.execution, settled.session

    def cancel(self, session: Session) -> tuple[Dropped | None, Session]:
        """Drop the open question without an utterance (Esc, an IPC `cancel`)."""
        question = session.question
        if question is None:
            return None, session
        return Dropped(question, self._dropped_toast(_CANCELLED, question)), session.settled()

    def expire(self, session: Session) -> tuple[Dropped | None, Session]:
        """Drop the open question if its deadline has passed, and say so."""
        session, question = session.expire(self.clock.now())
        if question is None:
            return None, session
        words = _EXPIRED if isinstance(question, Pending) else _UNCHOSEN
        return Dropped(question, self._dropped_toast(words, question)), session

    def _entered(self, entry: HistoryEntry) -> HistoryEntry:
        if self.clicked:
            return replace(entry, via=Entered.CLICK)
        return replace(entry, via=Entered.TYPED) if self.typed else entry

    def confirm_held(
        self, session: Session, held_id: str | None = None, *, click: bool = False
    ) -> Settled:
        """A `confirm` request (D-212): without `held_id`, the red match held, as
        `confirm` always did; with it, only the item of that id, Orfeo's held match or
        a voice session's tool call, asked or queued. A `click` confirms only once
        `CLICK_GRACE` has passed since the item was held, and is recorded as «confirmo»
        said is, marked `click`, so "otra vez" and the history treat both alike. The
        item stays held when it is refused."""
        now = self.clock.now()
        session, _ = session.expire(now)
        if held_id is None:
            target = None if session.pending is None else HeldQuestion(session.pending)
            if target is None:
                return Settled(session)
        else:
            target = find(held(session, self._signed_out(), now), held_id)
            if target is None:
                return Settled(session, refused=Unanswered.GONE)
        refused = confirmable(target, now, click=click)
        execution: Execution
        match target:
            case HeldQuestion(question=Pending() as pending) if refused is None:
                language = Language(pending.match.language)
                heard = self._clicked_confirm(language) if click else None
                execution = self._confirmed(pending, heard, session)
                after = self._after(session.settled(), execution)
            case HeldCall(approving=approving) if refused is None:
                language = self._call_language(session, approving)
                heard = self._clicked_confirm(language) if click else None
                execution, after = self._rule_held(session, approving, heard, allowed=True)
            case _:
                return Settled(session, refused=refused)
        decided = (
            target.id,
            Ruling(Decision.CONFIRMED, DecidedVia.CLICK if click else DecidedVia.REQUEST),
        )
        if not click:
            return Settled(after, execution, ruled=decided)
        unrecorded = self._record_click(execution, heard, language, now)
        return Settled(after, execution, unrecorded=unrecorded, ruled=decided)

    def cancel_held(self, session: Session, held_id: str, *, click: bool = False) -> Settled:
        """A `cancel` request naming an item (D-212): Orfeo's open question dropped, or a
        voice session's tool call denied, asked or queued; nothing else changes. `click`
        only says how it was decided (D-216): cancelling needs no grace."""
        now = self.clock.now()
        target = find(held(session, self._signed_out(), now), held_id)
        decided = (
            held_id,
            Ruling(Decision.DENIED, DecidedVia.CLICK if click else DecidedVia.REQUEST),
        )
        match target:
            case None:
                return Settled(session, refused=Unanswered.GONE)
            case HeldQuestion():
                dropped, after = self.cancel(session)
                return Settled(after, dropped=dropped, ruled=decided)
            case HeldCall(approving=approving):
                denied, after = self._rule_held(session, approving, None, allowed=False)
                return Settled(after, denied, ruled=decided)
            case _:
                return Settled(session, refused=Unanswered.SIGN_IN)

    # --- an option by click (D-216) --------------------------------------------------

    def option_refused(
        self, session: Session, held_id: str, option: int
    ) -> Unanswered | Unpicked | None:
        """Why a click on `option` of the item `held_id` must do nothing, or None."""
        now = self.clock.now()
        session, _ = session.expire(now)
        target = find(held(session, self._signed_out(), now), held_id)
        if target is None:
            return Unanswered.GONE
        asked = isinstance(target, HeldCall) and target.approving is session.approving
        return answerable(target, option, now, asked=asked)

    def answer_held(
        self, session: Session, held_id: str, option: int
    ) -> Report | Unanswered | Unpicked:
        """A click on `option` of a choice or of the agent's question asked (D-216):
        heard as its number said is, in the item's language, so the pick is labelled
        and recorded as the word would be, marked `click`."""
        refused = self.option_refused(session, held_id, option)
        if refused is not None:
            return refused
        now = self.clock.now()
        target = find(held(session.expire(now)[0], self._signed_out(), now), held_id)
        match target:
            case HeldCall(approving=approving):
                language = self._call_language(session, approving)
            case HeldQuestion(question=Choosing(choice=choice)):
                language = Language(choice.options[0].language)
            case HeldQuestion(question=Selecting(match=asked_for)):
                language = _language(asked_for)
            case _:
                return Unanswered.GONE
        choose = self._meta_intent(MetaKind.CHOOSE_OPTION)
        if choose is None:
            return Unpicked.NO_OPTIONS
        heard = Match(intent=choose, slots={OPTION_SLOT: str(option)}, language=language.value)
        text = said_as(heard) or str(option)
        return replace(self, clicked=True)._hear(heard, text, session)

    def _signed_out(self) -> tuple[str, ...]:
        return () if self.mcp is None else tuple(self.mcp.signed_out())

    def _call_language(self, session: Session, approving: Approving) -> Language:
        running = session.of(approving.conversation.id)
        return Language.ES if running is None else running.language

    def _rule_held(
        self, session: Session, approving: Approving, heard: Match | None, *, allowed: bool
    ) -> tuple[Ruled, Session]:
        """Allow or deny a held tool call by its id, asked or only queued: toasted in its
        session's language; the next asked, and toasted, only if it was the one asked."""
        language = self._call_language(session, approving)
        words = (_ALLOWED if allowed else _DENIED)[language]
        toast = self.notifier.notify("Orfeo", f"{words} {_tool_text(approving.request)}")
        was_asked = session.approving is approving
        after = session.abandoned(approving.call, self.clock.now(), self.approve_window)
        next_toast = self.asking(after) if was_asked else None
        ruled = Ruled(approving, allowed, heard, toast, next_toast=next_toast)
        return ruled, after

    def _clicked_confirm(self, language: Language) -> Match | None:
        """The «confirmo» a click stands for (D-212), in the held item's language."""
        intent = next((i for i in self.catalog if i.action == Meta(MetaKind.CONFIRM)), None)
        return None if intent is None else Match(intent=intent, slots={}, language=language)

    def _record_click(
        self, execution: Execution, heard: Match | None, language: Language, now: datetime
    ) -> Failure | None:
        """A click's entry, as «confirmo» said would have written it, marked `click`: its
        text the intent's first phrase in the held item's language."""
        sheet = cheat_sheet(self.catalog, language)
        said = None if heard is None else heard.intent.id
        text = next((e.phrases[0] for e in sheet if e.intent_id == said), "")
        entry = replace(history_entry(text, execution, at=now), via=Entered.CLICK)
        try:
            self.history.append(entry)
        except OSError as error:
            return Failure(f"click not recorded: {_reason(error)}")
        return None

    def _turn(
        self, response: Response, found: Match | Choice | None, session: Session, text: str
    ) -> tuple[Execution | None, Session]:
        # What a held red match was interrupted by: a choice by its first reading.
        heard = found.options[0] if isinstance(found, Choice) else found
        execution: Execution | None
        match response:
            case Proceed(match=found):
                execution = self._proceed(found, text, session)
            case Confirm(pending=pending):
                execution = self._confirmed(pending, heard, session)
            case Deny(pending=pending) if heard is not None:
                toast = self._dropped_toast(_CANCELLED, pending)
                execution = Handled(heard, f"cancelled {pending.match.intent.id}", toast)
            case Deny(pending=pending) | Interrupt(pending=pending):
                execution = Cancelled(pending, heard, self._dropped_toast(_CANCELLED, pending))
            case Choose(choosing=choosing, heard=said):
                execution = self._chose(choosing, said, session)
            case Selected() as selected:
                execution = self._selected(selected, session)
            case Withdraw(choosing=choosing, heard=said):
                toast = self._dropped_toast(_CANCELLED, choosing)
                execution = Handled(said, "cancelled the choice", toast)
            case Approve(approving=approving, heard=said):
                execution = self._ruled(approving, said, allowed=True)
            case Reject(approving=approving, heard=said) if approving.asking is not None:
                execution = self._unpicked(approving, said, text)
            case Reject(approving=approving, heard=said):
                execution = self._ruled(approving, said, allowed=False)
            case Picked(approving=approving, heard=said, label=label):
                execution = self._picked(session, approving, said, label)
        after = self._after(session, execution)
        if isinstance(execution, Ruled) and execution.further is None:
            execution = replace(execution, next_toast=self.asking(after))
        return execution, after

    def _picked(self, session: Session, approving: Approving, heard: Match, label: str) -> Ruled:
        """An option picked: the call is allowed with every answer once the last question
        has one, else held for the next (D-168)."""
        now = self.clock.now()
        held = session.picked(approving, label, now, self.approve_window).approving
        if held is None or held.asking is not None:
            return Ruled(approving, allowed=False, match=heard, further=held)
        return self._ruled(held, heard, allowed=True)

    def _unpicked(self, approving: Approving, heard: Match | None, text: str) -> Ruled:
        """No option named: the agent's question is denied, and the agent told what was
        said instead, which it may take as the answer (D-168)."""
        ruled = self._ruled(approving, heard, allowed=False)
        said = " ".join(command_text(text).split())
        reason = (
            f'The user picked no option by voice. They said instead: "{said}"'
            if said
            else "The user picked no option by voice."
        )
        return replace(ruled, reason=reason)

    def _ruled(self, approving: Approving, heard: Match | None, *, allowed: bool) -> Ruled:
        language = Language(heard.language) if heard is not None else Language.ES
        words = (_ALLOWED if allowed else _DENIED)[language]
        toast = self.notifier.notify("Orfeo", f"{words} {_tool_text(approving.request)}")
        return Ruled(approving, allowed, heard, toast)

    def _proceed(  # noqa: PLR0911 - one return per way an utterance is carried out
        self, found: Match | Choice | None, text: str, session: Session
    ) -> Execution | None:
        if self.address is not None and not self.spoken_to_orfeo:
            named_ = self._named_turn(self.address, text, session)
            if named_ is not None:
                return named_
        conversing = session.conversing
        if conversing is not None and not self.spoken_to_orfeo and _for_agent(found, text):
            return self._turned(conversing, text, found)
        if found is None:
            return None
        if isinstance(found, Choice):
            return Offered(found, text, self._offer_toast(found))
        if (focused := self._from_focus(found, text, session)) is not None:
            return focused
        planned = _plan(found, can_ask=self.confirms)
        if isinstance(planned, Run) and found.intent.this_window:
            return self._on_target(found, planned)
        return self._carry_out(found, planned, session, text)

    def _from_focus(self, found: Match, text: str, session: Session) -> Execution | None:
        """An intent whose one ref slot was left unsaid, "léeme ese correo", acts on the
        focus item (D-193): under its own risk, the item said back first, its trust the
        farthest of the match's and the listing's. None when the slot was said, or the
        intent has no such slot; a failure saying why when no item of its kind is in
        focus."""
        ref = ref_slot(found.intent)
        if ref is None or ref.name in found.slots:
            return None
        focused = session.in_focus(self.clock.now())
        if focused is None:
            minutes = f"{FOCUS_ITEM_WINDOW.total_seconds() / 60:g}"
            return Failed(
                found,
                None,
                Failure(
                    f"{found.intent.id} acts on the {bare(ref.kind)} last read or picked,"
                    + f" and none was in the last {minutes} minutes"
                ),
            )
        item = focused.item
        linked = self._linked(item, ref.kind)
        if isinstance(linked, Failure):
            return Failed(found, None, linked)
        item = item if linked is None else linked
        return self._on_item(found, ref, replace(focused, item=item), session, text)

    def _on_item(
        self, found: Match, ref: RefSlot, held: FocusItem, session: Session, text: str
    ) -> Execution:
        """`found` carried out on the item `held`, reached through the focus item: its
        `ref` slot filled with it, under its own risk, the item said back first."""
        item = held.item
        filled = fill_ref(found.intent, item)
        if isinstance(filled, str):
            return Failed(found, None, Failure(filled))
        match_ = replace(
            found, slots={**found.slots, **filled}, trust=farthest(found.trust, held.trust)
        )
        planned = _plan(match_, can_ask=self.confirms)
        match planned:
            case Ask(argv=argv):
                picked = picked_text(match_, (ref.name,), (item,))
                return self._asked(match_, argv, said_back=(None, picked), text=text, items=(item,))
            case Run() | Resolve() | Handle() | Call():
                # A green action is toasted too: the toast is where its item is said back.
                planned = replace(planned, toast=True)
            case _:
                pass
        saying = replace(self, notifier=_SaidBack(self.notifier, item))
        done = saying._carry_out(match_, planned, session, text, picked=item)
        if isinstance(done, Answered):
            done = replace(
                done,
                answer=said_back(done.answer, item),
                spoken=None if done.spoken is None else said_back(done.spoken, item),
                trust=farthest(done.trust, match_.trust),
            )
        return _acted_on(done, item, VIA_FOCUS)

    def _linked(self, item: Item, kind: str) -> Item | Failure | None:
        """The item a to-do in focus was kept from, for an intent acting on its `kind`:
        "léeme ese correo" on a to-do kept from a mail (D-200), named by the to-do's
        title and found by the app's id kept as its hint. None when `item` is no to-do
        kept from an item of `kind`."""
        if (
            item.kind != TODO_ITEM_KIND
            or kind == TODO_ITEM_KIND
            or self.todos is None
            or not item.id.isascii()
            or not item.id.isdigit()
        ):
            return None
        todo = self.todos.get(int(item.id))
        if isinstance(todo, Failure):
            return todo
        link = None if todo is None else todo.link
        if todo is None or link is None or qualified(link.kind, link.app) != kind:
            return None
        if not link.hint:
            # Finding it by its Message-ID alone, through the app's search, is deferred.
            return Failure(f"to-do {todo.id} keeps no {link.app} id for its {bare(kind)}")
        return Item(link.hint, todo.title, kind)

    def _on_target(self, match_: Match, planned: Run) -> Ran | Failed:
        """Run on the window focused as the utterance began (D-166): focus it again
        first if the focus has moved, or fail if it has closed; a focus that cannot be
        read leaves the run as it would be without a target."""
        refocus = self._refocus(match_)
        if isinstance(refocus, Failed):
            return refocus
        return self._perform(match_, *refocus, planned.argv, toast=planned.toast)

    def _refocus(self, match_: Match) -> tuple[tuple[str, ...], ...] | Failed:
        target = self.target
        if target is None or self.focus is None or self.windows is None:
            return ()
        focused = self.focus.focused()
        if isinstance(focused, Failure) or (
            focused is not None and focused.address == target.address
        ):
            return ()
        windows = self.windows.windows()
        if isinstance(windows, Failure):
            failure = Failure(f"cannot tell the window you spoke over: {windows}")
            return Failed(match_, None, failure)
        if not any(window.address == target.address for window in windows):
            return Failed(match_, None, Failure("the window you spoke over is closed"))
        return (window_focus_argv(target),)

    def _chose(self, choosing: Choosing, said: Match, session: Session) -> Execution:
        """Carry out the option `said` names, as if it had been heard alone: a red one
        still waits for "confirmo"."""
        chosen = _chosen(choosing, said)
        if chosen is None:
            return Failed(said, None, Failure("no option 1 or 2 was named"))
        planned = _plan(chosen, can_ask=self.confirms)
        done = self._carry_out(chosen, planned, session, choosing.text)
        return _carried(done, said)

    def _after(self, session: Session, execution: Execution | None) -> Session:  # noqa: PLR0911, PLR0912 - one return per kind of execution
        """The session an execution leaves: a new question, or a new action to undo."""
        if execution is None:
            return session
        session = self._held_kept(self._refocused(session, execution), execution)
        session = self._formed(session, execution)
        session = self._offered(session, execution)
        if _undid(execution):
            return session.undone()
        match execution:
            case Acted(steps=steps, selecting=Selecting() as selecting):
                return reduce(self._after, steps, session).select(selecting)
            case Acted(steps=steps, held=held, course=course):
                session = reduce(self._after, steps, session)
                if held is None or course is None:
                    return session
                return session.ask(
                    held.match,
                    self.clock.now(),
                    self.confirm_window,
                    steps=held.steps,
                    summary=held.summary,
                    plan=course,
                    looked=held.looked,
                    picked=held.picked,
                    pressing=held.pressing,
                    opens=held.opens,
                )
            case Handled(steps=(_, *_) as steps) | Failed(steps=(_, *_) as steps):
                return reduce(Session.ran, steps, session)
            case Ruled(further=Approving() as further):
                return replace(session, approvals=(further, *session.approvals[1:]))
            case Ruled():
                return session.ruled(self.clock.now(), self.approve_window)
            case Handled(
                match=heard, joined=Conversation() as joined, language=language, said=said
            ):
                session = session.converse(joined, language or _language(heard))
                return session if said is None else session.unheard(joined.id, None)
            case Handled(left=True):
                return session.left()
            case Handled(closed=Conversation() as closed):
                return session.closed(closed.id, self.clock.now(), self.approve_window)
            case Handled(interrupted=Conversation() as interrupted):
                return session.working(interrupted.id, busy=False)
            case Handled(match=heard, timer=int() as timer):
                return session.timed(heard, timer)
            case Handled(
                match=heard,
                kept=Added()
                | Completed()
                | Postponed()
                | Advanced()
                | Stopped()
                | Noted()
                | Reverse()
                | Refill() as kept,
            ):
                return session.keep(heard, kept)
            case Handled(match=heard, rewrote=True):
                return session.rewritten(heard)
            case Asked(
                match=held,
                steps=steps,
                summary=summary,
                looked=looked,
                picked=picked,
                text=text,
                pressing=pressing,
                opens=opens,
            ):
                return session.ask(
                    held,
                    self.clock.now(),
                    self.confirm_window,
                    steps=steps,
                    summary=summary,
                    looked=looked,
                    picked=picked,
                    text=text,
                    pressing=pressing,
                    opens=opens,
                )
            case Turned(conversation=conversation, text=text, failure=failure) if session.of(
                conversation.id
            ):
                if failure is None:
                    session = session.working(conversation.id)
                spoken = spoken_language(text)
                return session if spoken is None else session.heard_in(spoken, conversation.id)
            case Offered(choice=choice, text=text):
                return session.offer(choice, text, self.clock.now(), self.choice_window)
            case Ran(match=done):
                return session.ran(done)
            case Answered(match=heard) as answered if _meta_kind(heard) is MetaKind.SESSION_SAID:
                return self._heard_said(self._shown(session, answered), heard)
            case Answered(offers=offers, listing=listing) as answered:
                # A newer answer replaces what was shown, and its offers the last (D-194);
                # a newer listing the last, which an answer without one leaves (D-201).
                session = self._shown(session, answered).offered(offers)
                return session if listing is None else session.listed(listing)
            case Handled(match=heard) if _meta_kind(heard) is MetaKind.ANSWER_SOURCES:
                web = session.web
                if web is None:
                    return session
                return session.opened(replace(web, at=self.clock.now()))
            case _:
                return session

    def _refocused(self, session: Session, execution: Execution) -> Session:
        """The focus item an execution leaves (D-193): the one item a listing listed, or
        the item it acted on, renewed; none after a pick of several. A failure, or a
        listing of several, leaves it."""
        match execution:
            case Answered(items=(item,), private=False) | Answered(on=Item() as item):
                trust = farthest(execution.trust, execution.match.trust)
            case Ran(on=Item() as item) | Handled(on=Item() as item):
                trust = execution.match.trust
            case Ran(match=done) | Handled(match=done) | Answered(match=done) if _batch(done):
                return session.focused_on(None)
            case _:
                return session
        if not is_qualified(item.kind):
            return session
        return session.focused_on(FocusItem(item, self.clock.now(), trust))

    def _held_kept(self, session: Session, execution: Execution) -> Session:
        """Keep an action on a held item that the history records under the utterance
        that carried it out, "¿y qué dice ese?" through a tool, "hecho", a "sí": that
        entry keeps no item, so "otra vez" finds the item here (D-203)."""
        if (
            isinstance(execution, Ran | Handled | Answered)
            and execution.on is not None
            and execution.reached is not None
            and execution.via is not None
        ):
            return session.acted_held(HeldAction(execution.match, self.clock.now()))
        return session

    def _shown(self, session: Session, answered: Answered) -> Session:
        """Keep an answer for "cuéntame más", an agent's only (D-094), for "léela en voz
        alta", any but one that must not be said (D-145), and a web answer for "muestra
        las fuentes" (D-147)."""
        if answered.exchange is not None:
            session = session.answered(answered.exchange)
        elif _meta_kind(answered.match) is MetaKind.ASK_SCREEN:
            session = session.answered(None)
        if answered.private:
            return session.showed(None)
        language = _language(answered.match)
        shown = Shown(answered.answer, language, self.clock.now(), long=answered.long)
        if _meta_kind(answered.match) is MetaKind.ASK_WEB or answered.sources:
            # What the panel shows of it, should "muestra las fuentes" open it (D-147): a
            # web answer, or a plugin's reply with sources (D-154).
            shown = replace(
                shown,
                question=answered.question,
                sources=answered.sources,
                trust=answered.trust,
                intent=answered.match.intent.id,
            )
            session = session.cited(shown)
        return session.showed(shown)

    def _confirmed(self, pending: Pending, heard: Match | None, session: Session) -> Execution:
        if pending.plan is not None and pending.plan.waiting is not None:
            return self._look_on(pending.plan, pending.plan.waiting, heard, session)
        if pending.plan is not None and _in_page(pending, pending.plan):
            return self._touch_on(pending, pending.plan, heard, session)
        item = self._held_pick(pending, session)
        done: Execution
        if pending.steps:
            # What the question stated runs, not what the handler would resolve to now.
            done = self._perform(pending.match, *pending.steps, toast=True, opens=pending.opens)
        elif pending.pressing is not None:
            done = self._press(pending.match, pending.pressing, toast=True)
        else:
            done = self._carry_out(
                pending.match,
                _plan(pending.match, confirmed=True),
                session,
                pending.text,
                in_plan=pending.plan is not None,
                picked=item,
            )
        if pending.plan is not None:
            done = done if item is None else _acted_on(done, item)
            said_back = (pending.looked is not None, pending.picked is not None)
            return self._resume(
                pending.plan, pending.match, done, heard, session, said_back=said_back
            )
        if item is not None:
            # Held from the focus item, its pick said back in the question (D-193).
            done = _acted_on(done, item, VIA_FOCUS)
        return _carried(done, heard)

    def _held_pick(self, pending: Pending, session: Session) -> Item | None:
        """The item a held step picked: from its plan's results, else the focus item or
        one the open listing numbers."""
        if pending.picked is None:
            return None
        if pending.plan is not None:
            return acted_on(pending.match, pending.plan.items)
        ref = ref_slot(pending.match.intent)
        item_id = None if ref is None else pending.match.slots.get(ref.name)
        if ref is None or not isinstance(item_id, str):
            return None
        held = session.holding(ref.kind, item_id, self.clock.now())
        return None if held is None else held.item

    def _carry_out(  # noqa: PLR0913 - the step, its plan, and where it is carried out
        self,
        match_: Match,
        planned: Plan | Failed,
        session: Session,
        text: str | None = None,
        *,
        opened: tuple[str, ...] = (),
        in_plan: bool = False,
        picked: Item | None = None,
        window: int | None = None,
    ) -> Execution:
        """`text` is the utterance `match_` was heard in, which `ask` answers; a held
        match has none, and a meta ask_general is never red, so it is never held.
        `opened` names the apps a plan's earlier steps opened (D-133); `in_plan`, that
        it is a plan's step, whose model reads a tool's result itself (D-181); `picked`,
        the item its ref slot names, as it was listed; `window`, the process whose window
        a plan read, which alone it may type into (D-249)."""
        match planned:
            case Failed():
                return planned
            case Handle(kind=kind, toast=toast):
                done = self._meta(match_, kind, session, text)
                # A change to the to-dos or notes was toasted in its own words.
                if toast and isinstance(done, Ran | Handled) and not _kept(done):
                    failure = self._toast(match_)
                    done = replace(done, toast_failure=done.toast_failure or failure)
                return done
            case Call(binding=McpBinding(result=ResultMap(todo=TodoMap() as keeps))):
                return self._kept_todo(match_, keeps, picked)
            case Call(binding=binding, toast=toast):
                return self._call(match_, binding, text, toast=toast, in_plan=in_plan)
            case _:
                return self._act(match_, planned, text, opened, in_plan=in_plan, window=window)

    def _call(  # noqa: PLR0911 - one return per way a tool's result is told
        self,
        match_: Match,
        binding: McpBinding,
        text: str | None,
        *,
        toast: bool,
        in_plan: bool = False,
    ) -> Execution:
        """Call an MCP tool (D-181) and tell what came of it: the reply its manifest
        words, with the items it lists; an answer the agent layer gives from it
        (`answer: model`), or in a plan its text, for the planner to read itself; or,
        with neither, that it was called. A failure is short and names the tool."""
        if self.mcp is None:
            return Failed(match_, None, Failure(f"mcp {binding.tool}: no MCP client"))
        called = self.mcp.call(match_, now=self.clock.now().astimezone())
        if isinstance(called, Failure):
            return Failed(match_, None, called)
        read, result = called.read, binding.result
        question = _question(text)
        data = cut(read.text, LOOK_LIMIT)
        sources = _tool_sources(called, data, answer=result.answer) if result.external else ()
        said = read.said
        # A listing that came back empty says the manifest's `empty`: nothing to ask about.
        # Read aloud (D-189), the result is the answer: said as any reply, no model.
        if result.answer and not result.aloud and not in_plan and (said is None or read.items):
            return self._from_result(match_, question or match_.intent.id, called, result)
        if result.answer and in_plan:
            # The planner is the agent layer: it reads the result itself, as a look's.
            return Answered(
                match_,
                question,
                said or "",
                trust=called.trust,
                items=read.items,
                tool=called.target,
                data=data,
                read=sources,
            )
        if called.undo is not None:
            return self._changed(match_, called, said, toast=toast)
        if said is None:
            toasted = self._toast(match_) if toast else None
            return Handled(match_, f"called {called.target}", toasted)
        items, needs_by = read.items, NeedsBy.DATA
        if not in_plan and (needed := self._needs(result, items)) is not None:
            items, needs_by = needed, NeedsBy.READER
            said = needs_reply(result, _language(match_), items) or said
        # Read aloud, the whole text is shown in the panel and its first words said (D-189).
        aloud = result.aloud
        shown = read.text if aloud else said
        offers, listing = (
            (None, None)
            if in_plan
            else self._offering(match_, items, called.trust, needs_by=needs_by)
        )
        body = _with_offers(glance(shown) if aloud else said, offers)
        notified = self.notifier.notify(question or "Orfeo", body)
        return Answered(
            match_,
            question,
            shown,
            notified,
            called.trust,
            long=aloud,
            spoken=said if aloud else None,
            items=items,
            tool=called.target,
            read=sources,
            offers=offers,
            listing=listing,
        )

    def _changed(self, match_: Match, called: Called, said: str | None, *, toast: bool) -> Handled:
        """A tool call that changed something "deshaz" can take back (D-206): told in
        its manifest's words, else as any action is, and its undo kept for "deshaz",
        in memory only. Never an answer: nothing in it is the user's to read further."""
        detail = f"called {called.target}"
        if said is None:
            return Handled(match_, detail, self._toast(match_) if toast else None, kept=called.undo)
        toasted = self.notifier.notify("Orfeo", said) if toast else None
        return Handled(match_, detail, toasted, said=said, kept=called.undo)

    def _kept_todo(self, match_: Match, keeps: TodoMap, picked: Item | None) -> Execution:
        """A to-do kept from the item a tool read (D-200), "recuérdame ese correo
        mañana": titled by the result (a mail's subject), else by the item as it was
        listed, never by a slot; linked by the latest message's Message-ID, with the
        app's id only as a hint, so none is kept without one. Due when said, else
        tomorrow at nine, said back."""
        todos, mcp = self.todos, self.mcp
        if todos is None or mcp is None:
            missing = "no to-dos are kept here" if todos is None else "no MCP client"
            return Failed(match_, None, Failure(missing))
        called = mcp.call(match_, now=self.clock.now().astimezone())
        if isinstance(called, Failure):
            return Failed(match_, None, called)
        read = called.read.todo
        if read is None or read.link is None:
            failure = Failure(f"{called.target}: the result names no message to link to")
            return Failed(match_, None, failure)
        ref = ref_slot(match_.intent)
        hint = None if ref is None else match_.slots.get(ref.name)
        now = self.clock.now().astimezone()
        try:
            title = todo_title(read.title or ("" if picked is None else picked.label))
            link = ToDoLink(
                keeps.kind, called.plugin.name, read.link, hint if isinstance(hint, str) else ""
            )
            due = due_from(match_.slots, now) or tomorrow(now)
        except (ToDoError, DueError) as error:
            return Failed(match_, None, Failure(f"{called.target}: {error}"))
        language = _language(match_)
        added = todos.add(title, language, due, link)
        if isinstance(added, Failure):
            return Failed(match_, None, added)
        said = added_text(added, now, language)
        toast = self.notifier.notify("Orfeo", said)
        detail = f"to-do {added.id} added from {called.target}{_due_detail(added)}"
        return Handled(match_, detail, toast, said=said, kept=Added(added.id))

    def _needs(self, result: ResultMap, items: Sequence[Item]) -> tuple[Item, ...] | None:
        """`items` with the needs the reader reads in them (D-196), glanced at through
        the runnable intent of their plugin that reads one of their kind; None when
        their needs are not the reader's, the reader is off, there is nothing to glance
        through, or none was read, for the listing to be said as it was."""
        mapped = result.items
        if (
            self.reader is None
            or not self.reader.on
            or self.mcp is None
            or not items
            or mapped is None
            or not isinstance(mapped.need, NeedReader)
        ):
            return None
        intent = next((i for i in self.catalog.runnable() if glances(i, mapped.kind)), None)
        if intent is None:
            return None
        glance = self.mcp.glancer(intent)
        if isinstance(glance, Failure):
            return None
        self._thinking(Working.READER)
        read = self.reader.needs(items, glance)
        return read if any(item.need is not None for item in read) else None

    def _from_result(
        self, match_: Match, question: str, called: Called, result: ResultMap
    ) -> Execution:
        """The agent layer's answer to the request from a tool's result, as `ask_web`'s
        from snippets (D-127): neither reaches the history or a log. The model answers
        the manifest's `request` when it words one; `question` is still what is shown."""
        if self.results is None:
            return Failed(match_, None, Failure("no agent model: set [layers.agent]"))
        language = _language(match_)
        data = cut(called.read.text, LOOK_LIMIT)
        sources = _tool_sources(called, data, answer=True) if result.external else ()
        self._thinking(Working.AGENT)
        answer = self.results.from_result(result.request.get(language, question), data, language)
        if isinstance(answer, Failure):
            return Failed(match_, None, answer)
        offers, listing = self._offering(
            match_, called.read.items, farthest(answer.trust, called.trust)
        )
        answered = self._answered(match_, question, answer, offers=offers)
        return replace(
            answered,
            trust=farthest(answered.trust, called.trust),
            items=called.read.items,
            tool=called.target,
            read=sources,
            offers=offers,
            listing=listing,
        )

    def _offering(
        self,
        listing: Match,
        items: Sequence[Item],
        trust: Trust | None,
        *,
        needs_by: NeedsBy = NeedsBy.DATA,
    ) -> tuple[OfferSet | None, Listing | None]:
        """What a listing offers to do next with its items (D-194), if anything, and its
        items numbered with what may act on each (D-201); an offer is taken by the
        phrase of its item's number and verb, so one no phrase takes is not made. How
        often each was taken only ranks them: a log that cannot be read ranks none."""
        if self.offer_log is None or not items:
            return None, None
        taken = self._taken_counts()
        language = _language(listing)
        now = self.clock.now()
        trust = farthest(listing.trust, trust)
        runnable = tuple(self.catalog.runnable())
        offers = offers_for(
            listing.intent.id,
            items,
            runnable,
            taken=taken,
            language=language,
            at=now,
            trust=trust,
            needs_by=needs_by,
        )
        numbered = self._numbered(
            listing.intent.id, items, language, trust, now=now, needs_by=needs_by, taken=taken
        )
        if offers is not None:
            offers = None if numbered is None else taken_by_number(offers, numbered)
        return offers, numbered

    def _taken_counts(self) -> Mapping[tuple[str, Role], int]:
        if self.offer_log is None:
            return {}
        try:
            return self.offer_log.counts()
        except OSError:
            return {}

    def _numbered(  # noqa: PLR0913 - the listing, its items, and how they are said
        self,
        listing: str,
        items: Sequence[Item],
        language: Language,
        trust: Trust | None,
        *,
        now: datetime,
        needs_by: NeedsBy = NeedsBy.DATA,
        taken: Mapping[tuple[str, Role], int],
    ) -> Listing | None:
        """`items` numbered with what may act on each, and the phrase that does; the
        phrase that picks each, and the one that shows them all in the panel (D-201)."""
        act = self._meta_intent(MetaKind.ITEM_ACT)
        choose = self._meta_intent(MetaKind.CHOOSE_OPTION)
        shown = self._meta_intent(MetaKind.LIST_PANEL)

        def said(intent: Intent | None, slots: dict[str, SlotValue]) -> str | None:
            if intent is None:
                return None
            return said_as(Match(intent=intent, slots=slots, language=language.value))

        def take(n: int, role: Role) -> str | None:
            return said(act, {ITEM_NUMBER_SLOT: str(n), ITEM_ROLE_SLOT: role.value})

        def pick(n: int) -> str | None:
            return said(choose, {OPTION_SLOT: str(n)})

        return listing_for(
            listing,
            items,
            tuple(self.catalog.runnable()),
            taken=taken,
            language=language,
            # Sections and due times are by the day and hour of the user's zone (D-200).
            now=now.astimezone(),
            take=take,
            pick=pick,
            panel=said(shown, {}),
            trust=trust,
            needs_by=needs_by,
        )

    def _numbers_of(self, session: Session, now: datetime) -> Listing | Failure | None:
        """The listing whose numbers the utterance means (D-201): for a button's phrase,
        the one it was built from while it is still the last; else the open listing."""
        if self.shown is None:
            return session.open_listing(now)
        listing = session.listing
        if listing is None or listing.id != self.shown:
            return Failure(f"list {self.shown} was replaced by a newer one")
        return listing

    def _meta_intent(self, kind: MetaKind) -> Intent | None:
        return next((i for i in self.catalog if i.action == Meta(kind)), None)

    def _pick(self, said: Match, listing: Listing) -> Execution:
        """ "La tres": the open listing's item of that number made the focus item
        (D-201), said back with the words that act on it now. Nothing runs, so its risk
        is none of the actions'; the item goes as far as the listing's reply did."""
        number = said.slots.get(OPTION_SLOT)
        listed = listing.numbered(int(number)) if isinstance(number, str) else None
        if listed is None:
            count = len(listing.items)
            failure = Failure(
                f"the list has {count} item{'s' if count != 1 else ''}, not {number}",
                said=trouble_said(ShortList(count), _language(said)),
            )
            return Failed(said, None, failure)
        language = _language(said)
        text = pick_said(listed, language)
        toast = self.notifier.notify("Orfeo", text)
        picked = replace(said, trust=farthest(said.trust, listing.trust))
        return Handled(
            picked,
            f"picked item {listed.n}",
            toast,
            said=text,
            language=language,
            on=listed.item,
        )

    def _item_act(self, said: Match, session: Session) -> Execution:
        """ "La tres hecha", or the button that sends it (D-201): the action of the role
        said that the last listing offered for its item of that number, carried out as
        an offer is, under its intent's own risk, the item said back."""
        found = self._listed_action(said, session)
        if isinstance(found, Failure):
            return Failed(said, None, found)
        listing, item, intent = found
        slots = fill_ref(intent, item)
        if isinstance(slots, str):
            return Failed(said, None, Failure(slots))
        if WHEN_SLOT in said.slots and WHEN_SLOT in intent.slots:
            slots = {**slots, WHEN_SLOT: said.slots[WHEN_SLOT]}
        trust = farthest(said.trust, listing.trust)
        taken = Match(intent=intent, slots=slots, language=said.language, trust=trust)
        language = _language(said)
        text = offer_text(intent.offer[language], item.label) if language in intent.offer else ""
        planned = _plan(taken, can_ask=self.confirms)
        ref = ref_slot(intent)
        if isinstance(planned, Ask) and ref is not None:
            # Its pick is held with it, so "confirmo" acts on that item and keeps it.
            picked = picked_text(taken, (ref.name,), (item,))
            asked = self._asked(
                taken, planned.argv, said_back=(None, picked), text=text, items=(item,)
            )
            return _carried(asked, said)
        done = self._carry_out(taken, planned, session, text, picked=item)
        return _carried(_on(done, item), said)

    def _listed_action(
        self, said: Match, session: Session
    ) -> tuple[Listing, Item, Intent] | Failure:
        """The open listing, its item `said` numbers and the intent of the role said
        that it offered for the item; else why not."""
        listing = self._numbers_of(session, self.clock.now())
        if isinstance(listing, Failure):
            return _replaced(listing, said)
        if listing is None:
            minutes = f"{LISTING_WINDOW.total_seconds() / 60:g}"
            return Failure(
                f"no list was shown in the last {minutes} minutes",
                said=trouble_said(Trouble.NO_LIST, _language(said)),
            )
        number, role = said.slots.get(ITEM_NUMBER_SLOT), said.slots.get(ITEM_ROLE_SLOT)
        if role is None and WHEN_SLOT in said.slots:
            # "Pon la tres para el viernes": a day said alone puts the item off (D-205).
            role = Role.LATER.value
        listed = listing.numbered(int(number)) if isinstance(number, str) else None
        if listed is None:
            return Failure(
                f"the list has no item {number}",
                said=trouble_said(ShortList(len(listing.items)), _language(said)),
            )
        action = listed.action(Role(role)) if isinstance(role, str) else None
        if action is None:
            return Failure(
                f"nothing does {role} on item {number}",
                said=trouble_said(Trouble.CANNOT_ACT, _language(said)),
            )
        if action.intent not in self.catalog or action.intent in self.catalog.idle:
            return Failure(f"{action.intent} cannot run now")
        return listing, listed.item, self.catalog.get(action.intent)

    def _focus_act(self, heard: Match, text: str | None, session: Session) -> Execution:
        """ "Hecho", "ábrelo": the focus item acted on by the action of the role said
        (D-201), the one its listing gave it if the open listing numbers it, else the
        runnable intent of that role for its kind that may be offered, never a red one;
        carried out as "léeme ese correo" is, under its own risk."""
        role = _role_said(heard)
        now = self.clock.now()
        focused = session.in_focus(now)
        if focused is None or role is None:
            minutes = f"{FOCUS_ITEM_WINDOW.total_seconds() / 60:g}"
            return Failed(
                heard,
                None,
                Failure(
                    f"{heard.intent.id} acts on the item last read or picked, and none was"
                    + f" in the last {minutes} minutes",
                    said=trouble_said(Trouble.NOTHING_PICKED, _language(heard)),
                ),
            )
        item = focused.item
        listing = session.open_listing(now)
        n = None if listing is None else listing.number_of(item)
        listed = None if listing is None or n is None else listing.numbered(n)
        action = None if listed is None else listed.action(role)
        runnable = tuple(self.catalog.runnable())
        target = (
            next((i for i in runnable if i.id == action.intent), None)
            if action is not None
            else next(
                (
                    intent
                    for intent in runnable
                    if intent.role is role and intent.acts_on == item.kind and offerable(intent)
                ),
                None,
            )
        )
        if target is None:
            return Failed(
                heard,
                None,
                Failure(
                    f"nothing does {role} on a {bare(item.kind)}",
                    said=trouble_said(Trouble.CANNOT_ACT, _language(heard)),
                ),
            )
        found = Match(intent=target, slots={}, language=heard.language, trust=heard.trust)
        done = self._from_focus(found, text or "", session)
        if done is None:
            return Failed(heard, None, Failure(f"{target.id} acts on no single item"))
        return _carried(done, heard)

    def _list_panel(self, heard: Match, session: Session) -> Execution:
        """ "Muéstralos todos": the open listing shown in the panel, which a UI does on
        this execution's event (D-201); its numbers last a window more. A listing of
        to-dos that changed since is shown as they are now, numbered anew under the next
        id; any other is shown as it was, since listing it again would ask its plugin."""
        listing = self._numbers_of(session, self.clock.now())
        if isinstance(listing, Failure):
            return Failed(heard, None, _replaced(listing, heard))
        if listing is None:
            minutes = f"{LISTING_WINDOW.total_seconds() / 60:g}"
            return Failed(
                heard,
                None,
                Failure(
                    f"no list was shown in the last {minutes} minutes",
                    said=trouble_said(Trouble.NO_LIST, _language(heard)),
                ),
            )
        again = self._todos_again(listing) if self._lists_todos(listing) else None
        if again is None or again.lists_alike(listing):
            return Handled(heard, f"showed list {listing.id} in the panel")
        return Handled(heard, f"showed list {listing.id + 1} in the panel", listed=again)

    def _act(  # noqa: PLR0911, PLR0913 - one return per way a resolved handler is carried out; the match, and where it is carried out
        self,
        match_: Match,
        planned: Run | Resolve | Ask | Refuse,
        text: str | None = None,
        opened: tuple[str, ...] = (),
        *,
        in_plan: bool = False,
        window: int | None = None,
    ) -> Ran | Handled | Refused | Failed | Asked | Answered:
        match planned:
            case Refuse(reason=reason):
                return Refused(match_, reason)
            case Ask(argv=argv):
                return self._asked(match_, argv, text=text)
            case Run(argv=argv, toast=toast):
                return self._perform(match_, argv, toast=toast)
            case Resolve(target=target, toast=toast):
                match self._resolve(match_, target, opened):
                    case Reply(text=reply, toast=toast_text) as replied:
                        question = "" if text is None else command_text(text).strip()
                        body = reply if toast_text is None else toast_text
                        trust = self.reaches.get(target)
                        offers, listing = (
                            (None, None)
                            if replied.private or in_plan
                            else self._offering(match_, replied.items, trust)
                        )
                        toast_failure = self.notifier.notify(
                            question or "Orfeo", _with_offers(body, offers)
                        )
                        return Answered(
                            match_,
                            question,
                            reply,
                            toast_failure,
                            trust,
                            private=replied.private,
                            sources=replied.sources,
                            items=replied.items,
                            offers=offers,
                            listing=listing,
                            pointed=replied.pointed,
                            fills=() if in_plan else replied.fills,
                        )
                    case Steps(argvs=argvs, note=note, opens=opens):
                        ran = self._perform(match_, *argvs, toast=toast, opens=opens)
                        return (
                            ran
                            if note is None or isinstance(ran, Failed)
                            else replace(ran, note=note)
                        )
                    case Press(control=control):
                        return self._press_or_hold(match_, control, toast=toast)
                    case Fill(target=field) if window is not None and field.pid != window:
                        return Failed(match_, None, _FOCUS_LOST)
                    case Fill() as fill:
                        return self._fill(match_, fill, toast=toast)
                    case resolved:
                        return resolved

    def _asked(  # noqa: PLR0911, PLR0913 - one return per way a red match is held; the match, what it runs, and what its question says
        self,
        match_: Match,
        argv: tuple[str, ...] | None,
        plan: str | None = None,
        said_back: tuple[str | None, str | None] = (None, None),
        opened: tuple[str, ...] = (),
        *,
        text: str | None = None,
        items: Sequence[Item] = (),
    ) -> Asked | Refused | Failed:
        """Hold a red match and ask. A handler is resolved first, so the question states
        what it does (D-110); resolving only reads state. One that would only reply has
        nothing to confirm. `plan` says which plan's step it is (D-116), `said_back` the
        values a look read (D-123) and the items it picked (D-178), `items` those its
        ref slots may name, for its question in words; `text` what was heard, kept for
        a tool call's answer (D-181)."""
        looked, picked = said_back
        ask = ask_text(match_.intent, _language(match_), match_.slots, items)
        action = match_.intent.action
        if isinstance(action, McpBinding):
            asked = self._ask_call(match_, action, plan, said_back, ask)
            return asked if isinstance(asked, Failed) else replace(asked, text=text)
        if argv is not None or not isinstance(action, Handler):
            toast = self._ask_toast(match_, argv, plan=plan, said_back=said_back, ask=ask)
            return Asked(match_, argv, toast, plan=plan, looked=looked, picked=picked, ask=ask)
        target = action.target
        match self._resolve(match_, target, opened):
            case Steps(argvs=argvs, summary=summary, opens=opens):
                shown = argvs[0] if summary is None and len(argvs) == 1 else None
                toast = self._ask_toast(
                    match_, shown, summary, plan=plan, said_back=said_back, ask=ask
                )
                return Asked(
                    match_,
                    shown,
                    toast,
                    steps=argvs,
                    summary=summary,
                    plan=plan,
                    looked=looked,
                    picked=picked,
                    ask=ask,
                    opens=opens,
                )
            case Press(control=control):
                return self._ask_press(match_, control)
            case Reply():
                return Failed(match_, None, Failure(f"{target}: a red intent replied"))
            case Fill():
                return Failed(match_, None, Failure(f"{target}: a red intent filled a field"))
            case resolved:
                return resolved

    def _press_or_hold(
        self, match_: Match, control: Pressable, *, toast: bool
    ) -> Handled | Refused | Failed | Asked:
        """A yellow press runs at once, unless the domain holds it as red (D-223): only
        the daemon can ask, so a one-shot run refuses it."""
        if not press_held(control, hands_free=self.hands_free):
            return self._press(match_, control, toast=toast)
        if not self.confirms:
            return Refused(match_, Refusal.NEEDS_CONFIRMATION)
        return self._ask_press(match_, control)

    def _ask_press(self, match_: Match, control: Pressable, plan: str | None = None) -> Asked:
        """Hold a press (D-223): the question names the role, the label and the window;
        the history, the role and the label alone. `plan` says which plan's step it is
        (D-249)."""
        summary = press_summary(control)
        ask = press_question(control, _language(match_))
        toast = self._ask_toast(match_, None, summary, plan=plan, ask=ask)
        return Asked(match_, None, toast, summary=summary, plan=plan, ask=ask, pressing=control)

    def _press(self, match_: Match, control: Pressable, *, toast: bool) -> Handled | Failed:
        """Press `control` by its own action; nothing is pressed if it changed."""
        if self.presser is None:
            return Failed(match_, None, Failure(f"{match_.intent.id}: nothing can press controls"))
        failure = self.presser.press(control)
        if failure is not None:
            said = failure.said or gone_text(control, _language(match_))
            return Failed(match_, None, replace(failure, said=said))
        told = pressed_text(control, _language(match_))
        shown = self.notifier.notify("Orfeo", told) if toast else None
        return Handled(match_, pressed_detail(control), shown, told=told, pressed=control)

    def _press_intent(self) -> Intent | None:
        return next((i for i in self.catalog if i.action == Handler(PRESS_HANDLER)), None)

    def _submit(self, match_: Match, session: Session) -> Execution:  # noqa: PLR0911 - one return per way a form is not sent
        """Send the held form (D-226, F1b): its send control found as `press_control`
        finds "enviar", or "send" in a page in the other language, and held for
        "confirmo", whose question names the fields filled. Nothing is sent without a
        form held, or once its app lost the focus."""
        language = _language(match_)
        form = session.held_form(self.clock.now())
        press = self._press_intent()
        if form is None or press is None:
            return Failed(match_, None, Failure("no form is held", said=no_form_text(language)))
        others = tuple(other for other in Language if other is not language)
        resolved: Steps | Reply | Press | Fill | Refused | Failed | None = None
        for word in (submit_word(language), *(submit_word(other) for other in others)):
            pressing = Match(press, {TARGET_SLOT: word}, match_.language, match_.layer)
            resolved = self._resolve(pressing, PRESS_HANDLER)
            if not isinstance(resolved, Failed):
                break
        match resolved:
            case Press(control=control) if control.pid == form.pid:
                if not self.confirms:
                    return Refused(match_, Refusal.NEEDS_CONFIRMATION)
                summary = press_summary(control)
                ask = f"{press_question(control, language)} {filled_names_text(form, language)}"
                toast = self._ask_toast(match_, None, summary, ask=ask)
                return Asked(match_, None, toast, summary=summary, ask=ask, pressing=control)
            case Press():
                return Failed(
                    match_,
                    None,
                    Failure("the form's window lost the focus", said=no_form_text(language)),
                )
            case Reply(text=reply, pointed=pointed):
                shown = self.notifier.notify("Orfeo", reply)
                return Answered(match_, "", reply, shown, pointed=pointed)
            case Failed(failure=failure):
                return Failed(match_, None, failure)
            case _:
                return Failed(match_, None, Failure("the form's send control cannot be pressed"))

    def _offered(self, session: Session, execution: Execution) -> Session:
        """The fields a fill's name fitted, offered to the next utterance alone: any
        other drops them (D-226)."""
        match execution:
            case Answered(fills=(first, _, *_) as fills):
                offered = OfferedFields(
                    tuple(fill.target for fill in fills),
                    first.text,
                    append=first.append,
                    at=self.clock.now(),
                )
                return session.fields_offered(offered)
            case _ if session.fields is not None:
                return session.fields_offered(None)
            case _:
                return session

    def _formed(self, session: Session, execution: Execution) -> Session:
        """The form `execution` holds (D-226, F1b): a field filled, or a control pressed,
        holds the form of its app's window, kept with the fields filled while that app is
        the same; a press that sends drops it, and "deshaz" of a fill that emptied a
        field takes its name off."""
        filled = isinstance(execution, Handled) and isinstance(execution.kept, Refill)
        pressed = isinstance(execution, Handled) and execution.pressed is not None
        if not (filled or pressed or (_undid(execution) and session.form is not None)):
            return session
        now = self.clock.now()
        held = session.held_form(now)
        match execution:
            case Handled(kept=Refill(target=field), match=heard):
                form = held if held is not None and held.pid == field.pid else None
                form = form or HeldForm(field.pid, now, _language(heard))
                return session.formed(form.used(now, field.name))
            case Handled(pressed=Pressable() as control) if submits(control):
                return session.formed(None)
            case Handled(pressed=Pressable() as control, match=heard):
                form = held if held is not None and held.pid == control.pid else None
                return session.formed(
                    (form or HeldForm(control.pid, now, _language(heard))).used(now)
                )
            case _ if (
                _undid(execution)
                and held is not None
                and isinstance(kept := session.kept, Refill)
                and not kept.before
            ):
                names = tuple(name for name in held.filled if name != kept.target.name)
                return session.formed(replace(held, filled=names))
            case _:
                return session

    def _fill_picked(self, said: Match, offered: OfferedFields) -> Handled | Failed:
        """ "Dos": the second of the fields a fill's name fitted, filled with what that
        fill was to type (D-226)."""
        number = said.slots.get(OPTION_SLOT)
        field = offered.numbered(int(number)) if isinstance(number, str) else None
        if field is None:
            count = len(offered.fields)
            failure = Failure(
                f"{count} fields were named, not {number}",
                said=trouble_said(ShortList(count), _language(said)),
            )
            return Failed(said, None, failure)
        return self._fill(said, Fill(field, offered.text, offered.append), toast=True)

    def _fill(self, match_: Match, fill: Fill, *, toast: bool) -> Handled | Failed:
        """Type into a field on screen (D-226); "deshaz" puts back what it held. The
        history and what is said name the field, never the text."""
        if self.filler is None:
            return Failed(
                match_, None, Failure(f"{match_.intent.id}: nothing can type into fields")
            )
        if fill.target.role is ControlRole.FOLDED:
            opened = self._unfolded(match_, fill.target)
            if isinstance(opened, Failed):
                return opened
            fill = replace(fill, target=opened)
        before = self.filler.fill(fill.target, fill.text, append=fill.append)
        if isinstance(before, Failure):
            return Failed(match_, None, before)
        told = filled_text(fill.target, _language(match_), appended=fill.append)
        shown = self.notifier.notify("Orfeo", told) if toast else None
        return Handled(
            match_,
            filled_detail(fill.target, appended=fill.append),
            shown,
            told=told,
            kept=Refill(fill.target, before),
        )

    def _unfolded(self, match_: Match, label: Pressable) -> Pressable | Failed:
        """Press a folded field's label (D-226), then read the window again, a few times
        while the page draws it, for the field it opened: the one the handler now finds
        by the same name."""
        if self.presser is None:
            return Failed(match_, None, Failure(f"{match_.intent.id}: nothing can press controls"))
        if (failure := self.presser.press(label)) is not None:
            return Failed(match_, None, failure)
        action = match_.intent.action
        target = action.target if isinstance(action, Handler) else FILL_HANDLER
        for _ in range(UNFOLD_READS):
            match self._resolve(match_, target):
                case Fill(target=field) if field.role is not ControlRole.FOLDED:
                    return field
                case Fill():
                    continue
                case Failed() as failed:
                    return failed
                case _:
                    break
        return Failed(match_, None, Failure(f"pressing {kept_as(label)} opened no one field"))

    def _ask_call(
        self,
        match_: Match,
        binding: McpBinding,
        plan: str | None,
        said_back: tuple[str | None, str | None],
        ask: str | None,
    ) -> Asked | Failed:
        """Hold a red tool call, its question stating the call whole: the plugin, the
        tool and every argument (D-181). One that could not be made now is not asked."""
        if self.mcp is None:
            return Failed(match_, None, Failure(f"mcp {binding.tool}: no MCP client"))
        summary = self.mcp.describe(match_, now=self.clock.now().astimezone())
        if isinstance(summary, Failure):
            return Failed(match_, None, summary)
        looked, picked = said_back
        toast = self._ask_toast(match_, None, summary, plan=plan, said_back=said_back, ask=ask)
        return Asked(
            match_,
            None,
            toast,
            summary=summary,
            plan=plan,
            looked=looked,
            picked=picked,
            ask=ask,
        )

    def _resolve(
        self, match_: Match, target: str, opened: tuple[str, ...] = ()
    ) -> Steps | Reply | Press | Fill | Refused | Failed:
        handler = self.handlers.get(target)
        if handler is None:
            # catalog check already rejects an unknown handler; this is the second line.
            return Refused(match_, Refusal.UNKNOWN_HANDLER)
        after = self.plan_handlers.get(target) if opened else None
        resolved = handler.resolve(match_) if after is None else after.resolve_after(match_, opened)
        match resolved:
            case Failure() as failure:
                return Failed(match_, None, failure)
            case () | Steps(argvs=()):
                return Failed(match_, None, Failure(f"{target}: resolved to no command"))
            case Steps(argvs=argvs) if () in argvs:
                return Failed(match_, None, Failure(f"{target}: resolved to an empty step"))
            case tuple() as argv:
                return Steps((argv,))
            case Reply() | Steps() | Press() | Fill() as resolved:
                return resolved

    def _perform(
        self, match_: Match, *argvs: tuple[str, ...], toast: bool, opens: App | None = None
    ) -> Ran | Failed:
        """Run each argv in order; the first that fails stops the rest (D-087). The last
        gives way to focusing the window of `opens` the others opened, if any (D-256)."""
        watch = None if opens is None else self.new_windows
        known = None if watch is None else watch.known()
        *before, last = argvs
        for count, argv in enumerate(argvs):
            if opens is not None and watch and known is not None and count == len(before):
                new = watch.opened(opens, known)
                argv = last = last if new is None else window_focus_argv(new)  # noqa: PLW2901
            if (failure := self.runner.run(argv)) is not None:
                if count:
                    failure = replace(
                        failure, message=f"{failure} (after {count} of {len(argvs)} steps ran)"
                    )
                return Failed(match_, argv, failure)
        return Ran(match_, last, self._toast(match_) if toast else None, before=tuple(before))

    def _toast(self, match_: Match) -> Failure | None:
        if _copies(match_):
            # The rewrite is not seen being typed: say where it went, never what it is.
            return self.notifier.notify("Orfeo", f"{_COPIED[_language(match_)]} {match_.intent.id}")
        return self.notifier.notify("Orfeo", f"Ran {match_.intent.id}")

    def _ask_toast(  # noqa: PLR0913 - the match, what it runs, and what its question says
        self,
        match_: Match,
        argv: tuple[str, ...] | None,
        summary: str | None = None,
        *,
        plan: str | None = None,
        said_back: tuple[str | None, str | None] = (None, None),
        ask: str | None = None,
    ) -> Failure | None:
        """The question as a toast: in words when the manifest gives them, the exact
        action under it either way (D-110)."""
        language = _language(match_)
        how = _CONFIRM_HOW[language].format(s=f"{self.confirm_window.total_seconds():g}")
        shown = describe(match_, argv, summary, *said_back)
        if plan is not None:
            shown = f"{plan}: {shown}"
        return self.notifier.notify(ask or _CONFIRM_ASK[language], f"{shown}\n{how}")

    def _offer_toast(self, choice: Choice) -> Failure | None:
        language = _language(choice.options[0])
        how = _WHICH_HOW[language].format(s=f"{self.choice_window.total_seconds():g}")
        first, second = (option_text(option) for option in choice.options)
        return self.notifier.notify(_WHICH[language], f"1. {first}\n2. {second}\n{how}")

    def _dropped_toast(self, words: Mapping[Language, str], question: Question) -> Failure | None:
        language = _language(question_matches(question)[0])
        return self.notifier.notify("Orfeo", f"{words[language]} {question_text(question)}")

    def _meta(  # noqa: PLR0911, PLR0912 - one return per kind of meta intent
        self, match_: Match, kind: MetaKind, session: Session, text: str | None
    ) -> Execution:
        match kind:
            case MetaKind.REPEAT:
                return self._repeat(match_, session)
            case MetaKind.MISROUTE:
                return self._misroute(match_)
            case MetaKind.HELP:
                return self._help(match_)
            case MetaKind.UNDO:
                return self._undo(match_, session)
            case MetaKind.CANCEL if session.conversing is not None:
                return self._interrupt(match_, session.conversing)
            case MetaKind.SESSION_OPEN | MetaKind.SESSION_RESUME:
                return self._join(match_, kind, text, session)
            case MetaKind.SESSION_END:
                return self._leave(match_, session.conversing)
            case MetaKind.SESSION_SHOW if PROJECT_SLOT in match_.slots:
                return self._focus_on(match_, session, show=True)
            case MetaKind.SESSION_SHOW | MetaKind.SESSION_HIDE:
                return self._window(match_, kind, session.conversing)
            case MetaKind.SESSION_AUTO_ON | MetaKind.SESSION_AUTO_OFF:
                return self._mode(match_, kind, session)
            case MetaKind.SESSION_SWITCH:
                return self._focus_on(match_, session)
            case MetaKind.SESSION_CLOSE:
                return self._close(match_, session)
            case MetaKind.SESSION_LIST:
                return self._sessions(match_, session)
            case MetaKind.SESSION_SAID:
                return self._said(match_, session)
            case MetaKind.CANCEL if session.halted:
                # The utterance stopped the agent's plan before it was heard (D-116).
                return Handled(match_, "cancelled the plan")
            case MetaKind.CHOOSE_OPTION if session.fields is not None and (
                offered := session.offered_fields(self.clock.now())
            ):
                return self._fill_picked(match_, offered)
            case MetaKind.CHOOSE_OPTION if (
                listing := self._numbers_of(session, self.clock.now())
            ) is not None:
                # No choice or question is open, or it would have taken the number: a
                # number picks a listed item (D-201).
                if isinstance(listing, Failure):
                    return Failed(match_, None, _replaced(listing, match_))
                return self._pick(match_, listing)
            case MetaKind.CONFIRM | MetaKind.CANCEL | MetaKind.CHOOSE_OPTION:
                # An open question never gets here: `Session.respond` took the answer.
                said = trouble_said(_NOTHING_OPEN_SAID[kind], _language(match_))
                return Failed(match_, None, Failure(_NOTHING_OPEN[kind], said=said))
            case (
                MetaKind.WAKE_WORD_ON
                | MetaKind.WAKE_WORD_OFF
                | MetaKind.VOICE_ON
                | MetaKind.VOICE_OFF
                | MetaKind.SOUNDS_ON
                | MetaKind.SOUNDS_OFF
                | MetaKind.PROFILE_SET
            ):
                return self._switch(match_, kind)
            case (
                MetaKind.ASK_GENERAL
                | MetaKind.ASK_DETAIL
                | MetaKind.ASK_MORE
                | MetaKind.ASK_SELECTION
                | MetaKind.ASK_SCREEN
                | MetaKind.ASK_WEB
            ):
                return self._answer(match_, kind, session, text)
            case MetaKind.ANSWER_CLOSE:
                # Only a UI has a panel to close; it closes it on this event (D-094).
                return Handled(match_, "closed the answer")
            case MetaKind.ANSWER_SAY | MetaKind.ANSWER_SAY_PANEL:
                return self._read_aloud(match_, session, panel=kind is MetaKind.ANSWER_SAY_PANEL)
            case MetaKind.ANSWER_SOURCES:
                return self._sources(match_, session)
            case (
                MetaKind.TIMER_SET | MetaKind.REMIND | MetaKind.TIMER_CANCEL | MetaKind.TIMER_STATUS
            ):
                return self._timer(match_, kind, text)
            case MetaKind.TRANSLATE_TYPE:
                return self._translate(match_)
            case MetaKind.DICTATE_EDIT:
                return self._edit(match_, text)
            case MetaKind.DICTATE_START | MetaKind.PRESS_ENTER:
                return self._dictation(match_, kind)
            case MetaKind.SCENE_SET:
                return self._scene(match_, session)
            case MetaKind.ACT:
                return self._act_on(match_, session, text)
            case (
                MetaKind.TODO_ADD
                | MetaKind.TODO_LIST
                | MetaKind.TODO_DONE
                | MetaKind.TODO_LATER
                | MetaKind.TODO_STOP
            ):
                return self._todo(match_, kind, text)
            case MetaKind.LATER:
                return self._later(match_, text, session)
            case MetaKind.ITEM_ACT:
                return self._item_act(match_, session)
            case MetaKind.FOCUS_ACT | MetaKind.FOCUS_READ:
                return self._focus_act(match_, text, session)
            case MetaKind.LIST_PANEL:
                return self._list_panel(match_, session)
            case MetaKind.NOTE_ADD | MetaKind.NOTE_SEARCH:
                return self._note(match_, kind, text)
            case MetaKind.FORM_FILLED:
                told = filled_names_text(session.held_form(self.clock.now()), _language(match_))
                return Handled(
                    match_, "said the fields filled", self.notifier.notify("Orfeo", told), told=told
                )
            case MetaKind.FORM_SUBMIT:
                return self._submit(match_, session)

    def _turned(
        self, conversation: Conversation, text: str, found: Match | Choice | None
    ) -> Turned:
        heard = found.options[0] if isinstance(found, Choice) else found
        if self.conversations is None:
            failure = Failure("a session needs the daemon (orfeo daemon)")
        else:
            self._thinking(Working.SESSION)
            failure = self.conversations.turn(conversation, text)
        return Turned(conversation, text, failure, heard)

    def _join(self, heard: Match, kind: MetaKind, text: str | None, session: Session) -> Execution:
        """Open a voice session, or resume one by its title (D-137), in the language its
        words were said in: a template knows it, the slot LLM's is a guess. Those running
        keep running (D-169)."""
        conversations = self.conversations
        if conversations is None:
            return Failed(
                heard, None, Failure(f"{heard.intent.id} needs the daemon (orfeo daemon)")
            )
        title = heard.slots.get(TITLE_SLOT)
        said = title if isinstance(title, str) else None
        language = _language(heard)
        if heard.layer is not Layer.TEMPLATE and text is not None:
            language = spoken_language(text) or language
        running = tuple(one.conversation for one in session.running)
        if kind is MetaKind.SESSION_OPEN:
            named = heard.slots.get(PROJECT_SLOT)
            project = named if isinstance(named, str) else None
            joined = conversations.open(said, language, project, running)
        else:
            joined = conversations.resume(said, running)
        if isinstance(joined, Failure):
            return Failed(heard, None, joined)
        conversation = joined.conversation
        verb = "opened" if kind is MetaKind.SESSION_OPEN else "resumed"
        if joined.focused:
            verb = "focused"
        detail = f"{verb} session {conversation.id}"
        for unmet in (joined.unkept, joined.unshown):
            if unmet is not None:
                detail = f"{detail}; {unmet}"
        toast = self.notifier.notify("Orfeo", f"{_JOINED[language]} {conversation.title}")
        # Focusing one already running is switching to it: what it said unheard is said.
        before = session.of(conversation.id) if joined.focused else None
        unheard = None if before is None else before.unheard
        said = None if unheard is None else unheard.said
        return Handled(heard, detail, toast, joined=conversation, language=language, said=said)

    def _leave(self, heard: Match, conversation: Conversation | None) -> Execution:
        if conversation is None:
            return Failed(heard, None, Failure("no session is open"))
        toast = self.notifier.notify("Orfeo", f"{_LEFT[_language(heard)]} {conversation.title}")
        detail = f"left session {conversation.id}"
        if self.conversations is not None and (unshown := self.conversations.hide()):
            detail = f"{detail}; {unshown}"
        return Handled(heard, detail, toast, left=True)

    def _window(self, heard: Match, kind: MetaKind, conversation: Conversation | None) -> Execution:
        """Show the session's window, or close it (D-138). Closing needs no session: a
        window left from one before the daemon restarted closes too."""
        conversations = self.conversations
        if conversations is None:
            return Failed(heard, None, Failure("a session needs the daemon (orfeo daemon)"))
        if kind is MetaKind.SESSION_HIDE:
            if (failure := conversations.hide()) is not None:
                return Failed(heard, None, failure)
            return Handled(heard, "hid the session window")
        if conversation is None:
            return Failed(heard, None, Failure("no session is open"))
        if (failure := conversations.show(conversation)) is not None:
            return Failed(heard, None, failure)
        return Handled(heard, f"showed session {conversation.id}")

    def _mode(self, heard: Match, kind: MetaKind, session: Session) -> Execution:
        """Switch the session's agent to auto mode or back (D-167): it starts again in
        it, and the session goes on with the conversation that says it."""
        conversations, conversation = self.conversations, session.conversing
        if conversations is None:
            return Failed(heard, None, Failure("a session needs the daemon (orfeo daemon)"))
        if conversation is None:
            return Failed(heard, None, Failure("no session is open"))
        auto = kind is MetaKind.SESSION_AUTO_ON
        switched = conversations.switch(conversation, auto=auto)
        if isinstance(switched, Failure):
            return Failed(heard, None, switched)
        mode = "auto" if auto else "default"
        detail = f"session {conversation.id} in {mode} mode"
        if switched.conversation == conversation:
            detail = f"{detail} already"
        for unmet in (switched.unkept, switched.unshown):
            if unmet is not None:
                detail = f"{detail}; {unmet}"
        language = session.conversing_language or _language(heard)
        toast = self.notifier.notify("Orfeo", f"{_MODE[language, auto]} {conversation.title}")
        return Handled(heard, detail, toast, joined=switched.conversation, language=language)

    def _interrupt(self, heard: Match, conversation: Conversation) -> Execution:
        if self.conversations is None:
            return Failed(heard, None, Failure("a session needs the daemon (orfeo daemon)"))
        if (failure := self.conversations.interrupt(conversation)) is not None:
            return Failed(heard, None, failure)
        return Handled(heard, f"interrupted session {conversation.id}", interrupted=conversation)

    def _named_turn(self, address: Address, text: str, session: Session) -> Execution | None:
        """A turn that began with a running session's name (D-170): the rest is that
        session's turn, the focus unmoved; the name alone focuses it, as "cambia a la
        sesión de …" would. None if that session no longer runs."""
        running = _in_project(session, address.project)
        if running is None:
            return None
        conversation = running.conversation
        if address.rest:
            return self._turned(conversation, address.rest, None)
        intent = next((i for i in self.catalog if i.action == Meta(MetaKind.SESSION_SWITCH)), None)
        if intent is None:
            return self._turned(conversation, text, None)
        language = spoken_language(text) or running.language
        heard = Match(intent=intent, slots={PROJECT_SLOT: address.project}, language=language)
        return self._focus_on(heard, session)

    def _running(self, heard: Match, session: Session) -> Running | Failed:
        """The running session `heard` names, by its project or its title (D-170)."""
        if self.conversations is None:
            return Failed(heard, None, Failure("a session needs the daemon (orfeo daemon)"))
        said = heard.slots.get(PROJECT_SLOT, heard.slots.get(TITLE_SLOT))
        if not isinstance(said, str) or not said.strip():
            return Failed(heard, None, Failure("no session was named"))
        running = [one.conversation for one in session.running]
        found = named(said, running, self.conversations.phrases)
        if found is None:
            return Failed(heard, None, Failure(f"no running session is called {said!r}"))
        one = session.of(found.id)
        return Failed(heard, None, Failure("no session runs")) if one is None else one

    def _focus_on(self, heard: Match, session: Session, *, show: bool = False) -> Execution:
        """Move the focus to the session named (D-170): every utterance goes there next,
        and an answer it gave unheard is said now. `show` brings its window up too."""
        running = self._running(heard, session)
        if isinstance(running, Failed):
            return running
        return self._focused(heard, running, session, show=show)

    def _focused(
        self, heard: Match, running: Running, session: Session, *, show: bool = False
    ) -> Execution:
        """The focus on `running`, and the session window, if open, showing it (D-175);
        with `show`, opened on it if none is (D-176)."""
        conversation, language = running.conversation, running.language
        detail = f"focused session {conversation.id}"
        if (unshown := self._shown_on(conversation, session, show=show)) is not None:
            detail = f"{detail}; {unshown}"
        shown = f"{self.pet(conversation)} {conversation.name}"
        toast = self.notifier.notify("Orfeo", f"{_FOCUSED[_language(heard)]} {shown}")
        unheard = running.unheard
        return Handled(
            heard,
            detail,
            toast,
            joined=conversation,
            language=language,
            said=None if unheard is None else unheard.said,
        )

    def _shown_on(
        self, conversation: Conversation, session: Session, *, show: bool
    ) -> Failure | None:
        conversations = self.conversations
        if conversations is None:
            return None
        moved = session.focus != conversation.id
        if not moved:
            return conversations.show(conversation) if show else None
        return conversations.reattach(conversation) if show else conversations.follow(conversation)

    def _close(self, heard: Match, session: Session) -> Execution:
        """Stop the agent of the session named (D-170): the index keeps it to resume, and
        its held tool calls are denied. Closing the focused one leaves session mode, and
        "cierra esta sesión", naming none, closes it."""
        unnamed = PROJECT_SLOT not in heard.slots and TITLE_SLOT not in heard.slots
        focused = None if session.focus is None else session.of(session.focus)
        if unnamed and focused is not None:
            return self._closing(heard, focused, session)
        running = self._running(heard, session)
        if isinstance(running, Failed):
            return running
        return self._closing(heard, running, session)

    def _closing(self, heard: Match, running: Running, session: Session) -> Execution:
        conversations, conversation = self.conversations, running.conversation
        if conversations is None:
            return Failed(heard, None, Failure("a session needs the daemon (orfeo daemon)"))
        if (failure := conversations.close(conversation)) is not None:
            return Failed(heard, None, failure)
        detail = f"closed session {conversation.id}"
        if session.focus == conversation.id and (unshown := conversations.hide()):
            detail = f"{detail}; {unshown}"
        shown = f"{self.pet(conversation)} {conversation.name}"
        toast = self.notifier.notify("Orfeo", f"{_CLOSED[_language(heard)]} {shown}")
        return Handled(heard, detail, toast, closed=conversation)

    def _sessions(self, heard: Match, session: Session) -> Execution:
        """The running sessions, each with its pet, its name and what it is doing (D-170);
        the pets only shown, never said."""
        language = _language(heard)
        if not session.running:
            return Answered(heard, "", _NO_SESSIONS[language])
        shown: list[str] = []
        spoken: list[str] = []
        for one in session.running:
            conversation = one.conversation
            state = session.state(conversation.id) or RunState.IDLE
            line = f"{conversation.name}, {_STATES[language, state]}"
            if session.focus == conversation.id:
                line = f"{line} ({_FOCUS_MARK[language]})"
            shown.append(f"{self.pet(conversation)} {line}")
            spoken.append(line)
        head = _SESSIONS[language]
        return Answered(
            heard, "", f"{head} {'; '.join(shown)}.", spoken=f"{head} {'; '.join(spoken)}."
        )

    def _said(self, heard: Match, session: Session) -> Execution:
        """Say the answer the session named gave while in the background (D-170), and
        mark it heard."""
        running = self._running(heard, session)
        if isinstance(running, Failed):
            return running
        unheard = running.unheard
        if unheard is None:
            name = running.conversation.name
            return Failed(heard, None, Failure(f"{name} has no answer left unheard"))
        return Answered(heard, "", unheard.said, trust=Trust.CLOUD)

    def _heard_said(self, session: Session, heard: Match) -> Session:
        """The unheard answer `session_said` just said is heard."""
        if self.conversations is None:
            return session
        said = heard.slots.get(PROJECT_SLOT, heard.slots.get(TITLE_SLOT))
        if not isinstance(said, str):
            return session
        running = [one.conversation for one in session.running]
        found = named(said, running, self.conversations.phrases)
        return session if found is None else session.unheard(found.id, None)

    def tool(
        self, session: Session, request: ToolRequest, call: str, conversation_id: str
    ) -> tuple[Gate, Session]:
        """The agent asks whether a tool call may run: only where Claude Code's own check
        would show its dialog, so the call is held for "confirmo" (D-137), behind any
        already held, from the focused session or one in the background (D-169). Denied
        when no session of that id runs, the policy refuses sessions, or a question of
        Orfeo's own is open."""
        now = self.clock.now()
        session, _ = session.expire_approval(now, self.approve_window)
        if session.of(conversation_id) is None:
            return Gate(allowed=False, reason="not a session Orfeo runs"), session
        if self.conversations is not None and (refused := self.conversations.refusal()):
            return Gate(allowed=False, reason=refused.message), session
        if session.question is not None:
            return Gate(allowed=False, reason="another question is open"), session
        session = session.approve(request, call, now, self.approve_window, asker=conversation_id)
        held = session.approving
        toast = self.asking(session) if held is not None and held.call == call else None
        return Gate(allowed=None, toast_failure=toast), session

    def asking(self, session: Session) -> Failure | None:
        """Toast the tool call asked now, if any: the focused session's as Claude's, a
        background one's by its pet and name (D-169)."""
        held = session.approving
        if held is None:
            return None
        conversation = held.conversation
        running = session.of(conversation.id)
        language = Language.ES if running is None else running.language
        asking = held.asking
        shown = _tool_text(held.request) if asking is None else question_shown(asking)
        if session.focus == conversation.id:
            words = (_WANTS if asking is None else _QUESTIONS)[language]
        else:
            verb = (_WANTS_FROM if asking is None else _QUESTIONS_FROM)[language]
            words = f"{self.pet(conversation)} {conversation.name} {verb}"
        return self.notifier.notify("Orfeo", f"{words} {shown}")

    def focus_session(
        self, session: Session, conversation_id: str
    ) -> tuple[Execution | None, Session]:
        """Focus a running session by its id, as a UI's click does (D-171): heard as
        `session_switch` in that session's language, an unheard answer said; not an
        utterance, so not in the history, and no open question is answered. None when no
        session of that id runs."""
        clicked = self._clicked(session, conversation_id, MetaKind.SESSION_SWITCH)
        if clicked is None:
            return None, session
        heard, running = clicked
        execution = self._focused(heard, running, session)
        return execution, self._after(session, execution)

    def close_session(
        self, session: Session, conversation_id: str
    ) -> tuple[Execution | None, Session]:
        """Close a running session by its id, as a UI's click does (D-171): heard as
        `session_close`, not recorded. None when no session of that id runs."""
        clicked = self._clicked(session, conversation_id, MetaKind.SESSION_CLOSE)
        if clicked is None:
            return None, session
        heard, running = clicked
        execution = self._closing(heard, running, session)
        return execution, self._after(session, execution)

    def _clicked(
        self, session: Session, conversation_id: str, kind: MetaKind
    ) -> tuple[Match, Running] | None:
        running = session.of(conversation_id)
        intent = next((i for i in self.catalog if i.action == Meta(kind)), None)
        if running is None or intent is None:
            return None
        return Match(intent=intent, slots={}, language=running.language), running

    def pet(self, conversation: Conversation) -> str:
        """The session's pet, as toasts and the `sessions` event show it (D-169)."""
        if self.conversations is not None:
            return self.conversations.pet(conversation)
        return pet(conversation.name)

    def withdraw_approval(self, session: Session) -> tuple[Ruled | None, Session]:
        """Deny the tool call asked without an utterance (Esc, an IPC `cancel`); the next
        held is asked."""
        approving = session.approving
        if approving is None:
            return None, session
        running = session.of(approving.conversation.id)
        language = Language.ES if running is None else running.language
        text = f"{_DENIED[language]} {_tool_text(approving.request)}"
        toast = self.notifier.notify("Orfeo", text)
        session = session.ruled(self.clock.now(), self.approve_window)
        return Ruled(
            approving, allowed=False, toast_failure=toast, next_toast=self.asking(session)
        ), session

    def turn_answered(self, session: Session, conversation_id: str, answer: str) -> TurnAnswer:
        """The agent's answer to a turn, summarized and delivered as `session` stands."""
        summary = self.turn_summary(session, conversation_id, answer)
        return self.turn_delivered(session, conversation_id, answer, summary)

    def turn_summary(self, session: Session, conversation_id: str, answer: str) -> TurnSummary:
        """What of the agent's answer to a turn is said: the agent layer's summary, or its
        first sentence when no agent model answers, in the language of the session's
        turn; noted in the index as what the session was about. Slow: the daemon asks it
        without its lock, and delivers it as the session stands by then."""
        running = session.of(conversation_id)
        language = Language.ES if running is None else running.language
        said, failure = first_sentence(answer), None
        if running is not None and self.answers is not None and answer.strip():
            summary = self.answers.answer(_SUMMARY[language] + answer, language)
            if isinstance(summary, Failure):
                failure = summary
            elif summary.text.strip():
                said = summary.text.strip()
        if running is not None and self.conversations is not None:
            unkept = self.conversations.answered(running.conversation, said)
            failure = failure or unkept
        return TurnSummary(said, language, failure)

    def turn_delivered(
        self, session: Session, conversation_id: str, answer: str, summary: TurnSummary
    ) -> TurnAnswer:
        """Deliver a summarized answer as `session` has the session now: the focused
        session's is said; a background one's is toasted by its pet and name and kept
        unheard (D-169)."""
        running = session.of(conversation_id)
        current = running is not None and session.focus == conversation_id
        conversation = None if running is None else running.conversation
        said, language = summary.said, summary.language
        toast = None
        if conversation is not None and not current:
            line = " ".join(said.split())
            words = f"{self.pet(conversation)} {conversation.name} {_FINISHED[language]}"
            toast = self.notifier.notify("Orfeo", f"{words} {line}")
        return TurnAnswer(answer, said, language, current, conversation, summary.failure, toast)

    def abandon_approval(self, session: Session, call: str) -> tuple[Ruled | None, Session]:
        """Drop the tool call `call` once its hook stopped waiting (Claude Code has denied
        it by then): denied as one not confirmed in time when it was the one asked, which
        the next held then is; one only queued goes unsaid."""
        approving = session.approving
        session = session.abandoned(call, self.clock.now(), self.approve_window)
        if approving is None or approving.call != call:
            return None, session
        running = session.of(approving.conversation.id)
        language = Language.ES if running is None else running.language
        text = f"{_UNAPPROVED[language]} {_tool_text(approving.request)}"
        toast = self.notifier.notify("Orfeo", text)
        return Ruled(
            approving, allowed=False, toast_failure=toast, next_toast=self.asking(session)
        ), session

    def expire_approval(self, session: Session) -> tuple[Ruled | None, Session]:
        """Deny the tool call asked if its time ran out unanswered (D-137); the next held
        is asked."""
        session, approving = session.expire_approval(self.clock.now(), self.approve_window)
        if approving is None:
            return None, session
        running = session.of(approving.conversation.id)
        language = Language.ES if running is None else running.language
        text = f"{_UNAPPROVED[language]} {_tool_text(approving.request)}"
        toast = self.notifier.notify("Orfeo", text)
        return Ruled(
            approving, allowed=False, toast_failure=toast, next_toast=self.asking(session)
        ), session

    def _scene(self, heard: Match, session: Session) -> Execution:
        """Switch to the scene's profile, then run each of its steps as if said alone,
        under its own risk (D-112). Every step is checked before anything changes; once
        the profile is switched, a step that fails does not stop the others."""
        controls, scenes = self.controls, self.scenes
        if controls is None or scenes is None:
            return Failed(
                heard, None, Failure(f"{heard.intent.id} needs the daemon (orfeo daemon)")
            )
        name = heard.slots.get(SCENE_SLOT)
        scene = scenes.scene(name) if isinstance(name, str) else None
        if scene is None:
            return Failed(heard, None, Failure(f"no scene {name!r}"))
        steps = scene_matches(scene, self.catalog, heard.language)
        if isinstance(steps, list):
            return Failed(heard, None, Failure(f"scene {scene.name}: {'; '.join(steps)}"))
        done = [f"scene {scene.name}"]
        if scene.profile is not None:
            if (failure := controls.set_profile(scene.profile)) is not None:
                return Failed(heard, None, failure)
            done.append(f"profile {scene.profile}")
        ran, failed = self._steps(steps, session)
        if ran:
            done.append(f"ran {', '.join(step.intent.id for step in ran)}")
        if failed:
            failure = Failure(f"scene {scene.name}: {'; '.join(failed)}")
            return Failed(heard, None, failure, steps=ran)
        toast = self.notifier.notify("Orfeo", f"{_SCENE[_language(heard)]} {scene.name}")
        return Handled(heard, "; ".join(done), toast, steps=ran)

    def _steps(
        self, steps: tuple[Match, ...], session: Session
    ) -> tuple[tuple[Match, ...], list[str]]:
        """Run every step of a scene; those that ran, and why the others failed."""
        ran: list[Match] = []
        failed: list[str] = []
        for step in steps:
            match self._carry_out(step, _plan(step), session):
                case Failed() as failure:
                    failed.append(f"{step.intent.id}: {failure.told}")
                case Refused(reason=reason):
                    failed.append(f"{step.intent.id}: {reason}")
                case _:
                    ran.append(step)
        return tuple(ran), failed

    def _dictation(self, heard: Match, kind: MetaKind) -> Execution:
        """Latch dictation, or press the Return that sends, through the daemon's
        dictation (D-104)."""
        if self.writing is None:
            return Failed(
                heard, None, Failure(f"{heard.intent.id} needs the daemon (orfeo daemon)")
            )
        if kind is MetaKind.DICTATE_START:
            failure, detail = self.writing.latch(), "latched dictation"
        else:
            failure, detail = self.writing.send(), "pressed Return"
        if failure is not None:
            return Failed(heard, None, failure)
        return Handled(heard, detail)

    def _edit(self, heard: Match, text: str | None) -> Execution:
        """Rewrite what was just typed, or the selection, as the utterance says (D-092):
        the whole command is the instruction, but for the tail that sends the rewrite to
        the clipboard (D-125). The detail never holds either text."""
        if self.writing is None:
            return Failed(
                heard, None, Failure(f"{heard.intent.id} needs the daemon (orfeo daemon)")
            )
        instruction = command_text(text or "")
        copies = _copies(heard)
        if copies:
            # "Y cópialo" says where the rewrite goes, not how to rewrite.
            bare = before_tail(instruction, clipboard_tails(heard.intent.slots))
            instruction = instruction if bare is None else bare
        if not instruction:
            return Failed(heard, None, Failure("no instruction to rewrite by"))
        done = self.writing.edit(instruction, to_clipboard=copies)
        if isinstance(done, Failure):
            return Failed(heard, None, done)
        if done.copied:
            detail = f"copied a {done.what} to the clipboard ({done.chars} characters)"
        else:
            detail = f"typed a {done.what} ({done.chars} characters)"
        return Handled(heard, detail, rewrote=True)

    def _translate(self, heard: Match) -> Execution:
        """Type what was said, translated, where dictation goes (D-091). The detail
        names the language and the length, never the text."""
        if self.writing is None:
            return Failed(
                heard, None, Failure(f"{heard.intent.id} needs the daemon (orfeo daemon)")
            )
        text = heard.slots.get(TRANSLATE_TEXT_SLOT)
        target = heard.slots.get(TRANSLATE_LANGUAGE_SLOT)
        if not isinstance(text, str) or not isinstance(target, str):
            return Failed(heard, None, Failure("nothing to translate"))
        done = self.writing.translate(text, target)
        if isinstance(done, Failure):
            return Failed(heard, None, done)
        detail = f"typed a {done.what} into {target} ({done.chars} characters)"
        return Handled(heard, detail, rewrote=True)

    def _answer(
        self, heard: Match, kind: MetaKind, session: Session, text: str | None
    ) -> Execution:
        match kind:
            case MetaKind.ASK_DETAIL:
                return self._explain(heard, _question(text), None)
            case MetaKind.ASK_MORE:
                return self._more(heard, text, session)
            case MetaKind.ASK_SELECTION:
                return self._about_selection(heard, text)
            case MetaKind.ASK_SCREEN:
                return self._about_screen(heard, text)
            case MetaKind.ASK_WEB:
                return self._ask_web(heard, text)
            case _:
                return self._ask(heard, text)

    def _ask(self, heard: Match, text: str | None) -> Execution:
        question = _question(text)
        if not question:
            return Failed(heard, None, Failure("no question to answer"))
        if self.answers is None:
            return Failed(heard, None, Failure("no agent model: set [layers.agent]"))
        self._thinking(Working.AGENT)
        answer = self.answers.answer(question, _language(heard))
        if isinstance(answer, Failure):
            return Failed(heard, None, answer)
        return self._answered(heard, question, answer)

    def _about_selection(self, heard: Match, text: str | None) -> Execution:
        """A short answer about the selected text (D-111). The selection reaches the
        model only: never the history, a toast or the exchange "cuéntame más" expands."""
        question = _question(text)
        if not question:
            return Failed(heard, None, Failure("no question to answer"))
        if self.answers is None:
            return Failed(heard, None, Failure("no agent model: set [layers.agent]"))
        self._thinking(Working.AGENT)
        answer = self.answers.about(question, _language(heard))
        if isinstance(answer, Failure):
            return Failed(heard, None, answer)
        return self._answered(heard, question, answer)

    def _about_screen(self, heard: Match, text: str | None) -> Execution:
        """An answer about a screenshot of the focused window (D-111), which only the
        vision model sees: short, or long for the panel, as the model chose (D-115). It
        sets no exchange: "cuéntame más" would send what the vision model read off the
        screen to the agent layer, which `max_trust.screenshot` does not cap."""
        question = _question(text)
        if not question:
            return Failed(heard, None, Failure("no question to answer"))
        if self.screen is None:
            return Failed(heard, None, Failure("no vision model: set [layers.vision]"))
        language = _language(heard)
        self._thinking(Working.VISION)
        answer = self.screen.answer(question, language)
        if isinstance(answer, Failure):
            return Failed(heard, None, answer)
        if not answer.long:
            return self._answered(heard, question, answer, follows=False)
        text = answer.text
        note = _LONG_TOAST[language].format(n=len(text))
        toast = self.notifier.notify(question, f"{glance(text)}\n{note}")
        trust = farthest(heard.trust, answer.trust)
        return Answered(heard, question, text, toast, trust, long=True)

    def _ask_web(self, heard: Match, text: str | None) -> Execution:
        """A short answer from a web search (D-127): the query is what a template left
        for it, else the whole question. Neither it nor the results reach the history,
        a toast or a log; the answer's links travel with it, and with the exchange
        "cuéntame más" expands."""
        question = _question(text)
        if not question:
            return Failed(heard, None, Failure("no question to answer"))
        if self.web is None:
            return Failed(heard, None, Failure("no web lookups: set [layers.agent] and [search]"))
        said = heard.slots.get(WEB_QUERY_SLOT)
        query = said if isinstance(said, str) and said else question
        self._thinking(Working.SEARCH)
        answer = self.web.answer(question, query, _language(heard))
        if isinstance(answer, Failure):
            return Failed(heard, None, answer)
        return self._answered(heard, question, answer)

    def _answered(
        self,
        heard: Match,
        question: str,
        answer: Answer,
        *,
        follows: bool = True,
        offers: OfferSet | None = None,
    ) -> Answered:
        """A short answer, shown; `follows` keeps it for "cuéntame más" to expand. The
        toast lists `offers`, which the caller puts on the answer."""
        toast = self.notifier.notify(question, _with_offers(answer.text, offers))
        exchange = Exchange(question, answer.text, self.clock.now()) if follows else None
        trust = farthest(heard.trust, answer.trust)
        return Answered(
            heard, question, answer.text, toast, trust, exchange=exchange, sources=answer.sources
        )

    def _explain(self, heard: Match, question: str, earlier: Exchange | None) -> Execution:
        """A long answer (D-094): to `question`, or, with `earlier`, more on that answer,
        shown under its question."""
        if not question:
            return Failed(heard, None, Failure("no question to answer"))
        if self.answers is None:
            return Failed(heard, None, Failure("no agent model: set [layers.agent]"))
        language = _language(heard)
        self._thinking(Working.AGENT)
        answer = self.answers.explain(question, language, earlier)
        if isinstance(answer, Failure):
            return Failed(heard, None, answer)
        text = answer.text
        asked = question if earlier is None else earlier.question
        note = _LONG_TOAST[language].format(n=len(text))
        toast = self.notifier.notify(asked, f"{glance(text)}\n{note}")
        # No web answer's links: what the model writes here is from memory, not from them.
        exchange = Exchange(asked, text, self.clock.now())
        trust = farthest(heard.trust, answer.trust)
        return Answered(heard, asked, text, toast, trust, long=True, exchange=exchange)

    def _more(self, heard: Match, text: str | None, session: Session) -> Execution:
        """More on the agent's last answer, if it is recent (D-094)."""
        earlier = session.follows_up(self.clock.now())
        if earlier is None:
            failure = Failure(
                "no recent answer to say more about",
                said=trouble_said(Trouble.NO_RECENT_ANSWER, _language(heard)),
            )
            return Failed(heard, None, failure)
        return self._explain(heard, _question(text), earlier)

    def _read_aloud(self, heard: Match, session: Session, *, panel: bool) -> Execution:
        """Say the last answer shown again, as prose (D-098), in its own language
        (D-145), or with `panel` the panel's (D-147). Never its text in the history: the
        detail only says it was read."""
        shown = session.to_read(self.clock.now(), panel=panel)
        said = "" if shown is None else aloud(shown.text, long=shown.long)
        if shown is None or not said.strip():
            failure = Failure(
                "no answer to read", said=trouble_said(Trouble.NO_ANSWER_TO_READ, _language(heard))
            )
            return Failed(heard, None, failure)
        if self.voice is None:
            return Failed(heard, None, Failure("no voice: answers are said by the daemon"))
        failure = self.voice.read_aloud(said, shown.language)
        if failure is not None:
            return Failed(heard, None, failure)
        return Handled(heard, "read the answer aloud")

    def _sources(self, heard: Match, session: Session) -> Execution:
        """Open the last web answer in the panel with its sources (D-147): only a UI has
        a panel, and it opens it on this event, which carries the answer. The history
        keeps only that they were shown, never the answer or its links (D-127)."""
        if session.to_cite(self.clock.now()) is None:
            failure = Failure(
                "no sources to show", said=trouble_said(Trouble.NO_SOURCES, _language(heard))
            )
            return Failed(heard, None, failure)
        return Handled(heard, "showed the sources")

    def _timer(self, heard: Match, kind: MetaKind, text: str | None) -> Execution:
        timers = self.timers
        if timers is None:
            return Failed(
                heard, None, Failure(f"{heard.intent.id} needs the daemon (orfeo daemon)")
            )
        language = _language(heard)
        if kind is MetaKind.TIMER_STATUS:
            question = "" if text is None else command_text(text).strip()
            answer = status_text(timers.pending(), self.clock.now(), language)
            return Answered(heard, question, answer, self.notifier.notify(question, answer))
        if kind is MetaKind.TIMER_CANCEL:
            return self._cancel_timers(heard, timers, language)
        note = heard.slots.get(NOTE_SLOT) if kind is MetaKind.REMIND else None
        note = note if isinstance(note, str) else None
        if text is not None and says_clock_time(command_text(text), note):
            return Failed(heard, None, Failure(_CLOCK_TIME_REFUSED))
        try:
            length = timer_length(heard.slots)
            timer = timers.start(length, language, note)
        except TimerError as error:
            return Failed(heard, None, Failure(str(error)))
        toast = self.notifier.notify("Orfeo", set_text(timer, language))
        kind_word = "reminder" if timer.reminder else "timer"
        detail = f"{kind_word} {timer.id} set for {timer.length.total_seconds():g} s"
        return Handled(heard, detail, toast, timer=timer.id)

    def _cancel_timers(self, heard: Match, timers: Timers, language: Language) -> Execution:
        which = heard.slots.get(WHICH_SLOT)
        chosen = to_cancel(timers.pending(), Which(which) if which in set(Which) else Which.LAST)
        cancelled = tuple(t for t in chosen if timers.cancel(t.id) is not None)
        if not cancelled:
            failure = Failure(
                "no timer is pending", said=trouble_said(Trouble.NO_TIMER, _language(heard))
            )
            return Failed(heard, None, failure)
        toast = self.notifier.notify("Orfeo", cancelled_text(cancelled, language))
        ids = ", ".join(str(t.id) for t in cancelled)
        return Handled(heard, f"cancelled timer {ids}", toast)

    # --- to-dos and notes (D-200) -----------------------------------------------------

    def _todo(self, heard: Match, kind: MetaKind, text: str | None) -> Execution:  # noqa: PLR0911 - one return per to-do meta
        todos = self.todos
        if todos is None:
            return Failed(heard, None, Failure("no to-dos are kept here"))
        # Every day and hour said is the user's zone's (D-200).
        now = self.clock.now().astimezone()
        if kind is MetaKind.TODO_LIST:
            return self._todo_list(heard, todos, now, text)
        if kind is MetaKind.TODO_ADD:
            return self._todo_add(heard, todos, now)
        todo_id = _todo_id(heard)
        if todo_id is None:
            return Failed(heard, None, Failure(f"{heard.intent.id}: no to-do was named"))
        if kind is MetaKind.TODO_DONE:
            return self._todo_done(heard, todos, todo_id, now)
        if kind is MetaKind.TODO_STOP:
            return self._todo_stop(heard, todos, todo_id, now)
        return self._todo_later(heard, todos, todo_id, now)

    def _todo_done(self, heard: Match, todos: ToDos, todo_id: int, now: datetime) -> Execution:
        """Done: closed, or for a to-do that repeats, this time done and the to-do moved
        to its next time after both its due time and now (D-208)."""
        current = todos.get(todo_id)
        if isinstance(current, Failure):
            return Failed(heard, None, current)
        if current is None or current.repeat is None or current.due is None:
            return self._todo_changed(heard, todos.done(todo_id), Completed(todo_id), now)
        comes = current.repeat.after(max(current.due.astimezone(now.tzinfo), now))
        return self._todo_changed(heard, todos.advance(todo_id, comes), Advanced(todo_id), now)

    def _todo_stop(self, heard: Match, todos: ToDos, todo_id: int, now: datetime) -> Execution:
        """ "Ya no me lo recuerdes": a to-do that repeats stops, closed (D-208)."""
        current = todos.get(todo_id)
        if isinstance(current, Failure):
            return Failed(heard, None, current)
        if current is not None and current.open and current.repeat is None:
            said = trouble_said(Trouble.NOT_REPEATING, _language(heard))
            return Failed(heard, None, Failure(f"to-do {todo_id} does not repeat", said=said))
        return self._todo_changed(heard, todos.stop(todo_id), Stopped(todo_id), now)

    def _todo_later(self, heard: Match, todos: ToDos, todo_id: int, now: datetime) -> Execution:
        """Put off to the time said, keeping the to-do's own hour when only a day, or
        no time, was said (D-207); an undated one goes to nine. Said back."""
        current = todos.get(todo_id)
        if isinstance(current, Failure):
            return Failed(heard, None, current)
        keep = (
            None
            if current is None or current.due is None
            else current.due.astimezone(now.tzinfo).time()
        )
        try:
            due = due_from(heard.slots, now, keep) or tomorrow(now, keep)
        except DueError as error:
            return Failed(heard, None, Failure(str(error)))
        return self._todo_changed(heard, todos.postpone(todo_id, due), Postponed(todo_id), now)

    def _todo_changed(
        self,
        heard: Match,
        changed: ToDo | Failure | None,
        kept: Completed | Postponed | Advanced | Stopped,
        now: datetime,
    ) -> Execution:
        if isinstance(changed, Failure):
            return Failed(heard, None, changed)
        if changed is None:
            return Failed(heard, None, Failure(f"to-do {kept.todo} is not open"))
        language = _language(heard)
        match kept:
            case Completed():
                said, detail = done_text(changed, language), f"to-do {kept.todo} done"
            case Advanced():
                said = advanced_text(changed, now, language)
                detail = f"to-do {kept.todo} done this time{_due_detail(changed)}"
            case Stopped():
                said, detail = stopped_text(changed, language), f"to-do {kept.todo} stopped"
            case Postponed():
                said = postponed_text(changed, now, language)
                detail = f"to-do {kept.todo} put off{_due_detail(changed)}"
        toast = self.notifier.notify("Orfeo", said)
        return Handled(heard, detail, toast, said=said, kept=kept)

    def _todo_add(self, heard: Match, todos: ToDos, now: datetime) -> Execution:
        said_title = heard.slots.get(TODO_TITLE_SLOT)
        try:
            title = todo_title(said_title if isinstance(said_title, str) else "")
            repeats = repeat_from(heard.slots, now)
            repeat, due = repeats if repeats is not None else (None, due_from(heard.slots, now))
        except (ToDoError, DueError) as error:
            return Failed(heard, None, Failure(str(error)))
        language = _language(heard)
        added = todos.add(title, language, due, repeat=repeat)
        if isinstance(added, Failure):
            return Failed(heard, None, added)
        said = added_text(added, now, language)
        toast = self.notifier.notify("Orfeo", said)
        repeats = "" if added.repeat is None else ", repeats"
        detail = f"to-do {added.id} added{_due_detail(added)}{repeats}"
        return Handled(heard, detail, toast, said=said, kept=Added(added.id))

    def _todo_list(self, heard: Match, todos: ToDos, now: datetime, text: str | None) -> Execution:
        """The open to-dos, said, and listed as items: offers follow, and the one item of
        a list of one is the focus item (D-194)."""
        pending = todos.pending()
        if isinstance(pending, Failure):
            return Failed(heard, None, pending)
        answer = list_text(pending, now, _language(heard))
        items = tuple(todo.item(now) for todo in listed(pending))
        offers, listing = self._offering(heard, items, None)
        question = "" if text is None else command_text(text).strip()
        toast = self.notifier.notify(question or "Orfeo", _with_offers(answer, offers))
        return Answered(heard, question, answer, toast, items=items, offers=offers, listing=listing)

    def _later(self, heard: Match, text: str | None, session: Session) -> Execution:
        """ "Más tarde": the focus item put off by the intent of role `later` for its kind,
        as if that intent was heard pointing at it, with the time said, if any."""
        focused = session.in_focus(self.clock.now())
        if focused is None:
            minutes = f"{FOCUS_ITEM_WINDOW.total_seconds() / 60:g}"
            return Failed(
                heard,
                None,
                Failure(
                    f"{heard.intent.id} acts on the item last read or picked, and none was"
                    + f" in the last {minutes} minutes",
                    said=trouble_said(Trouble.NOTHING_PICKED, _language(heard)),
                ),
            )
        kind = focused.item.kind
        target = next(
            (
                intent
                for intent in self.catalog.runnable()
                if intent.role is Role.LATER and intent.acts_on == kind
            ),
            None,
        )
        if target is None:
            return Failed(
                heard,
                None,
                Failure(
                    f"nothing puts off a {bare(kind)}",
                    said=trouble_said(Trouble.CANNOT_ACT, _language(heard)),
                ),
            )
        slots = {name: value for name, value in heard.slots.items() if name in target.slots}
        found = Match(intent=target, slots=slots, language=heard.language, trust=heard.trust)
        done = self._from_focus(found, text or "", session)
        if done is None:
            return Failed(heard, None, Failure(f"{target.id} acts on no single item"))
        return _carried(done, heard)

    def _note(self, heard: Match, kind: MetaKind, text: str | None) -> Execution:
        notes = self.notes
        if notes is None:
            return Failed(heard, None, Failure(_NOTES_OFF))
        language = _language(heard)
        if kind is MetaKind.NOTE_SEARCH:
            query = heard.slots.get(NOTE_QUERY_SLOT)
            query = query if isinstance(query, str) else ""
            found = notes.search(query, _FOUND_NOTES)
            if isinstance(found, Failure):
                return Failed(heard, None, found)
            answer = found_text(found, query, language)
            question = "" if text is None else command_text(text).strip()
            return Answered(heard, question, answer, self.notifier.notify(question, answer))
        said_body = heard.slots.get(NOTE_TEXT_SLOT)
        try:
            note = note_from(
                said_body if isinstance(said_body, str) else "",
                self.clock.now(),
                language,
                self.note_tags,
            )
        except NoteError as error:
            return Failed(heard, None, Failure(refused_text(error, language)))
        written = notes.write(note)
        if isinstance(written, Failure):
            return Failed(heard, None, written)
        said = noted_text(note, language)
        toast = self.notifier.notify("Orfeo", said)
        kept = Noted(written.path, written.digest)
        return Handled(heard, "wrote a note in the vault", toast, said=said, kept=kept)

    def _switch(self, heard: Match, kind: MetaKind) -> Execution:
        if self.controls is None:
            return Failed(
                heard, None, Failure(f"{heard.intent.id} needs the daemon (orfeo daemon)")
            )
        controls = self.controls
        match kind:
            case MetaKind.PROFILE_SET:
                return self._profile(heard, controls)
            case MetaKind.VOICE_ON | MetaKind.VOICE_OFF:
                enabled = kind is MetaKind.VOICE_ON
                failure = controls.set_voice(enabled=enabled)
                return self._toggled(heard, "voice", failure, enabled=enabled)
            case MetaKind.SOUNDS_ON | MetaKind.SOUNDS_OFF:
                enabled = kind is MetaKind.SOUNDS_ON
                failure = controls.set_sounds(enabled=enabled)
                return self._toggled(heard, "sounds", failure, enabled=enabled)
            case _:
                return self._wake_word(heard, controls, enabled=kind is MetaKind.WAKE_WORD_ON)

    def _recent(self, limit: int = LOOKBACK) -> list[HistoryEntry] | Failure:
        try:
            return self.history.recent(limit)
        except OSError as error:
            return Failure(f"cannot read history: {_reason(error)}")

    def _repeat(self, heard: Match, session: Session) -> Execution:
        """Re-run the entry a request named (D-146), else the user's last command (D-203)."""
        entry = self.repeating
        if entry is None:
            entries = self._recent()
            if isinstance(entries, Failure):
                return Failed(heard, None, entries)
            entry = to_repeat(entries)
        if entry is None:
            failure = Failure(
                "nothing to repeat", said=trouble_said(Trouble.NOTHING_TO_REPEAT, _language(heard))
            )
            return Failed(heard, None, failure)
        if isinstance(entry, NotRepeatable):
            entry = self._held_in_place(entry, session, _language(heard))
        if isinstance(entry, NotRepeatable):
            return Failed(heard, None, _not_repeated(entry, _language(heard)))
        if isinstance(entry, Failure):
            return Failed(heard, None, entry)
        if was_held(entry):
            return self._repeat_held(heard, entry, session)
        return self._repeat_entry(heard, entry)

    def _repeat_held(self, heard: Match, entry: HistoryEntry, session: Session) -> Execution:
        """Repeat an action on an item the session held (D-203): on that same item, by its
        id, while it is still the focus item or listed, as "léeme ese correo" acts on
        it; else nothing runs, and the user is told why in their language."""
        intent_id = entry.intent_id or ""
        intent = self.catalog.get(intent_id) if intent_id in self.catalog else None
        ref = None if intent is None else ref_slot(intent)
        item_id = None if ref is None else entry.slots.get(ref.name)
        if intent is None or ref is None or not isinstance(item_id, str):
            return self._repeat_entry(heard, entry)
        held = self._still_held(session, ref.kind, item_id)
        if isinstance(held, Failure):
            return Failed(heard, None, held)
        if held is None:
            return Failed(heard, None, _not_held(intent, _language(heard)))
        rest = {name: value for name, value in entry.slots.items() if name != ref.name}
        try:
            slots = intent.bind(rest)
        except SlotValueError as error:
            return Failed(heard, None, Failure(f"cannot repeat {intent_id}: {error}"))
        language = (entry.language or _language(heard)).value
        found = Match(intent=intent, slots=slots, language=language)
        return _carried(self._on_item(found, ref, held, session, entry.text), heard)

    def _held_in_place(
        self, last: NotRepeatable, session: Session, language: Language
    ) -> HistoryEntry | NotRepeatable | Failure:
        """The action on a held item that `last` was recorded in place of (D-203), as the
        session kept it, in memory only: an entry to repeat on that item, while it is
        still held; why not, once a focus item would have lasted; else `last` as it is."""
        action = session.held_action
        entry = last.entry
        if (
            action is None
            or last.why is not Unrepeatable.ABOUT_ORFEO
            or not was_held(entry)
            or not _names_action(entry, action.match.intent.id)
        ):
            return last
        done = action.match
        if not action.current(self.clock.now()):
            return _not_held(done.intent, language)
        return replace(
            entry, intent_id=done.intent.id, language=_language(done), slots=done.slots, meta=None
        )

    def _still_held(self, session: Session, kind: str, item_id: str) -> FocusItem | Failure | None:
        """The item of `kind` and `item_id` the session still holds (D-203), or the item a
        to-do in focus was kept from, as "léeme ese correo" finds it (D-200)."""
        now = self.clock.now()
        if (held := session.holding(kind, item_id, now)) is not None:
            return held
        focused = session.in_focus(now)
        linked = None if focused is None else self._linked(focused.item, kind)
        if focused is None or not isinstance(linked, Item) or linked.id != item_id:
            return linked if isinstance(linked, Failure) else None
        return replace(focused, item=linked)

    def _repeat_entry(self, heard: Match, entry: HistoryEntry) -> Execution:  # noqa: PLR0911 - one return per kind of plan
        press = self._press_intent()
        if entry.layer is Layer.AGENT and press is not None and entry.intent_id == press.id:
            # Picked from a page read then: by its name it could be any other (D-249).
            said = _PLANNED_PRESS[_language(heard)]
            return Failed(heard, None, Failure("cannot repeat a press a plan made", said=said))
        original = self._rebuild(entry, _language(heard))
        if isinstance(original, Failure):
            return Failed(heard, None, original)
        planned = _plan(original, can_ask=self.confirms)
        match planned:
            case Failed():
                return replace(planned, via=heard)
            case Handle():
                failure = Failure(f"cannot repeat {entry.intent_id}: it is a meta intent")
                return Failed(heard, None, failure)
            case Call() if self.confirms and self.hands_free and was_looked(entry):
                return replace(self._asked(original, None, text=entry.text), via=heard)
            case Call(binding=binding, toast=toast):
                return _carried(self._call(original, binding, entry.text, toast=toast), heard)
            case Run() | Resolve() if self.confirms and self.hands_free and was_looked(entry):
                # A value a look read is said back again before it runs hands-free (D-123).
                argv = planned.argv if isinstance(planned, Run) else None
                return replace(self._asked(original, argv), via=heard)
            case _:
                done = self._act(original, planned, entry.text)
                return done if isinstance(done, Answered) else replace(done, via=heard)

    def _rebuild(self, entry: HistoryEntry, fallback: Language) -> Match | Failure:
        """The entry's match against the *current* catalog: risk and handlers apply anew."""
        intent_id = entry.intent_id or ""
        if intent_id not in self.catalog:
            return Failure(f"cannot repeat {intent_id}: it is no longer in the catalog")
        intent = self.catalog.get(intent_id)
        if picked := sorted(
            name for name in entry.slots if isinstance(intent.slots.get(name), RefSlot)
        ):
            # D-178: the result its items came from is its plan's, gone with it.
            return Failure(
                f"cannot repeat {intent_id}: {picked[0]} picked an item of a result its plan"
                + " had"
            )
        try:
            slots = intent.bind(entry.slots)
        except SlotValueError as error:
            return Failure(f"cannot repeat {intent_id}: {error}")
        language = entry.language or fallback
        return Match(intent=intent, slots=slots, language=language.value)

    def _misroute(self, heard: Match) -> Execution:
        entries = self._recent()
        if isinstance(entries, Failure):
            return Failed(heard, None, entries)
        entry = to_misroute(entries)
        if entry is None:
            return Failed(heard, None, Failure("nothing to mark as misrouted"))
        try:
            self.misroutes.append(Misroute(at=self.clock.now(), entry=entry))
        except OSError as error:
            return Failed(heard, None, Failure(f"misroute not recorded: {_reason(error)}"))
        toast = self.notifier.notify("Orfeo", f"{_NOTED[_language(heard)]} {entry.intent_id}")
        return Handled(heard, f"misroute of {entry.intent_id}", toast)

    def _help(self, heard: Match) -> Execution:
        language = _language(heard)
        body = format_cheat_sheet_toast(cheat_sheet(self.catalog, language))
        if (failure := self.notifier.notify(_YOU_CAN_SAY[language], body)) is not None:
            return Failed(heard, None, failure)
        return Handled(heard, f"showed the {language} cheat sheet")

    def _undo(self, heard: Match, session: Session) -> Execution:  # noqa: PLR0911 - one return per kind of undo
        """Run the undo of the newest undoable action, once (D-048); a timer's undo
        cancels it (D-085), typed text's takes it back (D-091)."""
        original = session.undoable
        if original is None:
            return Failed(
                heard,
                None,
                Failure(
                    "nothing to undo", said=trouble_said(Trouble.NOTHING_TO_UNDO, _language(heard))
                ),
            )
        if session.timer is not None:
            return self._untime(heard, original, session.timer)
        if session.rewrote:
            return self._unwrite(heard, original)
        if session.kept is not None:
            return self._unkeep(heard, original, session.kept)
        argvs = self._undo_argvs(original)
        match argvs:
            case Failed():
                return replace(argvs, via=heard)
            case None:
                return Failed(
                    heard,
                    None,
                    Failure(
                        "nothing to undo",
                        said=trouble_said(Trouble.NOTHING_TO_UNDO, _language(heard)),
                    ),
                )
            case _:
                pass
        for argv in argvs:
            if (failure := self.runner.run(argv)) is not None:
                return Failed(original, argv, failure, via=heard)
        words = _UNDONE[_language(heard)]
        toast = self.notifier.notify("Orfeo", f"{words} {original.intent.id}")
        *before, last = argvs
        return Ran(original, last, toast, via=heard, before=tuple(before))

    def _undo_argvs(self, original: Match) -> tuple[tuple[str, ...], ...] | Failed | None:
        """What undoes `original`: its rendered `undo` argv, or the steps its undo
        handler resolves from it (D-089)."""
        match original.intent.undo:
            case Handler(target=target):
                match self._resolve(original, target):
                    case Steps(argvs=argvs):
                        return argvs
                    case Reply() | Press() | Fill():
                        return Failed(original, None, Failure(f"{target}: undid nothing"))
                    case Refused(reason=reason):
                        return Failed(original, None, Failure(f"cannot undo: {reason}"))
                    case Failed(failure=failure):
                        return Failed(original, None, Failure(f"cannot undo: {failure}"))
            case _:
                try:
                    argv = undo_argv(original)
                except SlotValueError as error:
                    return Failed(original, None, Failure(f"cannot undo: {error}"))
                return None if argv is None else (argv,)

    def _untime(self, heard: Match, original: Match, timer_id: int) -> Execution:
        timer = None if self.timers is None else self.timers.cancel(timer_id)
        if timer is None:
            return Failed(heard, None, Failure(f"timer {timer_id} is no longer pending"))
        language = _language(heard)
        toast = self.notifier.notify("Orfeo", f"{_UNDONE[language]} {original.intent.id}")
        return Handled(
            heard,
            f"undo of {original.intent.id}: cancelled timer {timer_id}",
            toast,
            told=undid_said(Undid.TIMER_CANCELLED, language),
        )

    def _unkeep(self, heard: Match, original: Match, kept: Kept) -> Execution:
        """Take back a change to the to-dos or the notes (D-200)."""
        failure: Failure | None
        language = _language(heard)
        match kept:
            case Noted(path=path, digest=digest):
                notes = self.notes
                failure = (
                    Failure(_NOTES_OFF)
                    if notes is None
                    else notes.remove(WrittenNote(path, digest))
                )
                undid, told = "deleted the note", undid_said(Undid.NOTE_DELETED, language)
            case Reverse():
                failure, undid, told = self._unchange(kept, language)
            case Refill(target=field, before=before):
                failure = (
                    Failure(f"{original.intent.id}: nothing can type into fields")
                    if self.filler is None
                    else self.filler.restore(field, before)
                )
                shown = "a field" if kept.unsaid else kept_as(field)
                undid = f"put {shown} back as it was"
                told = undid_said(Undid.FIELD_RESTORED, language)
            case _:
                failure, undid, told = self._untodo(kept, language)
        if failure is not None:
            return Failed(heard, None, failure)
        toast = self.notifier.notify("Orfeo", f"{_UNDONE[language]} {original.intent.id}")
        return Handled(heard, f"undo of {original.intent.id}: {undid}", toast, told=told)

    def _unchange(self, kept: Reverse, language: Language) -> tuple[Failure | None, str, str]:
        """Take back a change made through a plugin's server, with the undo rendered
        when it was made (D-206): why not, the note the history keeps, and what a card
        says."""
        if self.mcp is None:
            return Failure(f"mcp {kept.tool}: no MCP client"), "", ""
        made = self.mcp.reverse(kept, language)
        if isinstance(made, Failure):
            return made, "", ""
        return None, f"called {made}", undid_said(Undid.REVERSED, language)

    def _untodo(self, kept: ToDoKept, language: Language) -> tuple[Failure | None, str, str]:
        """Take back a change to a to-do: why not, the note the history keeps, and what
        a card says, the to-do named by its title (D-201)."""
        todos = self.todos
        if todos is None:
            return Failure("no to-dos are kept here"), "", ""
        todo_id = kept.todo
        changed: ToDo | bool | Failure | None
        match kept:
            case Added():
                before = todos.get(todo_id)
                title = before.title if isinstance(before, ToDo) else None
                changed, undid = todos.remove(todo_id), f"removed to-do {todo_id}"
                said = undid_said(Undid.REMOVED, language, title)
            case Completed() | Stopped():
                changed, undid = todos.reopen(todo_id), f"reopened to-do {todo_id}"
                title = changed.title if isinstance(changed, ToDo) else None
                said = undid_said(Undid.REOPENED, language, title)
            case Advanced():
                changed, undid = todos.unadvance(todo_id), f"put to-do {todo_id} back"
                title = changed.title if isinstance(changed, ToDo) else None
                said = undid_said(Undid.PUT_BACK, language, title)
            case Postponed():
                changed, undid = todos.unpostpone(todo_id), f"put to-do {todo_id} back"
                title = changed.title if isinstance(changed, ToDo) else None
                said = undid_said(Undid.PUT_BACK, language, title)
        if isinstance(changed, Failure):
            return changed, undid, said
        if changed is None or changed is False:
            failure = Failure(
                f"to-do {todo_id} has changed since",
                said=trouble_said(Trouble.CHANGED_SINCE, language),
            )
            return failure, undid, said
        return None, undid, said

    def _unwrite(self, heard: Match, original: Match) -> Execution:
        failure = (
            Failure("nothing typed to take back") if self.writing is None else self.writing.revert()
        )
        if failure is not None:
            return Failed(heard, None, failure)
        language = _language(heard)
        toast = self.notifier.notify("Orfeo", f"{_UNDONE[language]} {original.intent.id}")
        return Handled(
            heard,
            f"undo of {original.intent.id}: took the typed text back",
            toast,
            told=undid_said(Undid.TEXT_TAKEN_BACK, language),
        )

    def _wake_word(self, heard: Match, controls: Controls, *, enabled: bool) -> Execution:
        if (failure := controls.set_wake_word(enabled=enabled)) is not None:
            return Failed(heard, None, failure)
        toast = self.notifier.notify("Orfeo", _WAKE_WORD[_language(heard), enabled])
        return Handled(heard, f"wake word {'on' if enabled else 'off'}", toast)

    def _toggled(
        self, heard: Match, what: str, failure: Failure | None, *, enabled: bool
    ) -> Execution:
        """The voice or the earcons switched, or why not (D-142)."""
        if failure is not None:
            return Failed(heard, None, failure)
        toast = self.notifier.notify("Orfeo", _TOGGLED[what, _language(heard), enabled])
        return Handled(heard, f"{what} {'on' if enabled else 'off'}", toast)

    def _profile(self, heard: Match, controls: Controls) -> Execution:
        name = heard.slots.get(PROFILE_SLOT)
        if not isinstance(name, str):
            return Failed(heard, None, Failure("no profile was named"))
        if (failure := controls.set_profile(name)) is not None:
            return Failed(heard, None, failure)
        toast = self.notifier.notify("Orfeo", f"{_PROFILE[_language(heard)]} {name}")
        return Handled(heard, f"profile {name}", toast)

    # --- the agent's plans (D-116) ------------------------------------------------

    def _act_on(self, heard: Match, session: Session, text: str | None) -> Execution:
        """Start a plan for what was said: the agent chooses each step, and each is
        carried out as if said alone."""
        request = _question(text)
        if not request:
            return Failed(heard, None, Failure("nothing to do"))
        planner = self.planner
        budget = None if planner is None else planner.budget()
        if planner is None or budget is None:
            return Failed(heard, None, Failure("no agent model: set [layers.agent]"))
        course = Course(
            act=heard,
            request=request,
            left=budget,
            hands_free=self.hands_free,
            trust=heard.trust,
            began=self.clock.now(),
        )
        if self.plans is not None:
            self.plans.started(course)
        return self._go_on(planner, course, (), session, None)

    def _go_on(  # noqa: PLR0911, PLR0912, PLR0913, PLR0915 - one return per way a plan ends; the plan, and where it goes on from
        self,
        planner: Planner,
        course: Course,
        steps: tuple[Execution, ...],
        session: Session,
        via: Match | None,
        *,
        first: PlanStep | None = None,
        before: Course | None = None,
        fresh: bool = False,
        moved: bool = False,
    ) -> Acted:
        """Turn after turn until the plan ends or a step waits for a confirmation. The
        clock runs from here: what a held step waited is not counted. `first` is a step
        already chosen, carried out before any turn (D-249). After a step just confirmed,
        `before` is the plan before it, `fresh` says that it read the page again, and `moved`
        that it may have left another window in focus."""
        mark = self.clock.now()
        unrecorded: list[str] = []
        before = before or course
        while True:
            if self._stopped():
                return self._ended(course, steps, PlanEnd.CANCELLED, via, unrecorded)
            if first is not None:
                asked, first = first, None
            else:
                if course.page_read and not fresh and course.spent() is None:
                    course, mark = self._repaged(course, mark)
                if not moved and self._lost_focus(before, course.page):
                    say = self._focus_words(course)
                    end = PlanEnd.CANCELLED
                    return self._ended(course, steps, end, via, unrecorded, say=say)
                fresh = moved = False
                if (end := course.spent()) is not None:
                    return self._ended(course, steps, end, via, unrecorded)
                course = before = course.seeing(self._desktop_now())
                self._thinking(Working.AGENT)
                turn = planner.turn(course)
                now = self.clock.now()
                spent, mark = (now - mark).total_seconds(), now
                course = course.turned(spent, None if isinstance(turn, Failure) else turn.trust)
                if self._stopped():
                    # A reply that came after the stop is dropped, whatever it said.
                    return self._ended(course, steps, PlanEnd.CANCELLED, via, unrecorded)
                match turn:
                    case Failure() as failure:
                        out = course.spent() is PlanEnd.BUDGET
                        end = PlanEnd.BUDGET if out else PlanEnd.FAILED
                        return self._ended(course, steps, end, via, unrecorded, failure=failure)
                    case PlanDone(say=say, cannot=cannot):
                        end = PlanEnd.CANNOT if cannot else PlanEnd.DONE
                        # Why it gave up stands over what it read last (D-246).
                        said = say if cannot else ""
                        say = said or self._last_words(course, steps, say)
                        return self._ended(course, steps, end, via, unrecorded, say=say)
                    case PlanLook() | PlanStep() | PlanUnusable() | PlanAsk() as asked:
                        pass
            aside = self._aside(course, asked, steps, (via, unrecorded))
            if isinstance(aside, Acted):
                return aside
            if isinstance(aside, Course):
                course, mark = aside, self.clock.now()
                fresh = isinstance(asked, PlanLook) and asked.look.target is Target.CONTROLS
                continue
            chosen: PlanStep = aside
            if course.typed and course.redoes(chosen.match) and owes_play(course):
                # Not done, as another step asked for twice is: only the search is (D-252).
                course = self._ruled_out(course, chosen.match.intent, _TYPED)
                mark = self.clock.now()
                continue
            step, said_back = chosen.match, (bool(chosen.looked), bool(chosen.picked))
            if (stop := self._stop_before(course, steps, chosen)) is not None:
                end, say = stop
                return self._ended(course, steps, end, via, unrecorded, say=say)
            done, course = self._step(chosen, course, session)
            if (ended := self._halted(course, steps, done, (via, unrecorded))) is not None:
                return ended
            if isinstance(done, Asked):
                if done.pressing is not None:
                    # The page was read again for it; the wait that follows costs nothing.
                    course = _spent(course, mark, self.clock.now())
                self._report(course, step, _unnamed(course, step, done), said_back)
                return Acted(
                    course.act,
                    steps,
                    None,
                    held=done,
                    course=course,
                    trust=course.trust,
                    via=via,
                    unrecorded=_unrecorded(unrecorded),
                    looks=course.looks,
                    lookups=course.lookups,
                )
            steps = (*steps, done)
            stuck = isinstance(done, Failed) and course.stuck(step, done.told)
            course = self._stepped(course, step, done, unrecorded, said_back)
            fresh, moved = course.page_read and _touched(done), _moved(step, done)
            if (end := PlanEnd.STUCK if stuck else _step_end(done)) is not None:
                say = self._stuck_words(course, steps) if stuck else ""
                return self._ended(course, steps, end, via, unrecorded, say=say)

    def _desktop_now(self) -> Desktop | None:
        return None if self.desktop is None else self.desktop.now()

    def _repaged(self, course: Course, mark: datetime) -> tuple[Course, datetime]:
        """The plan with the controls as they are now (D-246), none when they cannot be
        read, and its clock: all since `mark` is spent, so the turn has what is left."""
        page = self._read_page(course)
        now = self.clock.now()
        course = course.repaged(None if isinstance(page, Failure) else page)
        return _spent(course, mark, now), now

    def _read_page(self, course: Course) -> Page | Failure | None:
        """The controls as they are now, as `course` reads them; None with no reader."""
        read = None if self.pages is None else self.pages.now(course.said)
        return course.uncovered(read) if isinstance(read, Page) else read

    def _lost_focus(self, course: Course, now: Page | Failure | None) -> bool:
        """Whether another window has the focus than the one whose page `course` read
        (D-249): of another process, or, when nothing can be read of it, of another app."""
        page = course.page
        if page is None:
            return False
        if isinstance(now, Page):
            return page.pid is not None and now.pid is not None and now.pid != page.pid
        desktop = self._desktop_now()
        was = None if course.desktop is None else course.desktop.focused
        focused = None if desktop is None else desktop.focused
        return was is not None and focused is not None and focused.app != was.app

    def _page_now(self, course: Course) -> Page | Failure:
        """The page right before a press or a fill in it: the plan's list is a model's turn
        old (D-246). `_FOCUS_LOST` when it is another window's (D-249)."""
        page = self._read_page(course)
        if self._lost_focus(course, page):
            return _FOCUS_LOST
        return Failure("the page cannot be read here") if page is None else page

    def _focus_words(self, course: Course) -> str:
        done = [said_as(step) or step.intent.id for step in course.acts]
        return focus_lost_words(course.language, done)

    def _halted(
        self,
        course: Course,
        steps: tuple[Execution, ...],
        done: Execution,
        ended: tuple[Match | None, list[str]],
        *,
        held: bool = False,
    ) -> Acted | None:
        """The plan ended by a press or a fill that was not made (D-249): another window
        had the focus, or the plan had pressed that control. None for any other step."""
        via, unrecorded = ended
        if not isinstance(done, Failed) or done.failure not in _HALTS:
            return None
        course = course.traced(
            action_step(done.match, StepOutcome.REFUSED, str(done.failure), held=held)
        )
        if done.failure is _FOCUS_LOST:
            end, say = PlanEnd.CANCELLED, self._focus_words(course)
        else:
            end, say = PlanEnd.LIMIT, _already_words(course, done.match)
        return self._ended(course, steps, end, via, unrecorded, say=say)

    def _step(self, asked: PlanStep, course: Course, session: Session) -> tuple[Execution, Course]:
        """Carry a step out, or hold it for a confirmation (`Asked`): a red one, a
        yellow one hands-free (D-116), one with a value a look read (D-123), one that
        picked items of an earlier result (D-178), a press the rule holds (D-249). The
        course comes back with the page a press or a fill read again."""
        step, names, refs = asked.match, asked.looked, asked.picked
        if (wanted := _picked_control(course, asked)) is not None:
            return self._press_listed(step, wanted, course)
        looked = looked_text(step, names) if names else None
        picked = picked_text(step, refs, course.items) if refs else None
        if (looked is not None or picked is not None) and not self.confirms:
            # Nobody can hear the value said back, as for a red step.
            return Refused(step, Refusal.NEEDS_CONFIRMATION), course
        risk = step.intent.risk
        if self.confirms and needs_voice(
            risk, hands_free=course.hands_free, looked=bool(names), picked=bool(refs)
        ):
            return self._hold(step, course, (looked, picked)), course
        return self._carry_on(step, _plan(step), course, session)

    def _carry_on(
        self, step: Match, planned: Plan | Failed, course: Course, session: Session
    ) -> tuple[Execution, Course]:
        """Carry out a step nothing holds; a fill only in the window the plan read."""
        page, name = course.page, step.slots.get(FIELD_SLOT)
        if step.intent.action != Handler(FILL_HANDLER):
            page = None
        if page is not None and isinstance(name, str) and page.fields_named(name):
            return self._fill_listed(step, name, course)
        done = self._carry_out(
            step,
            planned,
            session,
            course.request,
            opened=course.opened,
            in_plan=True,
            window=None if page is None else page.pid,
        )
        return done, course

    def _fill_listed(
        self, step: Match, name: str, course: Course
    ) -> tuple[Handled | Failed, Course]:
        """Fill the field the planner picked from the page (D-246), found again by that
        name among those the page lists now."""
        page = self._page_now(course)
        if isinstance(page, Failure):
            return Failed(step, None, page), course
        course = course.repaged(page)
        fill = listed_fill(page, name, step)
        if isinstance(fill, Failure):
            return Failed(step, None, fill), course
        done = self._fill(step, fill, toast=True)
        if isinstance(done, Handled) and isinstance(done.kept, Refill):
            unsaid = not says(course.said, name)
            return replace(done, kept=replace(done.kept, unsaid=unsaid)), course
        return done, course

    def _press_listed(
        self, step: Match, wanted: PlacedControl, course: Course
    ) -> tuple[Handled | Failed | Refused | Asked, Course]:
        """Press the control the planner picked from the page (D-249): that one, found
        again where it was, never another its name fits. The rule decides whether it is
        pressed at once or held, hands-free too; held, it is refused where nobody can
        confirm it."""
        page = self._page_now(course)
        if isinstance(page, Failure):
            return Failed(step, None, page), course
        course, found = course.repaged(page), listed_press(page, wanted)
        if isinstance(found, Failure):
            return Failed(step, None, found), course
        placed, control = found
        if course.has_pressed(pressed_of(placed, page)):
            return Failed(step, None, _PRESSED), course
        verdict = plan_press(
            placed, page, request=course.said, home=course.home, filled=course.filled
        )
        if verdict.hold is Hold.FREE:
            return self._press(step, control, toast=True), course
        if not self.confirms:
            return Refused(step, Refusal.NEEDS_CONFIRMATION), course
        if self.log is not None:
            self.log(f"a plan's press held: {verdict.row}")
        course = replace(course, asked=placed, ending=verdict.hold is Hold.LAST)
        return self._ask_press(step, control, plan_context(course)), course

    def _press_confirmed(self, step: Match, course: Course) -> tuple[Handled | Failed, Course]:
        """Press the very control the question named, on the very page (D-249): the same
        press on another mail deletes another mail."""
        page, asked, before = self._page_now(course), course.asked, course.page
        if isinstance(page, Failure):
            return Failed(step, None, page), course
        changed = replace(_CHANGED, said=_CHANGED_SAID[course.language])
        if asked is None or before is None or _where(page) != _where(before):
            return Failed(step, None, changed), course
        found = listed_press(page, asked)
        if isinstance(found, Failure):
            return Failed(step, None, replace(found, said=changed.said)), course
        placed, control = found
        now = plan_press(placed, page, request=course.said, home=course.home, filled=course.filled)
        if now.hold is Hold.LAST and not course.ending:
            # What was confirmed was a lesser press.
            return Failed(step, None, changed), course
        return self._press(step, control, toast=True), course.repaged(page)

    def _touch_on(
        self, pending: Pending, course: Course, heard: Match | None, session: Session
    ) -> Acted:
        """A press or a fill in a page was confirmed: made only in the window it was asked
        for, then the plan goes on, or ends as `_resume` says."""
        started = self.clock.now()
        step = pending.match
        if pending.pressing is not None:
            done, course = self._press_confirmed(step, course)
        else:
            planned = _plan(step, confirmed=True)
            done, course = self._carry_on(step, planned, course, session)
        course = _spent(course, started, self.clock.now())
        if (ended := self._halted(course, (), done, (heard, []), held=True)) is not None:
            return ended
        said_back = (pending.looked is not None, pending.picked is not None)
        return self._resume(course, step, done, heard, session, said_back=said_back)

    def _choice(
        self,
        course: Course,
        ask: PlanAsk,
        steps: tuple[Execution, ...],
        ended: tuple[Match | None, list[str]],
    ) -> Course | Acted | PlanStep:
        """A press whose control is the user's to choose (D-249): the one their words name,
        else the one kept for the site, else asked. Where nobody can be asked, the plan
        gives up and says what must be chosen."""
        via, unrecorded = ended
        page = course.page
        offered = {} if page is None else {n: page.numbered(n) for n in ask.controls}
        placed = {n: found for n, found in offered.items() if found is not None}
        if (
            page is None
            or not placed
            or len(placed) != len(offered)
            or ask.intent.action != Handler(PRESS_HANDLER)
        ):
            return self._ruled_out(course, ask.intent, _NOT_LISTED)
        names = {n: found.control.name for n, found in placed.items()}
        step = Match(ask.intent, {}, course.act.language, Layer.AGENT, ask.trust)
        if (number := self._chosen_before(course, page.host, ask, names)) is not None:
            return _presses(step, number, names[number])
        if course.actions >= course.max_actions:
            return self._ended(course, steps, PlanEnd.LIMIT, via, unrecorded)
        shown = tuple(names)[:MAX_CHOICES]
        options = tuple(names[n] for n in shown)
        if not self.confirms:
            say = must_choose_words(course.language, options)
            return self._ended(course, steps, PlanEnd.CANNOT, via, unrecorded, say=say)
        now = self.clock.now()
        deadline = now + self.select_window
        how = _SELECT_HOW[course.language].format(s=f"{self.select_window.total_seconds():g}")
        toast = self.notifier.notify(which_question(course.language, options), how)
        return Acted(
            course.act,
            steps,
            None,
            selecting=Selecting(step, course, ask.kind, shown, options, now, deadline),
            course=course,
            trust=course.trust,
            via=via,
            toast_failure=toast,
            unrecorded=_unrecorded(unrecorded),
            looks=course.looks,
            lookups=course.lookups,
        )

    def _chosen_before(
        self, course: Course, host: str, ask: PlanAsk, names: Mapping[int, str]
    ) -> int | None:
        """The one control of `names` nothing need be asked about: the only one, the one
        the user's words name, or the one kept for this site. A memory that cannot be read
        keeps none."""
        said = [
            n
            for n, name in names.items()
            if named_in(course.request, name) or any(says(a, name) for a in course.answers)
        ]
        if len(names) == 1 or said:
            only = said or list(names)
            return only[0] if len(only) == 1 else None
        kept = self.memory.choice(host, ask.kind) if self.memory is not None and host else None
        if kept is None or isinstance(kept, Failure):
            return None
        same = [n for n, name in names.items() if name.split() == kept.name.split()]
        return same[0] if len(same) == 1 else None

    def _selected(self, selected: Selected, session: Session) -> Execution:
        """The user said which (D-249): kept for the site, counted as said, and pressed as
        any press is, then the plan goes on."""
        selecting = selected.selecting
        course, name = selecting.plan, selecting.names[selected.number - 1]
        course = replace(course, answers=(*course.answers, name))
        host = "" if course.page is None else course.page.host
        unkept = None
        if self.memory is not None and host:
            unkept = self.memory.remember(KeptChoice(host, selecting.kind, name))
        problems = [] if unkept is None else [f"choice not kept: {unkept}"]
        if (planner := self.planner) is None:
            return self._ended(course, (), PlanEnd.FAILED, selected.heard, problems)
        step = _presses(selecting.match, selecting.controls[selected.number - 1], name)
        acted = self._go_on(planner, course, (), session, selected.heard, first=step)
        return _also_unrecorded(acted, problems)

    def _aside(  # noqa: PLR0911 - one return per kind of answer
        self,
        course: Course,
        asked: PlanLook | PlanStep | PlanUnusable | PlanAsk,
        steps: tuple[Execution, ...],
        ended: tuple[Match | None, list[str]],
    ) -> Course | Acted | PlanStep:
        """What a turn that is no action to carry out came to: a look taken or held
        (D-123), a step whose text only points refused (D-136), or a tool the model
        could not fill ruled out (D-232), as is one no plan may run, whatever the planner
        answers: among them a press of a control its page does not list (D-246). A step to
        carry out comes back as it was, and a choice of the user's as the press it came to,
        or a question (D-249)."""
        via, unrecorded = ended
        match asked:
            case PlanUnusable(intent=intent, why=why):
                return self._ruled_out(course, intent, why)
            case PlanLook(look=look) if look.target is Target.CONTROLS:
                return self._look_controls(course, look)
            case PlanLook(look=look):
                return self._looking(course, look, steps, via, unrecorded)
            case PlanAsk():
                return self._choice(course, asked, steps, ended)
            case PlanStep() if _picked_control(course, asked) is not None:
                return asked
            case PlanStep(match=step) if (why := never_a_tool(step.intent)) is not None:
                return self._ruled_out(course, step.intent, why)
            case PlanStep(match=step, looked=names):
                text = pointer(step, names)
                return asked if text is None else self._pointing(course, step, text, steps, ended)

    def _pointing(
        self,
        course: Course,
        step: Match,
        text: str,
        steps: tuple[Execution, ...],
        ended: tuple[Match | None, list[str]],
    ) -> Course | Acted:
        """A step whose text only points at the selection or the screen is refused and
        runs nothing (D-136): the model is told once to read it first, or to copy what
        it read; asked again, the plan ends there, and the user hears why."""
        via, unrecorded = ended
        refusal = pointer_refusal(read=course.looks > course.lookups)
        course = course.traced(action_step(step, StepOutcome.REFUSED, refusal))
        if course.pointed:
            said = pointer_refused(course.language, text)
            return self._ended(
                course, steps, PlanEnd.REFUSED, via, unrecorded, say=said, failure=Failure(refusal)
            )
        return course.refused_pointer(observation(step, Seen.REFUSED, refusal))

    def _looking(
        self,
        course: Course,
        look: Look,
        steps: tuple[Execution, ...],
        via: Match | None,
        unrecorded: list[str],
    ) -> Course | Acted:
        """The plan after a look it asked for, or how it ends here: past `MAX_LOOKS`,
        or held to ask first, hands-free (D-123). A web lookup is never held: its query
        is what was just said aloud, and a value it finds is confirmed anyway (D-127).

        A lookup after a read is refused and nothing is sent (D-129). The model is told
        once, with the step that does search for what was read; asked again, the plan
        ends there, and the user hears why (D-132)."""
        if look.target is Target.WEB and (refusal := course.refuses_lookup()) is not None:
            if course.told:
                said = lookup_refused(course.language)
                return self._ended(
                    course,
                    steps,
                    PlanEnd.REFUSED,
                    via,
                    unrecorded,
                    say=said,
                    failure=Failure(refusal),
                )
            if self.plans is not None:
                self.plans.looked(LookReport(look.target, "refused", refusal))
            course = course.traced(look_step(look.target, StepOutcome.REFUSED, reason=refusal))
            return course.refused_lookup(look_observation(look, None, refusal))
        if (end := course.refuses_look()) is not None:
            return self._ended(course, steps, end, via, unrecorded)
        if look.target is Target.WEB:
            return self._lookup(course, look)
        if self.confirms and course.hands_free:
            return self._hold_look(course, look, steps, via, unrecorded)
        return self._look(course, look)

    def _resume(  # noqa: PLR0913 - the step, what came of it, and what was said back
        self,
        course: Course,
        step: Match,
        done: Execution,
        heard: Match | None,
        session: Session,
        *,
        said_back: tuple[bool, bool] = (False, False),
    ) -> Acted:
        """A held step was confirmed and has run: a red one ends the plan, since its
        confirmation named only it; a yellow one lets the plan go on (D-116), and so
        does one whose looked values (D-123) or picked items (D-178) the confirmation
        named, even when it failed, unless that leaves the plan stuck (D-232). A press that
        sends or deletes ends it as a red one does (D-249)."""
        unrecorded: list[str] = []
        before = course
        failed = isinstance(done, Failed)
        stuck = isinstance(done, Failed) and course.stuck(step, done.told)
        course = self._stepped(course, step, done, unrecorded, said_back, held=True)
        end = _step_end(done)
        if end is None and (step.intent.risk is Risk.RED or course.ending):
            end = PlanEnd.FAILED if failed else PlanEnd.DONE
        if end is None and stuck:
            say = self._stuck_words(course, (done,))
            return self._ended(course, (done,), PlanEnd.STUCK, heard, unrecorded, say=say)
        planner = self.planner
        if end is None and planner is None:
            end = PlanEnd.FAILED
        if end is not None or planner is None:
            say = (done.failure.said or "") if isinstance(done, Failed) and course.ending else ""
            end = end or PlanEnd.FAILED
            return self._ended(course, (done,), end, heard, unrecorded, say=say)
        fresh, moved = course.page_read and _touched(done), _moved(step, done)
        acted = self._go_on(
            planner, course, (done,), session, heard, before=before, fresh=fresh, moved=moved
        )
        return _also_unrecorded(acted, unrecorded)

    def _hold(
        self, step: Match, course: Course, said_back: tuple[str | None, str | None]
    ) -> Asked | Refused | Failed:
        """A step that waits for "confirmo": the question states it, the plan, the
        values a look read and the items it picked."""
        argv: tuple[str, ...] | None = None
        if isinstance(step.intent.action, Command):
            try:
                argv = step.intent.action.render(step.slots)
            except SlotValueError as error:
                return Failed(step, None, Failure(str(error)))
        return self._asked(
            step, argv, plan_context(course), said_back, course.opened, items=course.items
        )

    def _look(self, course: Course, look: Look) -> Course:
        """Take a look and tell the model what it read, or why nothing (D-123). The
        plan goes on either way. Nothing it read is shown, logged or recorded."""
        started = self.clock.now()
        read: str | Failure
        if self.looker is None:
            read = Failure("nothing can be read here")
        elif look.target is Target.SELECTION:
            read = self.looker.selection()
        else:
            self._thinking(Working.VISION)
            read = self.looker.screen(look.question, course.language, budget=course.left)
        spent = (self.clock.now() - started).total_seconds()
        if isinstance(read, Failure):
            seen, sources = look_observation(look, None, str(read)), ()
            report = LookReport(look.target, "refused", str(read))
            kept = look_step(look.target, StepOutcome.REFUSED, reason=str(read))
        else:
            seen, sources = look_observation(look, read), look_sources(look, read)
            report = LookReport(look.target, "looked")
            kept = look_step(look.target, StepOutcome.LOOKED, read=len(read))
        if self.plans is not None:
            self.plans.looked(report)
        return course.looked(seen, sources, spent).traced(kept)

    def _look_controls(self, course: Course, look: Look) -> Course:
        """Read the controls of the window in focus for the turns to come, once what the
        plan opened has loaded, or tell the model why not (D-246). The plan goes on
        either way. It is never held, and counts toward no limit but the turns and the
        time. No name or title is shown, logged or recorded, only how much was read."""
        started = self.clock.now()
        if self.pages is not None and course.actions:
            self.pages.settle(self._stopped)
        page = (
            Failure("the controls of a window cannot be read here")
            if self.pages is None
            else self.pages.now(course.said)
        )
        spent = (self.clock.now() - started).total_seconds()
        if isinstance(page, Failure):
            why = str(page)
            course = course.unpaged(look_observation(look, None, why), spent)
            report = LookReport(look.target, "refused", why)
            kept = look_step(look.target, StepOutcome.REFUSED, reason=why)
        else:
            course = course.paged(page, PAGE_SEEN, spent)
            report = LookReport(look.target, "looked")
            kept = look_step(look.target, StepOutcome.LOOKED, read=len(page_text(page)))
        if self.plans is not None:
            self.plans.looked(report)
        return course.traced(kept)

    def _lookup(self, course: Course, look: Look) -> Course:
        """Search the web and tell the model what it found, or why nothing (D-127). The
        plan goes on either way. Neither the query nor the results are shown, logged or
        recorded. One after a read never gets here (`_looking`, D-129)."""
        started = self.clock.now()
        found: Found | Missed | Failure
        if self.looker is None:
            found = Failure("nothing can be looked up here")
        else:
            self._thinking(Working.SEARCH)
            found = self.looker.web(look.question, course.language, budget=course.left)
        spent = (self.clock.now() - started).total_seconds()
        if isinstance(found, Found):
            seen = lookup_observation(look, found.results)
            report = LookReport(look.target, "looked")
            sources = result_sources(found.results)
            course = course.looked(seen, sources, spent, web=True, trust=found.trust)
            course = course.traced(look_step(look.target, StepOutcome.LOOKED, read=len(seen)))
        else:
            failure, trust = (
                (found.failure, found.trust) if isinstance(found, Missed) else (found, None)
            )
            seen = look_observation(look, None, str(failure))
            report = LookReport(look.target, "refused", str(failure))
            course = course.looked(seen, (), spent, web=True, trust=trust)
            course = course.traced(look_step(look.target, StepOutcome.REFUSED, reason=str(failure)))
        if self.plans is not None:
            self.plans.looked(report)
        return course

    def _hold_look(
        self,
        course: Course,
        look: Look,
        steps: tuple[Execution, ...],
        via: Match | None,
        unrecorded: list[str],
    ) -> Acted:
        """A plan the wake word started asks before it looks (D-123)."""
        language = course.language
        how = _CONFIRM_HOW[language].format(s=f"{self.confirm_window.total_seconds():g}")
        question = look_question(look.target, language)
        toast = self.notifier.notify(question, f"{plan_context(course)}\n{how}")
        held = Asked(course.act, None, toast, plan=plan_context(course), look=look.target)
        if self.plans is not None:
            self.plans.looked(LookReport(look.target, "pending"))
        return Acted(
            course.act,
            steps,
            None,
            held=held,
            course=course.wait(look),
            trust=course.trust,
            via=via,
            unrecorded=_unrecorded(unrecorded),
            looks=course.looks,
            lookups=course.lookups,
        )

    def _look_on(self, course: Course, look: Look, heard: Match | None, session: Session) -> Acted:
        """A look was confirmed: take it, and go on with the plan."""
        course = self._look(course, look)
        planner = self.planner
        if planner is None:
            return self._ended(course, (), PlanEnd.FAILED, heard, [])
        return self._go_on(planner, course, (), session, heard)

    def _stepped(  # noqa: PLR0913 - the step, what came of it, and how it was asked
        self,
        course: Course,
        step: Match,
        done: Execution,
        unrecorded: list[str],
        said_back: tuple[bool, bool] = (False, False),
        *,
        held: bool = False,
    ) -> Course:
        """Record a step that was carried out, show it, and tell the model what came of
        it. A looked step is recorded as any, with its values (D-123), and so is one
        that picked items, with their ids (D-178). The items a reply carried reach the
        model only when its text does: a private reply keeps them too. After a press or a
        fill in a plan that reads the page, the page is read again, and the model is told
        what changed (D-249)."""
        looked, picked = said_back
        kept = _unnamed(course, step, done, confirmed=held)
        entry = self._entered(history_entry(course.request, kept, at=self.clock.now()))
        via = VIA_LOOK if looked else VIA_PICK if picked else VIA_AGENT
        detail = via if entry.detail is None else f"{via}; {entry.detail}"
        try:
            self.history.append(replace(entry, detail=detail))
        except OSError as error:
            unrecorded.append(f"step not recorded: {_reason(error)}")
        self._report(course, step, kept, said_back)
        waited = self.clock.now() if held and self.pages is not None else None
        self._settled(course, step, done)
        course, saw = self._saw(course, done)
        if waited is not None:
            # The clock of a held step's plan starts only once it goes on (`_go_on`).
            course = _spent(course, waited, self.clock.now())
        seen, text = _seen(done)
        answered = done if isinstance(done, Answered) and seen is Seen.ANSWERED else None
        items, trust = (answered.items, answered.trust) if answered is not None else ((), None)
        if answered is not None and answered.data is not None:
            seen_text = tool_observation(step, answered.data, shown_items(items))
        else:
            told = _quoted(step) if course.page_read else step
            seen_text = observation(told, seen, text, shown_items(items)) + saw
        return course.acted(
            step,
            seen_text,
            ran=isinstance(done, Ran),
            items=items,
            trust=trust,
            sources=() if answered is None else answered.read,
            failed=text if seen is Seen.FAILED else None,
            answered=answered is not None,
        ).traced(_episode_step(step, done, held=held))

    def _saw(self, course: Course, done: Execution) -> tuple[Course, str]:
        """The plan after a press or a fill it made in a page: the control counted, the
        page as it is now, and what changed in it, as the model reads it."""
        before = course.page
        if not course.page_read or not _touched(done):
            return course, ""
        course = _touches(course, done)
        if self.pages is None or course.ending:
            return course, ""
        read = self._read_page(course)
        after = read if isinstance(read, Page) else None
        saw = "" if before is None else f"; {page_change(before, after)}"
        return course.repaged(after), saw

    def _settled(self, course: Course, step: Match, done: Execution) -> None:
        """Wait for what a step started to show (D-241), and, in a plan that reads the
        controls, for the page it launched or filled to load (D-246): any other plan
        waits only when it looks. One a press just ended waits for nothing (D-249)."""
        if course.ending:
            return
        launched = isinstance(done, Ran) and launches(step, (*done.before, done.argv))
        if launched and self.desktop is not None:
            self.desktop.settle(course.desktop, self._stopped)
        if self.pages is not None and course.page_read and (launched or _touched(done)):
            self.pages.settle(self._stopped, _awaited(course, step, done))
            pressed = isinstance(done, Handled) and done.pressed is not None
            if (
                pressed
                and self.desktop is not None
                and silent(course)
                and asks_play(course.request)
            ):
                self.desktop.settle_sound(self._stopped)

    def _report(
        self,
        course: Course,
        step: Match,
        done: Execution,
        said_back: tuple[bool, bool] = (False, False),
    ) -> None:
        if self.plans is None:
            return
        if isinstance(done, Handled | Failed | Refused | Answered | Asked):
            # Without a name the user never said (`_unnamed`).
            step = done.match
        argv: tuple[str, ...] | None = None
        detail: str | None = None
        match done:
            case Ran(argv=argv):
                outcome = "ran"
            case Answered():
                outcome = "answered"
            case Handled(detail=detail):
                outcome = "ran"
            case Asked(argv=argv, summary=summary, looked=values, picked=picked):
                outcome, detail = "pending", describe(step, argv, summary, values, picked)
            case Failed() as failed:
                outcome, argv, detail = "failed", failed.argv, failed.told
            case Refused(reason=reason):
                outcome, detail = "refused", reason.value
            case _:
                outcome = "ran"
        index = course.actions + 1
        looked, picked = said_back
        report = StepReport(
            index, step, outcome, argv, detail, step.trust, looked=looked, picked=picked
        )
        self.plans.stepped(report)

    def _ended(  # noqa: PLR0913 - what a plan ending reports, each its own
        self,
        course: Course,
        steps: tuple[Execution, ...],
        end: PlanEnd,
        via: Match | None,
        unrecorded: list[str],
        *,
        say: str = "",
        failure: Failure | None = None,
    ) -> Acted:
        toast = None
        if say:
            toast = self.notifier.notify(course.request, say)
        if (unkept := self._keep_episode(course, end)) is not None:
            unrecorded.append(str(unkept))
        return Acted(
            course.act,
            steps,
            end,
            say,
            failure,
            trust=course.trust,
            via=via,
            toast_failure=toast,
            unrecorded=_unrecorded(unrecorded),
            looks=course.looks,
            lookups=course.lookups,
        )

    def plan_dropped(self, question: Question) -> Failure | None:
        """Keep the plan `question` held a step of, ended there unconfirmed (D-230):
        cancelled, run out of time, or interrupted. Nothing for any other question."""
        if isinstance(question, Selecting):
            asked = action_step(question.match, StepOutcome.DENIED, held=True)
            return self._keep_episode(question.plan.traced(asked), PlanEnd.DENIED)
        if not isinstance(question, Pending) or question.plan is None:
            return None
        course = question.plan
        if course.waiting is not None:
            held = look_step(course.waiting.target, StepOutcome.DENIED)
        else:
            held = action_step(question.match, StepOutcome.DENIED, held=True)
        return self._keep_episode(course.traced(held), PlanEnd.DENIED)

    def _keep_episode(self, course: Course, end: PlanEnd) -> Failure | None:
        if self.memory is None:
            return None
        failure = self.memory.keep(episode(course, end, self.clock.now()))
        return None if failure is None else Failure(f"plan not kept: {failure}")

    def _stop_before(
        self, course: Course, steps: tuple[Execution, ...], chosen: PlanStep
    ) -> tuple[PlanEnd, str] | None:
        """Why the plan ends before `step`, and what it says, if it does. Asked for a
        result it already read, just now (D-188) or earlier in the plan (D-237), right
        after another read, the planner has nothing more to do: the plan is done, and
        says what it read last. Asked for an action it already carried out, the same
        slots, it is done too, and does it once (D-239). Asked for the step that just
        failed again, it is stuck, and says what it tried (D-232). Any other repeat, or
        the actions spent, is the plan's limit. A press is told apart by its control, since
        two may have one name: of one already pressed, it ends the plan, saying only that
        (D-249)."""
        step, wanted = chosen.match, _picked_control(course, chosen)
        if wanted is not None and course.page is not None:
            if course.has_pressed(pressed_of(wanted, course.page)):
                return PlanEnd.LIMIT, _already_words(course, step)
            return (PlanEnd.LIMIT, "") if course.actions >= course.max_actions else None
        if (_read(steps) and course.reread(step)) or course.redoes(step):
            return PlanEnd.DONE, self._last_words(course, steps, "")
        end = course.refuses(step)
        if end is PlanEnd.STUCK:
            return end, self._stuck_words(course, steps)
        return None if end is None else (end, "")

    def _stuck_words(self, course: Course, steps: tuple[Execution, ...]) -> str:
        """What a plan that ended stuck says (D-232): the steps that failed as a card
        names them, why the last one failed in the user's words when Orfeo knows them,
        and the steps that did run."""
        language = course.language
        tried = [said_as(failing.step) or failing.step.intent.id for failing in course.failures]
        failed = next((done for done in reversed(steps) if isinstance(done, Failed)), None)
        if failed is not None:
            unnamed = _unnamed(course, failed.match, failed)
            failed = unnamed if isinstance(unnamed, Failed) else failed
        why = None if failed is None else failed.shown
        if why == trouble_said(None, language):
            why = None
        done = [
            said_as(execution.match) or execution.match.intent.id
            for execution in steps
            if isinstance(execution, Ran | Handled | Answered)
        ]
        return stuck_words(language, tried, why, done)

    def _ruled_out(self, course: Course, intent: Intent, why: str) -> Course:
        """A tool the model chose and could not fill, even told why (D-229): it runs
        nothing, is kept in the episode as refused, and is out until a step does its part
        (D-232, D-244). No event: no step was shown."""
        tried = Match(intent, {}, course.act.language, Layer.AGENT)
        return course.ruled_out(intent.id, why).traced(action_step(tried, StepOutcome.REFUSED, why))

    def _last_words(self, course: Course, steps: tuple[Execution, ...], say: str) -> str:
        """What a plan done says (D-187): after a tool whose result the agent answers
        from (`answer: model`), that answer to the request, from the result, as outside
        a plan; else the planner's own sentence. The planner's sentence says what was
        done, so "léeme el primero" ended in "te leí el correo" with nothing read. With
        no answer to be had, the planner's sentence stands."""
        last = steps[-1] if steps else None
        if not isinstance(last, Answered) or last.data is None or self.results is None:
            return say
        binding = last.match.intent.action
        if not isinstance(binding, McpBinding) or not binding.result.answer:
            return say
        if binding.result.aloud:
            return last.answer or say
        language = course.language
        self._thinking(Working.AGENT)
        asked = binding.result.request.get(language, course.request)
        answer = self.results.from_result(asked, last.data, language)
        return say if isinstance(answer, Failure) else answer.text

    def _stopped(self) -> bool:
        return self.plans is not None and self.plans.stopped()


def _spent(course: Course, since: datetime, now: datetime) -> Course:
    return replace(course, left=max(course.left - (now - since).total_seconds(), 0.0))


_FOCUS_LOST = Failure("another window took the focus; nothing was done in it")
_PRESSED = Failure("the plan had pressed that control already")
_HALTS = (_FOCUS_LOST, _PRESSED)
"""Why a press or a fill was not made, which end their plan rather than go back to the
model."""
_CHANGED = Failure("the page changed since the question; nothing was pressed")
_NOT_LISTED = "it names controls the page does not list"
_TYPED = "it typed that already; what the request asks to play is still to be pressed"


def _picked_control(course: Course, asked: PlanStep) -> PlacedControl | None:
    """The control a planned press names by its number in the plan's page (D-249); None for
    any other step, and for a press of nothing listed, which no plan may run."""
    if asked.match.intent.action != Handler(PRESS_HANDLER) or asked.control is None:
        return None
    return None if course.page is None else course.page.numbered(asked.control)


def _presses(step: Match, number: int, name: str) -> PlanStep:
    return PlanStep(replace(step, slots={TARGET_SLOT: name}), step.trust, control=number)


def _in_page(pending: Pending, course: Course) -> bool:
    """Whether a held step acts in the page its plan read: a press, or a fill."""
    filling = pending.match.intent.action == Handler(FILL_HANDLER)
    return pending.pressing is not None or (filling and course.page is not None)


def _where(page: Page) -> tuple[int | None, str, str]:
    return page.pid, page.host, page.title


def _touched(done: Execution) -> bool:
    """Whether a step pressed a control or filled a field."""
    return isinstance(done, Handled) and (done.pressed is not None or isinstance(done.kept, Refill))


def _moved(step: Match, done: Execution) -> bool:
    """Whether a step may have left another window in focus (D-249): a press, a launch,
    or whatever it asked of the compositor."""
    if isinstance(done, Ran):
        return moves_focus(step, (*done.before, done.argv))
    return isinstance(done, Handled) and done.pressed is not None


def _awaited(course: Course, step: Match, done: Execution) -> Callable[[PageRead], bool] | None:
    """What a page shows once a search just typed in it lists its results (D-252); None
    for any other step."""
    page, typed = course.page, step.slots.get(VALUE_SLOT)
    if page is None or not isinstance(typed, str):
        return None
    match done:
        case Handled(kept=Refill(target=field)):
            placed = _at(page, field.path)
            if asks_search(course.request) or (placed is not None and placed.search):
                return partial(results_shown, before=page, typed=typed)
        case _:
            pass
    return None


def _touches(course: Course, done: Execution) -> Course:
    """The plan with the control or the field `done` acted on, as its page has it: a
    search box is not among the fields filled (D-249)."""
    page = course.page
    match done:
        case Handled(pressed=Pressable(path=path)):
            placed = None if page is None else _at(page, path)
            if page is None or placed is None:
                return course
            return course.presses(pressed_of(placed, page))
        case Handled(kept=Refill(target=field)):
            placed = None if page is None else _at(page, field.path)
            course = course.types()
            return course if placed is not None and placed.search else course.fills(field.name)
        case _:
            return course


def _at(page: Page, path: tuple[int, ...]) -> PlacedControl | None:
    return next((placed for placed in page.controls if placed.control.path == path), None)


def _already_words(course: Course, step: Match) -> str:
    name = step.slots.get(TARGET_SLOT)
    if not isinstance(name, str) or not says(course.said, name):
        name = None
    return already_pressed_words(course.language, name)


def _also_unrecorded(acted: Acted, problems: list[str]) -> Acted:
    if not problems:
        return acted
    earlier = [] if acted.unrecorded is None else [str(acted.unrecorded)]
    return replace(acted, unrecorded=_unrecorded([*problems, *earlier]))


def _unnamed(  # noqa: PLR0911 - one return per kind of outcome
    course: Course, step: Match, done: Execution, *, confirmed: bool = False
) -> Execution:
    """`done` as the history and the events keep it: a fill or a press whose field or
    control the planner picked among a page's, under a name the user never said, without
    that name (D-246). A press `confirmed` in a question that named its control keeps it,
    but a row's, which is content, and kept by its place (D-249)."""
    presses = step.intent.action == Handler(PRESS_HANDLER)
    if not course.page_read or not (presses or step.intent.action == Handler(FILL_HANDLER)):
        return done
    named_in = TARGET_SLOT if presses else FIELD_SLOT
    name = step.slots.get(named_in)
    match done:
        case Handled(pressed=Pressable(private=True)) | Asked(pressing=Pressable(private=True)):
            named = False
        case _:
            named = isinstance(name, str) and says(course.said, name)
            named = named or (presses and confirmed and course.asked is not None)
    if named or not isinstance(name, str):
        return done
    slots = {slot: value for slot, value in step.slots.items() if slot != named_in}
    match done:
        case Handled(pressed=Pressable() as control):
            return replace(done, match=replace(step, slots=slots), detail=_press_kept(control))
        case Asked(pressing=Pressable() as control):
            kept = _press_kept(control).replace("pressed", "press", 1)
            return replace(done, match=replace(step, slots=slots), summary=kept, ask=None)
        case Failed(failure=failure) if presses:
            # A failure to press names nothing of the page, but `said`, for a card, does.
            unnamed = Failure(failure.message)
            return replace(done, match=replace(step, slots=slots), failure=unnamed)
        case Handled():
            return replace(done, match=replace(step, slots=slots), detail="filled a field")
        case Failed():
            failure = Failure("a field of the page could not be filled")
            return replace(done, match=replace(step, slots=slots), failure=failure)
        case Answered() | Refused():
            return replace(done, match=replace(step, slots=slots))
        case _:
            return done


def _press_kept(control: Pressable) -> str:
    """What a record says of a press without its name: its role, or a row's place."""
    if control.private:
        return pressed_detail(control)
    role = role_shown(control.role)
    return f"pressed {'an' if role[0] in 'aeiou' else 'a'} {role}"


def _quoted(step: Match) -> Match:
    """`step` as the planner reads it back: a field's or a control's name, which the page
    wrote, cleaned and quoted as the page's list shows it (D-246)."""
    match step.intent.action:
        case Handler(target=target) if target == FILL_HANDLER:
            slot = FIELD_SLOT
        case Handler(target=target) if target == PRESS_HANDLER:
            slot = TARGET_SLOT
        case _:
            return step
    name = step.slots.get(slot)
    if not isinstance(name, str):
        return step
    return replace(step, slots={**step.slots, slot: f"«{name_shown(name)}»"})


def _read(steps: tuple[Execution, ...]) -> bool:
    """Whether the last step was a tool's result the agent answers from (D-187)."""
    return bool(steps) and isinstance(steps[-1], Answered) and steps[-1].data is not None


def _step_end(done: Execution) -> PlanEnd | None:
    """A step that was refused ends its plan; nothing is rolled back. One that failed
    does not: the model reads why and chooses again (D-232)."""
    match done:
        case Refused():
            return PlanEnd.REFUSED
        case _:
            return None


def _seen(done: Execution) -> tuple[Seen, str]:
    match done:
        case Answered(private=True):
            return Seen.KEPT, ""
        case Answered(answer=answer):
            return Seen.ANSWERED, answer
        case Failed() as failed:
            return Seen.FAILED, failed.told
        case Refused(reason=reason):
            return Seen.REFUSED, reason.value
        case Ran(note=str(note)):
            return Seen.RAN, note
        case _:
            return Seen.RAN, ""


def _unrecorded(problems: list[str]) -> Failure | None:
    return Failure("; ".join(problems)) if problems else None


def _episode_step(step: Match, done: Execution, *, held: bool) -> EpisodeStep:
    match done:
        case Answered():
            return action_step(step, StepOutcome.ANSWERED, held=held)
        case Failed(failure=failure):
            return action_step(step, StepOutcome.FAILED, str(failure), held=held)
        case Refused(reason=reason):
            return action_step(step, StepOutcome.REFUSED, reason.value, held=held)
        case _:
            return action_step(step, StepOutcome.RAN, held=held)


_PLAN_OUTCOMES: Mapping[PlanEnd | None, Outcome] = {
    None: Outcome.PENDING,
    PlanEnd.CANNOT: Outcome.FAILED,
    PlanEnd.FAILED: Outcome.FAILED,
    PlanEnd.STUCK: Outcome.FAILED,
    PlanEnd.REFUSED: Outcome.REFUSED,
    PlanEnd.CANCELLED: Outcome.REFUSED,
    PlanEnd.DENIED: Outcome.REFUSED,
}


def _plan_detail(acted: Acted) -> str:
    count = len(acted.steps)
    steps = f"plan of {count} step{'' if count == 1 else 's'}"
    looks = acted.looks - acted.lookups
    if looks:
        steps += f", {looks} look{'' if looks == 1 else 's'}"
    if acted.lookups:
        steps += f", {acted.lookups} lookup{'' if acted.lookups == 1 else 's'}"
    if acted.end is None:
        return f"{steps}; awaiting confirmation"
    if acted.failure is not None:
        return f"{steps}; {acted.end}: {acted.failure}"
    return f"{steps}; {acted.end}"


def describe(
    match_: Match,
    argv: tuple[str, ...] | None,
    summary: str | None = None,
    looked: str | None = None,
    picked: str | None = None,
) -> str:
    """The exact action, as a confirmation question shows it: id and what the handler
    says it does (D-110), or id and argv, or the handler; then the values a look read,
    in full (D-123), and the items it picked, by label (D-178)."""
    return "; ".join(
        part for part in (_described(match_, argv, summary), looked, picked) if part is not None
    )


def _described(match_: Match, argv: tuple[str, ...] | None, summary: str | None) -> str:
    intent = match_.intent
    if summary is not None:
        return f"{intent.id}: {summary}"
    if argv is not None:
        return f"{intent.id}: {shlex.join(argv)}"
    match intent.action:
        case Handler(target=target):
            return f"{intent.id} ({target})"
        case Meta(kind=kind):
            return f"{intent.id} (meta {kind})"
        case McpBinding(tool=tool):
            return f"{intent.id} (mcp {tool})"
        case _:
            return intent.id


def option_text(match_: Match) -> str:
    """One option of a choice as its question shows it: the intent and its slot values,
    dictated words left out (D-091)."""
    private = match_.intent.private_slots
    values = (KEPT_OUT if name in private else str(value) for name, value in match_.slots.items())
    return " ".join([match_.intent.id, *values])


def question_matches(question: Question) -> tuple[Match, ...]:
    """What an open question would run: the held match, the press a plan asks about, or
    the two options."""
    return question.choice.options if isinstance(question, Choosing) else (question.match,)


def question_text(question: Question) -> str:
    """The open question in a few words: the held intent, or "a / b" for a choice."""
    return _ids(question_matches(question))


def _ids(matches: tuple[Match, ...]) -> str:
    return " / ".join(match_.intent.id for match_ in matches)


def _chosen(choosing: Choosing, said: Match) -> Match | None:
    number = said.slots.get(OPTION_SLOT)
    return choosing.choice.option(number) if isinstance(number, str) else None


def _plan(match_: Match, *, can_ask: bool = False, confirmed: bool = False) -> Plan | Failed:
    try:
        return plan(match_, can_ask=can_ask, confirmed=confirmed)
    except SlotValueError as error:
        return Failed(match_, None, Failure(str(error)))


def _language(match_: Match) -> Language:
    return Language(match_.language)


def _not_held(intent: Intent, language: Language) -> Failure:
    """Why `intent` is not repeated: the item it acted on is no longer held (D-203)."""
    ref = ref_slot(intent)
    kind = "item" if ref is None else bare(ref.kind)
    return Failure(
        f"cannot repeat {intent.id}: the {kind} it acted on is no longer in focus or listed",
        said=_NOT_HELD[language],
    )


def _names_action(entry: HistoryEntry, intent_id: str) -> bool:
    """Whether `entry` was recorded in place of `intent_id`, which it carried out: its
    detail says "via <id>" or "confirmed <id>"."""
    named = {f"{verb} {intent_id}" for verb in ("via", *_VIA.values())}
    return not named.isdisjoint((entry.detail or "").split("; "))


def _not_repeated(last: NotRepeatable, language: Language) -> Failure:
    # A cancellation is recorded under what was said to cancel, not what it cancelled.
    named = None if last.why is Unrepeatable.CANCELLED else last.entry.intent_id
    command = named or "the last command"
    return Failure(f"cannot repeat {command}: {last.why}", said=_CANNOT_REPEAT[last.why, language])


def _replaced(failure: Failure, heard: Match) -> Failure:
    """A button's listing replaced since (`_numbers_of`), told in the language heard."""
    return replace(failure, said=trouble_said(Trouble.LIST_REPLACED, _language(heard)))


def _question(text: str | None) -> str:
    """What the agent is asked: the utterance without wake word or courtesy."""
    return "" if text is None else command_text(text).strip()


def _meta_kind(match_: Match) -> MetaKind | None:
    action = match_.intent.action
    return action.kind if isinstance(action, Meta) else None


def _via(execution: Execution) -> Match | None:
    if isinstance(execution, Cancelled | Offered | Turned | Ruled):
        return None
    return execution.via


def _carried(done: Execution, via: Match | None) -> Execution:
    """`done`, carried out by `via` (a "sí", a "dos", a repeat), which the history then
    records it under: an action, and a tool call whatever came of it (D-181). A meta
    intent and a handler's reply are recorded as themselves."""
    if isinstance(done, Handled | Answered) and isinstance(done.match.intent.action, McpBinding):
        return replace(done, via=via)
    if isinstance(done, Handled | Cancelled | Offered | Answered | Acted):
        return done
    return replace(done, via=via)


def _typed_due(
    typed: str, adding: Intent | None, now: datetime
) -> tuple[str, datetime | None, Recurrence | None]:
    """A typed to-do's title, due time and repeat: the date that ends it, if `adding`
    takes one and it names a time to come, or how often when `adding` takes that
    (D-208); else the whole text, undated, since a typed title that merely ends in a
    date ("comprar pan hoy") is still a title (D-205)."""
    slot = None if adding is None else adding.slots.get(WHEN_SLOT)
    if not isinstance(slot, DateSlot):
        return typed, None, None
    split = trailing_date(typed, repeat=slot.repeat)
    if split is None:
        return typed, None, None
    title, when = split
    try:
        repeats = repeat_from({WHEN_SLOT: when}, now) if slot.repeat else None
        if repeats is not None:
            repeat, due = repeats
            return title, due, repeat
        due = due_from({WHEN_SLOT: when}, now)
    except DueError:
        return typed, None, None
    return title, due, None


def _role_said(heard: Match) -> Role | None:
    """The role `item_act` or `focus_act` names in its slot; `focus_read`'s is read
    (D-203)."""
    if _meta_kind(heard) is MetaKind.FOCUS_READ:
        return Role.READ
    said = heard.slots.get(ITEM_ROLE_SLOT)
    return Role(said) if isinstance(said, str) else None


def _acted_on(done: Execution, item: Item, reached: str | None = None) -> Execution:
    """`done`, as having acted on `item`, reached as `reached` says (D-193)."""
    if isinstance(done, Ran | Handled | Failed | Answered):
        return replace(done, on=item, reached=reached)
    return done


def _kept(done: Ran | Handled) -> bool:
    return isinstance(done, Handled) and done.kept is not None


def _todo_id(heard: Match) -> int | None:
    """The to-do the match's ref slot names, by its id; None when it names none."""
    ref = ref_slot(heard.intent)
    value = None if ref is None else heard.slots.get(ref.name)
    if not isinstance(value, str) or not value.isascii() or not value.isdigit():
        return None
    return int(value)


def _due_detail(todo: ToDo) -> str:
    """When a to-do is due, as the history says it: never its title."""
    return "" if todo.due is None else f", due {todo.due.isoformat(timespec='minutes')}"


def _batch(match_: Match) -> bool:
    """Whether `match_` acted on several items at once, through a ref slot that takes
    them (D-178)."""
    return any(
        isinstance(spec, RefSlot) and spec.multiple and name in match_.slots
        for name, spec in match_.intent.slots.items()
    )


@dataclass(frozen=True, slots=True)
class _SaidBack:
    """A notifier that names `item` first in each toast: an item reached without its
    name is said back (D-193)."""

    notifier: Notifier
    item: Item

    def notify(self, summary: str, body: str) -> Failure | None:
        return self.notifier.notify(summary, said_back(body, self.item))


def _on(done: Execution, item: Item) -> Execution:
    """`done`, acting on `item`, which an answer says back first (D-178)."""
    match done:
        case Answered(spoken=spoken, answer=answer):
            return replace(
                done, on=item, reached=VIA_OFFER, spoken=said_back(spoken or answer, item)
            )
        case Ran() | Handled() | Failed():
            return replace(done, on=item, reached=VIA_OFFER)
        case _:
            return done


def _taken(  # noqa: PLR0913 - what was open, what was said and done, when and how
    offers: OfferSet | None,
    listing: Listing | None,
    said: Match | Choice | None,
    done: Execution | None,
    *,
    at: datetime,
    via: Via,
) -> Taken | None:
    """The record of the action `said` took on an item of the open listing, if it took
    one (D-201): by the item's number and a role, "la tres hecha", or by a verb alone
    on the item picked from it, "hecho", "más tarde". Its position and whether it was
    suggested come from the listing; the offer's number, when an open offer was that
    same action on that item."""
    if (
        listing is None
        or not isinstance(said, Match)
        or not isinstance(done, Ran | Handled | Failed | Answered)
        or done.on is None
    ):
        return None
    match _meta_kind(said):
        case MetaKind.ITEM_ACT | MetaKind.FOCUS_ACT | MetaKind.FOCUS_READ:
            role = _role_said(said)
            if role is None:
                return None
        case MetaKind.LATER:
            role = Role.LATER
        case _:
            return None
    item = done.on
    position = listing.number_of(item)
    listed = None if position is None else listing.numbered(position)
    if listed is None:
        return None
    picked = listed.suggested
    offer = next(
        (
            n
            for n, one in enumerate(() if offers is None else offers.offers, start=1)
            if one.role is role and one.item.id == item.id and one.item.kind == item.kind
        ),
        None,
    )
    return Taken(
        at=at,
        offered_at=listing.made,
        offer=offer,
        via=via,
        role=role,
        kind=item.kind,
        position=position,
        suggested=picked is not None and picked.role is role,
    )


def _with_offers(body: str, offers: OfferSet | None) -> str:
    """A toast's `body` and the offers after it, one a line, each with the phrase that
    takes it (D-194, D-201)."""
    if offers is None:
        return body
    lines = (f"{offer.text} · «{offer.take}»" for offer in offers.offers)
    return "\n".join((body, *lines))


_TODO_KEPT = (Added, Completed, Postponed, Advanced, Stopped)
"""Every change to a to-do a session keeps for "deshaz" (`ToDoKept`)."""


def _kept_listing(session: Session, listing: Listing) -> ToDosListed:
    kept = session.listed(listing)
    return ToDosListed(kept.listing or listing, kept, relisted=True)


def _changed_todos(execution: Execution, before: Session) -> bool:
    """Whether `execution` changed the to-dos: kept a change to one, or took back the
    one `before` held (D-200)."""
    if not isinstance(execution, Handled):
        return False
    if _undid(execution):
        return isinstance(before.kept, _TODO_KEPT)
    return isinstance(execution.kept, _TODO_KEPT)


def _undid(execution: Execution) -> bool:
    """Whether an undo was tried: what it could undo is spent, whatever came of it."""
    if isinstance(execution, Cancelled | Offered | Turned | Ruled):
        return False
    return _meta_kind(_via(execution) or execution.match) is MetaKind.UNDO


def _undictated(text: str, execution: Execution) -> str:
    """The utterance without the words it dictated (D-091), whichever reading heard
    them: the match, the meta utterance that carried it out, a choice's both options."""
    if isinstance(execution, Offered):
        readings = list(execution.choice.options)
    else:
        readings = [found for found in (execution.match, _via(execution)) if found is not None]
    for found in readings:
        text, _ = kept_private(text, found.slots, found.intent.private_slots)
    return text


def _reason(error: OSError) -> str:
    return error.strerror or str(error)


def history_entry(text: str, execution: Execution | None, *, at: datetime) -> HistoryEntry:  # noqa: PLR0912, PLR0915 - one branch per kind of execution
    """One history entry per utterance (D-041).

    An action carried out by a meta utterance (a repeat, a "sí", an undo) is recorded
    under that meta intent, with the argv it ran and "repeat of <id>", "confirmed <id>"
    or "undo of <id>" as detail: the next "otra vez" skips it and finds the original.
    An utterance that cancelled a pending match ran nothing, whatever it said.
    """
    if execution is None:
        return HistoryEntry(at=at, text=text, outcome=Outcome.NO_MATCH)
    details: list[str] = []
    argv: tuple[str, ...] | None = None
    toast_failure: Failure | None = None
    heard: Match | None = execution.match
    match execution:
        case Ran(argv=argv, toast_failure=toast_failure, before=before, note=note):
            outcome = Outcome.RAN
            details.extend(f"after {shlex.join(step)}" for step in before)
            if note is not None:
                details.append(note)
        case Handled(detail=detail, toast_failure=toast_failure):
            outcome = Outcome.RAN
            details.append(detail)
        case Asked(toast_failure=toast_failure):
            outcome = Outcome.PENDING
            details.append("awaiting confirmation")
        case Refused(reason=reason):
            outcome = Outcome.REFUSED
            details.append(reason.value)
        case Failed(argv=argv, failure=failure):
            outcome = Outcome.FAILED
            details.append(str(failure))
        case Cancelled(pending=pending, toast_failure=toast_failure):
            outcome = Outcome.NO_MATCH if heard is None else Outcome.REFUSED
            details.append(f"{CANCELLED_PENDING} {pending.match.intent.id}; ran nothing")
        case Offered(choice=choice, toast_failure=toast_failure):
            outcome = Outcome.PENDING
            details.append(f"{OFFERED} {_ids(choice.options)}")
        case Answered(toast_failure=toast_failure, tool=tool):
            # The answer itself stays out: the history records what was said and done.
            outcome = Outcome.RAN
            details.append("answered" if tool is None else f"answered by {tool}")
        case Acted(toast_failure=toast_failure) as acted:
            # The agent's words stay out too; each step has its own entry (D-116).
            outcome = _PLAN_OUTCOMES.get(acted.end, Outcome.RAN)
            details.append(_plan_detail(acted))
        case Turned(conversation=conversation):
            # `run` keeps turns out of the history; under no intent, should one get here.
            heard = None
            outcome = Outcome.NO_MATCH
            details.append(f"turn of session {conversation.id}")
        case Ruled(approving=approving, further=Approving()):
            outcome = Outcome.RAN
            details.append(
                f"picked for {approving.request.tool} of session {approving.conversation.id}"
            )
        case Ruled(approving=approving, allowed=allowed, toast_failure=toast_failure):
            # As a red confirmation's answer is recorded; the tool's input stays out, since
            # a command can hold anything.
            if allowed:
                outcome = Outcome.RAN
            else:
                outcome = Outcome.NO_MATCH if heard is None else Outcome.REFUSED
            verb = "allowed" if allowed else "denied"
            details.append(
                f"{verb} {approving.request.tool} of session {approving.conversation.id}"
            )
    if toast_failure is not None:
        details.append(f"toast not shown: {toast_failure}")
    if (via := _via(execution)) is not None and heard is not None:
        kind = _meta_kind(via)
        verb = "via" if kind is None else _VIA.get(kind, "via")
        details.insert(0, f"{verb} {heard.intent.id}")
        heard = via
    if isinstance(execution, Ran | Handled | Failed | Answered) and execution.reached:
        details.insert(0, execution.reached)
    detail = "; ".join(details) or None
    text = _undictated(text, execution)
    if heard is None:
        return HistoryEntry(at=at, text=text, outcome=outcome, detail=detail)
    _, slots = kept_private(text, heard.slots, heard.intent.private_slots)
    return HistoryEntry(
        at=at,
        text=text,
        outcome=outcome,
        intent_id=heard.intent.id,
        language=_language(heard),
        slots=slots,
        argv=argv,
        detail=detail,
        meta=_meta_kind(heard),
        layer=heard.layer,
    )


def _copies(match_: Match) -> bool:
    """Whether `match_` is a rewrite sent to the clipboard, not typed (D-125)."""
    return (
        match_.intent.action == Meta(MetaKind.DICTATE_EDIT)
        and match_.slots.get(EDIT_DESTINATION_SLOT) == TO_CLIPBOARD
    )


def _in_project(session: Session, project: str) -> Running | None:
    return next((one for one in session.running if one.conversation.project == project), None)


def _for_agent(found: Match | Choice | None, text: str) -> bool:
    """In session mode, whether an utterance is the focused session's turn (D-170): all
    but Orfeo's own session phrases and a strict template match, one that is neither red
    nor took free text, is no answer to a question nothing asked, and is not said of the
    agent's own work (D-173)."""
    if not isinstance(found, Match):
        return True
    if _stays(found):
        return False
    if found.layer is not Layer.TEMPLATE or found.intent.risk is Risk.RED:
        return True
    if _meta_kind(found) in _TURNS or folded(command_text(text)) in _GO_ON:
        return True
    return any(isinstance(found.intent.slots.get(name), TextSlot) for name in found.slots)


def _stays(found: Match | Choice | None) -> bool:
    """Whether Orfeo hears `found` itself in a voice session, not as a turn (D-137)."""
    return isinstance(found, Match) and _meta_kind(found) in _STAYS


def _tool_text(request: ToolRequest) -> str:
    return f"{request.tool}: {request.detail}"


def _tool_sources(called: Called, data: str, *, answer: bool) -> tuple[str, ...]:
    """What a plan's model read of a tool's result, each whole, that a later value may
    be copied from (D-181): its reply, each item's label it was shown, and, for `answer:
    model`, the text it read. Nothing it was not shown: the slot question lists them."""
    read = called.read
    said = () if read.said is None else (read.said,)
    labels = tuple(item.label for item in shown_items(read.items))
    return (*said, *labels, *((data,) if answer and data else ()))
