import pytest

from orfeo.adapters.matching.hassil_matcher import HassilMatcher
from orfeo.domain.catalog import Catalog
from orfeo.domain.intent import Command, Handler
from orfeo.domain.language import Language
from orfeo.domain.slots import ChoiceSlot, DynamicSlot, IntSlot, TextSlot
from tests.factories import make_intent
from tests.fakes import FIREFOX, NAUTILUS, FixedApps

CATALOG = Catalog(
    [
        make_intent(),
        # Same slot name, different range: lists must not collide across intents.
        make_intent(
            "volume_set",
            action=Command(("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "{ws}%")),
            slots={"ws": IntSlot(name="ws", minimum=0, maximum=100)},
            templates={Language.ES: ("volumen al {ws}",), Language.EN: ("volume to {ws}",)},
        ),
    ]
)
MATCHER = HassilMatcher(CATALOG)


@pytest.mark.parametrize(
    ("text", "intent_id", "slots", "language"),
    [
        ("mueve esto al workspace 3", "window_move_ws", {"ws": 3}, "es"),
        ("Mueve esto al workspace tres.", "window_move_ws", {"ws": 3}, "es"),
        ("move this to workspace seven", "window_move_ws", {"ws": 7}, "en"),
        ("volumen al 80", "volume_set", {"ws": 80}, "es"),
    ],
)
def test_matches_both_languages_with_typed_slots(
    text: str, intent_id: str, slots: dict[str, int], language: str
) -> None:
    match = MATCHER.match(text)
    assert match is not None
    assert (match.intent.id, dict(match.slots), match.language) == (intent_id, slots, language)


@pytest.mark.parametrize("text", ["mueve esto al workspace 80", "abre firefox", ""])
def test_out_of_range_or_unknown_is_no_match(text: str) -> None:
    assert MATCHER.match(text) is None


APP_OPEN = make_intent(
    "app_open",
    action=Handler("orfeo.apps:open"),
    slots={"app": DynamicSlot(name="app", source="apps")},
    templates={Language.ES: ("abre [el] {app}",), Language.EN: ("open {app}",)},
)
APPS = FixedApps(
    FIREFOX, NAUTILUS, phrases={"firefox": FIREFOX.desktop_id, "files": NAUTILUS.desktop_id}
)


@pytest.mark.parametrize(
    ("text", "app"),
    [("abre el firefox", "firefox.desktop"), ("Open Files", "org.gnome.Nautilus.desktop")],
)
def test_dynamic_slot_matches_phrases_from_its_source(text: str, app: str) -> None:
    matcher = HassilMatcher(Catalog([APP_OPEN]), value_sources={"apps": APPS})
    match = matcher.match(text)
    assert match is not None
    assert dict(match.slots) == {"app": app}


@pytest.mark.parametrize("text", ["abre gimp", "open nautilus", "abre"])
def test_a_phrase_the_source_lacks_is_no_match(text: str) -> None:
    matcher = HassilMatcher(Catalog([APP_OPEN]), value_sources={"apps": APPS})
    assert matcher.match(text) is None


def test_a_missing_source_matches_nothing_instead_of_failing() -> None:
    assert HassilMatcher(Catalog([APP_OPEN])).match("abre firefox") is None


STEP = make_intent(
    "volume_step",
    action=Command(("wpctl", "5%{dir}")),
    slots={
        "dir": ChoiceSlot(
            name="dir",
            values={"turbo": "+"},
            phrases={
                Language.ES: {"sube": "+", "baja": "-"},
                Language.EN: {"up": "+", "down": "-"},
            },
        )
    },
    templates={Language.ES: ("volumen {dir}",), Language.EN: ("volume {dir}",)},
)


@pytest.mark.parametrize(
    ("text", "value", "language"),
    [
        ("volumen sube", "+", "es"),
        ("volume down", "-", "en"),
        ("volumen turbo", "+", "es"),
        ("volume turbo", "+", "en"),
    ],
)
def test_each_grammar_offers_its_own_and_neutral_choice_phrases(
    text: str, value: str, language: str
) -> None:
    match = HassilMatcher(Catalog([STEP])).match(text)
    assert match is not None
    assert (dict(match.slots), match.language) == ({"dir": value}, language)


@pytest.mark.parametrize("text", ["volumen up", "volume sube", "volume baja"])
def test_a_choice_phrase_of_the_other_language_is_no_match(text: str) -> None:
    assert HassilMatcher(Catalog([STEP])).match(text) is None


@pytest.mark.parametrize(
    ("text", "intent_id"),
    [
        ("MUEVE ESTO AL WORKSPACE 3", "window_move_ws"),
        ("muevé ésto al workspace 3", "window_move_ws"),
    ],
)
def test_case_and_stray_accents_still_match(text: str, intent_id: str) -> None:
    match = MATCHER.match(text)
    assert match is not None
    assert match.intent.id == intent_id


def test_accented_templates_match_unaccented_speech() -> None:
    accented = Catalog(
        [
            make_intent(
                "next",
                action=Command(("playerctl", "next")),
                slots={},
                templates={Language.ES: ("siguiente canción",), Language.EN: ("next song",)},
            )
        ]
    )
    match = HassilMatcher(accented).match("siguiente cancion")
    assert match is not None
    assert match.intent.id == "next"


def test_number_words_keep_their_accents_on_the_exact_pass() -> None:
    match = MATCHER.match("volumen al dieciséis")
    assert match is not None
    assert dict(match.slots) == {"ws": 16}


SEARCH = make_intent(
    "web_search",
    action=Handler("orfeo.web:search"),
    slots={"query": TextSlot(name="query")},
    templates={
        Language.ES: (
            "busca [en internet] {query}",
            "busca {query} en google",
            "hazme una búsqueda de {query}",
        ),
        Language.EN: ("search for {query}",),
    },
)
# Declared after the wildcard intent: a fixed template still wins (D-081).
FIND = make_intent(
    templates={Language.ES: ("busca el workspace {ws}",), Language.EN: ("find workspace {ws}",)}
)
SEARCHING = HassilMatcher(Catalog([SEARCH, FIND]))


@pytest.mark.parametrize(
    ("text", "query", "language"),
    [
        ("Busca recetas de pasta.", "recetas de pasta", "es"),
        ("busca en internet la canción de Shakira", "la canción de Shakira", "es"),
        ("busca recetas en google", "recetas", "es"),
        ("busca el workspace once", "el workspace once", "es"),
        ("search for rust tutorials", "rust tutorials", "en"),
        # Hassil's own value drops the punctuation inside it; the span keeps it (D-127).
        ("busca https://hyprland.org/news?page=2", "https://hyprland.org/news?page=2", "es"),
        ("busca recetas: pasta, rápida.", "recetas: pasta, rápida", "es"),
    ],
)
def test_free_text_is_what_the_template_leaves_as_said(
    text: str, query: str, language: str
) -> None:
    match = SEARCHING.match(text)
    assert match is not None
    assert (match.intent.id, dict(match.slots), match.language) == (
        "web_search",
        {"query": query},
        language,
    )


def test_a_fixed_template_wins_over_free_text() -> None:
    match = SEARCHING.match("busca el workspace 3")
    assert match is not None
    assert (match.intent.id, dict(match.slots)) == ("window_move_ws", {"ws": 3})


@pytest.mark.parametrize(
    ("text", "query"),
    [
        ("hazme una busqueda de la canción de Shakira", "la canción de Shakira"),
        ("HAZME UNA BUSQUEDA DE Straße in Köln", "Straße in Köln"),
    ],
)
def test_free_text_templates_are_accent_insensitive_and_keep_the_text_as_said(
    text: str, query: str
) -> None:
    match = SEARCHING.match(text)
    assert match is not None
    assert (match.intent.id, dict(match.slots)) == ("web_search", {"query": query})


@pytest.mark.parametrize("text", ["busca", "search for", f"busca {'x' * 201}"])
def test_no_text_or_too_much_is_no_match(text: str) -> None:
    assert SEARCHING.match(text) is None
