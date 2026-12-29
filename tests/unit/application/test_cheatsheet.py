import pytest

from orfeo.application.cheatsheet import (
    CheatSheetEntry,
    cheat_sheet,
    example_phrase,
    format_cheat_sheet,
    format_cheat_sheet_toast,
    said_as,
)
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import Command, Handler, Intent, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.slots import ChoiceSlot, IntSlot, SlotSpec, TextSlot
from tests.factories import make_intent

SLOTS: dict[str, SlotSpec] = {
    "ws": IntSlot(name="ws", minimum=1, maximum=10),
    "pct": IntSlot(name="pct", minimum=0, maximum=100),
    "dir": ChoiceSlot(name="dir", values={"sube": "+", "baja": "-"}),
}


@pytest.mark.parametrize(
    ("template", "phrase"),
    [
        ("pausa", "pausa"),
        ("(siguiente|próxima) (canción|pista)", "siguiente canción"),
        ("skip [this|the] [song|track]", "skip"),
        ("[(pon|vuelve a)] [la] (canción|pista) anterior", "canción anterior"),
        ("((a|b) c|d) e", "a c e"),
        ("(pon [el]|sube) volumen", "pon volumen"),
        ("(a;b) c", "a b c"),
        ("volumen [al] {pct} [por ciento]", "volumen 50"),
        ("mueve al workspace {ws}", "mueve al workspace 5"),
        ("{dir} [un poco] el volumen", "sube el volumen"),
        ("di {unknown}", "di <unknown>"),
        ("(abierto [sin cerrar", "abierto"),
        ("roto {ws", "roto 5"),
    ],
)
def test_example_phrase_takes_first_alternatives_and_samples_slots(
    template: str, phrase: str
) -> None:
    assert example_phrase(template, SLOTS, Language.ES) == phrase


@pytest.mark.parametrize(("language", "phrase"), [(Language.ES, "sube"), (Language.EN, "up")])
def test_example_phrase_samples_the_language_own_choice_phrases(
    language: Language, phrase: str
) -> None:
    direction = ChoiceSlot(
        name="dir",
        values={"turbo": "++"},
        phrases={Language.ES: {"sube": "+"}, Language.EN: {"up": "+", "more": "+"}},
    )
    assert example_phrase("{dir}", {"dir": direction}, language) == phrase


def test_sheet_shows_examples_of_an_intent_no_template_holds() -> None:
    ask = Intent(
        id="ask_general",
        risk=Risk.GREEN,
        action=Meta(MetaKind.ASK_GENERAL),
        examples={Language.ES: ("¿qué es un mol?",), Language.EN: ("what is a mole?",)},
    )
    catalog = Catalog([ask])
    assert cheat_sheet(catalog, Language.EN) == [
        CheatSheetEntry("ask_general", ("what is a mole?",))
    ]


def test_toast_format_keeps_the_first_phrase_of_each_intent() -> None:
    toast = format_cheat_sheet_toast(
        [CheatSheetEntry("lock", ("bloquea", "bloquea pantalla")), CheatSheetEntry("mute", ("x",))]
    )
    assert toast == "bloquea\nx"


def test_sheet_lists_each_language_sorted_and_deduplicated() -> None:
    catalog = Catalog(
        [
            make_intent(),
            make_intent(
                "next",
                action=Command(("playerctl", "next")),
                slots={},
                templates={
                    Language.ES: ("(siguiente|próxima) canción", "siguiente [la] canción"),
                    Language.EN: ("next (song|track)",),
                },
            ),
            make_intent("noop", action=Handler("orfeo.handlers:noop"), slots={}, templates={}),
            make_intent(
                "silent",
                action=Command(("true",)),
                slots={},
                templates={Language.ES: ("[shh]",), Language.EN: ("[shh]",)},
            ),
        ]
    )
    assert cheat_sheet(catalog, Language.ES) == [
        CheatSheetEntry("next", ("siguiente canción",)),
        CheatSheetEntry("window_move_ws", ("mueve esto al workspace 5",)),
    ]
    assert cheat_sheet(catalog, Language.EN) == [
        CheatSheetEntry("next", ("next song",)),
        CheatSheetEntry("window_move_ws", ("move this to workspace 5",)),
    ]


def test_format_aligns_ids_and_joins_phrases() -> None:
    text = format_cheat_sheet(
        [CheatSheetEntry("lock", ("bloquea", "bloquea pantalla")), CheatSheetEntry("mute", ("x",))]
    )
    assert text == "lock  bloquea · bloquea pantalla\nmute  x"


def test_format_of_nothing_is_empty() -> None:
    assert format_cheat_sheet([]) == ""


def test_said_as_names_the_action_with_its_own_values() -> None:
    moved = Match(make_intent(), {"ws": 3}, "es")
    assert said_as(moved) == "mueve esto al workspace 3"
    assert said_as(Match(make_intent(), {"ws": 3}, "en")) == "move this to workspace 3"


def test_said_as_says_a_choice_value_as_spoken_in_the_language() -> None:
    slots: dict[str, SlotSpec] = {
        "dir": ChoiceSlot(
            name="dir",
            phrases={Language.ES: {"sube": "+"}, Language.EN: {"up": "+"}},
        )
    }
    templates = {Language.ES: ("{dir} el volumen",), Language.EN: ("turn it {dir}",)}
    action = Command(("pamixer", "{dir}"))
    intent = make_intent("volume", action=action, slots=slots, templates=templates)
    assert said_as(Match(intent, {"dir": "+"}, "es")) == "sube el volumen"
    assert said_as(Match(intent, {"dir": "+"}, "en")) == "turn it up"


def test_said_as_leaves_free_text_out_and_needs_a_template() -> None:
    slots: dict[str, SlotSpec] = {"query": TextSlot(name="query")}
    templates = {Language.ES: ("busca {query} en internet",), Language.EN: ("look up {query}",)}
    action = Handler("orfeo.handlers:web_search")
    intent = make_intent("web_search", action=action, slots=slots, templates=templates)
    assert said_as(Match(intent, {"query": "mi contraseña"}, "es")) == "busca … en internet"
    unsaid = make_intent("web_search", action=action, slots=slots, templates={})
    assert said_as(Match(unsaid, {"query": "my password"}, "en")) is None
