"""Idle intents (D-151): a plugin's whose handler will not run load and match their
templates, but no model is offered them, nor the cheat sheet."""

import pytest

from orfeo.application.cheatsheet import CheatSheetEntry, cheat_sheet
from orfeo.application.llm_matcher import build_offer, offered
from orfeo.application.plugins import Skipped, idling
from orfeo.domain.agent import AgentTools, tools
from orfeo.domain.catalog import Catalog
from orfeo.domain.errors import CatalogError
from orfeo.domain.intent import Command, Handler, Intent, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.plugins import Plugin
from tests.factories import make_intent

LOCK = make_intent(
    "lock",
    action=Command(("loginctl", "lock-session")),
    slots={},
    templates={Language.ES: ("bloquea",), Language.EN: ("lock",)},
)
WEATHER = Intent(
    id="weather_now",
    risk=Risk.GREEN,
    action=Handler("weather:now"),
    templates={Language.ES: ("qué tiempo hace",), Language.EN: ("what's the weather",)},
)
ASK_WEB = Intent(
    id="ask_web",
    risk=Risk.GREEN,
    action=Meta(MetaKind.ASK_WEB),
    examples={Language.ES: ("¿quién ganó anoche?",), Language.EN: ("who won last night?",)},
)
PLUGIN = Plugin("weather", "/plugins/weather", ("python3", "handler.py"))


def test_an_idle_intent_stays_in_the_catalog_but_is_not_runnable() -> None:
    catalog = Catalog([LOCK, WEATHER], idle=["weather_now"])
    assert "weather_now" in catalog
    assert [i.id for i in catalog] == ["lock", "weather_now"]
    assert [i.id for i in catalog.runnable()] == ["lock"]


def test_an_idle_intent_must_be_in_the_catalog() -> None:
    with pytest.raises(CatalogError, match="idle intents not in the catalog: x, y"):
        Catalog([LOCK], idle=["y", "x"])


def test_the_intents_of_a_skipped_handler_are_idle() -> None:
    skipped = [Skipped("weather:now", PLUGIN, "not enabled")]
    catalog = idling(Catalog([LOCK, WEATHER]), skipped)
    assert catalog.idle == {"weather_now"}
    assert idling(Catalog([LOCK, WEATHER]), []).idle == frozenset()


def test_an_idle_intent_keeps_why_it_was_skipped() -> None:
    by_handler = idling(Catalog([LOCK, WEATHER]), [Skipped("weather:now", PLUGIN, "off")])
    assert by_handler.why_idle == {"weather_now": "off"}
    by_tool = Skipped("mcp weather:now", PLUGIN, "cannot reach", "lock")
    assert idling(by_handler, [by_tool]).why_idle == {"weather_now": "off", "lock": "cannot reach"}


def test_the_slot_llm_is_never_offered_an_idle_intent() -> None:
    catalog = Catalog([LOCK, WEATHER, ASK_WEB], idle=["weather_now"])
    assert [i.id for i in offered(catalog)] == ["ask_web", "lock"]
    offer = build_offer(catalog, {})
    assert "weather_now" not in offer.system
    assert "weather_now" not in str(offer.schema)


def test_an_idle_plugin_intent_is_never_a_tool_even_when_named() -> None:
    catalog = Catalog([LOCK, WEATHER], idle=["weather_now"])
    chosen = tools(catalog, AgentTools(plugins=frozenset({"weather_now"})), {"lock"})
    assert [i.id for i in chosen] == ["lock"]
    assert chosen.problems == ()


def test_an_idle_intent_is_left_out_of_the_cheat_sheet() -> None:
    catalog = Catalog([LOCK, WEATHER], idle=["weather_now"])
    assert cheat_sheet(catalog, Language.ES) == [CheatSheetEntry("lock", ("bloquea",))]
