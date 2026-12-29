"""The agent's looks (D-123): what a look reads back, what a value may be copied from,
and the limits of looking."""

import pytest

from orfeo.domain.agent import (
    LOOK_LIMIT,
    LOOKS,
    MAX_LOOKS,
    PLAN_BUDGET,
    Course,
    Look,
    PlanEnd,
    Target,
    compound,
    look_observation,
    look_question,
    look_sources,
    looked_text,
    needs_a_look,
    needs_voice,
    pointed,
    pointer,
    quoted,
    unplanned,
)
from orfeo.domain.catalog import Catalog, Layer, Match
from orfeo.domain.intent import Handler, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.slots import ChoiceSlot, TextSlot
from orfeo.domain.transcript import only_points
from tests.factories import make_intent

ACT = make_intent("act", action=Meta(MetaKind.ACT), slots={}, templates={})
SEARCH = make_intent(
    "web_search",
    action=Handler("orfeo.web:search"),
    slots={"text": TextSlot(name="text")},
    templates={},
)
SCREEN = Look(Target.SCREEN, "¿qué error muestra la terminal?")


def plain() -> Course:
    return Course(act=Match(ACT, {}, "es"), request="busca el error", left=PLAN_BUDGET)


def test_spans_in_any_double_quotes_are_quoted() -> None:
    answer = 'Muestra "TypeError: x" y «ENOENT», además de “exit 1”; nada más.'
    assert quoted(answer) == ("TypeError: x", "ENOENT", "exit 1")


def test_an_answer_with_no_quotes_or_empty_ones_quotes_nothing() -> None:
    assert quoted('La terminal no muestra ningún error "" ni «  ».') == ()


def test_a_screen_look_lends_only_its_quoted_spans() -> None:
    answer = 'La terminal muestra "TypeError: x is undefined" en la línea 3.'
    assert look_sources(SCREEN, answer) == ("TypeError: x is undefined",)


def test_a_selection_look_lends_the_whole_selection() -> None:
    assert look_sources(Look(Target.SELECTION), "una frase seleccionada") == (
        "una frase seleccionada",
    )


def test_the_model_reads_what_a_look_read_marked_off() -> None:
    selection = look_observation(Look(Target.SELECTION), "  hola\n mundo ")
    assert selection == "read_selection: «hola mundo»"
    screen = look_observation(SCREEN, 'Muestra "E1".')
    assert screen == (
        "look_screen asked '¿qué error muestra la terminal?', the vision model answered:"
        + ' «Muestra "E1".»'
    )


def test_a_look_that_read_nothing_says_why() -> None:
    told = look_observation(Look(Target.SELECTION), None, "nothing is selected to ask about")
    assert told == "read_selection refused: nothing is selected to ask about"


def test_what_a_look_read_is_clipped_at_the_look_limit() -> None:
    told = look_observation(Look(Target.SELECTION), "a" * (LOOK_LIMIT + 50))
    assert told.endswith("…»")
    assert len(told) == len("read_selection: «»") + LOOK_LIMIT


def test_a_look_costs_time_and_lends_its_sources_but_no_action() -> None:
    looked = plain().looked("read_selection: «x»", ("x",), 2.0)
    assert (looked.looks, looked.actions, looked.sources) == (1, 0, ("x",))
    assert (looked.left, looked.seen) == (PLAN_BUDGET - 2.0, ("read_selection: «x»",))


def test_a_plan_may_look_at_most_max_looks_times() -> None:
    course = plain()
    for _ in range(MAX_LOOKS):
        assert course.refuses_look() is None
        course = course.looked("seen", (), 0.0)
    assert course.refuses_look() is PlanEnd.LIMIT


def test_a_held_look_is_forgotten_once_it_is_taken() -> None:
    waiting = plain().wait(SCREEN)
    assert waiting.waiting == SCREEN
    assert waiting.looked("seen", (), 0.0).waiting is None


def test_a_looked_value_always_needs_a_voice_whatever_the_risk() -> None:
    assert needs_voice(Risk.GREEN, hands_free=False, looked=True)
    assert not needs_voice(Risk.GREEN, hands_free=False)


def test_the_confirmation_names_each_looked_value_in_full() -> None:
    found = Match(SEARCH, {"text": "TypeError: x is undefined"}, "es")
    assert looked_text(found, ("text",)) == "text «TypeError: x is undefined»"


def test_the_look_names_are_reserved_and_asked_in_the_plan_s_language() -> None:
    assert frozenset({"read_selection", "look_screen", "web_lookup", "look_controls"}) == LOOKS
    assert [target.shown for target in Target] == ["selection", "screen", "web", "controls"]
    assert look_question(Target.SCREEN, Language.ES) == "¿Miro la pantalla?"
    assert look_question(Target.SELECTION, Language.EN) == "Read the selection?"


@pytest.mark.parametrize(
    "text",
    [
        "lo seleccionado",
        "Lo que tengo seleccionado",
        "esto",
        "lo que hay en pantalla",
        "what I selected",
        "what's on the screen",
        "this",
        "los seleccionados",
        "lo seleccionados",
        "lo que seleccioné",
        "lo que está seleccionado",
        "mi selección",
        "what I've selected",
        "the selected text",
        "the selection",
    ],
)
def test_a_pointer_at_the_selection_or_the_screen_is_no_value(text: str) -> None:
    """D-124: "busca lo seleccionado" searches for the selection, not for those words."""
    assert only_points(text)


@pytest.mark.parametrize(
    "text",
    [
        "recetas de pasta",
        "esto es raro",
        "TypeError en la línea 3",
        "this week's news",
        "los seleccionados de Colombia",
        "los marcados",
        "lo que seleccioné ayer en Amazon",
        "the selection process",
        "what I selected for dinner",
    ],
)
def test_words_that_say_something_are_a_value(text: str) -> None:
    assert not only_points(text)


def test_an_action_whose_text_only_points_needs_a_look() -> None:
    assert needs_a_look(Match(SEARCH, {"text": "lo seleccionado"}, "es"))
    assert not needs_a_look(Match(SEARCH, {"text": "recetas"}, "es"))


def test_the_pointer_is_the_text_that_only_points_unless_a_look_gave_it() -> None:
    """D-136: a looked value is what was read, whatever its words."""
    assert pointer(Match(SEARCH, {"text": "los seleccionados"}, "es")) == "los seleccionados"
    assert pointer(Match(SEARCH, {"text": "recetas"}, "es")) is None
    assert pointer(Match(SEARCH, {"text": "esto"}, "es"), ("text",)) is None


def test_a_meta_intent_reads_the_selection_itself() -> None:
    edit = make_intent(
        "dictate_edit",
        action=Meta(MetaKind.DICTATE_EDIT),
        slots={"text": TextSlot(name="text")},
        templates={},
    )
    assert not needs_a_look(Match(edit, {"text": "esto"}, "es"))


def test_a_pointing_action_becomes_the_catalogs_plan() -> None:
    found = Match(SEARCH, {"text": "what I selected"}, "en", Layer.LLM)
    assert pointed(found, Catalog([ACT, SEARCH])) == Match(ACT, {}, "en", Layer.LLM)


def test_without_a_plan_or_a_pointer_the_match_stands() -> None:
    pointing = Match(SEARCH, {"text": "esto"}, "es")
    saying = Match(SEARCH, {"text": "recetas"}, "es")
    assert pointed(pointing, Catalog([SEARCH])) == pointing
    assert pointed(saying, Catalog([ACT, SEARCH])) == saying


# --- free text that swallowed a second action (D-131) -----------------------------------


def test_an_action_whose_text_adds_an_action_is_compound() -> None:
    assert compound(Match(SEARCH, {"text": "la web de Hyprland y ábrela"}, "es"))
    assert not compound(Match(SEARCH, {"text": "recetas de arroz y frijoles"}, "es"))


def test_a_question_whose_text_adds_an_action_is_compound() -> None:
    # The answer is only shown: the action asked after it would be lost.
    ask = make_intent(
        "ask_web",
        action=Meta(MetaKind.ASK_WEB),
        slots={"query": TextSlot(name="query")},
        templates={},
    )
    assert compound(Match(ask, {"query": "the Hyprland docs and open them"}, "en"))


@pytest.mark.parametrize("kind", [MetaKind.DICTATE_EDIT, MetaKind.ACT])
def test_a_meta_intent_that_keeps_its_text_is_never_compound(kind: MetaKind) -> None:
    kept = make_intent(
        "kept", action=Meta(kind), slots={"text": TextSlot(name="text")}, templates={}
    )
    assert not compound(Match(kept, {"text": "abre la puerta y ciérrala"}, "es"))


# --- a plan that asks for a rewrite is the edit (D-125) ---------------------------------

TRIGGERED = make_intent(
    "act", action=Meta(MetaKind.ACT), slots={"then": TextSlot(name="then")}, templates={}
)
EDIT = make_intent(
    "dictate_edit",
    action=Meta(MetaKind.DICTATE_EDIT),
    slots={
        "to": ChoiceSlot(
            name="to",
            phrases={
                Language.ES: {"cópialo": "clipboard", "cópialo en el clipboard": "clipboard"},
                Language.EN: {"copy it": "clipboard"},
            },
        )
    },
    templates={},
)
PLANS_AND_EDITS = Catalog([TRIGGERED, EDIT])
LIVE_REST = (
    "mira el texto que tengo seleccionado Quiero mejorar ese mensaje con una forma más formal"
    " Hazlo y copialo en el clipboard"
)


@pytest.mark.parametrize(
    ("then", "slots"),
    [
        (LIVE_REST, {"to": "clipboard"}),
        ("hazlo más formal", {}),
        ("corrígelo", {}),
        ("tradúcelo al inglés y cópialo", {"to": "clipboard"}),
        ("fix the grammar and copy it", {"to": "clipboard"}),
    ],
)
def test_a_triggered_plan_that_asks_for_a_rewrite_is_the_edit(
    then: str, slots: dict[str, str]
) -> None:
    found = Match(TRIGGERED, {"then": then}, "es")
    assert unplanned(found, PLANS_AND_EDITS) == Match(EDIT, slots, "es")


@pytest.mark.parametrize(
    "then", ["si hay un error búscalo", "búscalo", "resúmeme lo que dice", "tradúcelo al inglés"]
)
def test_a_triggered_plan_that_asks_for_no_rewrite_stays_a_plan(then: str) -> None:
    found = Match(TRIGGERED, {"then": then}, "es")
    assert unplanned(found, PLANS_AND_EDITS) == found


def test_the_slot_llms_plan_is_read_from_what_was_heard() -> None:
    found = Match(TRIGGERED, {}, "es", Layer.LLM)
    heard = "hazlo más formal y cópialo"
    assert unplanned(found, PLANS_AND_EDITS, heard) == Match(
        EDIT, {"to": "clipboard"}, "es", Layer.LLM
    )
    assert unplanned(found, PLANS_AND_EDITS, "pon música y sube el volumen") == found
    # Without a trigger, only a rewrite sent to the clipboard is the whole request.
    assert unplanned(found, PLANS_AND_EDITS, "hazlo más formal y bloquea") == found


def test_without_the_edit_or_a_plan_the_match_stands() -> None:
    found = Match(TRIGGERED, {"then": "hazlo más formal"}, "es")
    assert unplanned(found, Catalog([TRIGGERED])) == found
    searching = Match(SEARCH, {"text": "corrige la ortografía"}, "es")
    assert unplanned(searching, Catalog([SEARCH, EDIT])) == searching
