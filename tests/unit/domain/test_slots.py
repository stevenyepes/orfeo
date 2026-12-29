import pytest

from orfeo.domain.dates import SpanQuery
from orfeo.domain.errors import SlotValueError
from orfeo.domain.language import Language
from orfeo.domain.slots import TEXT_MAX_LENGTH, ChoiceSlot, DateSlot, DynamicSlot, IntSlot, TextSlot

WS = IntSlot(name="ws", minimum=1, maximum=10)


@pytest.mark.parametrize(("raw", "expected"), [(3, 3), (3.0, 3), ("7", 7), (10, 10)])
def test_int_slot_accepts_integral_values(raw: object, expected: int) -> None:
    assert WS.coerce(raw) == expected


@pytest.mark.parametrize("raw", [0, 11, 3.5, "tres", True, None])
def test_int_slot_rejects_out_of_range_or_non_integral(raw: object) -> None:
    with pytest.raises(SlotValueError):
        WS.coerce(raw)


def test_choice_slot_accepts_only_declared_values() -> None:
    player = ChoiceSlot(name="player", values={"spotify": "spotify", "firefox": "firefox"})
    assert player.coerce("spotify") == "spotify"
    with pytest.raises(SlotValueError):
        player.coerce("vlc")


def test_choice_slot_accepts_mapped_values_not_spoken_phrases() -> None:
    direction = ChoiceSlot(name="dir", values={"sube": "+", "baja": "-"})
    assert direction.coerce("+") == "+"
    with pytest.raises(SlotValueError):
        direction.coerce("sube")


def test_dynamic_slot_accepts_any_value_its_source_produced() -> None:
    app = DynamicSlot(name="app", source="apps")
    assert app.coerce("firefox.desktop") == "firefox.desktop"


@pytest.mark.parametrize("raw", ["", 3, None])
def test_dynamic_slot_rejects_empty_or_non_text(raw: object) -> None:
    with pytest.raises(SlotValueError):
        DynamicSlot(name="app", source="apps").coerce(raw)


DIRECTION = ChoiceSlot(
    name="dir",
    values={"turbo": "+"},
    phrases={Language.ES: {"sube": "+", "baja": "-"}, Language.EN: {"up": "+", "down": "-"}},
)


@pytest.mark.parametrize(
    ("language", "spoken"),
    [
        (Language.ES, {"sube": "+", "baja": "-", "turbo": "+"}),
        (Language.EN, {"up": "+", "down": "-", "turbo": "+"}),
    ],
)
def test_choice_slot_speaks_its_language_phrases_first_then_neutral_ones(
    language: Language, spoken: dict[str, str]
) -> None:
    assert list(DIRECTION.spoken(language).items()) == list(spoken.items())


def test_choice_slot_accepts_values_from_any_language() -> None:
    assert (DIRECTION.coerce("+"), DIRECTION.coerce("-")) == ("+", "-")
    assert DIRECTION.problems() == []


@pytest.mark.parametrize(
    ("slot", "problems"),
    [
        (ChoiceSlot(name="dir"), ["slot 'dir' has no phrases"]),
        (
            ChoiceSlot(name="dir", phrases={Language.ES: {"sube": "+"}}),
            ["slot 'dir' has no phrases for en"],
        ),
        (
            ChoiceSlot(name="dir", phrases={Language.ES: {"sube": "+"}, Language.EN: {}}),
            ["slot 'dir' has no phrases for en"],
        ),
        (
            ChoiceSlot(
                name="dir",
                phrases={Language.ES: {"sube": "+", "baja": "-"}, Language.EN: {"up": "+"}},
            ),
            ["slot 'dir': value '-' has no en phrase"],
        ),
        (
            ChoiceSlot(
                name="dir",
                values={"up": "+"},
                phrases={Language.ES: {"sube": "+"}, Language.EN: {"up": "+"}},
            ),
            ["slot 'dir': 'up' is in both 'values' and the en phrases"],
        ),
    ],
)
def test_choice_slot_problems(slot: ChoiceSlot, problems: list[str]) -> None:
    assert slot.problems() == problems


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("recetas de pasta", "recetas de pasta"),
        ("  recetas \t de\npasta.  ", "recetas de pasta"),
        ("¿qué es rust?", "qué es rust"),
        ("«canción»", "canción"),
        ("C++ tutorials", "C++ tutorials"),
        ("x" * TEXT_MAX_LENGTH, "x" * TEXT_MAX_LENGTH),
    ],
)
def test_text_slot_collapses_whitespace_and_drops_edge_punctuation(raw: str, expected: str) -> None:
    assert TextSlot(name="query").coerce(raw) == expected


@pytest.mark.parametrize("raw", ["", "  ", " .¿? ", "x" * (TEXT_MAX_LENGTH + 1), 3, None])
def test_text_slot_rejects_empty_too_long_or_non_text(raw: object) -> None:
    with pytest.raises(SlotValueError):
        TextSlot(name="query").coerce(raw)


WHEN = DateSlot(name="when")
DAYS = DateSlot(name="when", span=True)
EVERY = DateSlot(name="when", repeat=True)


@pytest.mark.parametrize(
    ("slot", "raw", "expected"),
    [
        (WHEN, "  el 15 de diciembre \t a las 3.", "el 15 de diciembre a las 3"),
        (WHEN, "Mañana a las 9 a. m.", "Mañana a las 9 a. m"),
        (WHEN, "en dos horas", "en dos horas"),
        (DAYS, "¿desde el lunes?", "desde el lunes"),
        (DAYS, "el lunes", "el lunes"),
        (DAYS, "del 1 al 5 de diciembre", "del 1 al 5 de diciembre"),
        (EVERY, "cada martes a las 8.", "cada martes a las 8"),
        (EVERY, "mañana a las 9", "mañana a las 9"),
    ],
)
def test_a_date_slot_keeps_the_words_said_once_they_read_as_one(
    slot: DateSlot, raw: str, expected: str
) -> None:
    assert slot.coerce(raw) == expected


@pytest.mark.parametrize(
    ("slot", "raw"),
    [
        (WHEN, "pagar la luz"),
        (WHEN, "esta semana"),
        (WHEN, "3"),
        (WHEN, ""),
        (WHEN, "mañana " * 20),
        (WHEN, 15),
        (WHEN, None),
        (DAYS, "a las 3"),
        (DAYS, "mañana a las 9"),
        (WHEN, "cada martes a las 8"),
        (DAYS, "todos los días"),
        (EVERY, "cada tres martes"),
    ],
)
def test_a_date_slot_refuses_words_that_say_no_date_of_its_kind(
    slot: DateSlot, raw: object
) -> None:
    with pytest.raises(SlotValueError):
        slot.coerce(raw)


def test_a_date_slot_reports_every_problem_with_its_query() -> None:
    query = SpanQuery(since='since:"{hours} hours ago"')
    assert DateSlot(name="when", span=True, query=query).problems() == []
    assert DateSlot(name="when", query=query).problems() == [
        "slot 'when': a query is only for a span"
    ]
    assert DateSlot(name="when", span=True, query=SpanQuery(since="{words}")).problems() == [
        "slot 'when': query.since: {words} is none of date, days, hours"
    ]


def test_a_repeat_is_a_moments_not_a_spans() -> None:
    assert EVERY.problems() == []
    assert DateSlot(name="when", span=True, repeat=True).problems() == [
        "slot 'when': a repeat is a moment's, not a span's"
    ]
