"""A plugin's intent that answers takes its own questions before `ask_web` and `ask_general`
(D-152); one that runs an action does not (D-158)."""

import pytest

from orfeo.application.llm_matcher import NONE, Chosen, LlmMatcher, build_offer, read_intent
from orfeo.application.ports import Json
from orfeo.domain.catalog import Catalog, Layer, Match
from orfeo.domain.intent import Command, Handler, Intent, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.plugins import builtin_target
from orfeo.domain.slots import TextSlot
from tests.factories import make_intent
from tests.fakes import ScriptedChat, SpelledNumbers, chain_of

LOCK = make_intent(
    "lock",
    action=Command(("loginctl", "lock-session")),
    slots={},
    templates={Language.ES: ("bloquea",), Language.EN: ("lock",)},
)
ASK = Intent(
    id="ask_general",
    risk=Risk.GREEN,
    action=Meta(MetaKind.ASK_GENERAL),
    examples={Language.ES: ("¿cuánto es 2 más 2?",), Language.EN: ("what's 2 plus 2?",)},
)
WEB = make_intent(
    "ask_web",
    action=Meta(MetaKind.ASK_WEB),
    slots={"query": TextSlot(name="query")},
    templates={Language.ES: ("busca en internet {query}",), Language.EN: ("look up {query}",)},
)
WEATHER = Intent(
    id="weather_now",
    risk=Risk.GREEN,
    action=Handler("weather:now"),
    slots={"place": TextSlot(name="place")},
    examples={
        Language.ES: ("¿va a llover mañana en Bogotá?",),
        Language.EN: ("will it rain tomorrow in London?",),
    },
    answers=True,
)
NOTE = Intent(
    id="note_add",
    risk=Risk.YELLOW,
    action=Handler("notes:add"),
    slots={"text": TextSlot(name="text")},
    examples={
        Language.ES: ("anota que mañana llueve en Bogotá",),
        Language.EN: ("note that it rains tomorrow in London",),
    },
)
PLAYING = Intent(
    id="now_playing",
    risk=Risk.GREEN,
    action=Handler("orfeo.media:now_playing"),
    examples={Language.ES: ("¿qué suena?",), Language.EN: ("what's playing?",)},
)
DEDICATED = "A question that weather_now answers, as its examples below show, is that intent"


def test_a_handler_target_is_built_in_only_under_orfeo() -> None:
    assert builtin_target("orfeo:x")
    assert builtin_target("orfeo.media:now_playing")
    assert not builtin_target("weather:now")
    assert not builtin_target("orfeon:x")


def test_the_prompt_puts_a_plugin_s_intent_before_ask_web_and_ask_general() -> None:
    system = build_offer(Catalog([LOCK, ASK, WEB, WEATHER]), {}).system
    assert (
        " A question that weather_now answers, as its examples below show, is that intent,"
        + " even when its answer changes or is recent, and ask_web or ask_general is not its"
        + " alternative: ask_web or ask_general takes only what no intent below answers."
    ) in system
    assert "is ask_web; a question about the date" in system


def test_without_ask_web_the_plugin_s_intent_still_goes_before_ask_general() -> None:
    system = build_offer(Catalog([LOCK, ASK, WEATHER]), {}).system
    assert "and ask_general is not its alternative: ask_general takes only" in system


def test_without_a_plugin_s_intent_the_prompt_is_unchanged() -> None:
    system = build_offer(Catalog([LOCK, ASK, WEB, PLAYING]), {}).system
    assert "as its examples below show" not in system
    assert "is ask_web; a question about the date" in system


def test_a_plugin_s_intent_that_runs_an_action_takes_no_question() -> None:
    system = build_offer(Catalog([LOCK, ASK, WEB, NOTE]), {}).system
    assert "as its examples below show" not in system
    with_weather = build_offer(Catalog([LOCK, ASK, WEB, NOTE, WEATHER]), {}).system
    assert "A question that weather_now answers," in with_weather


def test_without_a_question_intent_nothing_is_said_about_plugins() -> None:
    assert DEDICATED not in build_offer(Catalog([LOCK, WEATHER]), {}).system


CATALOG = Catalog([LOCK, ASK, WEB, WEATHER])


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("weather_now", "ask_web"),
        ("ask_web", "weather_now"),
        ("weather_now", "ask_general"),
        ("ask_general", "weather_now"),
    ],
)
def test_a_plugin_s_intent_is_never_a_choice_beside_a_general_answer(
    first: str, second: str
) -> None:
    answer: Json = {"intent": first, "alternative": second, "language": "es"}
    chosen = read_intent(answer, CATALOG, heard="¿va a llover en Cali?")
    assert chosen == Chosen(WEATHER, Language.ES)


def test_a_question_both_could_answer_runs_the_plugin_s_intent_with_its_slots() -> None:
    chat = ScriptedChat(
        {"intent": "ask_web", "alternative": "weather_now", "language": "es"}, {"place": "Cali"}
    )
    matcher = LlmMatcher(
        CATALOG, lambda: chain_of(chat), value_sources={}, numbers=SpelledNumbers({})
    )
    found = matcher.match("¿va a llover el sábado en Cali?")
    assert found == Match(WEATHER, {"place": "Cali"}, "es", Layer.LLM)


def test_two_general_answers_are_left_as_they_were() -> None:
    answer: Json = {"intent": "ask_web", "alternative": NONE, "language": "es"}
    chosen = read_intent(answer, CATALOG, heard="¿quién ganó anoche?")
    assert chosen == Chosen(WEB, Language.ES)


@pytest.mark.parametrize(
    ("first", "second"),
    [("note_add", "ask_web"), ("ask_web", "note_add"), ("ask_general", "note_add")],
)
def test_a_plugin_s_action_stays_a_choice_beside_a_general_answer(first: str, second: str) -> None:
    catalog = Catalog([LOCK, ASK, WEB, NOTE])
    answer: Json = {"intent": first, "alternative": second, "language": "es"}
    chosen = read_intent(answer, catalog, heard="¿llueve mañana en Bogotá?")
    assert chosen == Chosen(catalog.get(first), Language.ES, catalog.get(second))
