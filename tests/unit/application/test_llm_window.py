"""The slot LLM told the focused window's fields (D-226): "para …" lands on `fill_field`
with a field of the window, and only a model that may see the screen is told them."""

from orfeo.application.llm_matcher import NONE, LlmMatcher
from orfeo.application.ports import ChatModel, Failure
from orfeo.domain.catalog import Catalog, Layer, Match
from orfeo.domain.intent import Command, Handler, Risk
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from orfeo.domain.slots import TextSlot
from orfeo.domain.window import WindowFields
from tests.factories import make_intent
from tests.fakes import ScriptedChat, SpelledNumbers, chain_of

FILL = make_intent(
    "fill_field",
    risk=Risk.YELLOW,
    action=Handler("orfeo.screen:fill"),
    slots={
        "field": TextSlot(name="field"),
        "value": TextSlot(name="value", private=True),
    },
    templates={
        Language.ES: ("en el {field} pon {value}",),
        Language.EN: ("in the {field} put {value}",),
    },
)
LOCK = make_intent(
    "lock",
    action=Command(("loginctl", "lock-session")),
    slots={},
    templates={Language.ES: ("bloquea",), Language.EN: ("lock",)},
)
CATALOG = Catalog([FILL, LOCK])
GMAIL = WindowFields("Redactar - Gmail", ("Destinatarios", "Asunto", "Cuerpo del mensaje"))
SAID = "Para ana arroba gmail punto com"


def matcher(chat: ChatModel, *, sees: bool = True, fallback: Trust | None = None) -> LlmMatcher:
    # A fallback is never asked here: the first entry answers.
    chain = (
        chain_of(chat)
        if fallback is None
        else chain_of(chat, ScriptedChat(), trusts=(Trust.LOCAL, fallback))
    )
    return LlmMatcher(
        CATALOG,
        lambda: chain,
        value_sources={},
        numbers=SpelledNumbers({}),
        sees_screen=lambda trust: sees and trust is Trust.LOCAL,
    )


def test_a_field_said_by_what_the_screen_shows_beside_it_fills_the_windows_field() -> None:
    chat = ScriptedChat(
        {"intent": "fill_field", "alternative": NONE, "language": "es"},
        {"field": "Destinatarios", "value": "ana arroba gmail punto com"},
    )
    found = matcher(chat).ask(SAID, GMAIL)
    assert found == Match(
        FILL,
        {"field": "Destinatarios", "value": "ana arroba gmail punto com"},
        "es",
        Layer.LLM,
        trust=Trust.LOCAL,
    )
    intent_system, _, _ = chat.calls[0]
    assert 'The focused window is "Redactar - Gmail"' in intent_system
    assert '"Destinatarios", "Asunto", "Cuerpo del mensaje"' in intent_system
    slot_system, _, schema = chat.calls[1]
    assert "Para" in slot_system
    properties = schema["properties"]
    assert isinstance(properties, dict)
    assert properties["field"] == {"enum": ["Destinatarios", "Asunto", "Cuerpo del mensaje", NONE]}


def test_a_field_not_of_the_window_or_a_value_not_said_is_no_match() -> None:
    elsewhere = ScriptedChat(
        {"intent": "fill_field", "alternative": NONE, "language": "es"},
        {"field": "Contraseña", "value": "ana"},
    )
    assert matcher(elsewhere).ask(SAID, GMAIL) is None
    made_up = ScriptedChat(
        {"intent": "fill_field", "alternative": NONE, "language": "es"},
        {"field": "Destinatarios", "value": "juan arroba hotmail punto com"},
    )
    refused = matcher(made_up).ask(SAID, GMAIL)
    assert isinstance(refused, Failure)


def test_a_model_that_may_not_see_the_screen_is_never_told_the_window() -> None:
    for sees, fallback in ((False, None), (True, Trust.CLOUD)):
        chat = ScriptedChat({"intent": "lock", "alternative": NONE, "language": "es"})
        found = matcher(chat, sees=sees, fallback=fallback).ask("bloquea ya", GMAIL)
        assert isinstance(found, Match)
        system, _, _ = chat.calls[0]
        assert "Destinatarios" not in system
        assert "Redactar" not in system


def test_without_a_window_fill_field_is_asked_as_before() -> None:
    chat = ScriptedChat(
        {"intent": "fill_field", "alternative": NONE, "language": "es"},
        {"field": "asunto", "value": "hola"},
    )
    found = matcher(chat).ask("en el asunto pon hola")
    assert isinstance(found, Match)
    assert found.slots == {"field": "asunto", "value": "hola"}
    system, _, schema = chat.calls[1]
    assert "focused window" not in system
    properties = schema["properties"]
    assert isinstance(properties, dict)
    assert "enum" not in str(properties["field"])


def test_another_intent_with_a_window_shown_is_that_intent() -> None:
    chat = ScriptedChat({"intent": "lock", "alternative": NONE, "language": "es"})
    assert matcher(chat).ask("bloquea ya", GMAIL) == Match(
        LOCK, {}, "es", Layer.LLM, trust=Trust.LOCAL
    )
