"""The slot LLM layer of the router (v0.2, D-067): what the templates miss, resolved by a
model that may only answer with the catalog's intents and slot values.

Two questions, not one: which intent (a short prompt over the whole catalog), then, only
for an intent with slots, their values (a prompt with only that intent's values). One
prompt holding every app name buried the intent choice for a small model.

The schemas keep a well-behaved model inside the catalog; each answer is still checked
here as if it came from anywhere, since a provider is not part of the catalog's trust."""

import re
import threading
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from typing import TypeGuard, cast

from orfeo.application.chain import Link, ModelChain
from orfeo.application.cheatsheet import example_phrase
from orfeo.application.ports import (
    ChatModel,
    Failure,
    IntentMatcher,
    Json,
    NumberWords,
    ValueSource,
)
from orfeo.application.web import NAME_SLOT
from orfeo.domain.agent import pointed, unplanned
from orfeo.domain.catalog import Catalog, Choice, Layer, Match
from orfeo.domain.dates import DATE_MAX_LENGTH
from orfeo.domain.errors import SlotValueError
from orfeo.domain.intent import ANSWERING, Handler, Intent, Meta, MetaKind, clipboard_tails
from orfeo.domain.items import Item, bare
from orfeo.domain.language import Language
from orfeo.domain.latch import ends_latch
from orfeo.domain.providers import LayerSettings, Provider, Trust, farthest
from orfeo.domain.slots import (
    BoolSlot,
    ChoiceSlot,
    DateSlot,
    DynamicSlot,
    IntSlot,
    NumberSlot,
    RefSlot,
    SlotSpec,
    SlotValue,
    TextSlot,
)
from orfeo.domain.transcript import (
    before_tail,
    command_text,
    dictated,
    folded,
    says,
    says_decimal,
    says_number,
)
from orfeo.domain.web import SITE_HANDLER
from orfeo.domain.window import WindowFields

_APP_HANDLER = "orfeo.apps:open"
_NOT_AN_APP = """
No installed app has that name. Answer only name: the website or online service the
command names, or "none" when it names none by its own name (a thing, a file, "eso").
"""
_SLOT_FIELD = re.compile(r"\{[^}]*\}")
_TEMPLATE_PART = re.compile(r"\{[^{}]+\}|[()\[\]|]")

NONE = "none"
"""The answer for anything that is not one of the offered intents or values."""

TEMPLATE_ONLY: frozenset[MetaKind] = frozenset(
    {
        MetaKind.CONFIRM,
        MetaKind.CANCEL,
        MetaKind.CHOOSE_OPTION,
        MetaKind.ITEM_ACT,
        MetaKind.FOCUS_ACT,
        MetaKind.FOCUS_READ,
        MetaKind.LIST_PANEL,
        MetaKind.FORM_FILLED,
        MetaKind.FORM_SUBMIT,
    }
)
"""Never offered to the model: a pending red action is confirmed or dropped, a choice
made, and a listed item acted on by its number or a verb alone, the focus item read by
a question pointing at it (D-203), the listing shown again (D-201), or the held form
listed or sent (D-226), only by a phrase the templates know (D-019, D-069), never by a
guess."""

ACTION_COUNTS = (0, 1, 2, 3, 4)
"""How many actions the model may count in one text: past 4, a plan stops anyway."""

_EXAMPLES_PER_LANGUAGE = 3
_ROUTER_EXAMPLES = 1
"""Per language, for an intent in the first question, which lists the whole catalog: with
three, the prompt was twice as long and routed no better (D-228)."""

_LANGUAGES: list[Json] = [language.value for language in Language]

_INTENT_PROMPT = """\
You route one spoken command for a Linux desktop to an intent. The speaker uses \
Spanish, English, or both in one sentence; the text comes from speech recognition and \
may have small errors.

Answer the intent that does what the text asks, and the language the text is mostly \
in. Answer "none" when the text is not a command to the desktop ({not_commands}) or \
asks for something no intent below does. Never stretch an intent to fit: "none" is \
always better than a guess.{asking}

When the text could just as well ask for a second intent below, answer that one as \
the alternative, and the user will choose; otherwise the alternative is "none". Most \
commands have no alternative.{alternative}

Intents, with example phrases:
"""

_NOT_COMMANDS = "a greeting, a question, chat, dictation"
_NOT_COMMANDS_WHEN_ASKED = "a greeting, chat, dictation"
_ASKING = """

A question that wants an answer (a fact, a calculation, a definition) is {intents}, \
never a desktop intent; a greeting, small talk or a remark that asks nothing is still \
"none"."""
_ASKING_DETAIL = """ A question that asks for a detailed, in-depth or long explanation \
is {intents}."""
_ASKING_MORE = """ {intents} only asks to hear more about an answer just given, never \
for more of anything else."""
_ASKING_SELECTION = """ A question about the text the user selected ("this word", "the \
selection", "what does this mean") is {intents}."""
_ASKING_SCREEN = """ A question about what is on the screen or in this window ("what does \
this error say", "what's on my screen", "which button do I press here") is {intents}."""
_ASKING_WEB = """ A question whose answer must be looked up on the web because it \
changes or is recent (the weather, news, a match's result, prices, opening hours), or \
that asks to look something up and answer, is {intents}; a question about the date, \
the time or what is generally known is not."""
_ASKING_DEDICATED = """ A question that {intents} answers, as its examples below show, \
is that intent, even when its answer changes or is recent, and {general} is not its \
alternative: {general} takes only what no intent below answers."""

_ACTING = """

A request for two or more desktop actions in one sentence, or for an action that \
depends on what is found first ("if nothing is playing, …"), is {intents}. A request \
for one action is that action's intent, never {intents}. Reading or checking something and \
then doing something with it is two actions; whenever "actions" is 2 or more, the intent \
is {intents}."""

_ALTERNATIVE_WHEN_ACTING = """ An alternative is another reading of the same one \
action, never a second action the text also asks for: a text that asks for two \
actions is {intents}, with no alternative.

First count the separate desktop actions the text asks for, as "actions": 0 when it \
asks for none, 1 for one action, 2 or more when it asks for several, in one sentence \
or in two."""

_SLOT_PROMPT = """\
The spoken command below (Spanish, English or both, from speech recognition) asks \
for: {intent} ({examples}).

Give the value of each slot the text says. Leave out a slot the text does not say. \
Answer "none" for a slot when the text names something that is not one of its values: \
never pick the closest value.

Slots:
"""


_WINDOW = """

The focused window is "{title}". Its fields, which {fill} types into: {names}. A text \
that starts with one of these fields' names, or with what the screen shows beside one \
("para" or "to" for the recipients), and goes on with what to put there is {fill}, \
even without "pon" or "escribe": "para ana arroba gmail punto com", "asunto reunión \
del lunes". Any other command is the intent it asks for, as if no window were shown."""

_WINDOW_FIELD = """
The field is one of the focused window's: {names}. "Para" or "to" names the \
recipients. The value is the rest of the text, copied exactly as said."""

FILL_TARGET = "orfeo.screen:fill"
"""`fill_field`'s handler: the intent the window's fields are offered to (D-226)."""


def _quoted(names: Sequence[str]) -> str:
    return ", ".join(f'"{name}"' for name in names)


def _never(_trust: Trust) -> bool:
    return False


FIELD_SLOT = "field"


type Log = Callable[[str], None]


def _quiet(_message: str) -> None:
    return None


@dataclass(frozen=True, slots=True)
class SlotQuestion:
    """The second question, for one intent: its slots, with only their own values."""

    system: str
    schema: dict[str, Json]


@dataclass(frozen=True, slots=True)
class Offer:
    """What the model is told and allowed to answer, built once per catalog."""

    system: str
    schema: dict[str, Json]
    slots: Mapping[str, SlotQuestion]
    """Per intent with slots, the question that fills them."""
    allowed: Mapping[str, Mapping[str, frozenset[str]]]
    """Per intent, the values each dynamic slot may take: those its source offered."""


def offered(catalog: Catalog) -> list[Intent]:
    """The intents the model may answer with: every one with templates or examples, but
    the ones a confirmation or a choice needs and the idle ones, which cannot run
    (D-151)."""
    return [
        intent
        for intent in sorted(catalog.runnable(), key=lambda i: i.id)
        if (any(intent.templates.values()) or any(intent.examples.values()))
        and not (isinstance(intent.action, Meta) and intent.action.kind in TEMPLATE_ONLY)
    ]


def intent_prompt(intents: Sequence[Intent]) -> str:
    """The first question's instructions: questions go to an `ask_general` intent when one is
    offered (D-070), and are "none" like any other non-command when not; a long answer
    or more on the last one, to `ask_detail` or `ask_more` when offered (D-094); one about
    the selection or the screen, to `ask_selection` or `ask_screen` (D-111); one whose
    answer must be looked up, to `ask_web` (D-127), unless a plugin's intent answers it
    (D-152); several actions in one request, to `act` (D-116)."""
    act = _named(intents, MetaKind.ACT)
    acting = _ACTING.format(intents=act) if act else ""
    # Without this, a request for two actions came back as one with the other as its
    # alternative, offered as "uno / dos", so only one ran.
    alternative = _ALTERNATIVE_WHEN_ACTING.format(intents=act) if act else ""
    asking = _named(intents, MetaKind.ASK_GENERAL)
    if not asking:
        return _INTENT_PROMPT.format(
            not_commands=_NOT_COMMANDS, asking=acting, alternative=alternative
        )
    text = _ASKING.format(intents=asking)
    if detail := _named(intents, MetaKind.ASK_DETAIL):
        text += _ASKING_DETAIL.format(intents=detail)
    if more := _named(intents, MetaKind.ASK_MORE):
        text += _ASKING_MORE.format(intents=more)
    if selection := _named(intents, MetaKind.ASK_SELECTION):
        text += _ASKING_SELECTION.format(intents=selection)
    if screen := _named(intents, MetaKind.ASK_SCREEN):
        text += _ASKING_SCREEN.format(intents=screen)
    if web := _named(intents, MetaKind.ASK_WEB):
        text += _ASKING_WEB.format(intents=web)
    # Without this, gemma4 sent a weather question to ask_web, whose own sentence and
    # examples name the weather, even with a weather plugin's intent offered (D-152).
    if dedicated := " or ".join(i.id for i in intents if _answers_itself(i)):
        general = " or ".join(name for name in (web, asking) if name)
        text += _ASKING_DEDICATED.format(intents=dedicated, general=general)
    return _INTENT_PROMPT.format(
        not_commands=_NOT_COMMANDS_WHEN_ASKED, asking=text + acting, alternative=alternative
    )


def _named(intents: Sequence[Intent], kind: MetaKind) -> str:
    return " or ".join(i.id for i in intents if i.action == Meta(kind))


def _answers_itself(intent: Intent | None) -> bool:
    """A plugin's handler intent declared `answers`: one that replies to a question of
    its own (the weather, a rate), ahead of the general answering intents (D-152). One
    that runs an action takes no question from them (D-158)."""
    return intent is not None and intent.answers


def build_offer(catalog: Catalog, value_sources: Mapping[str, ValueSource]) -> Offer:
    """Each dynamic source is read once, here, as the template matcher does."""
    intents = offered(catalog)
    sources = {
        spec.source
        for intent in intents
        for spec in intent.slots.values()
        if isinstance(spec, DynamicSlot)
    }
    values = {name: dict(value_sources[name].values()) for name in sources if name in value_sources}
    lines = [
        intent_prompt(intents),
        *(f"- {i.id}: {examples_text(i, _ROUTER_EXAMPLES)}" for i in intents),
    ]
    properties: dict[str, Json] = {
        "intent": {"enum": [*(i.id for i in intents), NONE]},
        "alternative": {"enum": [*(i.id for i in intents), NONE]},
        "language": {"enum": _LANGUAGES},
    }
    if any(_plans(i) for i in intents):
        # Counted first, so the count is written before the intent is chosen.
        properties = {"actions": {"enum": list(ACTION_COUNTS)}, **properties}
    schema: dict[str, Json] = {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
    # A plan's slot only holds what follows its template's trigger: the plan reads the
    # whole utterance, so the model is never asked for it (D-124). `ask_web`'s query is
    # what its template left, else the whole question: a second question would cost a
    # turn to restate it (D-127).
    questions = {
        i.id: _slot_question(i, values)
        for i in intents
        if i.slots and not _plans(i) and i.action != Meta(MetaKind.ASK_WEB)
    }
    allowed = {
        intent.id: {
            name: frozenset(values.get(spec.source, {}).values())
            for name, spec in intent.slots.items()
            if isinstance(spec, DynamicSlot)
        }
        for intent in intents
    }
    return Offer("\n".join(lines), schema, questions, allowed)


def examples_text(intent: Intent, most: int = _EXAMPLES_PER_LANGUAGE) -> str:
    """Up to `most` phrases per language, as a prompt shows them."""
    examples = [phrase for language in Language for phrase in _examples(intent, language)[:most]]
    return "; ".join(f'"{phrase}"' for phrase in examples)


def _examples(intent: Intent, language: Language) -> list[str]:
    # A plan's templates only start it with a look (D-124); its examples say what one is.
    templates = () if _plans(intent) else intent.templates.get(language, ())
    phrases = dict.fromkeys(example_phrase(t, intent.slots, language) for t in templates)
    phrases.update(dict.fromkeys(intent.examples.get(language, ())))
    return [phrase for phrase in phrases if phrase][:_EXAMPLES_PER_LANGUAGE]


def _slot_question(intent: Intent, values: Mapping[str, Mapping[str, str]]) -> SlotQuestion:
    what = f"{intent.id}: {intent.description}" if intent.description else intent.id
    head = _SLOT_PROMPT.format(intent=what, examples=examples_text(intent))
    lines = [head, *(_slot_line(intent, name, spec, values) for name, spec in intent.slots.items())]
    properties: dict[str, Json] = {
        name: _slot_schema(spec, values) for name, spec in intent.slots.items()
    }
    schema: dict[str, Json] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    return SlotQuestion("\n".join(lines), schema)


def picking(question: SlotQuestion, intent: Intent, items: Sequence[Item]) -> SlotQuestion:
    """`question` with each ref slot of `intent` offered as the numbers of the items a
    plan's latest result showed (D-178) that are of its kind (D-182): `"1"` to `"n"`, or
    a list of them up to the slot's `maximum`. With no items, as it was: nothing can be
    picked; with none of its kind, a slot is offered no number."""
    refs = {name: spec for name, spec in intent.slots.items() if isinstance(spec, RefSlot)}
    if not refs or not items:
        return question
    properties = question.schema.get("properties")
    picked: dict[str, Json] = dict(properties) if isinstance(properties, dict) else {}
    for name, spec in refs.items():
        numbers: list[Json] = [str(n) for n in pickable(spec, items)]
        if spec.multiple:
            picked[name] = {
                "type": "array",
                "items": {"enum": numbers or [NONE]},
                "maxItems": min(spec.maximum, len(numbers)),
            }
        else:
            picked[name] = {"enum": [*numbers, NONE]}
    return SlotQuestion(question.system, {**question.schema, "properties": picked})


def _slot_line(
    intent: Intent, name: str, spec: SlotSpec, values: Mapping[str, Mapping[str, str]]
) -> str:
    """A slot as the second question shows it, with what goes in it when its manifest
    says (D-239), on the line after."""
    text = _slot_text(name, spec, values)
    note = intent.slot_descriptions.get(name)
    return text if note is None else f"{text}\n  {note}"


def _slot_text(name: str, spec: SlotSpec, values: Mapping[str, Mapping[str, str]]) -> str:  # noqa: PLR0911 - one return per slot kind
    match spec:
        case IntSlot(minimum=low, maximum=high):
            return f"- {name}: a whole number from {low} to {high}, in digits"
        case ChoiceSlot():
            spoken = {**spec.spoken(Language.ES), **spec.spoken(Language.EN)}
            return f"- {name}, each value followed by how it is said:{_by_value(spoken)}"
        case DynamicSlot(source=source):
            listed = _by_value(values.get(source, {}))
            return f"- {name}, each value followed by how it is said:{listed}"
        case TextSlot():
            return (
                f"- {name}: free text, the words of the command that say it, copied"
                + " exactly as written, without the command's own words"
            )
        case DateSlot(span=True):
            return (
                f"- {name}: the words of the command that say which days, copied exactly"
                + ' as written ("esta semana", "desde el lunes", "del 1 al 5 de diciembre")'
            )
        case DateSlot(repeat=True):
            return (
                f"- {name}: the words of the command that say when, a day, a time or both,"
                + " or how often it comes back, copied exactly as written"
                + ' ("el viernes a las 3", "cada martes a las 8", "every day")'
            )
        case DateSlot():
            return (
                f"- {name}: the words of the command that say when, a day, a time or both,"
                + ' copied exactly as written ("el viernes a las 3", "tomorrow morning")'
            )
        case BoolSlot():
            return f"- {name}: true or false, as the command says it"
        case NumberSlot(minimum=low, maximum=high):
            return f"- {name}: a number{_bounds(low, high)}, in digits, as the command says it"
        case RefSlot(multiple=False):
            return f"- {name}: the number of one item in the list of items given"
        case RefSlot(maximum=most):
            return f"- {name}: the numbers of up to {most} items in the list of items given"


def _bounds(low: float | None, high: float | None) -> str:
    match low, high:
        case None, None:
            return ""
        case _, None:
            return f" of at least {low:g}"
        case None, _:
            return f" of at most {high:g}"
        case _:
            return f" from {low:g} to {high:g}"


def _by_value(spoken: Mapping[str, str]) -> str:
    said: dict[str, list[str]] = {}
    for phrase, value in spoken.items():
        said.setdefault(value, []).append(phrase)
    return "".join(f'\n  - "{value}": {", ".join(p)}' for value, p in sorted(said.items()))


def _slot_schema(spec: SlotSpec, values: Mapping[str, Mapping[str, str]]) -> Json:  # noqa: PLR0911 - one return per slot kind
    match spec:
        case IntSlot():
            # No minimum or maximum: with them, Ollama's grammar turned "two" into 10.
            # The prompt states the range, and binding checks it.
            return {"type": "integer"}
        case ChoiceSlot():
            return {"enum": [*sorted(spec.allowed()), NONE]}
        case DynamicSlot(source=source):
            return {"enum": [*sorted(set(values.get(source, {}).values())), NONE]}
        case TextSlot(max_length=max_length):
            return {"type": "string", "maxLength": max_length}
        case DateSlot():
            return {"type": "string", "maxLength": DATE_MAX_LENGTH}
        case BoolSlot():
            return {"type": "boolean"}
        case NumberSlot():
            # No minimum or maximum, as for an int slot (D-068); binding checks them.
            return {"type": "number"}
        case RefSlot():
            # Its numbers come from a plan's latest items: `picking` offers them per step.
            return {"enum": [NONE]}


def required_slots(intent: Intent) -> list[str]:
    """The slots every way through every template of the intent fills, but those it
    marks `optional` (D-178); the others are optional. A slot only inside `[…]` is
    optional: `dictate_edit`'s `[y {to}]` (D-125), and so is one only some alternatives
    of a `(…|…)` fill (D-229). With no template, every slot not marked is required. A
    ref slot is never in a template: it is required unless marked, whatever the
    templates say, since one that points at the focus item names no item (D-193)."""
    ways = _template_ways(intent)
    return [
        name
        for name, spec in intent.slots.items()
        if name not in intent.optional
        and (isinstance(spec, RefSlot) or all(name in way for way in ways))
    ]


def _fills_a_template(intent: Intent, answered: Collection[str]) -> bool:
    """Whether `answered` holds every slot of at least one way through one of the
    intent's templates, but those it marks `optional` (D-229): `open_url` fills `site`
    or `bare_site`, and neither alone is required, yet one of them is. An intent with no
    template, or one way that fills no slot, needs none."""
    ways = _template_ways(intent)
    return not ways or any(way - intent.optional <= set(answered) for way in ways)


def _template_ways(intent: Intent) -> set[frozenset[str]]:
    return {
        way
        for sentences in intent.templates.values()
        for template in sentences
        for way in _ways_through(template)
    }


def _ways_through(template: str) -> set[frozenset[str]]:
    """The slots each way through `template` fills for sure: one set per alternative of
    a `(…|…)`, nothing from inside `[…]`, which a match may skip."""
    return _ways([part[0] for part in _TEMPLATE_PART.finditer(template)], 0)[0]


def _ways(parts: Sequence[str], start: int) -> tuple[set[frozenset[str]], int]:
    """The ways through `parts` from `start` to the end of its group, and where the
    group ends."""
    done: set[frozenset[str]] = set()
    ways: set[frozenset[str]] = {frozenset()}
    at = start
    while at < len(parts):
        part = parts[at]
        at += 1
        match part:
            case ")" | "]":
                break
            case "|":
                done |= ways
                ways = {frozenset()}
            case "(":
                inner, at = _ways(parts, at)
                ways = {way | more for way in ways for more in inner}
            case "[":
                _, at = _ways(parts, at)
            case slot:
                ways = {way | {slot[1:-1]} for way in ways}
    return done | ways, at


@dataclass(frozen=True, slots=True)
class Chosen:
    """The first answer: an intent the model may give, and the language it heard."""

    intent: Intent
    language: Language
    alternative: Intent | None = None
    """A second intent the text could as well ask for (D-069): the user chooses."""


def read_intent(answer: Json, catalog: Catalog, *, heard: str) -> Chosen | Failure | None:
    """The intent the model chose, None for "none", or why the answer is unusable. An
    alternative is held to the catalog like the intent; the same intent twice is none.
    Neither may be a dictation intent stretched over `heard` (`stretched`, D-104)."""
    if not isinstance(answer, dict):
        return Failure("the model's answer is not a JSON object")
    intent = _offered_intent(answer.get("intent"), catalog) or _counted_plan(
        answer, None, catalog, heard
    )
    if not isinstance(intent, Intent):
        return intent
    if stretched(intent, heard):
        return Failure(f"the model stretched {intent.id} over a dictation phrase")
    language = answer.get("language")
    if not isinstance(language, str) or language not in _LANGUAGES:
        return Failure(f"the model answered no known language: {language!r}")
    alternative = _offered_intent(answer.get("alternative", NONE), catalog)
    if isinstance(alternative, Failure):
        return Failure(f"alternative: {alternative}")
    if alternative is not None and stretched(alternative, heard):
        alternative = None
    if intent.action == Meta(MetaKind.DICTATE_EDIT) and _copied(intent, heard):
        # "… y cópialo" says where the rewrite goes, not another reading (D-125).
        alternative = None
    if alternative == intent or (_answers(intent) and _answers(alternative)):
        # Two ways to answer a question are not worth a "uno o dos" (D-094).
        alternative = None
    if alternative is not None and _general(intent) and _answers_itself(alternative):
        intent, alternative = alternative, intent
    if _answers_itself(intent) and _general(alternative):
        # gemma4 kept offering ask_web beside a weather plugin's intent, whatever the
        # prompt said: the intent that answers its own questions goes first, alone (D-152).
        alternative = None
    if (plan := _counted_plan(answer, intent, catalog, heard)) is not None:
        intent = plan
    if _plans(intent) or _plans(alternative):
        # A plan's alternative is one of its own steps or an answer: either way, the
        # pick would cost more than it gives (D-116).
        alternative = None
    return Chosen(intent, Language(language), alternative)


def stretched(intent: Intent, heard: str) -> bool:
    """Whether the model stretched a dictation intent over what was said (D-104): an
    utterance that starts with a dictation prefix ("escribe …") is never a rewrite of
    the text (`dictate_edit`), and neither it nor an end phrase ("fin del dictado")
    starts dictation (`dictate_start`); "dicta" alone may."""
    match intent.action:
        case Meta(kind=MetaKind.DICTATE_EDIT):
            return dictated(heard) is not None
        case Meta(kind=MetaKind.DICTATE_START):
            return bool(dictated(heard)) or ends_latch(heard)
        case _:
            return False


def _answers(intent: Intent | None) -> bool:
    return (
        intent is not None and isinstance(intent.action, Meta) and intent.action.kind in ANSWERING
    )


def _general(intent: Intent | None) -> bool:
    """`ask_general` or `ask_web`: what answers a question no other intent answers."""
    return intent is not None and intent.action in (
        Meta(MetaKind.ASK_GENERAL),
        Meta(MetaKind.ASK_WEB),
    )


def _counted_plan(
    answer: dict[str, Json], intent: Intent | None, catalog: Catalog, heard: str
) -> Intent | None:
    """`act` when the model counted several actions but named one desktop intent, often
    with the other as its alternative (D-121), or none at all (D-228), unless what was
    said is dictation; a question or a plan stays what it is. A rewrite copied to the
    clipboard ("hazlo más formal y cópialo") is one action: the copy is where it goes
    (D-125)."""
    count = answer.get("actions")
    if not isinstance(count, int) or count < 2 or _answers(intent) or _plans(intent):
        return None
    if intent is None:
        if dictated(heard) is not None:
            return None
    elif intent.action == Meta(MetaKind.DICTATE_EDIT) and _copied(intent, heard):
        return None
    return next((i for i in catalog if _plans(i)), None)


def _copied(intent: Intent, heard: str) -> bool:
    return before_tail(command_text(heard), clipboard_tails(intent.slots)) is not None


def listing_first(chosen: Chosen, catalog: Catalog) -> Match | None:
    """`act` in place of an intent that must pick from an earlier result, when the
    catalog has `act` (D-181): "léeme el primer correo sin leer" names `mail_read`, which
    only a plan's step after a listing can fill, so the plan gets the whole utterance
    and lists first. An intent whose ref slot is optional is filled as it is."""
    needs = any(
        isinstance(chosen.intent.slots[name], RefSlot) for name in required_slots(chosen.intent)
    )
    plan = next((i for i in catalog if _plans(i)), None) if needs else None
    return None if plan is None else Match(plan, {}, chosen.language.value, Layer.LLM)


def _planned(found: Match | None) -> bool:
    return found is not None and _plans(found.intent)


def _plans(intent: Intent | None) -> bool:
    return intent is not None and intent.action == Meta(MetaKind.ACT)


def _offered_intent(intent_id: Json, catalog: Catalog) -> Intent | Failure | None:
    if intent_id == NONE:
        return None
    if not isinstance(intent_id, str) or intent_id not in catalog:
        return Failure(f"the model answered an intent not in the catalog: {intent_id!r}")
    intent = catalog.get(intent_id)
    if intent not in offered(catalog):
        return Failure(f"the model answered {intent_id}, which only a template may reach")
    return intent


def read_slots(  # noqa: PLR0911, PLR0913 - one return per way an answer fails; the answer, and each place a value may come from
    answer: Json,
    chosen: Chosen,
    allowed: Mapping[str, frozenset[str]],
    *,
    heard: str,
    numbers: NumberWords,
    looked: Sequence[str] = (),
    items: Sequence[Item] = (),
    listed: Collection[str] = (),
) -> Match | Failure | None:
    """The match with the slots the model gave, None when a slot every template fills
    has no value or the slots fill no template (D-229), or why the answer is unusable.
    "none" for an optional slot leaves it unset: the model says "none" for a slot the
    text never mentions as readily as for a value the slot does not have. A text slot is
    held to `heard`, the utterance: the model may only copy words from it, never write
    its own (D-081). A number is held to it too: the utterance must say it, in digits or
    in words (D-100, D-178). Text made only of the command's own words is no text, as
    "none" is (D-122).

    `looked` is what a plan's looks read (D-123): a value may instead be found whole in
    one of them, each checked alone, so no value is stitched from two places.

    `items` are the items a plan's latest result showed, in order (D-178): a ref slot
    answers their numbers, and holds the ids. Without them a ref slot the intent needs,
    or one answered, fails: only a plan's step can pick an item. Nor may it pick an
    item of another kind, or of another plugin's listing (D-182).

    `listed` names the text slots whose value the caller offered from a list and found
    there (D-246): one is taken as it is, held neither to `heard` nor to `looked`."""
    intent = chosen.intent
    if not isinstance(answer, dict):
        return Failure("the model's slots are not a JSON object")
    answer = {
        name: value
        for name, value in answer.items()
        if value not in (NONE, []) and (name in listed or not _command_only(intent, name, value))
    }
    required = required_slots(intent)
    if (unpicked := _unpicked(intent, answer, required, items)) is not None:
        return unpicked
    if any(name not in answer for name in required) or not _fills_a_template(intent, answer):
        return None
    places = (heard, *looked)
    held = {name: value for name, value in answer.items() if name not in listed}
    if (failure := _outside(held, intent, allowed, places)) is not None:
        return failure
    picked = _picked(answer, intent, items)
    if isinstance(picked, Failure):
        return picked
    try:
        slots: dict[str, SlotValue] = intent.bind({**answer, **picked})
    except SlotValueError as error:
        return Failure(f"the model's slots do not fit {intent.id}: {error}")
    for name, value in slots.items():
        if _numeric(value, intent.slots[name]) and not any(
            _says_value(place, value, numbers) for place in places
        ):
            return Failure(f"the model answered a {name} that was not said")
    return Match(intent=intent, slots=slots, language=chosen.language.value, layer=Layer.LLM)


def _unpicked(
    intent: Intent, answer: Mapping[str, Json], required: Sequence[str], items: Sequence[Item]
) -> Failure | None:
    """Why a ref slot the intent needs, or that the model answered, cannot be filled:
    no step listed items, or none of the slot's kind."""
    for name, spec in intent.slots.items():
        if not isinstance(spec, RefSlot) or (name not in answer and name not in required):
            continue
        if not items:
            return Failure(
                f"{intent.id} picks {name} from an earlier step's items, and no step gave"
                + " any: only a plan's step after a result with items can"
            )
        if not pickable(spec, items):
            listed = ", ".join(sorted({bare(item.kind) or "unkinded" for item in items}))
            return Failure(
                f"{intent.id} picks {name}, a {bare(spec.kind) or 'kind not named'}, and"
                + f" the latest result listed {listed}"
            )
    return None


def pickable(spec: RefSlot, items: Sequence[Item]) -> list[int]:
    """The numbers, from 1, of the items `spec` may pick: those of its kind, listed by
    its own plugin (D-182). A slot or an item without a kind picks or is picked by
    nothing."""
    return [n for n, item in enumerate(items, 1) if spec.kind and item.kind == spec.kind]


def _picked(
    answer: Mapping[str, Json], intent: Intent, items: Sequence[Item]
) -> dict[str, Json] | Failure:
    """Each ref slot answered, its numbers replaced by the ids of those items."""
    picked: dict[str, Json] = {}
    for name, spec in intent.slots.items():
        if not isinstance(spec, RefSlot) or name not in answer:
            continue
        value = answer[name]
        said = cast("list[Json]", value) if spec.multiple and isinstance(value, list) else [value]
        ids: list[Json] = []
        offered = pickable(spec, items)
        for number in said:
            if not (isinstance(number, str) and number.isdigit() and int(number) in offered):
                return Failure(f"the model answered {name}={value!r}, which is no item offered")
            ids.append(items[int(number) - 1].id)
        picked[name] = ids if spec.multiple else ids[0]
    return picked


def unsaid(found: Match, heard: str, numbers: NumberWords) -> tuple[str, ...]:
    """The text and number slots of `found` whose value `heard` does not say: in a
    plan's step, the ones a look filled (D-123)."""
    names: list[str] = []
    for name, value in found.slots.items():
        spec = found.intent.slots[name]
        match spec, value:
            case TextSlot() | DateSlot(), str() if not says(heard, value):
                names.append(name)
            case _ if _numeric(value, spec) and not _says_value(heard, value, numbers):
                names.append(name)
            case _:
                pass
    return tuple(names)


def _numeric(value: SlotValue, spec: SlotSpec) -> TypeGuard[int | float]:
    """Whether `value` is an int or number slot's: one the utterance must say."""
    return isinstance(spec, IntSlot | NumberSlot) and isinstance(value, int | float)


def _outside(
    answer: Mapping[str, Json],
    intent: Intent,
    allowed: Mapping[str, frozenset[str]],
    places: Sequence[str],
) -> Failure | None:
    """Why the slots answered are not the intent's, or not values it may take."""
    unknown = sorted(answer.keys() - intent.slots.keys())
    if unknown:
        return Failure(f"the model answered slots {intent.id} does not have: {unknown}")
    for name, values in allowed.items():
        if name in answer and answer[name] not in values:
            return Failure(f"the model answered {name}={answer[name]!r}, which is not offered")
    for name, spec in intent.slots.items():
        value = answer.get(name)
        if isinstance(spec, TextSlot | DateSlot) and value is not None and not _said(value, places):
            # Not the value: free text may be a dictation (D-091), which never reaches a log.
            # A date is the words said too (D-205), never one the model worked out.
            return Failure(f"the model answered a {name} that was not said")
    return None


def _command_only(intent: Intent, name: str, value: Json) -> bool:
    """Whether a text value holds only words the intent's templates and phrases already
    spell out: "tradúcelo" for translate_type is the command taken for its text."""
    if not isinstance(intent.slots.get(name), TextSlot) or not isinstance(value, str):
        return False
    words = folded(value).split()
    return bool(words) and set(words) <= _command_words(intent)


def _command_words(intent: Intent) -> frozenset[str]:
    words: set[str] = set()
    for sentences in intent.templates.values():
        for sentence in sentences:
            words.update(folded(_SLOT_FIELD.sub(" ", sentence)).split())
    for spec in intent.slots.values():
        if isinstance(spec, ChoiceSlot):
            for phrases in (spec.values, *spec.phrases.values()):
                for phrase in phrases:
                    words.update(folded(phrase).split())
    return frozenset(words)


def _said(value: Json, places: Sequence[str]) -> bool:
    return isinstance(value, str) and any(says(place, value) for place in places)


_SPELLED_BELOW = 10**9
"""A number from a slot with no `max` may be any size: past this one it counts only in
digits, so no spelling engine is asked for it, nor caches it."""


def _says_value(heard: str, value: float, numbers: NumberWords) -> bool:
    """`_says` for a whole number, `says_decimal` for one with a fraction (D-178)."""
    spell = numbers.spellings if abs(value) < _SPELLED_BELOW else _unspelled
    if value.is_integer():
        return says_number(heard, int(value), spell(int(value)))
    return says_decimal(heard, value, spell)


def _unspelled(_value: int) -> tuple[str, ...]:
    return ()


class LlmMatcher:
    """An `IntentMatcher` that asks the model the slot layer names right now.

    `model` gives the `ModelChain` of the settings in force, or None while the layer is
    off, so a profile switch takes effect at the next utterance. A model that fails or
    answers outside the catalog is no match, and `log` says why. A match carries the
    trust of the farthest provider its questions went to (D-095)."""

    def __init__(  # noqa: PLR0913 - the catalog, the model, and what each may be told
        self,
        catalog: Catalog,
        model: Callable[[], ModelChain | None],
        *,
        value_sources: Mapping[str, ValueSource],
        numbers: NumberWords,
        log: Log = _quiet,
        sees_screen: Callable[[Trust], bool] = _never,
    ) -> None:
        self._catalog: Catalog = catalog
        self._numbers: NumberWords = numbers
        self._model: Callable[[], ModelChain | None] = model
        self._offer: Offer = build_offer(catalog, value_sources)
        self._log: Log = log
        self._sees_screen: Callable[[Trust], bool] = sees_screen
        self._fills: Intent | None = next(
            (i for i in offered(catalog) if i.action == Handler(FILL_TARGET)), None
        )
        self._site: Intent | None = next(
            (
                i
                for i in offered(catalog)
                if i.action == Handler(SITE_HANDLER) and NAME_SLOT in i.slots
            ),
            None,
        )

    def match(self, text: str) -> Match | Choice | None:
        found = self.ask(text)
        return None if isinstance(found, Failure) else found

    def prime(self) -> Failure | None:
        """Has the model in force read the instructions every utterance is asked with."""
        model = self._model()
        return None if model is None else model.prime(self._offer.system, self._offer.schema)

    def ask(self, text: str, window: WindowFields | None = None) -> Match | Choice | Failure | None:
        """`window` is the focused window's fields, told the model only when every entry
        of its chain may see the screen (`max_trust.screenshot`, D-226): else it is
        never sent, and the text is routed as without one."""
        if not text.strip():
            return None
        model = self._model()
        if model is None:
            return None
        if window is not None and (
            self._fills is None or not all(self._sees_screen(link.trust) for link in model.links)
        ):
            window = None
        asked = _Asked(model)
        found = self._ask(asked, text, window)
        if isinstance(found, Failure):
            self._log(f"slot LLM: {found}")
            return found
        match found:
            case Match():
                return replace(found, trust=asked.trust)
            case Choice(options=(first, second)):
                return Choice(
                    (replace(first, trust=asked.trust), replace(second, trust=asked.trust))
                )
            case None:
                return None

    def _ask(  # noqa: PLR0911 - one return per way the answer ends
        self, model: _Asked, text: str, window: WindowFields | None
    ) -> Match | Choice | Failure | None:
        offer = self._offer
        system = offer.system
        if window is not None and self._fills is not None:
            names = _quoted(window.names)
            system += _WINDOW.format(title=window.title, fill=self._fills.id, names=names)
        answer = model.ask(system, text, offer.schema)
        if isinstance(answer, Failure):
            return answer
        chosen = read_intent(answer, self._catalog, heard=text)
        if not isinstance(chosen, Chosen):
            return chosen
        if window is not None and chosen.intent == self._fills:
            return self._fill_window(model, text, chosen, window)
        first = listing_first(chosen, self._catalog) or self._slots(model, text, chosen)
        if isinstance(first, Match):
            # A plan of a rewrite could only stall: it is the edit (D-125).
            first = unplanned(pointed(first, self._catalog), self._catalog, command_text(text))
        alternative = chosen.alternative
        if (
            first is None
            and self._site is not None
            and chosen.intent.action == Handler(_APP_HANDLER)
            and alternative in (None, self._site)
        ):
            return self._named_site(model, text, Chosen(self._site, chosen.language))
        if alternative is None or isinstance(first, Failure) or _planned(first):
            return first
        second = self._slots(model, text, Chosen(alternative, chosen.language))
        if isinstance(second, Failure):
            # The first reading stands on its own; only the offer of a second one is lost.
            self._log(f"slot LLM: alternative {alternative.id}: {second}")
            return first
        if first is None or second is None:
            return first or second
        return Choice((first, second))

    def _named_site(self, model: _Asked, text: str, chosen: Chosen) -> Match | None:
        """The site "abre Netflix" names, once no installed app is called that (D-250).
        Only `name` is asked: beside the listed sites, the model answers "none" for one
        that is not listed and never gives its name."""
        question = self._offer.slots[chosen.intent.id]
        named = _slot_schema(chosen.intent.slots[NAME_SLOT], {})
        schema: dict[str, Json] = {
            **question.schema,
            "properties": {NAME_SLOT: named},
            "required": [NAME_SLOT],
        }
        answer = model.ask(question.system + _NOT_AN_APP, text, schema)
        found = (
            answer
            if isinstance(answer, Failure)
            else read_slots(answer, chosen, {}, heard=text, numbers=self._numbers)
        )
        if isinstance(found, Failure):
            self._log(f"slot LLM: {chosen.intent.id} by name: {found}")
            return None
        return found

    def _fill_window(
        self, model: _Asked, text: str, chosen: Chosen, window: WindowFields
    ) -> Match | Failure | None:
        """`fill_field`'s slots with its field one of `window`'s (D-226): the name is
        held to the window, as a value to the utterance, since "para" names a field the
        tree calls "Destinatarios"."""
        question = self._offer.slots.get(chosen.intent.id)
        if question is None:
            return None
        properties = question.schema.get("properties")
        fields: dict[str, Json] = dict(properties) if isinstance(properties, dict) else {}
        fields[FIELD_SLOT] = {"enum": [*window.names, NONE]}
        system = question.system + _WINDOW_FIELD.format(names=_quoted(window.names))
        answer = model.ask(system, text, {**question.schema, "properties": fields})
        if isinstance(answer, Failure):
            return answer
        named = answer.get(FIELD_SLOT) if isinstance(answer, dict) else None
        if not isinstance(named, str) or named not in window.names:
            return None
        allowed = self._offer.allowed.get(chosen.intent.id, {})
        return read_slots(
            answer, chosen, allowed, heard=text, numbers=self._numbers, looked=(named,)
        )

    def _slots(self, model: _Asked, text: str, chosen: Chosen) -> Match | Failure | None:
        """The second question, for an intent with slots: their values."""
        question = self._offer.slots.get(chosen.intent.id)
        if question is None:
            return Match(chosen.intent, {}, chosen.language.value, Layer.LLM)
        answer = model.ask(question.system, text, question.schema)
        if isinstance(answer, Failure):
            return answer
        allowed = self._offer.allowed.get(chosen.intent.id, {})
        return read_slots(answer, chosen, allowed, heard=text, numbers=self._numbers)


class _Asked:
    """One utterance's questions to the chain: the answers, and the farthest provider
    any of them came from, since the intent and the slots may come from two entries."""

    def __init__(self, chain: ModelChain) -> None:
        self._chain: ModelChain = chain
        self.trust: Trust | None = None

    def ask(self, system: str, text: str, schema: Mapping[str, Json]) -> Json | Failure:
        reply = self._chain.ask(system, text, schema)
        if isinstance(reply, Failure):
            return reply
        self.trust = farthest(self.trust, reply.link.trust)
        return reply.content


@dataclass(frozen=True, slots=True)
class Layered:
    """The router's layers in order (D-007): the first one that matches wins."""

    layers: Sequence[IntentMatcher]

    def match(self, text: str) -> Match | Choice | None:
        for layer in self.layers:
            if (found := layer.match(text)) is not None:
                return found
        return None


@dataclass(frozen=True, slots=True)
class LayerChoice:
    """A layer's settings in force and the providers they name, if the config has them:
    `provider` for the layer's own, `fallbacks` one per `settings.fallback` entry."""

    settings: LayerSettings
    provider: Provider | None
    fallbacks: tuple[Provider | None, ...] = ()


type BuildModel = Callable[[Provider, str], ChatModel | Failure]


class LayerModels:
    """The `ModelChain` of a layer's settings in force, built once per settings and
    providers: a profile switch picks another, switching back reuses the first (and what
    it remembers of failures), and a reload that changes a provider builds anew.
    `build` makes one entry's `ChatModel`; the chain calls it at that entry's first use.

    Thread-safe: utterances are matched in worker threads."""

    def __init__(
        self,
        choice: Callable[[], LayerChoice],
        build: BuildModel,
        *,
        name: str = "slot",
        log: Log = _quiet,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._name: str = name
        self._choice: Callable[[], LayerChoice] = choice
        self._build: BuildModel = build
        self._log: Log = log
        self._clock: Callable[[], float] = clock
        self._built: dict[LayerChoice, ModelChain | None] = {}
        self._lock: threading.Lock = threading.Lock()

    def current(self) -> ModelChain | None:
        choice = self._choice()
        if not choice.settings.active:
            return None
        with self._lock:
            if choice not in self._built:
                self._built[choice] = self._chain(choice)
            return self._built[choice]

    def _chain(self, choice: LayerChoice) -> ModelChain | None:
        settings = choice.settings
        providers = (choice.provider, *choice.fallbacks)
        links = [
            (
                Link(provider.name, entry.model, provider.trust),
                partial(self._build, provider, entry.model),
            )
            for entry, provider in zip(settings.chain, providers, strict=False)
            if provider is not None
        ]
        if not links or links[0][0].provider != settings.provider:
            # Only a config the domain rejected names a provider it lacks.
            self._log(f"{self._name} LLM off: no provider {settings.provider!r}")
            return None
        return ModelChain(
            links,
            budget=settings.timeout_seconds,
            clock=self._clock,
            name=self._name,
            log=self._log,
        )

    def warm_up(self) -> Failure | None:
        """Load the model in force, if the layer is on."""
        chain = self.current()
        return None if chain is None else chain.warm_up()
