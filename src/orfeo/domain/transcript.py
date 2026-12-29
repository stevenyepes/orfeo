import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from orfeo.domain.language import Language

# D-045: how people address Orfeo is not part of any intent. The wake word (D-018)
# opens the transcript, and courtesy wraps the command without changing it.
_ADDRESS = "orfeo|por favor|please|(?:me )?puedes|podr[ií]as|can you|could you|would you"
_LEADING = re.compile(rf"^(?:{_ADDRESS})\b[\s,.:;!¡¿?]*", re.IGNORECASE)
_TRAILING = re.compile(r"[\s,]*\b(?:por favor|please)[\s.!?]*$", re.IGNORECASE)
_EDGE = re.compile(r"^[\s¿¡,.:;]+")
_SEPARATOR = re.compile(r"^[\s,.:;…—-]+")
_WORD = re.compile(r"\w+")
_NOT_WORDS = re.compile(r"[^\w]+")
_THOUSANDS = re.compile(r"(?<=\d)[.,](?=\d{3}(?!\d))")
_ORDINAL_SUFFIXES = "st|nd|rd|th|º|ª|o|a|er|ro|ra|do|da|to|ta|vo|va|mo|ma|no|na"

WAKE_PHRASES: tuple[str, ...] = ("orfeo",)
DICTATION_PREFIXES: Mapping[Language, tuple[str, ...]] = {
    Language.ES: ("escribe", "dicta"),
    Language.EN: ("write", "type"),
}
"""An utterance, hands-free or on the command key, is a command unless it starts with
one of these (D-059, D-104)."""
COMMANDS_ALONE: frozenset[str] = frozenset({"dicta"})
"""Dictation prefixes that, said alone, are a command rather than an empty dictation:
"dicta" starts latched dictation (`dictate_start`, D-104)."""


def command_text(transcript: str) -> str:
    """The command inside a transcript: wake word and courtesy removed.

    "¿Orfeo, puedes abrir zen, por favor?" -> "abrir zen".
    """
    return _TRAILING.sub("", _addressed(transcript))


def _addressed(transcript: str) -> str:
    """`transcript` without the wake word and courtesy it starts with."""
    text = _EDGE.sub("", transcript)
    while (stripped := _EDGE.sub("", _LEADING.sub("", text, count=1))) != text:
        text = stripped
    return text


def folded(text: str) -> str:
    """`text` as words to compare: no case, accents or punctuation, single spaces.

    Parakeet capitalises and punctuates ("Nueva línea.", "Orfeo, sube…").
    """
    decomposed = unicodedata.normalize("NFD", text.casefold())
    bare = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(_NOT_WORDS.sub(" ", bare).split())


def says(transcript: str, words: str) -> bool:
    """Whether `words` occur in `transcript` as whole words, in order, ignoring case,
    accents and punctuation: free text a model gives must be what was said (D-081)."""
    wanted = folded(words)
    return bool(wanted) and f" {wanted} " in f" {folded(transcript)} "


def says_number(transcript: str, value: int, spellings: Iterable[str]) -> bool:
    """Whether `transcript` says `value`: in digits, alone or as an ordinal ("4", "4th",
    "4ª", "1.440"), or in one of `spellings`, as whole words (D-100)."""
    digits = re.compile(rf"(?<!\w)0*{value}(?:{_ORDINAL_SUFFIXES})?(?!\w)")
    return bool(digits.search(folded(_THOUSANDS.sub("", transcript)))) or any(
        says(transcript, spelling) for spelling in spellings
    )


_DECIMAL_POINTS = ("coma", "punto", "point")


def says_decimal(transcript: str, value: float, spell: Callable[[int], Iterable[str]]) -> bool:
    """Whether `transcript` says `value`, a number with a fraction (D-178): in digits with
    either decimal mark ("2.5", "2,5"), or in words, its whole part, "coma", "punto" or
    "point", then the digits after the mark as one number or one by one ("dos coma
    cinco", "three point one four"), each as `spell` spells it. A number below zero
    counts only in digits."""
    text = _decimal_digits(value)
    whole, fraction = text.split(".")
    digits = re.compile(rf"(?<![\w.,]){re.escape(whole)}[.,]{fraction}(?!\w|[.,]\d)")
    if digits.search(transcript):
        return True
    if whole.startswith("-") or not fraction:
        return False
    one_by_one = " ".join(_spelled(spell(int(digit))) for digit in fraction)
    after = (
        one_by_one if fraction.startswith("0") else f"{_spelled(spell(int(fraction)))}|{one_by_one}"
    )
    spelled_whole = [spelling for spelling in spell(int(whole)) if folded(spelling)]
    if not spelled_whole:
        return False
    points = "|".join(_DECIMAL_POINTS)
    words = re.compile(rf" {_spelled(spelled_whole)} (?:{points}) (?:{after}) ")
    return words.search(f" {folded(transcript)} ") is not None


def _spelled(spellings: Iterable[str]) -> str:
    """A group that matches any of `spellings`, folded."""
    return "(?:" + "|".join(sorted({re.escape(folded(s)) for s in spellings if folded(s)})) + ")"


def _decimal_digits(value: float) -> str:
    """`value` in the fewest digits that read back as it, never in exponent form."""
    text = repr(value)
    if "e" in text or "." not in text:
        text = f"{value:.15f}".rstrip("0")
    return text


# D-136: the plural is how STT hears "lo seleccionado" ("busca los seleccionados", seen
# live); "lo que seleccioné" folds to "seleccione".
_POINTERS = (
    "esto|eso|this|that|los? seleccionados?|lo marcado|(?:la|mi) seleccion",
    "el texto seleccionado|lo que (?:seleccione|marque|esta seleccionado)",
    "(?:lo|el texto) que (?:tengo|he|has) (?:seleccionado|marcado)",
    "lo (?:que )?(?:hay|pone|sale|dice|se ve) en (?:la )?pantalla|lo de la pantalla",
    "the selection|the selected text|what i (?:ve |have )?selected|what s selected",
    "what is selected|what (?:s|is) on (?:the |my )?screen|the text on (?:the )?screen",
)
_POINTS = re.compile("|".join(_POINTERS))


def only_points(text: str) -> bool:
    """Whether `text` is no value but a pointer at the selection or the screen ("lo
    seleccionado", "esto", "what's on the screen"): what it means must be read first
    (D-124)."""
    return _POINTS.fullmatch(folded(text)) is not None


# D-131: a second action joined to free text. Curated, not taken from the catalog's
# templates: their first words bring articles, nouns and question words ("y el", "y
# escritorio", "and the"), which joins in an ordinary query. Spanish says an imperative
# apart from a noun by its clitic ("ábrela"), so a verb that is also a noun ("sube y
# baja", "copia") counts only with one; an English imperative is its infinitive and
# often a noun, so it counts only before what it acts on ("and open it").
_JOINER = r"(?:(?:y|e|and)(?: (?:luego|despues|entonces|tambien|then))?|luego|despues|then)"
_ES_VERBS = (
    "abre|cierra|mueve|pon|manda|envia|lleva|cambia|ve|entra|visita|busca|guarda|minimiza"
    "|maximiza|enfoca|reproduce|silencia|apaga|enciende|bloquea|lanza|ejecuta|inicia"
    "|arranca|quita|muestra|ensena"
)
_ES_CLITIC_VERBS = f"{_ES_VERBS}|sube|baja|copia|pega|pasa|haz|mete|deja|lee|pausa|mata"
_ES_CLITICS = "(?:me|te|se|nos)(?:lo|la|los|las)?|lo|la|los|las|le|les"
_EN_VERBS = (
    "open|close|move|put|send|take|switch|copy|paste|save|play|launch|start|run|focus"
    "|maximize|minimize|kill|lock|turn|go|bring|show|search|look"
)
_EN_OBJECTS = (
    "it|them|that|this|these|those|the|a|an|to|on|in|into|onto|up|down|off|back|over|my|its"
)
_ES_ACTION = f"(?:{_ES_VERBS})|(?:{_ES_CLITIC_VERBS})(?:{_ES_CLITICS})"
_EN_ACTION = f"(?:{_EN_VERBS}) (?:{_EN_OBJECTS})"
_ADDED_ACTION = re.compile(rf"\w {_JOINER} (?:{_ES_ACTION}|{_EN_ACTION})\b")


def adds_action(text: str) -> bool:
    """Whether `text` goes on, after a conjunction, to ask for another action: "la web
    oficial de Hyprland y ábrela en el 2", "the docs and open them". Free text that only
    holds a "y" stays one value: "recetas de arroz y frijoles", "salt and pepper" (D-131)."""
    return _ADDED_ACTION.search(folded(text)) is not None


_TRAIL = re.compile(r"[\s,;:.…—-]+$")
TAIL_JOINERS = frozenset({"y", "e", "and"})
"""The word that may join a tail to what it follows: "hazlo más formal y cópialo"."""


def before_tail(text: str, tails: Iterable[str]) -> str | None:
    """`text` without the one of `tails` it ends with, as whole words, and the joining
    word before it, as said; None when it ends with none of them (D-125). The longest
    tail is tried first: "Hazlo y cópialo al portapapeles." -> "Hazlo"."""
    words = list(_WORD.finditer(text))
    spoken = [folded(w.group()) for w in words]
    for wanted in sorted((folded(t).split() for t in tails), key=len, reverse=True):
        if not wanted or spoken[-len(wanted) :] != wanted:
            continue
        start = len(spoken) - len(wanted)
        if start and spoken[start - 1] in TAIL_JOINERS:
            start -= 1
        return _TRAIL.sub("", text[: words[start].start()]) if start else ""
    return None


_STYLES_ES = "formal|informal|educado|amable|cortes|profesional|claro|conciso|corto|breve"
_STYLES_EN = "formal|informal|polite|friendly|professional|clear|concise|direct|natural"
_REWRITES = re.compile(
    r"\b(?:"
    + "|".join(
        (
            r"reescrib\w*|redact\w*|reformul\w*|corrig\w*|mejor(?:a|ar|arlo|alo|amelo)",
            r"pasalo a limpio|ortografia|gramatica|faltas|puntuacion|redaccion",
            rf"(?:mas|menos) (?:{_STYLES_ES})",
            r"rewrite|rephrase|reword|proofread|polish|improve",
            r"grammar|spelling|typos|punctuation|wording",
            rf"(?:more|less) (?:{_STYLES_EN})",
        )
    )
    + r")\b"
)
_CHANGES = re.compile(
    r"\b(?:tradu[cz]\w*|resum\w*|acort\w*|simplific\w*"
    + r"|translate|summari[sz]e|shorten|simplify)\b"
)


def asks_rewrite(text: str, *, copied: bool = False) -> bool:
    """Whether `text` asks to rewrite text, in words only a rewrite uses ("corrígelo",
    "más formal", "fix the grammar"); or, when the rewrite is `copied` to the clipboard,
    to translate, summarise or shorten it, which alone may ask about the screen (D-125)."""
    words = folded(text)
    return _REWRITES.search(words) is not None or (copied and _CHANGES.search(words) is not None)


NEAR_MISS_EDITS = 3
"""How many letters a mishearing may differ from a wake phrase: "or fair" is 3 from
"orfeo", and the rest of a sentence is never nearer than that by chance."""


def near_wake(transcript: str, phrases: Sequence[str]) -> str | None:
    """The opening words of `transcript` when they sound like a wake phrase without being
    one, such as "or fair" for "orfeo"; None otherwise (D-107). Only those words, never
    what follows: an utterance without the wake phrase may be speech not meant for Orfeo
    (D-061)."""
    words = folded(transcript).split()
    best: tuple[int, int, str] | None = None
    for phrase in phrases:
        phrase_words = folded(phrase).split()
        wanted = "".join(phrase_words)
        for count in range(1, min(len(phrase_words) + 2, len(words)) + 1):
            if words[:count] == phrase_words:
                return None
            heard = "".join(words[:count])
            if len(heard) < len(wanted) - 1:
                # Too short to be a mishearing: "or" alone is 3 from "orfeo" too.
                continue
            edits = _edits(heard, wanted)
            if edits <= NEAR_MISS_EDITS and (best is None or (edits, -count) < best[:2]):
                best = (edits, -count, " ".join(words[:count]))
    return None if best is None else best[2]


def _edits(a: str, b: str) -> int:
    """Levenshtein distance."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


def after_words(text: str, phrases: Sequence[str]) -> str | None:
    """What follows the first of `phrases` that `text` starts with, as whole words, with
    the punctuation right after it dropped; None when it starts with none of them."""
    words = list(_WORD.finditer(text))
    spoken = [folded(w.group()) for w in words]
    for phrase in phrases:
        wanted = folded(phrase).split()
        if wanted and spoken[: len(wanted)] == wanted:
            return _SEPARATOR.sub("", text[words[len(wanted) - 1].end() :]).strip()
    return None


@dataclass(frozen=True, slots=True)
class Command:
    text: str


@dataclass(frozen=True, slots=True)
class Dictate:
    text: str


@dataclass(frozen=True, slots=True)
class Addressed:
    """Meant for Orfeo, but nothing to do: the wake phrase alone, or a dictation prefix
    with nothing after it."""


@dataclass(frozen=True, slots=True)
class Unaddressed:
    """No wake phrase where one was needed: a false trigger, dropped without a word."""


type WakeRoute = Command | Dictate | Addressed | Unaddressed
type PressRoute = Command | Dictate | Addressed


def dictated(
    transcript: str, prefixes: Mapping[Language, Sequence[str]] = DICTATION_PREFIXES
) -> str | None:
    """What `transcript` dictates: the words after a dictation prefix, once the wake word
    and courtesy before it are gone ("Orfeo, escribe hola" -> "hola"); "" for a prefix
    with nothing after it; None when it starts with no prefix, or is a prefix that alone
    is a command ("dicta", `COMMANDS_ALONE`). Courtesy after it is dictated: "escribe
    ven, por favor" types "ven, por favor"."""
    text = _addressed(transcript)
    if folded(text) in COMMANDS_ALONE:
        return None
    return after_words(text, [p for language in Language for p in prefixes.get(language, ())])


def press_route(
    transcript: str, prefixes: Mapping[Language, Sequence[str]] = DICTATION_PREFIXES
) -> PressRoute:
    """Where a command-key transcript goes (D-104): typed as dictation when it starts
    with a dictation prefix, as a hands-free one is; nothing at all for a prefix alone;
    otherwise the command router, given the transcript as it was heard."""
    rest = dictated(transcript, prefixes)
    if rest is None:
        return Command(transcript)
    return Dictate(rest) if rest else Addressed()


def wake_route(
    transcript: str,
    *,
    needs_wake_phrase: bool,
    wake_phrases: Sequence[str] = WAKE_PHRASES,
    dictation_prefixes: Mapping[Language, Sequence[str]] = DICTATION_PREFIXES,
) -> WakeRoute:
    """Where a hands-free transcript goes. It must start with a wake phrase unless it
    came in the follow-up window; then it goes where a command-key one would
    (`press_route`), except that nothing but the wake phrase is still meant for Orfeo."""
    rest = after_words(transcript, wake_phrases)
    if rest is None:
        if needs_wake_phrase:
            return Unaddressed()
        rest = _EDGE.sub("", transcript).strip()
    route = press_route(rest, dictation_prefixes)
    if isinstance(route, Command) and not folded(rest):
        return Addressed()
    return route
