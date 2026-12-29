import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum

from orfeo.domain.due import DUE_SLOTS, due_slot_problems
from orfeo.domain.errors import ManifestError, SlotValueError
from orfeo.domain.items import (
    ITEM_PLACEHOLDER,
    ITEMS_SHOWN,
    Item,
    Need,
    Role,
    bare,
    is_qualified,
    kind_problem,
    qualified,
)
from orfeo.domain.language import Language
from orfeo.domain.mcp import McpBinding, argument_use
from orfeo.domain.notes import NOTE_LIMIT, NOTE_QUERY_SLOT, NOTE_TEXT_SLOT, QUERY_LIMIT
from orfeo.domain.plugins import builtin_target
from orfeo.domain.rewrite import TARGETS
from orfeo.domain.slots import (
    BoolSlot,
    ChoiceSlot,
    DateSlot,
    DynamicSlot,
    NumberSlot,
    RefSlot,
    SlotSpec,
    SlotValue,
    TextSlot,
)
from orfeo.domain.timers import timer_slot_problems, which_slot_problems
from orfeo.domain.todos import TITLE_LIMIT, TODO_KIND, TODO_TITLE_SLOT
from orfeo.domain.transcript import folded

TRANSLATE_TEXT_SLOT = "text"
TRANSLATE_LANGUAGE_SLOT = "lang"
"""`translate_type` translates the `text` slot into the `lang` slot's language (D-091)."""
EDIT_DESTINATION_SLOT = "to"
TO_CLIPBOARD = "clipboard"
"""`dictate_edit` copies its rewrite to the clipboard, typing nothing, when its optional
`to` slot says so (D-125)."""
_INTENT_ID = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)*")
_HANDLER = re.compile(r"[A-Za-z_][\w.]*:[A-Za-z_]\w*")
_SOURCE = re.compile(r"[a-z][a-z0-9_]*")
PROFILE_SLOT = "profile"
PROFILE_SOURCE = "profiles"
"""`profile_set` names the profile in this slot, whose values are the config's profiles."""
SCENE_SLOT = "scene"
SCENE_SOURCE = "scenes"
"""`scene_set` names the scene in this slot, whose values are the scenes in force (D-112)."""
TITLE_SLOT = "title"
"""The voice session `session_open` names and `session_resume` finds (D-137)."""
PROJECT_SLOT = "project"
PROJECT_SOURCE = "projects"
"""The project `session_open` starts in, whose values are `[session.projects]` (D-137)."""
VERB_LIMIT = 24
"""Characters of an action's button or spoken word (D-201): a word or two."""
ITEM_NUMBER_SLOT = "number"
ITEM_ROLE_SLOT = "act"
"""`item_act` names the item by its number in `number`, "1" to the items a listing
numbers, and what to do with it by its role in `act` (D-201); `focus_act` names only
the role, in `act`."""
ITEM_NUMBERS = frozenset(str(n) for n in range(1, ITEMS_SHOWN + 1))
OPTION_SLOT = "option"
OPTIONS = ITEM_NUMBERS
"""`choose_option` names the option in this slot, "1" to the items a listing numbers:
a choice between readings offers two, a question of the coding agent's up to four
(D-168), and with neither open it picks a listed item (D-201)."""
_MODEL_KINDS: Mapping[type, str] = {BoolSlot: "bool", NumberSlot: "number", RefSlot: "ref"}
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
# argv tokens, left to right: `{{` and `}}` are literal braces (Lua tables need them),
# anything else in braces is a slot placeholder.
_ARGV_TOKEN = re.compile(r"\{\{|\}\}|\{([^{}]*)\}")


def translate_slot_problems(slots: Mapping[str, SlotSpec]) -> list[str]:
    """The executor reads `translate_type`'s slots by name, whatever manifest declares
    it: a text slot `text` and a choice slot `lang` of known target languages."""
    problems: list[str] = []
    if not isinstance(slots.get(TRANSLATE_TEXT_SLOT), TextSlot):
        problems.append(f"meta translate_type needs text slot {TRANSLATE_TEXT_SLOT!r}")
    language = slots.get(TRANSLATE_LANGUAGE_SLOT)
    if not isinstance(language, ChoiceSlot):
        problems.append(f"meta translate_type needs choice slot {TRANSLATE_LANGUAGE_SLOT!r}")
    elif unknown := sorted(language.allowed() - TARGETS.keys()):
        known = ", ".join(TARGETS)
        problems.append(
            f"meta translate_type: slot {TRANSLATE_LANGUAGE_SLOT!r} has values that are no"
            + f" language it translates into: {', '.join(unknown)} (known: {known})"
        )
    return problems


def destination_slot_problems(slots: Mapping[str, SlotSpec]) -> list[str]:
    """`dictate_edit`'s `to` slot is optional; declared, it is a choice of where the
    rewrite goes, and the executor knows only the clipboard (D-125)."""
    if EDIT_DESTINATION_SLOT not in slots:
        return []
    to = slots[EDIT_DESTINATION_SLOT]
    if not isinstance(to, ChoiceSlot) or to.allowed() != {TO_CLIPBOARD}:
        return [
            f"meta dictate_edit: slot {EDIT_DESTINATION_SLOT!r} must be a choice of"
            + f" {TO_CLIPBOARD!r} only"
        ]
    return []


def clipboard_tails(slots: Mapping[str, SlotSpec]) -> tuple[str, ...]:
    """The phrases of `dictate_edit`'s `to` slot, in every language: the tail that sends
    the rewrite to the clipboard ("cópialo", "and copy it to the clipboard", D-125)."""
    to = slots.get(EDIT_DESTINATION_SLOT)
    if not isinstance(to, ChoiceSlot):
        return ()
    return tuple(
        phrase
        for language in Language
        for phrase, value in to.spoken(language).items()
        if value == TO_CLIPBOARD
    )


class Risk(StrEnum):
    """🟢 run · 🟡 run + toast (undo only if declared) · 🔴 confirm by voice first."""

    GREEN = "green"
    YELLOW = "yellow"
    RED = "red"


def _placeholders(text: str) -> list[str]:
    return _PLACEHOLDER.findall(text)


def _argv_placeholders(arg: str) -> list[str]:
    return [m.group(1) for m in _ARGV_TOKEN.finditer(arg) if m.group(1) is not None]


def _has_stray_brace(arg: str) -> bool:
    stripped = _ARGV_TOKEN.sub("", arg)
    return "{" in stripped or "}" in stripped


@dataclass(frozen=True, slots=True)
class Command:
    """An argv run without a shell. `{slot}` placeholders are substituted per element.

    `{{` and `}}` stand for a literal `{` and `}`, as Lua tables need (D-043).
    Substitution is a regex replace, deliberately not `str.format`: format fields
    accept attribute and index access (`{ws.__class__}`), which a manifest from a
    third-party plugin must never reach.

    `inverse` maps a choice slot's value to the one this command receives instead, so
    an undo rendered with the original values can step the other way (D-047).
    """

    argv: tuple[str, ...]
    inverse: Mapping[str, Mapping[str, str]] = field(
        default_factory=dict[str, Mapping[str, str]], kw_only=True
    )

    def slot_names(self) -> set[str]:
        return {name for arg in self.argv for name in _argv_placeholders(arg)}

    def render(self, values: Mapping[str, SlotValue]) -> tuple[str, ...]:
        def substitute(match: re.Match[str]) -> str:
            name = match.group(1)
            if name is None:
                return match.group(0)[0]
            if name not in values:
                raise SlotValueError(f"{name}: no value for a slot the command needs")
            value = _argv_text(name, values[name])
            if name not in self.inverse:
                return value
            if value not in self.inverse[name]:
                raise SlotValueError(f"{name}: {value!r} has no inverse")
            return self.inverse[name][value]

        return tuple(_ARGV_TOKEN.sub(substitute, arg) for arg in self.argv)


def _argv_text(name: str, value: SlotValue) -> str:
    """A slot value as an argv element: `true` / `false`, a whole number without its
    `.0` (D-178)."""
    match value:
        case bool():
            return "true" if value else "false"
        case float() if value.is_integer():
            return str(int(value))
        case tuple():
            raise SlotValueError(f"{name}: a list of items never reaches an argv")
        case _:
            return str(value)


def _inverse_problems(
    name: str, table: Mapping[str, str], command: Command, spec: SlotSpec | None
) -> list[str]:
    if not isinstance(spec, ChoiceSlot):
        return [f"inverse of {name!r} needs a declared choice slot"]
    allowed = spec.allowed()
    problems = [] if name in command.slot_names() else [f"inverse of {name!r} is never used"]
    problems.extend(
        f"value {value!r} of slot {name!r} has no inverse"
        for value in sorted(allowed - table.keys())
    )
    problems.extend(
        f"inverse of {name!r} maps {value!r}, which is not a value of the slot"
        for value in sorted(table.keys() - allowed)
    )
    problems.extend(
        f"inverse of {name!r} maps {value!r} to {inverse!r}, which is not a value of the slot"
        for value, inverse in sorted(table.items())
        if inverse not in allowed
    )
    return problems


@dataclass(frozen=True, slots=True)
class Handler:
    """Names a built-in handler, `package.module:function`, for intents that need logic.

    The target is a registry key, never imported (D-037): a handler resolves a match
    to argv, which then runs like a declarative `run` under the manifest's risk.
    """

    target: str


class MetaKind(StrEnum):
    """What a meta intent asks of Orfeo itself. Closed: a manifest cannot add one."""

    REPEAT = "repeat"
    MISROUTE = "misroute"
    HELP = "help"
    CONFIRM = "confirm"
    CANCEL = "cancel"
    UNDO = "undo"
    WAKE_WORD_ON = "wake_word_on"
    WAKE_WORD_OFF = "wake_word_off"
    VOICE_ON = "voice_on"
    VOICE_OFF = "voice_off"
    """Say answers aloud, or stop, over the profile's `[tts] enabled` (D-142)."""
    SOUNDS_ON = "sounds_on"
    SOUNDS_OFF = "sounds_off"
    """Play the earcons, or stop, over the profile's `earcons` (D-142)."""
    PROFILE_SET = "profile_set"
    CHOOSE_OPTION = "choose_option"
    ASK_GENERAL = "ask_general"
    """Answer the utterance as a question, from the agent model (D-070)."""
    TIMER_SET = "timer_set"
    REMIND = "remind"
    TIMER_CANCEL = "timer_cancel"
    TIMER_STATUS = "timer_status"
    """Timers and reminders the daemon keeps in memory (D-085)."""
    TRANSLATE_TYPE = "translate_type"
    """Type a translation of what was said where dictation would go (D-091)."""
    DICTATE_EDIT = "dictate_edit"
    """Rewrite the text Orfeo just typed, or the selection, as the utterance asks (D-092)."""
    ASK_DETAIL = "ask_detail"
    """Answer the utterance at length, in Markdown, for the answer panel (D-094)."""
    ASK_MORE = "ask_more"
    """Say more about the agent's last answer, at length (D-094)."""
    ANSWER_CLOSE = "answer_close"
    """Close the answer panel; a UI acts on it, the daemon only says so (D-094)."""
    DICTATE_START = "dictate_start"
    """Latch dictation, the voice twin of the double-tap (D-104)."""
    PRESS_ENTER = "press_enter"
    """Press Return in the focused window as it is, to send, through the dictation's
    typer (D-104)."""
    ASK_SELECTION = "ask_selection"
    """Answer the utterance about the selected text, from the agent model (D-111)."""
    ASK_SCREEN = "ask_screen"
    """Answer the utterance about a screenshot of the focused window, from the vision
    model (D-111)."""
    SCENE_SET = "scene_set"
    """Switch to a scene's profile and run its intents (D-112)."""
    ACT = "act"
    """Carry the utterance out in steps the agent model chooses, each a catalog intent
    under its own risk (D-116)."""
    ASK_WEB = "ask_web"
    """Answer the utterance from a web search, through the agent model (D-127)."""
    SESSION_OPEN = "session_open"
    """Open a voice session with the coding agent: every utterance a turn (D-137)."""
    SESSION_END = "session_end"
    """Leave the voice session; it keeps running and can be resumed (D-137)."""
    SESSION_RESUME = "session_resume"
    """Go back to a voice session, found by its title (D-137)."""
    SESSION_SHOW = "session_show"
    """Show the voice session's agent in a window, or focus the one open (D-138)."""
    SESSION_HIDE = "session_hide"
    """Close the voice session's window; the session goes on (D-138)."""
    SESSION_AUTO_ON = "session_auto_on"
    """Run the voice session's agent in Claude Code's auto permission mode (D-167)."""
    SESSION_AUTO_OFF = "session_auto_off"
    """Run the voice session's agent in Claude Code's default permission mode (D-167)."""
    SESSION_SWITCH = "session_switch"
    """Move the focus to another running voice session, named (D-170)."""
    SESSION_CLOSE = "session_close"
    """Stop a running voice session's agent, named; the index keeps it (D-170)."""
    SESSION_LIST = "session_list"
    """Say the running voice sessions, each with its pet and state (D-170)."""
    SESSION_SAID = "session_said"
    """Say a background session's answer not yet heard, named (D-170)."""
    ANSWER_SAY = "answer_say"
    """Say the last answer shown aloud, even with tts off (D-145)."""
    ANSWER_SAY_PANEL = "answer_say_panel"
    """Say the answer panel's answer aloud, the panel's button (D-147)."""
    ANSWER_SOURCES = "answer_sources"
    """Open the last web answer in the panel with its sources (D-147)."""
    TODO_ADD = "todo_add"
    """Add a to-do Orfeo keeps, maybe due at a time it rings (D-200)."""
    TODO_LIST = "todo_list"
    """Say the open to-dos, soonest due first, ending in offers (D-200)."""
    TODO_DONE = "todo_done"
    """Mark a to-do done; it is kept as history (D-200)."""
    TODO_LATER = "todo_later"
    """Put a to-do off to a new due time, tomorrow at nine unless said (D-200)."""
    TODO_STOP = "todo_stop"
    """Stop a to-do from repeating: it is closed, as stopped (D-208)."""
    LATER = "later"
    """"Más tarde" on the focus item: the intent of role `later` for its kind (D-200)."""
    NOTE_ADD = "note_add"
    """Write what was dictated as a note in the user's vault (D-200)."""
    NOTE_SEARCH = "note_search"
    """Find the notes about what was said (D-200)."""
    ITEM_ACT = "item_act"
    """Act on an item of the last listing by its number, "la tres hecha": the action of
    the role said, the button's phrase too (D-201)."""
    FOCUS_ACT = "focus_act"
    """Act on the focus item by a verb alone, "hecho", "ábrelo": the action of the role
    said for its kind (D-201)."""
    LIST_PANEL = "list_panel"
    """Show the last listing in the panel, "muéstralos todos" (D-201)."""
    FOCUS_READ = "focus_read"
    """Read the focus item by a question that points at it, "¿y qué dice ese?": the
    action of role `read` for its kind; with none in focus the templates miss (D-203)."""
    FORM_FILLED = "form_filled"
    """Say the names of the fields filled in the held form, never their values (D-226)."""
    FORM_SUBMIT = "form_submit"
    """Press the held form's send button, held for "confirmo" as such a press is; with
    a form held, "envíalo" means this and not Return (D-226)."""


ANSWERING: frozenset[MetaKind] = frozenset(
    {
        MetaKind.ASK_GENERAL,
        MetaKind.ASK_DETAIL,
        MetaKind.ASK_MORE,
        MetaKind.ASK_SELECTION,
        MetaKind.ASK_SCREEN,
        MetaKind.ASK_WEB,
    }
)
"""The meta kinds a model answers: the agent (D-070, D-094, D-111, D-127) or the vision
model (D-111)."""
NAMING: frozenset[MetaKind] = frozenset(
    {
        MetaKind.SESSION_OPEN,
        MetaKind.SESSION_SHOW,
        MetaKind.SESSION_SWITCH,
        MetaKind.SESSION_CLOSE,
        MetaKind.SESSION_SAID,
    }
)
"""The meta kinds that name a voice session's project in `PROJECT_SLOT` (D-137, D-170)."""


@dataclass(frozen=True, slots=True)
class Meta:
    """An intent about Orfeo rather than the desktop: the application carries it out.

    It never becomes argv of its own (D-040); `repeat` re-runs an earlier match, which
    goes through the normal risk policy again.
    """

    kind: MetaKind


type Action = Command | Handler | Meta | McpBinding
"""What an intent does: run argv, ask a handler for it, act on Orfeo itself, or call a
tool of its plugin's MCP server (D-181)."""


DESCRIPTION_MAX_LENGTH = 160
ASKED_BY_MIN_LENGTH = 3
"""A description is a sentence: the planner reads every tool's in every turn (D-238)."""

SLOT_DESCRIPTION_MAX_LENGTH = 100
"""A slot's description is a phrase, read with the slot it fills (D-239)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Intent:
    """One manifest: the single source for templates, labels, tool schemas and risk."""

    id: str
    risk: Risk
    action: Action
    slots: Mapping[str, SlotSpec] = field(default_factory=dict[str, SlotSpec])
    templates: Mapping[Language, tuple[str, ...]] = field(
        default_factory=dict[Language, tuple[str, ...]]
    )
    undo: Command | Handler | None = None
    """How to take the action back: argv rendered with the run's slot values, or a
    handler resolved with the match that ran (D-089)."""
    examples: Mapping[Language, tuple[str, ...]] = field(
        default_factory=dict[Language, tuple[str, ...]]
    )
    """What the intent is for, as said: shown to a model and in the cheat sheet, never
    matched. For an intent no template can hold, like a free-form question (D-070)."""
    description: str = ""
    """What it does, in one English sentence its manifest's author wrote, for the
    agent's planner to tell like tools apart (D-238). Never an MCP server's own text
    (D-181)."""
    slot_descriptions: Mapping[str, str] = field(default_factory=dict[str, str])
    """What goes in a slot, by its name, in a short English phrase its manifest's author
    wrote, for the model that fills it (D-239): "the sender's name alone"."""
    answers: bool = False
    """A plugin's handler intent that replies with what was asked (the weather, a
    rate): it takes its questions ahead of `ask_web` and `ask_general` (D-152, D-158).
    One that runs an action does not."""
    this_window: bool = False
    """Its `run` acts on the focused window ("cierra esta ventana"): the window focused
    as the utterance began, refocused first if the focus has moved since (D-166)."""
    optional: frozenset[str] = frozenset()
    """Slots a model may leave out though every template fills them, or the intent has
    none: a plugin tool's optional argument, offered by examples alone (D-178)."""
    acts_on: str = ""
    """The kind of item it lists or acts on (D-194), bare in a manifest and qualified
    with its plugin once loaded."""
    role: Role | None = None
    """What it does to an item of `acts_on`: lists them, or acts on one (D-194)."""
    serves: frozenset[Need] = frozenset()
    """The needs of the items it is offered for (D-194)."""
    offer: Mapping[Language, str] = field(default_factory=dict[Language, str])
    """What its offer says, per language, `{item}` standing for the item's label
    (D-194); an intent without one is never offered."""
    verb: Mapping[Language, str] = field(default_factory=dict[Language, str])
    """What its button on a listed item says, per language, "Hecho" (D-201): every
    intent with an `offer` has one."""
    say: Mapping[Language, str] = field(default_factory=dict[Language, str])
    """The word that says it after an item is picked, per language, "hecho" (D-201):
    every intent with an `offer` has one."""
    ask: Mapping[Language, str] = field(default_factory=dict[Language, str])
    """What a red intent's confirmation asks, per language, in words: `{slot}` stands
    for a slot's value, a ref slot's by its item's label (`ask_text`). Without one the
    question is its first template's words."""
    asked_by: Mapping[Language, tuple[str, ...]] = field(
        default_factory=dict[Language, tuple[str, ...]]
    )
    """How the words that ask for a red intent start, per language (D-245): a plan may
    take it only for a request that says one (`asked_in`), and never without any."""

    def __post_init__(self) -> None:
        if problems := self._problems():
            raise ManifestError(self.id, problems)

    def _description_problems(self) -> list[str]:
        text = self.description
        if not text:
            return []
        problems: list[str] = []
        if text != " ".join(text.split()):
            problems.append("description: one line, without extra spaces")
        if len(text) > DESCRIPTION_MAX_LENGTH:
            problems.append(f"description: at most {DESCRIPTION_MAX_LENGTH} characters")
        return problems

    def _slot_description_problems(self) -> list[str]:
        problems: list[str] = []
        for name, text in self.slot_descriptions.items():
            if name not in self.slots:
                problems.append(f"slot {name!r} has a description but is not declared")
            if text != " ".join(text.split()) or not text:
                problems.append(f"slot {name!r}: description is one line, not empty")
            if len(text) > SLOT_DESCRIPTION_MAX_LENGTH:
                problems.append(
                    f"slot {name!r}: description at most {SLOT_DESCRIPTION_MAX_LENGTH} characters"
                )
        return problems

    def _problems(self) -> list[str]:
        problems: list[str] = []
        if not _INTENT_ID.fullmatch(self.id):
            problems.append("id must be snake_case ascii")
        problems.extend(
            f"slot key {key!r} does not match its name {spec.name!r}"
            for key, spec in self.slots.items()
            if key != spec.name
        )
        problems.extend(
            f"slot {spec.name!r} has source {spec.source!r}, which is not snake_case ascii"
            for spec in self.slots.values()
            if isinstance(spec, DynamicSlot) and not _SOURCE.fullmatch(spec.source)
        )
        problems.extend(
            problem
            for spec in self.slots.values()
            if isinstance(spec, ChoiceSlot | TextSlot | DateSlot | NumberSlot | RefSlot)
            for problem in spec.problems()
        )
        problems.extend(
            f"optional slot {name!r} is not declared"
            for name in sorted(self.optional - self.slots.keys())
        )
        problems.extend(self._description_problems())
        problems.extend(self._slot_description_problems())
        problems.extend(self._template_problems())
        problems.extend(self._action_problems())
        if isinstance(self.action, McpBinding):
            problems.extend(self._mcp_problems(self.action))
        if self.answers and not self._may_answer():
            problems.append(
                "answers is only for a plugin's handler intent, or an mcp intent that replies"
            )
        if self.this_window and not isinstance(self.action, Command):
            problems.append("this_window is only for an intent that runs a command")
        problems.extend(self._offer_problems())
        problems.extend(self._ask_problems())
        problems.extend(self._asked_by_problems())
        return problems

    def _ask_problems(self) -> list[str]:
        """A question in every language, one line, naming only slots that always have
        a value fit to show: never an optional one, private words or a list of items."""
        if not self.ask:
            return []
        problems: list[str] = []
        if self.risk is not Risk.RED:
            problems.append("ask: only a red intent is asked before it runs")
        if missing := sorted(set(Language) - self.ask.keys()):
            problems.append(f"ask missing for {', '.join(missing)}")
        private = self.private_slots
        for language, question in sorted(self.ask.items()):
            where = f"ask.{language}"
            if not question.strip() or question != " ".join(question.split()):
                problems.append(f"{where}: one line, no spaces around it")
            stripped = _PLACEHOLDER.sub("", question)
            if "{" in stripped or "}" in stripped:
                problems.append(f"{where}: a brace outside a {{slot}} placeholder")
            for name in _placeholders(question):
                spec = self.slots.get(name)
                if spec is None:
                    problems.append(f"{where}: names undeclared slot {{{name}}}")
                elif name in self.optional:
                    problems.append(f"{where}: names optional slot {{{name}}}, which may be empty")
                elif name in private:
                    problems.append(f"{where}: names private slot {{{name}}}, kept out of it")
                elif isinstance(spec, RefSlot) and spec.multiple:
                    problems.append(f"{where}: names {{{name}}}, a list; a question names one item")
        return problems

    def _asked_by_problems(self) -> list[str]:
        if not self.asked_by:
            return []
        problems: list[str] = []
        if self.risk is not Risk.RED:
            problems.append("asked_by: only a red intent waits for its words")
        if missing := sorted(set(Language) - self.asked_by.keys()):
            problems.append(f"asked_by missing for {', '.join(missing)}")
        problems.extend(
            f"asked_by.{language}: {start!r} is under {ASKED_BY_MIN_LENGTH} letters"
            for language, starts in sorted(self.asked_by.items())
            for start in starts
            if len(folded(start)) < ASKED_BY_MIN_LENGTH
        )
        return problems

    def asked_in(self, request: str) -> bool:
        """Whether `request` says one of `asked_by`, in any language: words in a row that
        start so, whatever their case and accents ("reinici" in "Reiníciame el equipo")."""
        said = folded(request).split()
        wanted = [folded(start).split() for starts in self.asked_by.values() for start in starts]
        return any(
            all(word.startswith(start) for word, start in zip(said[at:], starts, strict=False))
            for starts in wanted
            for at in range(len(said) - len(starts) + 1)
        )

    def _offer_problems(self) -> list[str]:
        """Its place among its kind's intents (D-194): `acts_on` and `role` come
        together, and an acting role names its item through one ref slot."""
        problems: list[str] = []
        glance = isinstance(self.action, McpBinding) and self.action.result.glance is not None
        if glance and self.role is not Role.READ:
            problems.append("mcp.result.glance: only for an intent of role read")
        bare_kind = self.acts_on and not is_qualified(self.acts_on)
        if bare_kind and (problem := kind_problem(self.acts_on)) is not None:
            problems.append(f"acts_on: {problem}")
        if (self.role is None) != (not self.acts_on):
            problems.append("acts_on and role come together")
        if self.role is None:
            if self.serves or self.offer or self.verb or self.say:
                problems.append("serves, offer, verb and say need a role")
            return problems
        if self.role is Role.LIST:
            return problems + self._list_problems()
        refs = [
            spec
            for spec in self.slots.values()
            if isinstance(spec, RefSlot) and spec.kind == self.acts_on
        ]
        if len(refs) != 1 or refs[0].multiple or refs[0].name in self.optional:
            problems.append(
                f"role {self.role} needs one required ref slot of kind {self.acts_on!r}"
                + " that picks a single item"
            )
        problems.extend(self._offer_phrase_problems())
        return problems

    def _list_problems(self) -> list[str]:
        problems: list[str] = []
        if self.serves or self.offer or self.verb or self.say:
            problems.append("role list is never offered: it takes no serves, offer, verb or say")
        if isinstance(self.action, McpBinding):
            items = self.action.result.items
            if items is None or items.kind != self.acts_on:
                problems.append(f"role list: lists no item of kind {self.acts_on!r}")
        return problems

    def _offer_phrase_problems(self) -> list[str]:
        if not self.offer:
            if self.verb or self.say:
                return ["verb and say come with an offer"]
            return []
        problems: list[str] = list(self._verb_problems())
        if self.risk is Risk.RED:
            problems.append("offer: a red intent is never offered")
        if missing := sorted(set(Language) - self.offer.keys()):
            problems.append(f"offer missing for {', '.join(missing)}")
        for language, phrase in sorted(self.offer.items()):
            if ITEM_PLACEHOLDER not in phrase:
                problems.append(f"offer.{language}: {phrase!r} does not name {ITEM_PLACEHOLDER}")
            problems.extend(
                f"offer.{language}: {phrase!r} names {{{name}}}; only {ITEM_PLACEHOLDER} is filled"
                for name in _placeholders(phrase)
                if f"{{{name}}}" != ITEM_PLACEHOLDER
            )
        return problems

    def _verb_problems(self) -> list[str]:
        """An offered intent's button and the word that says it (D-201): short, one
        line, in every language, and naming nothing."""
        problems: list[str] = []
        for name, words in (("verb", self.verb), ("say", self.say)):
            if missing := sorted(set(Language) - words.keys()):
                problems.append(f"{name} missing for {', '.join(missing)}")
            for language, word in sorted(words.items()):
                if not word.strip() or word != " ".join(word.split()):
                    problems.append(f"{name}.{language}: one line, no spaces around it")
                elif len(word) > VERB_LIMIT:
                    problems.append(f"{name}.{language}: longer than {VERB_LIMIT} characters")
                elif any(not c.isprintable() or c in "{}" for c in word):
                    problems.append(f"{name}.{language}: no braces or control characters")
        return problems

    def _may_answer(self) -> bool:
        match self.action:
            case Handler(target=target):
                return not builtin_target(target)
            case McpBinding(result=result):
                return bool(result.reply) or result.answer
            case _:
                return False

    def _template_problems(self) -> list[str]:
        problems: list[str] = []
        languages = {lang for lang, sentences in self.templates.items() if sentences}
        # D-003: an intent reachable by template in one language must be in both.
        if languages and languages != set(Language):
            missing = sorted(set(Language) - languages)
            problems.append(f"templates missing for {', '.join(missing)}")
        examples = {lang for lang, said in self.examples.items() if said}
        if examples and examples != set(Language):
            missing = sorted(set(Language) - examples)
            problems.append(f"examples missing for {', '.join(missing)}")
        if any(not phrase.strip() for said in self.examples.values() for phrase in said):
            problems.append("an example must not be empty")
        for sentences in self.templates.values():
            for sentence in sentences:
                problems.extend(
                    f"template {sentence!r} uses undeclared slot {{{name}}}"
                    for name in _placeholders(sentence)
                    if name not in self.slots
                )
                # D-178: no words of a template say these; a model fills them.
                problems.extend(
                    f"template {sentence!r} uses {kind} slot {{{name}}}, which only a model fills"
                    for name in _placeholders(sentence)
                    if (kind := _MODEL_KINDS.get(type(self.slots.get(name)))) is not None
                )
        return problems

    def _action_problems(self) -> list[str]:
        problems: list[str] = []
        commands = [self.action] if isinstance(self.action, Command) else []
        if isinstance(self.undo, Command):
            commands.append(self.undo)
        for command in commands:
            if not command.argv or not command.argv[0]:
                problems.append("argv must start with a program name")
            if command.argv and _argv_placeholders(command.argv[0]):
                problems.append("the program name cannot be a slot")
            problems.extend(
                f"argv element {arg!r} has a brace outside a {{slot}} placeholder"
                for arg in command.argv
                if _has_stray_brace(arg)
            )
            problems.extend(
                f"argv uses undeclared slot {{{name}}}"
                for name in sorted(command.slot_names())
                if name not in self.slots
            )
            # D-043: hyprctl now evaluates its argument as Lua, so text from the machine
            # (app names, window titles) must go through a handler, never into argv.
            problems.extend(
                f"argv uses dynamic slot {{{name}}}; a dynamic value needs a handler"
                for name in sorted(command.slot_names())
                if isinstance(self.slots.get(name), DynamicSlot)
            )
            # D-081: free text is what anyone said; only a handler may decide where it goes.
            problems.extend(
                f"argv uses text slot {{{name}}}; free text needs a handler"
                for name in sorted(command.slot_names())
                if isinstance(self.slots.get(name), TextSlot)
            )
            # D-205: a date is words said, resolved against the time it is used.
            problems.extend(
                f"argv uses date slot {{{name}}}; a date needs a handler"
                for name in sorted(command.slot_names())
                if isinstance(self.slots.get(name), DateSlot)
            )
            # D-178: an item's id came from a handler's reply; only a handler may take it.
            problems.extend(
                f"argv uses ref slot {{{name}}}; an item's id needs a handler"
                for name in sorted(command.slot_names())
                if isinstance(self.slots.get(name), RefSlot)
            )
            problems.extend(
                problem
                for name, table in sorted(command.inverse.items())
                for problem in _inverse_problems(name, table, command, self.slots.get(name))
            )
        problems.extend(
            f"{what}handler {handler.target!r} is not 'module:function'"
            for what, handler in (("", self.action), ("undo ", self.undo))
            if isinstance(handler, Handler) and not _HANDLER.fullmatch(handler.target)
        )
        if isinstance(self.action, Meta) and self.undo is not None:
            problems.append("a meta intent cannot declare an undo")
        if self.action == Meta(MetaKind.PROFILE_SET) and self.slots.get(
            PROFILE_SLOT
        ) != DynamicSlot(name=PROFILE_SLOT, source=PROFILE_SOURCE):
            problems.append(
                f"meta profile_set needs slot {PROFILE_SLOT!r} of source {PROFILE_SOURCE!r}"
            )
        if self.action == Meta(MetaKind.SCENE_SET) and self.slots.get(SCENE_SLOT) != DynamicSlot(
            name=SCENE_SLOT, source=SCENE_SOURCE
        ):
            problems.append(f"meta scene_set needs slot {SCENE_SLOT!r} of source {SCENE_SOURCE!r}")
        kind = self.action.kind if isinstance(self.action, Meta) else None
        if (
            kind in NAMING
            and PROJECT_SLOT in self.slots
            and self.slots[PROJECT_SLOT] != DynamicSlot(name=PROJECT_SLOT, source=PROJECT_SOURCE)
        ):
            problems.append(
                f"meta {kind}: slot {PROJECT_SLOT!r} must be of source {PROJECT_SOURCE!r}"
            )
        if kind in ANSWERING and self.risk is Risk.RED:
            problems.append(f"meta {kind} cannot be red: an answer runs nothing to confirm")
        if kind is MetaKind.ACT and self.risk is Risk.RED:
            problems.append("meta act cannot be red: each of its steps has its own risk")
        problems.extend(self._timer_problems())
        problems.extend(self._todo_problems())
        problems.extend(self._writing_problems())
        problems.extend(self._item_act_problems())
        if self.action == Meta(MetaKind.CHOOSE_OPTION):
            option = self.slots.get(OPTION_SLOT)
            if not isinstance(option, ChoiceSlot) or frozenset(option.allowed()) != OPTIONS:
                problems.append(
                    f"meta choose_option needs choice slot {OPTION_SLOT!r} of values 1 to"
                    + f" {ITEMS_SHOWN}"
                )
        return problems

    def _item_act_problems(self) -> list[str]:
        """The executor reads `item_act`'s and `focus_act`'s slots by name (D-201);
        `focus_read` names the role itself, so it has none (D-203)."""
        kind = self.action.kind if isinstance(self.action, Meta) else None
        if kind not in {MetaKind.ITEM_ACT, MetaKind.FOCUS_ACT, MetaKind.FOCUS_READ}:
            return []
        problems: list[str] = []
        if self.risk is Risk.RED:
            problems.append(f"meta {kind} cannot be red: the action it takes has its own risk")
        if kind is MetaKind.FOCUS_READ:
            if self.slots:
                problems.append(f"meta {kind} takes no slots: it always reads")
            return problems
        number = self.slots.get(ITEM_NUMBER_SLOT)
        if kind is MetaKind.ITEM_ACT and (
            not isinstance(number, ChoiceSlot) or frozenset(number.allowed()) != ITEM_NUMBERS
        ):
            problems.append(
                f"meta item_act needs choice slot {ITEM_NUMBER_SLOT!r} of values 1 to"
                + f" {ITEMS_SHOWN}"
            )
        act = self.slots.get(ITEM_ROLE_SLOT)
        acting = {role.value for role in Role if role is not Role.LIST}
        if not isinstance(act, ChoiceSlot):
            problems.append(f"meta {kind} needs choice slot {ITEM_ROLE_SLOT!r} of roles")
        elif unknown := sorted(act.allowed() - acting):
            problems.append(
                f"meta {kind}: slot {ITEM_ROLE_SLOT!r} has values that are no acting role:"
                + f" {', '.join(unknown)}"
            )
        return problems

    def _mcp_problems(self, binding: McpBinding) -> list[str]:
        """A tool's arguments come from the intent's slots, each slot whole and into one
        argument (D-181). Any kind of slot may: arguments are JSON, never an argv."""
        problems = binding.problems()
        used = binding.slot_arguments()
        problems.extend(
            f"mcp.args.{argument}: uses undeclared slot {{{slot}}}"
            for slot, arguments in sorted(used.items())
            if slot not in self.slots
            for argument in arguments
        )
        problems.extend(
            f"mcp: slot {slot!r} fills {', '.join(arguments)}; a slot fills one argument"
            for slot, arguments in sorted(used.items())
            if len(arguments) > 1
        )
        # D-205: a date reaches a tool only written from its dates, never as words.
        problems.extend(
            f"mcp: date slot {slot!r} fills an argument only as a span with a query"
            for slot in sorted(used)
            if isinstance(spec := self.slots.get(slot), DateSlot) and spec.query is None
        )
        # A to-do's due time is the executor's to read, by name (D-200).
        keeps = binding.result.todo
        due = DUE_SLOTS if keeps is not None else frozenset[str]()
        problems.extend(
            f"mcp: slot {name!r} fills no argument"
            for name in self.slots
            if name not in used and name not in due
        )
        if self.undo is not None:
            problems.append("an mcp intent cannot declare an undo; mcp.undo is its own")
        problems.extend(self._call_slot_problems(binding))
        if keeps is not None:
            problems.extend(f"mcp.result.todo: {p}" for p in due_slot_problems(self.slots))
            if self.role is not Role.LATER or bare(self.acts_on) != keeps.kind:
                problems.append(
                    f"mcp.result.todo: only for an intent of role later acting on {keeps.kind!r}"
                )
            problems.extend(
                f"mcp.result.todo: due slot {name!r} must be optional"
                for name in sorted(DUE_SLOTS & self.slots.keys() - self.optional)
            )
        return problems

    def _call_slot_problems(self, binding: McpBinding) -> list[str]:
        """The slots each call's arguments name (D-206): declared, and one value where it
        goes in a list of one. An undo's and its read's may name any slot again."""
        problems: list[str] = []
        for where, _, args in binding.calls():
            for argument, value in args.items():
                use = argument_use(value)
                if use is None:
                    continue
                slot, listed = use
                spec = self.slots.get(slot)
                if spec is None and where != "mcp.args":
                    problems.append(f"{where}.{argument}: uses undeclared slot {{{slot}}}")
                if listed and isinstance(spec, RefSlot) and spec.multiple:
                    problems.append(
                        f'{where}.{argument}: ["{{{slot}}}"] sends one value in a list;'
                        + " a multiple ref slot is a list already"
                    )
        return problems

    def _writing_problems(self) -> list[str]:
        """The executor reads the text model's intents' slots by name (D-091, D-125)."""
        match self.action:
            case Meta(kind=MetaKind.TRANSLATE_TYPE):
                return translate_slot_problems(self.slots)
            case Meta(kind=MetaKind.DICTATE_EDIT):
                return destination_slot_problems(self.slots)
            case _:
                return []

    def _timer_problems(self) -> list[str]:
        """The executor reads a timer intent's slots by name (D-085), whatever manifest
        declares it."""
        kind = self.action.kind if isinstance(self.action, Meta) else None
        match kind:
            case MetaKind.TIMER_SET | MetaKind.REMIND:
                problems = timer_slot_problems(self.slots, note=kind is MetaKind.REMIND)
            case MetaKind.TIMER_CANCEL:
                problems = which_slot_problems(self.slots)
            case _:
                problems = []
        return [f"meta {kind} {problem}" for problem in problems]

    def _todo_problems(self) -> list[str]:
        """The executor reads a to-do or note intent's slots by name, and offers its acts
        on the to-dos it lists, whatever manifest declares it (D-200)."""
        kind = self.action.kind if isinstance(self.action, Meta) else None
        match kind:
            case MetaKind.TODO_ADD:
                problems = self._title_problems() + due_slot_problems(self.slots, repeat=True)
            case MetaKind.TODO_LIST:
                problems = self._role_problems(Role.LIST)
            case MetaKind.TODO_DONE:
                problems = self._role_problems(Role.DONE)
            case MetaKind.TODO_LATER:
                problems = self._role_problems(Role.LATER) + due_slot_problems(self.slots)
            case MetaKind.TODO_STOP:
                problems = self._todo_ref_problems()
            case MetaKind.LATER:
                problems = due_slot_problems(self.slots)
                if self.acts_on:
                    problems.append("acts on the focus item, whatever its kind: no acts_on")
            case MetaKind.NOTE_ADD:
                problems = self._text_problems(NOTE_TEXT_SLOT, NOTE_LIMIT)
            case MetaKind.NOTE_SEARCH:
                problems = self._text_problems(NOTE_QUERY_SLOT, QUERY_LIMIT)
            case _:
                problems = []
        return [f"meta {kind} {problem}" for problem in problems]

    def _title_problems(self) -> list[str]:
        return self._text_problems(TODO_TITLE_SLOT, TITLE_LIMIT)

    def _text_problems(self, name: str, limit: int) -> list[str]:
        slot = self.slots.get(name)
        if not isinstance(slot, TextSlot):
            return [f"needs text slot {name!r}"]
        if slot.max_length > limit:
            return [f"slot {name!r}: max_length must be at most {limit}"]
        return []

    def _todo_ref_problems(self) -> list[str]:
        """An intent that acts on one to-do, with no role: one required ref slot of its
        kind, filled by naming it or from the focus item."""
        refs = [
            spec
            for spec in self.slots.values()
            if isinstance(spec, RefSlot) and spec.name not in self.optional
        ]
        if len(refs) != 1 or bare(refs[0].kind) != TODO_KIND or refs[0].multiple:
            return [f"needs one required ref slot of kind {TODO_KIND!r}"]
        return []

    def _role_problems(self, role: Role) -> list[str]:
        if self.role is not role or bare(self.acts_on) != TODO_KIND:
            return [f"needs acts_on {TODO_KIND!r} and role {role}"]
        return []

    @property
    def private_slots(self) -> frozenset[str]:
        """The text slots that hold what the user dictated, not a command (D-091), and
        those a manifest marks `private`, a mail's body (D-206): kept out of the
        history, the picks and toasts."""
        marked = frozenset(
            name for name, spec in self.slots.items() if isinstance(spec, TextSlot) and spec.private
        )
        if self.action != Meta(MetaKind.TRANSLATE_TYPE):
            return marked
        return frozenset(name for name, spec in self.slots.items() if isinstance(spec, TextSlot))

    def bind(self, raw: Mapping[str, object]) -> dict[str, SlotValue]:
        """Coerce raw recognizer output to typed slot values; unknown keys are dropped."""
        return {
            name: self.slots[name].coerce(value)
            for name, value in raw.items()
            if name in self.slots
        }


def ask_text(
    intent: Intent,
    language: Language,
    values: Mapping[str, SlotValue],
    items: Sequence[Item] = (),
) -> str | None:
    """`intent`'s question in `language` with its slots' values, a ref slot's by the
    label of its item among `items`, never by its id. Filled by regex, never
    `str.format`: the question is a plugin's and a label a third party's (AGENTS.md §2).
    None when it has no question, or a value or its item is missing."""
    question = intent.ask.get(language)
    if question is None:
        return None
    said: dict[str, str] = {}
    for name in _placeholders(question):
        value = _asked_value(intent.slots.get(name), values.get(name), language, items)
        if value is None:
            return None
        said[name] = value
    return _PLACEHOLDER.sub(lambda found: said[found.group(1)], question)


def _asked_value(
    spec: SlotSpec | None, value: SlotValue | None, language: Language, items: Sequence[Item]
) -> str | None:
    match spec, value:
        case (None, _) | (_, None) | (_, tuple()):
            return None
        case RefSlot(kind=kind), str():
            labels = (item.label for item in items if item.id == value and item.kind == kind)
            label = next(labels, None)
            return None if label is None else " ".join(label.split())
        case ChoiceSlot() as choice, str():
            spoken = choice.spoken(language)
            return next((phrase for phrase, meant in spoken.items() if meant == value), value)
        case (spec, value):
            return " ".join(_argv_text(spec.name, value).split())


def kinds(intent: Intent) -> tuple[frozenset[str], frozenset[str]]:
    """The kinds of item `intent` lists, and those its ref slots pick (D-182). A built-in
    listing, which no tool result declares, lists what its `acts_on` names (D-200)."""
    binding = intent.action
    items = binding.result.items if isinstance(binding, McpBinding) else None
    listed = frozenset(() if items is None or not items.kind else (items.kind,))
    if intent.role is Role.LIST and intent.acts_on:
        listed |= {intent.acts_on}
    picked = frozenset(
        spec.kind for spec in intent.slots.values() if isinstance(spec, RefSlot) and spec.kind
    )
    return listed, picked


def glances(intent: Intent, kind: str) -> bool:
    """Whether `intent` reads one item of `kind` with a glance the reader reads (D-196)."""
    binding = intent.action
    return (
        bool(kind)
        and intent.role is Role.READ
        and intent.acts_on == kind
        and isinstance(binding, McpBinding)
        and binding.result.glance is not None
    )


def qualified_problems(intent: Intent) -> list[str]:
    """A kind a manifest qualified itself: the plugin is added on load, never written,
    or a manifest could name another plugin's items."""
    listed, picked = kinds(intent)
    acted = frozenset((intent.acts_on,) if intent.acts_on else ())
    return [
        f"kind {kind!r} names a plugin; say the bare kind, such as {kind.partition('@')[0]!r}"
        for kind in sorted(listed | picked | acted)
        if is_qualified(kind)
    ]


def with_plugin(intent: Intent, plugin: str) -> Intent:
    """`intent` as `plugin` loaded it: every kind it lists or picks qualified with the
    plugin, so its items go back only to that plugin's intents (D-182)."""
    slots = {
        name: replace(spec, kind=qualified(spec.kind, plugin))
        if isinstance(spec, RefSlot) and spec.kind
        else spec
        for name, spec in intent.slots.items()
    }
    action = intent.action
    if isinstance(action, McpBinding) and (items := action.result.items) is not None and items.kind:
        listed = replace(items, kind=qualified(items.kind, plugin))
        action = replace(action, result=replace(action.result, items=listed))
    acts_on = qualified(intent.acts_on, plugin) if intent.acts_on else ""
    return replace(intent, slots=slots, action=action, acts_on=acts_on)
