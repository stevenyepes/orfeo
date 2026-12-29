import pytest

from orfeo.domain.language import Language
from orfeo.domain.transcript import (
    Addressed,
    Command,
    Dictate,
    Unaddressed,
    WakeRoute,
    adds_action,
    after_words,
    asks_rewrite,
    before_tail,
    command_text,
    dictated,
    folded,
    near_wake,
    press_route,
    says,
    says_number,
    wake_route,
)


@pytest.mark.parametrize(
    ("transcript", "command"),
    [
        ("Orfeo abre zen", "abre zen"),
        ("Orfeo, abre zen.", "abre zen."),
        ("¿Puedes abrir zen?", "abrir zen?"),
        ("¿Orfeo, me puedes abrir zen, por favor?", "abrir zen"),
        ("Podrías subir el volumen", "subir el volumen"),
        ("abre zen, por favor", "abre zen"),
        ("Por favor, pausa", "pausa"),
        ("please open zen", "open zen"),
        ("Can you switch to kitty please", "switch to kitty"),
        ("could you mute", "mute"),
        ("abre zen", "abre zen"),
    ],
)
def test_wake_word_and_courtesy_are_not_part_of_the_command(transcript: str, command: str) -> None:
    assert command_text(transcript) == command


@pytest.mark.parametrize(
    "transcript",
    ["orfeonismo es una palabra", "pleased to meet you", "puedesito", "abre el orfeo"],
)
def test_only_whole_leading_words_are_stripped(transcript: str) -> None:
    assert command_text(transcript) == transcript


@pytest.mark.parametrize("transcript", ["Orfeo", "por favor", "Orfeo, por favor."])
def test_address_alone_leaves_nothing(transcript: str) -> None:
    assert command_text(transcript).strip(" .") == ""


# --- folding --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("Nueva línea.", "nueva linea"),
        ("  ¡ÓRFEO!  ", "orfeo"),
        ("Orfeo,sube…el volumen", "orfeo sube el volumen"),
        ("", ""),
    ],
)
def test_folding_ignores_case_accents_and_punctuation(text: str, words: str) -> None:
    assert folded(text) == words


@pytest.mark.parametrize(
    ("text", "rest"),
    [
        ("Hey Orfeo, sube", "sube"),
        ("hey, orfeo: sube", "sube"),
        ("Hey Orfeo", ""),
        ("Hey", None),
        ("Hey Orfeón", None),
        ("Orfeo hey", None),
    ],
)
def test_after_words_matches_whole_words_in_order(text: str, rest: str | None) -> None:
    assert after_words(text, ["hey orfeo"]) == rest


def test_after_words_takes_the_first_phrase_that_matches() -> None:
    assert after_words("Oye Orfeo, pausa", ["oye", "oye orfeo"]) == "Orfeo, pausa"


def test_a_phrase_without_words_matches_nothing() -> None:
    assert after_words("abre zen", ["", "¡!"]) is None


# --- the wake route -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("transcript", "route"),
    [
        ("Orfeo, sube el volumen.", Command("sube el volumen.")),
        ("Orfeo sube el volumen", Command("sube el volumen")),
        ("orfeo. Abre zen", Command("Abre zen")),
        ("¿Orfeo, puedes abrir zen?", Command("puedes abrir zen?")),
        ("ÓRFEO: pausa", Command("pausa")),
        ("Orfeo… next track", Command("next track")),
        ("Orfeo, switch to kitty.", Command("switch to kitty.")),
        ("Orfeo", Addressed()),
        ("Orfeo.", Addressed()),
        ("¡Orfeo!", Addressed()),
    ],
)
def test_a_woken_utterance_must_start_with_the_wake_phrase(
    transcript: str, route: WakeRoute
) -> None:
    assert wake_route(transcript, needs_wake_phrase=True) == route


@pytest.mark.parametrize(
    "transcript",
    [
        "sube el volumen",
        "Le dije a Orfeo que subiera",
        "Orfeón de Donostia",
        "Morfeo, abre zen",
        "",
        "...",
    ],
)
def test_without_the_wake_phrase_a_woken_utterance_is_a_false_trigger(transcript: str) -> None:
    assert wake_route(transcript, needs_wake_phrase=True) == Unaddressed()


@pytest.mark.parametrize(
    ("transcript", "route"),
    [
        ("Sube el volumen.", Command("Sube el volumen.")),
        ("¿Abre zen?", Command("Abre zen?")),
        ("Orfeo, pausa", Command("pausa")),
        ("sí", Command("sí")),
        ("Escribe hola", Dictate("hola")),
        ("", Addressed()),
        ("…", Addressed()),
    ],
)
def test_in_the_follow_up_window_no_wake_phrase_is_needed(
    transcript: str, route: WakeRoute
) -> None:
    assert wake_route(transcript, needs_wake_phrase=False) == route


@pytest.mark.parametrize(
    ("transcript", "text"),
    [
        ("Orfeo, escribe hola mundo.", "hola mundo."),
        ("Orfeo escribe: ¿qué tal?", "¿qué tal?"),
        ("Orfeo, dicta: nos vemos mañana", "nos vemos mañana"),
        ("ORFEO, ESCRIBE Hola", "Hola"),
        ("Orfeo, write see you tomorrow.", "see you tomorrow."),
        ("Orfeo, type hello, world", "hello, world"),
        ("Orfeo. Type. Hello", "Hello"),
    ],
)
def test_a_dictation_prefix_after_the_wake_phrase_forces_dictation(
    transcript: str, text: str
) -> None:
    assert wake_route(transcript, needs_wake_phrase=True) == Dictate(text)


@pytest.mark.parametrize(
    "transcript",
    ["Orfeo, escríbele a Ana", "Orfeo, dictado nuevo", "Orfeo, typewriter", "Orfeo, abre escribe"],
)
def test_only_a_whole_leading_prefix_forces_dictation(transcript: str) -> None:
    assert isinstance(wake_route(transcript, needs_wake_phrase=True), Command)


@pytest.mark.parametrize("transcript", ["Orfeo, escribe.", "Orfeo, type", "Orfeo write:"])
def test_a_prefix_with_nothing_to_type_is_only_addressed(transcript: str) -> None:
    assert wake_route(transcript, needs_wake_phrase=True) == Addressed()


@pytest.mark.parametrize(
    ("transcript", "command"), [("Orfeo, dicta.", "dicta."), ("Dicta", "Dicta")]
)
def test_dicta_alone_is_a_command_that_starts_dictation(transcript: str, command: str) -> None:
    assert wake_route(transcript, needs_wake_phrase=False) == Command(command)
    assert press_route(transcript) == Command(transcript)


def test_courtesy_before_the_prefix_is_dropped_hands_free_too() -> None:
    route = wake_route("Orfeo, por favor, escribe hola", needs_wake_phrase=True)
    assert route == Dictate("hola")


# --- the command key (D-104) ---------------------------------------------------------


@pytest.mark.parametrize(
    ("transcript", "text"),
    [
        ("Escribe esto es una prueba", "esto es una prueba"),
        ("Orfeo escribe Buenas, Luis, ¿cómo estás?", "Buenas, Luis, ¿cómo estás?"),
        ("Escribe Buenas, Luis, ¿cómo estás?", "Buenas, Luis, ¿cómo estás?"),
        ("¿Puedes escribir…", None),
        ("Por favor, escribe ven, por favor.", "ven, por favor."),
        ("Dicta: nos vemos mañana", "nos vemos mañana"),
        ("Write see you tomorrow.", "see you tomorrow."),
        ("Type. Hello", "Hello"),
    ],
)
def test_a_command_press_that_starts_with_a_prefix_is_dictated(
    transcript: str, text: str | None
) -> None:
    route = press_route(transcript)
    assert route == (Command(transcript) if text is None else Dictate(text))
    assert dictated(transcript) == text


@pytest.mark.parametrize("transcript", ["Escribe.", "Orfeo, type", "por favor escribe"])
def test_a_command_press_of_a_prefix_alone_has_nothing_to_do(transcript: str) -> None:
    assert press_route(transcript) == Addressed()
    assert dictated(transcript) == ""


@pytest.mark.parametrize(
    "transcript",
    ["Hazlo más formal", "Comienza el dictado", "escríbele a Ana", "abre escribe", "Dictado."],
)
def test_any_other_command_press_goes_to_the_router_as_heard(transcript: str) -> None:
    assert press_route(transcript) == Command(transcript)
    assert dictated(transcript) is None


def test_wake_phrases_and_prefixes_are_configurable() -> None:
    route = wake_route(
        "Oye Orfeo, apunta comprar pan",
        needs_wake_phrase=True,
        wake_phrases=("orfeo", "oye orfeo"),
        dictation_prefixes={Language.ES: ("apunta",)},
    )
    assert route == Dictate("comprar pan")
    plain = wake_route("Orfeo escribe hola", needs_wake_phrase=True, dictation_prefixes={})
    assert plain == Command("escribe hola")


@pytest.mark.parametrize(
    ("words", "said"),
    [
        ("recetas de pasta", True),
        ("Recetas de pasta.", True),
        ("recetas de", True),
        ("canción", True),
        ("recetas pasta", False),
        ("recetas de pastas", False),
        ("cetas de pasta", False),
        ("tutoriales de rust", False),
        ("", False),
        ("¿?", False),
    ],
)
def test_says_holds_free_text_to_whole_words_in_order(words: str, said: bool) -> None:
    assert says("Busca en internet recetas de pasta, la canción", words) is said


@pytest.mark.parametrize(
    ("transcript", "value", "said"),
    [
        ("pon el volumen al 25", 25, True),
        ("pon el volumen al 25%", 25, True),
        ("ve a la 4ª pestaña", 4, True),
        ("go to the 4th tab", 4, True),
        ("temporizador de 1.440 minutos", 1440, True),
        ("pon el volumen al veinticinco", 25, True),
        ("set the volume to Twenty-Five.", 25, True),
        ("pon el volumen al 125", 25, False),
        ("pon el volumen al 25", 2, False),
        ("ve a la pestaña de youtube", 4, False),
        ("ve a la pestaña cuatro", 3, False),
    ],
)
def test_says_number_holds_a_number_to_digits_or_whole_words(
    transcript: str, value: int, said: bool
) -> None:
    spellings = {25: ("veinticinco", "twenty-five"), 4: ("cuatro", "cuarta"), 3: ("tres",)}
    assert says_number(transcript, value, spellings.get(value, ())) is said


PHRASES = ("orfeo",)


@pytest.mark.parametrize(
    ("transcript", "near"),
    [
        ("Or fair play.", "or fair"),
        ("Or fail.", "or fail"),
        ("Or feel.", "or feel"),
        ("Porfeo, escritorio", "porfeo"),
        ("Orfeu, sube el volumen", "orfeu"),
    ],
)
def test_a_misheard_wake_phrase_is_named_alone(transcript: str, near: str) -> None:
    assert near_wake(transcript, PHRASES) == near


@pytest.mark.parametrize(
    "transcript",
    [
        "Y entonces le dije que no.",
        "Mañana vamos al cine con los niños",
        "Orfeo, abre zen",
        "",
    ],
)
def test_speech_not_like_the_wake_phrase_is_never_named(transcript: str) -> None:
    assert near_wake(transcript, PHRASES) is None


def test_only_the_opening_words_are_named_never_what_follows() -> None:
    near = near_wake("Or fair, mi contraseña es secreta", PHRASES)
    assert near == "or fair"


def test_a_two_word_phrase_is_compared_with_two_or_three_words() -> None:
    assert near_wake("Hey jar vis, pausa", ("hey jarvis",)) == "hey jar vis"


# --- the clipboard tail and rewrite requests (D-125) ------------------------------------

TAILS = ("cópialo", "cópialo al portapapeles", "cópialo en el clipboard", "copy it")


@pytest.mark.parametrize(
    ("text", "before"),
    [
        ("hazlo más formal y cópialo", "hazlo más formal"),
        ("Hazlo más formal, y cópialo al portapapeles.", "Hazlo más formal"),
        (
            "Quiero mejorar ese mensaje. Hazlo y copialo en el clipboard.",
            "Quiero mejorar ese mensaje. Hazlo",
        ),
        ("fix the grammar and Copy it", "fix the grammar"),
        ("hazlo más formal cópialo", "hazlo más formal"),
        ("cópialo", ""),
    ],
)
def test_a_tail_and_its_joining_word_are_cut_off_as_said(text: str, before: str) -> None:
    assert before_tail(text, TAILS) == before


def test_the_longest_tail_is_cut_off() -> None:
    tails = ("en el portapapeles", "déjalo en el portapapeles")
    assert before_tail("Hazlo y déjalo en el portapapeles", tails) == "Hazlo"


@pytest.mark.parametrize(
    "text", ["hazlo más formal", "cópialo y hazlo más formal", "copy it twice", "recópialo"]
)
def test_a_text_that_does_not_end_with_a_tail_has_none(text: str) -> None:
    assert before_tail(text, TAILS) is None


@pytest.mark.parametrize(
    "text",
    [
        "mira el texto que tengo seleccionado. Quiero mejorar ese mensaje con una forma más formal",
        "corrígelo",
        "hazlo más formal",
        "revisa la ortografía",
        "reescríbelo como un correo",
        "fix the grammar",
        "make it more polite",
        "rephrase it",
    ],
)
def test_words_only_a_rewrite_uses_ask_for_one(text: str) -> None:
    assert asks_rewrite(text)


@pytest.mark.parametrize(
    "text",
    [
        "si hay un error búscalo",
        "búscalo",
        "dime qué botón pulso",
        "abre la URL que hay en pantalla",
        "pon el temporizador que dice la ventana",
        "search for it",
        "resúmeme lo que dice",
        "tradúceme el error",
    ],
)
def test_other_requests_ask_for_no_rewrite(text: str) -> None:
    assert not asks_rewrite(text)


@pytest.mark.parametrize("text", ["tradúcelo al inglés", "resúmelo", "translate it", "shorten it"])
def test_a_translation_or_summary_is_a_rewrite_only_when_copied(text: str) -> None:
    # Alone it may ask about the screen ("resúmeme lo que dice"): an answer, not a rewrite.
    assert not asks_rewrite(text)
    assert asks_rewrite(text, copied=True)


@pytest.mark.parametrize(
    "text",
    [
        "la web oficial de Hyperland y ábrela en el escritorio dos",
        "la web oficial de Hyprland y Ábrela.",
        "el manual y abrelo en el 2",
        "la documentación de Rust y abre el primer resultado",
        "la página de Hyprland y luego ábrela",
        "la wiki de Arch, y ponla en el escritorio 3",
        "un video de gatos y mándalo al workspace 2",
        "la canción e inicia la reproducción",
        "el error y cópialo",
        "the Hyprland website and open it",
        "the Hyprland website and then open it on workspace 2",
        "rust docs then open the first one",
        "the docs and put them on workspace 2",
    ],
)
def test_a_conjunction_and_an_action_add_one(text: str) -> None:
    """D-131: seen live, "busca la web oficial de Hyperland y ábrela en el escritorio
    dos" searched for all of it."""
    assert adds_action(text)


@pytest.mark.parametrize(
    "text",
    [
        "recetas de arroz y frijoles",
        "tom y jerry",
        "la marea alta y baja",
        "sube y baja",
        "mesas y escritorios",
        "cómo abrir un archivo y cerrarlo",
        "salt and pepper",
        "rock and roll",
        "lock and key",
        "copy and paste shortcuts",
        "open and closed",
        "y ábrela",
        "ábrela",
    ],
)
def test_a_conjunction_alone_adds_no_action(text: str) -> None:
    assert not adds_action(text)
