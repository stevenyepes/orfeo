"""Controls on screen by name (D-220): what the focused window's accessibility tree
shows, matched against the target the user said. Element names are untrusted text a
program sets: compared with what was said, never followed."""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

from orfeo.domain.errors import ScreenError
from orfeo.domain.language import Language
from orfeo.domain.screen import Region
from orfeo.domain.transcript import folded

POINTED_SECONDS = 4.0
"""How long a pointed box stays drawn."""


@dataclass(frozen=True, slots=True)
class Bounds:
    """How much of a window's tree is read before it is called too large to read."""

    nodes: int = 6000
    """A YouTube page in Zen with its share dialog open is about 3600 (D-224)."""
    depth: int = 40
    seconds: float = 2.0
    """A web page in Firefox is about 1600 nodes, walked in 0.35 s (D-222); 3600 in
    0.5 s to 1 s (D-224)."""


class ControlRole(StrEnum):
    """The roles a person addresses by name. A label is not one: GTK gives a button's
    inner label the button's name, and the button is what was meant."""

    BUTTON = "button"
    TOGGLE = "toggle"
    CHECK_BOX = "check box"
    RADIO = "radio"
    MENU = "menu"
    MENU_ITEM = "menu item"
    TAB = "tab"
    LINK = "link"
    ENTRY = "entry"
    TEXT = "text"
    """A text area: an app's multi-line text, a web page's editable region (D-226)."""
    PASSWORD = "password"  # noqa: S105 - a role, not a secret
    """A password field: never filled by voice, never read (D-226)."""
    COMBO_BOX = "combo box"
    LIST_ITEM = "list item"
    SLIDER = "slider"
    ROW = "row"
    """A table's or a tree's row: a mail in a list, a file. Its name is what it holds,
    content and not a command (D-225)."""
    FOLDED = "folded field"
    """A field a web page shows as its label until it is clicked: Gmail's recipients
    once the caret left them (D-226). Its name is the label's text; pressed, it opens
    the field, named alike. Only `fill_field` reaches it."""


LISTED = frozenset({ControlRole.ROW, ControlRole.LIST_ITEM})
"""The roles a list is made of, which a position picks among (D-225)."""


@dataclass(frozen=True, slots=True)
class Control:
    """One element of the tree: its name, its role, and its box in window coordinates
    when the toolkit gave one with an area."""

    name: str
    role: ControlRole
    box: Region | None = None
    description: str = ""
    actions: int = 0
    path: tuple[int, ...] = ()
    """Where it is in its app's tree, by child index from the app (D-223)."""
    alert: bool = False
    """It sits in an alert."""
    enabled: bool = True
    editable: bool = False
    """Its text can be changed (D-226)."""

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ScreenError("a control needs a name")
        if self.actions < 0:
            raise ScreenError(f"{self.actions} is not a number of actions")


@dataclass(frozen=True, slots=True)
class Seen:
    """The focused window, in the compositor's layout pixels, and its controls."""

    window: Region
    title: str
    controls: tuple[Control, ...]
    pid: int | None = None


@dataclass(frozen=True, slots=True)
class Pointed:
    """What `point_at` draws: the label it says, and each box in layout pixels, numbered
    from 1 in order."""

    label: str
    boxes: tuple[Region, ...]

    def __post_init__(self) -> None:
        if not self.boxes:
            raise ScreenError("nothing to point at")


_ROLE_WORDS: dict[Language, tuple[tuple[str, frozenset[ControlRole]], ...]] = {
    Language.ES: (
        ("boton", frozenset({ControlRole.BUTTON, ControlRole.TOGGLE})),
        ("casilla", frozenset({ControlRole.CHECK_BOX})),
        ("opcion", frozenset({ControlRole.RADIO, ControlRole.MENU_ITEM, ControlRole.LIST_ITEM})),
        ("menu", frozenset({ControlRole.MENU, ControlRole.MENU_ITEM})),
        ("pestana", frozenset({ControlRole.TAB})),
        ("enlace", frozenset({ControlRole.LINK})),
        ("campo", frozenset({ControlRole.ENTRY, ControlRole.TEXT, ControlRole.COMBO_BOX})),
        ("desplegable", frozenset({ControlRole.COMBO_BOX})),
        ("fila", frozenset({ControlRole.ROW})),
    ),
    Language.EN: (
        ("button", frozenset({ControlRole.BUTTON, ControlRole.TOGGLE})),
        ("checkbox", frozenset({ControlRole.CHECK_BOX})),
        ("check box", frozenset({ControlRole.CHECK_BOX})),
        ("option", frozenset({ControlRole.RADIO, ControlRole.MENU_ITEM, ControlRole.LIST_ITEM})),
        ("menu", frozenset({ControlRole.MENU, ControlRole.MENU_ITEM})),
        ("tab", frozenset({ControlRole.TAB})),
        ("link", frozenset({ControlRole.LINK})),
        ("field", frozenset({ControlRole.ENTRY, ControlRole.TEXT, ControlRole.COMBO_BOX})),
        ("dropdown", frozenset({ControlRole.COMBO_BOX})),
        ("row", frozenset({ControlRole.ROW})),
    ),
}
_FILLER: dict[Language, re.Pattern[str]] = {
    Language.ES: re.compile(
        r"^(?:(?:en|a|al|el|la|los|las|un|una|de|del|que dice)(?:\s+|$))+"
        + r"|\s+(?:de\s+)?(?:aqui|ahi)$"
    ),
    Language.EN: re.compile(r"^(?:(?:the|a|an|that says|called)(?:\s+|$))+|\s+(?:here|there)$"),
}


@dataclass(frozen=True, slots=True)
class Target:
    """What was said, folded, without its role word: "el botón de guardar" is the
    words "guardar" and the roles a button has."""

    words: str
    roles: frozenset[ControlRole] = frozenset()


def target_of(said: str, language: Language) -> Target:
    """The words to look for in a target as said, and the roles its role word names."""
    text = folded(said)
    for word, named in _ROLE_WORDS[language]:
        stripped = re.sub(rf"(?:^|\s){word}(?:\s|$)", " ", f" {text} ", count=1)
        if stripped != f" {text} " and (rest := _unfilled(stripped, language)):
            return Target(rest, named)
    return Target(_unfilled(text, language))


def _unfilled(text: str, language: Language) -> str:
    """`text` without the articles and pointing words around a name."""
    text = " ".join(text.split())
    while (bare := _FILLER[language].sub("", text).strip()) != text:
        text = bare
    return text


def find_controls(
    said: str, language: Language, controls: tuple[Control, ...]
) -> tuple[Control, ...]:
    """The controls `said` names, in the tree's order: those named exactly, else those
    whose name or description has all its words, else those whose words begin with
    them, else the same with an infinitive's clitic left off either side ("unirme",
    "Unirse"). A role word ("el botón …") narrows them when any of its role match."""
    target = target_of(said, language)
    if not target.words:
        return ()
    for tier in (_exact, _all_words, _prefixes, _stems):
        found = tuple(c for c in controls if tier(target.words, c))
        if found:
            narrowed = tuple(c for c in found if c.role in target.roles)
            return narrowed or found
    return ()


def _exact(words: str, control: Control) -> bool:
    return folded(control.name) == words


def _all_words(words: str, control: Control) -> bool:
    wanted = set(words.split())
    return any(wanted <= set(folded(text).split()) for text in (control.name, control.description))


def _prefixes(words: str, control: Control) -> bool:
    named = folded(control.name).split()
    return all(any(n.startswith(w) for n in named) for w in words.split())


_CLITIC = re.compile(r"(?<=[aei]r)(?:me|te|se|nos|os|lo|la|le|los|las|les)$")


def _stems(words: str, control: Control) -> bool:
    """`_prefixes` with an infinitive's clitic left off: a button says "Unirse", the
    user "únirme"; "suscribirme" and "Suscribirse" (D-224)."""
    named = [_CLITIC.sub("", n) for n in folded(control.name).split()]
    return all(any(n.startswith(_CLITIC.sub("", w)) for n in named) for w in words.split())


def pointed(found: tuple[Control, ...], window: Region, said: str) -> Pointed | None:
    """The boxes to draw for `found`, offset by the window's place in the layout; None
    when no control found has a box. The label is the control's own name for one, and
    what was said for several."""
    boxes = tuple(
        Region(window.x + c.box.x, window.y + c.box.y, c.box.width, c.box.height)
        for c in found
        if c.box is not None
    )
    if not boxes:
        return None
    return Pointed(short(found[0].name) if len(found) == 1 else said.strip(), boxes)


_WHERE: dict[Language, tuple[tuple[str, str, str], ...]] = {
    Language.ES: (
        ("arriba a la izquierda", "arriba", "arriba a la derecha"),
        ("a la izquierda", "en el centro", "a la derecha"),
        ("abajo a la izquierda", "abajo", "abajo a la derecha"),
    ),
    Language.EN: (
        ("top left", "top", "top right"),
        ("left", "center", "right"),
        ("bottom left", "bottom", "bottom right"),
    ),
}


def where(box: Region, window: Region, language: Language) -> str:
    """Where `box`, in window coordinates, sits in the window, in thirds."""
    column = min(2, max(0, 3 * (2 * box.x + box.width) // (2 * window.width)))
    row = min(2, max(0, 3 * (2 * box.y + box.height) // (2 * window.height)))
    return _WHERE[language][row][column]


def pointed_text(found: tuple[Control, ...], window: Region, language: Language) -> str:
    """What `point_at` says of what it found: the name and where, or each numbered."""
    match found:
        case (Control(name=name, box=Region() as box),):
            return f"{short(name)}, {where(box, window, language)}."
        case (Control(name=name),):
            return {
                Language.ES: f"{short(name)} está en la ventana, pero no sé dónde.",
                Language.EN: f"{short(name)} is in the window, but I can't tell where.",
            }[language]
        case _:
            listed = ", ".join(f"{n} {short(c.name)}" for n, c in enumerate(found, 1))
            return {
                Language.ES: f"Hay {len(found)}: {listed}.",
                Language.EN: f"There are {len(found)}: {listed}.",
            }[language]


def nothing_named_text(said: str, language: Language) -> str:
    """What `point_at` says when nothing on screen carries the name said."""
    return {
        Language.ES: f"Nada en pantalla se llama «{said.strip()}».",
        Language.EN: f"Nothing on screen is called “{said.strip()}”.",
    }[language]


def unread_text(language: Language) -> str:
    """What is said when the window's controls could not be read."""
    return {
        Language.ES: "No puedo leer los controles de esta ventana.",
        Language.EN: "I can't read this window's controls.",
    }[language]


@dataclass(frozen=True, slots=True)
class Pressable:
    """A control `press_control` presses (D-220, G1, D-223): where it is in the tree of
    the app `pid` runs, and what it was when found, which it must still be when pressed:
    a window that changed in between presses nothing."""

    pid: int
    path: tuple[int, ...]
    name: str
    role: ControlRole
    description: str = ""
    window: str = ""
    """The title of the window it was found in."""
    alert: bool = False
    position: tuple[int, int] | None = None
    """Its place in its list and the list's length, from 1, for a row or a list item."""
    private: bool = False
    """Its name is content (a mail's line): it is said and kept by its place (D-225)."""

    def __post_init__(self) -> None:
        if self.pid <= 0:
            raise ScreenError(f"{self.pid} is not a process id")
        if not self.path:
            raise ScreenError("a control to press needs its place in the tree")
        if not self.name.strip():
            raise ScreenError("a control needs a name")


def pressable(seen: Seen, control: Control, *, by_place: bool = False) -> Pressable | None:
    """`control` as `press_control` holds it; None when its process or place is unknown.
    A row's name is content, and so is a list item's picked `by_place`: the user said
    its place, not its name (D-225)."""
    if seen.pid is None or seen.pid <= 0 or not control.path:
        return None
    return Pressable(
        seen.pid,
        control.path,
        control.name,
        control.role,
        control.description,
        seen.title,
        alert=control.alert,
        position=place_in_list(control, seen.controls),
        private=control.role is ControlRole.ROW or (by_place and control.role in LISTED),
    )


_HELD = re.compile(
    r"\b(?:"
    + "|".join(
        (
            # es
            r"envia(?:r(?:lo|la)?|lo|la)?|eliminar?|borrar?|pagar?|comprar?|confirmar?|publicar?",
            r"alquilar?(?:lo|la)?|reservar?(?:lo|la)?|donar?|hacer una donacion",
            r"(?:des)?instalar?|descartar?|formatear|vaciar|transferir|restablecer",
            r"(?:realizar|hacer) pedido|pedir",
            # en
            r"send|submit|delete|remove|erase|pay|buy|purchase|check ?out|place order|order",
            r"confirm|publish|post|(?:un)?install|discard|format|empty|transfer|reset",
            r"(?<!for )rent|donate|make a donation|^reserve",
            # "Book" is a noun wherever it does not open the label, or ask for the verb.
            r"^book(?! (?:\d+|of|club|reviews?|series|covers?|lists?|store|shop|details?)\b)",
            r"(?:to|and|or|instant) book",
        )
    )
    + r")\b"
)
"""The words that make a press red (D-220): it sends, deletes, pays, buys, rents,
books, donates, confirms, publishes, installs or discards. Matched as whole words of the
folded name or description, either language: a label may be in any."""


_INVISIBLE = frozenset("\u115f\u1160\u3164\uffa0")
"""Letters to Unicode that draw nothing: the Hangul fillers."""


def label_words(text: str) -> str:
    """`text`, which a page wrote, as `folded` compares it, but with nothing that draws
    nothing (a zero-width space, a variation selector) left to split a word, and a
    styled or full-width letter as the plain one it looks like."""
    plain = unicodedata.normalize("NFKD", text)
    seen = "".join(
        c
        for c in plain
        if c not in _INVISIBLE and unicodedata.category(c) not in {"Cf", "Mn", "Me"}
    )
    return folded(seen.replace("_", " "))


def label_sends(control: Control | Pressable) -> bool:
    """Whether `control`'s name or description says it sends, deletes, pays and the like."""
    return any(_HELD.search(label_words(text)) for text in (control.name, control.description))


def press_held(control: Pressable, *, hands_free: bool) -> bool:
    """Whether pressing `control` waits for "confirmo": its name or description says it
    sends, deletes, pays and the like, it sits in an alert, or the wake word asked for
    it, from someone who may not be looking at the window (D-220). Never lowered."""
    if hands_free or control.alert:
        return True
    if control.private:
        # A row's name is what it holds: a mail whose subject says "pagar" opens it.
        return False
    return label_sends(control)


_ROLE_SAID: dict[Language, dict[ControlRole, str]] = {
    Language.ES: {
        ControlRole.BUTTON: "el botón",
        ControlRole.TOGGLE: "el botón",
        ControlRole.CHECK_BOX: "la casilla",
        ControlRole.RADIO: "la opción",
        ControlRole.MENU: "el menú",
        ControlRole.MENU_ITEM: "la opción de menú",
        ControlRole.TAB: "la pestaña",
        ControlRole.LINK: "el enlace",
        ControlRole.ENTRY: "el campo",
        ControlRole.TEXT: "el campo",
        ControlRole.PASSWORD: "el campo de contraseña",
        ControlRole.COMBO_BOX: "el desplegable",
        ControlRole.LIST_ITEM: "el elemento",
        ControlRole.SLIDER: "el deslizador",
        ControlRole.ROW: "la fila",
        ControlRole.FOLDED: "el campo",
    },
    Language.EN: {
        ControlRole.BUTTON: "button",
        ControlRole.TOGGLE: "button",
        ControlRole.CHECK_BOX: "check box",
        ControlRole.RADIO: "option",
        ControlRole.MENU: "menu",
        ControlRole.MENU_ITEM: "menu item",
        ControlRole.TAB: "tab",
        ControlRole.LINK: "link",
        ControlRole.ENTRY: "field",
        ControlRole.TEXT: "field",
        ControlRole.PASSWORD: "password field",
        ControlRole.COMBO_BOX: "dropdown",
        ControlRole.LIST_ITEM: "item",
        ControlRole.SLIDER: "slider",
        ControlRole.ROW: "row",
        ControlRole.FOLDED: "field",
    },
}


SHORT = 60
"""How much of a long name is said: a row's is a whole mail line."""


_DRAWN = {"Cc": " ", "Cf": "", "Cs": ""}
"""What stands for a character of these Unicode categories: control, format (a
right-to-left override, a zero-width space), surrogate."""


def plain(text: str) -> str:
    """`text`, which a page or a program wrote, on one line, with nothing that could
    close its quotes or hide or reorder what follows."""
    kept = "".join(_DRAWN.get(unicodedata.category(c), c) for c in text)
    return " ".join(kept.replace("«", '"').replace("»", '"').split())


def short(name: str) -> str:
    """`name` on one line, cut at a word to about `SHORT` characters."""
    flat = plain(name)
    if len(flat) <= SHORT:
        return flat
    return flat[:SHORT].rsplit(" ", 1)[0] + "…"


def _private(control: Pressable) -> tuple[int, int] | None:
    """The place a row is said and kept by, in place of its name, which is content."""
    if not control.private:
        return None
    return control.position or (0, 0)


def _label(control: Pressable, language: Language) -> str:
    """The control as said: a row by its place, anything else by its name."""
    match _private(control), language:
        case (n, of), Language.ES if n:
            return f"el {n} de {of}"
        case (n, of), Language.EN if n:
            return f"number {n} of {of}"
        case (_, _), Language.ES:
            return "ese elemento"
        case (_, _), Language.EN:
            return "that item"
        case None, Language.ES:
            return f"«{control.name}»"
        case None, Language.EN:
            return f"“{control.name}”"


def press_question(control: Pressable, language: Language) -> str:
    """What a held press asks: the role, the label and the window it presses in; a row
    by its place and the start of what it shows, so the right one is confirmed."""
    title, name = plain(control.window), plain(control.name)
    if _private(control) is not None:
        said = _label(control, language)
        return {
            Language.ES: f"¿Pulso {said}, «{short(control.name)}»?",
            Language.EN: f"Press {said}, “{short(control.name)}”?",
        }[language]
    role = _ROLE_SAID[language][control.role]
    match language:
        case Language.ES:
            where_ = f" en «{title}»" if title else ""
            return f"¿Pulso {role} «{name}»{where_}?"
        case Language.EN:
            where_ = f" in “{title}”" if title else ""
            return f"Press the “{name}” {role}{where_}?"


def press_summary(control: Pressable) -> str:
    """The press in the history's words: the role and the label, never the window,
    whose title may be a mail's subject; a row by its place alone (D-225)."""
    match _private(control):
        case (n, of) if n:
            return f"press {control.role} {n} of {of}"
        case (_, _):
            return f"press a {control.role}"
        case None:
            return f"press {control.role} {control.name!r}"


def pressed_detail(control: Pressable) -> str:
    """What the history keeps once it was pressed."""
    return "pressed " + kept_as(control)


def pressed_text(control: Pressable, language: Language) -> str:
    """What is said once it was pressed."""
    said = _label(control, language)
    return {
        Language.ES: f"Pulsé {said}.",
        Language.EN: f"Pressed {said}.",
    }[language]


def several_text(
    found: tuple[Control, ...], language: Language, controls: tuple[Control, ...] = ()
) -> str:
    """What `press_control` says when the name fits several, and that nothing was
    pressed: each numbered and named, or, for rows, by their place in their list, the
    number that picks one (D-225)."""
    places = [place_in_list(c, controls) for c in found]
    if all(c.role in LISTED for c in found) and all(places):
        listed = ", ".join(
            f"{place[0]} «{short(c.name)}»" for c, place in zip(found, places, strict=True) if place
        )
        return {
            Language.ES: f"Hay {len(found)}: {listed}. No pulsé nada; dime cuál por su número.",
            Language.EN: (
                f"There are {len(found)}: {listed}. I pressed nothing; say which by number."
            ),
        }[language]
    listed = ", ".join(f"{n} {short(c.name)}" for n, c in enumerate(found, 1))
    return {
        Language.ES: f"Hay {len(found)}: {listed}. No pulsé nada; dime cuál por su nombre.",
        Language.EN: f"There are {len(found)}: {listed}. I pressed nothing; say which by name.",
    }[language]


def kept_as(control: Pressable) -> str:
    """The control in the history's words: its role and name, or a row by its place."""
    return press_summary(control).removeprefix("press ")


def _opening(control: Pressable, language: Language) -> str:
    said = _label(control, language)
    return said[0].upper() + said[1:]


def unpressable_text(control: Pressable, language: Language) -> str:
    """What is said of a control with no action of its own to run (D-220, D-221)."""
    return {
        Language.ES: f"{_opening(control, language)} no se puede pulsar sin mover el ratón.",
        Language.EN: f"I can't press {_label(control, language)} without moving the pointer.",
    }[language]


def disabled_text(control: Pressable, language: Language) -> str:
    return {
        Language.ES: f"{_opening(control, language)} está desactivado.",
        Language.EN: f"{_opening(control, language)} is disabled.",
    }[language]


def gone_text(control: Pressable, language: Language) -> str:
    """What is said when the window changed before the press: nothing was pressed."""
    said = _opening(control, language)
    return {
        Language.ES: f"{said} ya no está donde estaba; no lo pulsé.",
        Language.EN: f"{said} is no longer where it was; I didn't press it.",
    }[language]


# --- Lists and positions (D-225) ------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ordinal:
    """A place in a list as said: from 1 counting down, or from -1 counting up from the
    end ("el último")."""

    n: int

    def __post_init__(self) -> None:
        if self.n == 0:
            raise ScreenError("a place in a list is never 0")


_PLACES: dict[Language, dict[str, int]] = {
    Language.ES: {
        "primer": 1, "primero": 1, "primera": 1, "segundo": 2, "segunda": 2,
        "tercer": 3, "tercero": 3, "tercera": 3, "cuarto": 4, "cuarta": 4,
        "quinto": 5, "quinta": 5, "sexto": 6, "sexta": 6, "septimo": 7, "septima": 7,
        "octavo": 8, "octava": 8, "noveno": 9, "novena": 9, "decimo": 10, "decima": 10,
        "ultimo": -1, "ultima": -1, "penultimo": -2, "penultima": -2,
    },
    Language.EN: {
        "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
        "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "last": -1,
        "second to last": -2, "penultimate": -2,
    },
}  # fmt: skip
_NUMBERS: dict[Language, dict[str, int]] = {
    Language.ES: {
        "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6,
        "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
    },
    Language.EN: {
        "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
        "eight": 8, "nine": 9, "ten": 10,
    },
}  # fmt: skip
_ITEMS: dict[Language, str] = {
    Language.ES: (
        r"correo|correos|mail|email|mensaje|fila|resultado|elemento|archivo|carpeta"
        + r"|video|opcion|conversacion|hilo|chat|cancion|tarea|item"
    ),
    Language.EN: (
        r"e ?mail|mail|message|row|result|item|file|folder|video|entry|option"
        + r"|conversation|thread|chat|song|task|one"
    ),
}
_ARTICLES: dict[Language, str] = {
    Language.ES: r"(?:(?:el|la|en el|en la|al|a la)\s+)?",
    Language.EN: r"(?:the\s+)?",
}
_NUMBER_WORD: dict[Language, str] = {
    Language.ES: r"(?:numero|nro|n)",
    Language.EN: r"(?:number|no)",
}
_TAIL: dict[Language, str] = {
    Language.ES: r"(?:\s+de\s+(?:la\s+)?(?:lista|arriba|la tabla))?",
    Language.EN: r"(?:\s+(?:in|on|of)\s+the\s+(?:list|table)|\s+from\s+the\s+top)?",
}


def _place_patterns(language: Language) -> tuple[re.Pattern[str], re.Pattern[str]]:
    places = "|".join(sorted(map(re.escape, _PLACES[language]), key=len, reverse=True))
    number = r"\d+|" + "|".join(_NUMBERS[language])
    items, articles, tail = _ITEMS[language], _ARTICLES[language], _TAIL[language]
    by_word = re.compile(rf"^{articles}(?P<place>{places})(?:\s+(?:{items}))?{tail}$")
    by_number = re.compile(
        rf"^{articles}(?:(?:{items})\s+)?(?:{_NUMBER_WORD[language]}\s+)?(?P<number>{number}){tail}$"
    )
    return by_word, by_number


_PLACE_PATTERNS = {language: _place_patterns(language) for language in Language}


def ordinal_of(said: str, language: Language) -> Ordinal | None:
    """The place in a list `said` names, whole: "el primer correo", "la tercera",
    "el último", "el número 3", "el correo 3"; "the first email", "the last one",
    "number 3". None when it says anything else, a name among it."""
    text = folded(said)
    by_word, by_number = _PLACE_PATTERNS[language]
    if (found := by_word.match(text)) is not None:
        return Ordinal(_PLACES[language][found.group("place")])
    if (found := by_number.match(text)) is not None:
        word = found.group("number")
        n = int(word) if word.isdigit() else _NUMBERS[language][word]
        return Ordinal(n) if n > 0 else None
    return None


def _in_order(group: list[Control]) -> list[Control]:
    """A list's items top to bottom, then left to right, where each has a box; in the
    tree's order otherwise."""
    if all(c.box is not None for c in group):
        return sorted(group, key=lambda c: (c.box.y, c.box.x) if c.box else (0, 0))
    return group


def _lists(controls: tuple[Control, ...]) -> list[list[Control]]:
    """The lists among `controls`: rows and list items under one parent, in order."""
    groups: dict[tuple[int, ...], list[Control]] = {}
    for control in controls:
        if control.role in LISTED and control.path:
            groups.setdefault(control.path[:-1], []).append(control)
    return [_in_order(group) for group in groups.values()]


def nth_in_list(ordinal: Ordinal, controls: tuple[Control, ...]) -> Control | int:
    """The item at `ordinal` in the longest list among `controls` (the first, of two as
    long); else how many that list has, 0 for none."""
    lists = _lists(controls)
    if not lists:
        return 0
    longest = max(lists, key=len)
    index = ordinal.n - 1 if ordinal.n > 0 else len(longest) + ordinal.n
    if not 0 <= index < len(longest):
        return len(longest)
    return longest[index]


def place_in_list(control: Control, controls: tuple[Control, ...]) -> tuple[int, int] | None:
    """`control`'s place in its list and the list's length, from 1; None for a control
    in no list."""
    if control.role not in LISTED or not control.path:
        return None
    for group in _lists(controls):
        if control in group:
            return group.index(control) + 1, len(group)
    return None


def no_list_text(language: Language) -> str:
    return {
        Language.ES: "No veo ninguna lista en esta ventana.",
        Language.EN: "I see no list in this window.",
    }[language]


def out_of_list_text(count: int, language: Language) -> str:
    return {
        Language.ES: f"La lista solo tiene {count}.",
        Language.EN: f"The list has only {count}.",
    }[language]


def picked_controls(
    said: str, language: Language, controls: tuple[Control, ...]
) -> tuple[Control, ...] | int:
    """What `said` picks: a control named exactly so first ("3", a page link), then the
    item at the place it names in the longest list, then `find_controls`. When the place
    is past that list, its length; when there is no list and no name fits, 0."""
    ordinal = ordinal_of(said, language)
    if ordinal is None:
        return find_controls(said, language, controls)
    words = target_of(said, language).words
    if words and (exact := tuple(c for c in controls if _exact(words, c))):
        return exact
    picked = nth_in_list(ordinal, controls)
    if isinstance(picked, Control):
        return (picked,)
    if picked:
        return picked
    return find_controls(said, language, controls) or 0


# --- Fields of a form (D-226) ---------------------------------------------------------

FIELD_ROLES = frozenset(
    {ControlRole.ENTRY, ControlRole.TEXT, ControlRole.COMBO_BOX, ControlRole.PASSWORD}
)
"""The roles `fill_field` looks among: a password field too, to refuse it by name."""


_FIELD_ALIASES: dict[Language, dict[str, tuple[str, ...]]] = {
    Language.ES: {"para": ("destinatarios", "destinatario")},
    Language.EN: {"to": ("recipients", "recipient")},
}
"""What a field is called on screen but not in its tree: Gmail's recipients show "Para"
beside a field named "Destinatarios" (D-226). Tried only when no field has the name."""


def _aliased(said: str, language: Language) -> tuple[str, ...]:
    return (said, *_FIELD_ALIASES[language].get(target_of(said, language).words, ()))


def _find_named(
    said: str, language: Language, controls: tuple[Control, ...]
) -> tuple[Control, ...]:
    for name in _aliased(said, language):
        if found := find_controls(name, language, controls):
            return found
    return ()


def find_fields(
    said: str, language: Language, controls: tuple[Control, ...]
) -> tuple[Control, ...]:
    """The fields `said` names, as `find_controls` finds controls, among fields only:
    "Asunto" is the entry, never a button or a heading of that name. A name the field
    is shown by but not called ("para") is tried after."""
    return _find_named(said, language, tuple(c for c in controls if c.role in FIELD_ROLES))


def find_folded(
    said: str, language: Language, controls: tuple[Control, ...]
) -> tuple[Control, ...]:
    """The folded fields `said` names, as `find_fields` finds fields: what a fill
    presses open when no field of that name is shown (D-226). Never one whose label
    sends, deletes or pays."""
    return _find_named(said, language, unfoldable(controls))


def unfoldable(controls: tuple[Control, ...]) -> tuple[Control, ...]:
    """The folded fields among `controls` a fill may press open: none whose label sends."""
    return tuple(c for c in controls if c.role is ControlRole.FOLDED and not label_sends(c))


_SPOKEN_AT = {Language.ES: "arroba", Language.EN: "at"}
_SPOKEN_SYMBOLS: dict[Language, dict[str, str]] = {
    Language.ES: {"punto": ".", "guion": "-", "guión": "-", "barra baja": "_"},
    Language.EN: {"dot": ".", "dash": "-", "hyphen": "-", "underscore": "_"},
}


def _symbols(words: list[str], language: Language) -> str:
    """Spoken words of an address as typed: "juan punto perez" → "juan.perez"."""
    spoken = " ".join(words).lower()
    for word, symbol in sorted(_SPOKEN_SYMBOLS[language].items(), key=lambda w: -len(w[0])):
        spoken = re.sub(rf"(?:^|\s){word}(?:\s|$)", symbol, spoken)
    return spoken.replace(" ", "")


def spoken_address(value: str, language: Language) -> str:
    """`value` with a mail address said aloud written as one (D-226): "ana arroba example
    punto com" → "ana@example.com". When the whole value is the address, every word
    before the "arroba" is its name ("del campo arroba …" → "delcampo@…", as speech
    recognition splits it); inside a sentence, only the word before. A value with no
    "arroba" followed by a domain with a dot is left as said."""
    words = value.split()
    dot = next(w for w, s in _SPOKEN_SYMBOLS[language].items() if s == ".")
    for at, word in enumerate(words):
        if folded(word) != _SPOKEN_AT[language] or at == 0 or at + 1 >= len(words):
            continue
        end = at + 2
        while end + 1 < len(words) and folded(words[end]) == dot:
            end += 2
        domain = _symbols(words[at + 1 : end], language)
        if "." not in domain.strip("."):
            continue
        whole = end == len(words)
        name = _symbols(words[:at] if whole else words[at - 1 : at], language)
        before = [] if whole else words[: at - 1]
        return " ".join([*before, f"{name}@{domain}", *words[end:]])
    return value


def no_field_text(said: str, language: Language) -> str:
    named = " ".join(said.split())
    return {
        Language.ES: f"No veo ningún campo que se llame «{named}».",
        Language.EN: f"I don't see a field called “{named}”.",
    }[language]


def password_text(language: Language) -> str:
    return {
        Language.ES: "Las contraseñas no las escribo por voz.",
        Language.EN: "I don't type passwords by voice.",
    }[language]


def read_only_text(field: Pressable, language: Language) -> str:
    return {
        Language.ES: f"{_opening(field, language)} no se puede editar.",
        Language.EN: f"{_opening(field, language)} can't be edited.",
    }[language]


def several_fields_text(found: tuple[Control, ...], language: Language) -> str:
    """What `fill_field` says when the name fits several fields: nothing was typed."""
    listed = ", ".join(f"{n} {short(c.name)}" for n, c in enumerate(found, 1))
    return {
        Language.ES: f"Hay {len(found)}: {listed}. No escribí nada; dime cuál: uno, dos…",
        Language.EN: f"There are {len(found)}: {listed}. I typed nothing; say which: one, two…",
    }[language]


def joined(before: str, text: str) -> str:
    """`text` added after `before`, a space between them unless `before` ends in one."""
    if not before or before[-1].isspace():
        return before + text
    return f"{before} {text}"


def filled_text(field: Pressable, language: Language, *, appended: bool) -> str:
    """What is said once a field was filled: its name, never what was typed."""
    said = _label(field, language)
    match language, appended:
        case Language.ES, False:
            return f"Escrito en {said}."
        case Language.ES, True:
            return f"Añadido a {said}."
        case Language.EN, False:
            return f"Filled {said}."
        case Language.EN, True:
            return f"Added to {said}."


def filled_detail(field: Pressable, *, appended: bool) -> str:
    """What the history keeps once a field was filled: the field, never the value."""
    return f"{'appended to' if appended else 'filled'} {kept_as(field)}"


def submits(control: Pressable) -> bool:
    """Whether pressing `control` ends the form it sits in: its name or description says
    it sends, deletes, pays and the like, as a press held for "confirmo" (D-226, F1b)."""
    return not control.private and label_sends(control)


@dataclass(frozen=True, slots=True)
class FieldSaid:
    """A held form's field named first, then its value, with nothing between: "asunto
    prueba desde Orfeo" (D-226, F1b). `field` is the name as said."""

    field: str
    value: str


FIELD_WORDS = 4
"""The most words a field's name is said in, before its value."""

_TRAILING_STOP = re.compile(r"(?<!\.)\.$")


def field_said(text: str, language: Language, controls: tuple[Control, ...]) -> FieldSaid | None:
    """`text` as a field of `controls` then its value: the longest run of first words
    that names a field, exactly or by all its words, never by their beginnings, which
    would read any sentence as one. None when no first words name a field, or nothing
    follows them. The value keeps its case and punctuation, but for the colon or comma
    after the name and the one full stop speech recognition ends a sentence with."""
    fields = (*(c for c in controls if c.role in FIELD_ROLES), *unfoldable(controls))
    words = text.split()
    for count in range(min(FIELD_WORDS, len(words) - 1), 0, -1):
        head = " ".join(words[:count]).rstrip(",:;")
        value = _TRAILING_STOP.sub("", " ".join(words[count:]).lstrip(",:; ")).strip()
        if not value or not target_of(head, language).words:
            continue
        for name in _aliased(head, language):
            named = target_of(name, language).words
            if any(_exact(named, c) or _all_words(named, c) for c in fields):
                return FieldSaid(head, value)
    return None
