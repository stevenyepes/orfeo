import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from hassil import Intents, RecognizeResult, recognize, recognize_all
from hassil.models import MatchEntity

from orfeo.application.ports import ValueSource
from orfeo.domain.agent import compound, pointed, unplanned
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.dates import date_spans
from orfeo.domain.errors import SlotValueError
from orfeo.domain.intent import Intent
from orfeo.domain.language import Language
from orfeo.domain.slots import (
    BoolSlot,
    ChoiceSlot,
    DateSlot,
    DynamicSlot,
    IntSlot,
    NumberSlot,
    RefSlot,
    SlotSpec,
    TextSlot,
)
from orfeo.domain.web import unlinked

_ALL_LANGUAGES = tuple(Language)
_NO_SOURCES: Mapping[str, ValueSource] = MappingProxyType({})
_DATE_MARK = "orfeofechaorfeo"
"""What a date said is replaced with before a date slot's template is tried (D-205): the
one value its Hassil list holds, a word no one says."""
_DATE_TRIES = 6
"""The most places a date is looked for in one utterance, the longest first."""

type Dynamic = Mapping[str, Mapping[str, str]]


def _value(entity: MatchEntity) -> object:
    return entity.value  # pyright: ignore[reportAny]


class HassilMatcher:
    """Template layer of the router (D-007): exact matches with slots, ~1 ms.

    One Hassil grammar per language, tried in order. Number words need the
    grammar's language ("tres" vs "three"); code-switched sentences match when a
    template in either language spells them ("abre kitty en el workspace 3").

    Each dynamic slot's source is read once, here. A phrase the source lacks is no
    match (D-038), so it falls through to dictation instead of failing.

    Intents with a text slot (a wildcard) are a grammar of their own, tried only after
    every other intent missed (D-081): a wildcard would otherwise take any phrase that
    starts like one of its templates. They too are tried folded, but the text is taken
    from the transcript as said (D-084). A wildcard that took a second action
    ("… y ábrela") is no match, so the request reaches the slot LLM (D-131).

    A date slot (D-205) is found by the domain's reading, not by Hassil: each run of
    words that reads as a date is replaced by a mark, the one value the slot's list
    holds, and the templates are tried again; the mark's value is the words it
    replaced. A template's date is never a wildcard: two wildcards side by side match
    nothing in Hassil, and a run of words that is no date is never replaced.
    """

    def __init__(
        self,
        catalog: Catalog,
        languages: Sequence[Language] = _ALL_LANGUAGES,
        *,
        value_sources: Mapping[str, ValueSource] = _NO_SOURCES,
    ) -> None:
        self._catalog: Catalog = catalog
        wanted = {
            spec.source
            for intent in catalog
            for spec in intent.slots.values()
            if isinstance(spec, DynamicSlot)
        }
        dynamic: Dynamic = {
            name: dict(value_sources[name].values()) for name in wanted if name in value_sources
        }
        fixed = [i for i in catalog if not _has_text(i)]
        free = [i for i in catalog if _has_text(i)]
        self._grammars: list[tuple[Language, Intents]] = [
            (lang, _grammar(fixed, lang, dynamic)) for lang in languages
        ]
        self._folded: list[tuple[Language, Intents]] = [
            (lang, _grammar(fixed, lang, dynamic, fold=_fold)) for lang in languages
        ]
        self._free: list[tuple[Language, Intents]] = [
            (lang, _grammar(free, lang, dynamic)) for lang in languages
        ]
        self._free_folded: list[tuple[Language, Intents]] = [
            (lang, _grammar(free, lang, dynamic, fold=_fold)) for lang in languages
        ]

    def match(self, text: str) -> Match | None:
        """Exact spelling first; then accent-insensitive, for slips like "abré" (D-045);
        then the intents with free text, exact and then folded, the text always as said.

        The exact pass comes first because Hassil spells number words itself, with
        accents ("dieciséis"), and folding the transcript would miss them.
        """
        found = self._match(text, self._grammars) or self._match(_fold(text), self._folded)
        if found is None:
            dated = [_Dated.of(text, s, e) for s, e in date_spans(text)[:_DATE_TRIES]]
            found = (
                self._match_dated(dated)
                or self._match_free(text, self._free, _as_said(text), dated)
                or self._match_free_folded(text, dated)
            )
        # "Busca lo seleccionado" searches for the selection, which a plan reads first
        # (D-124), never for the words "lo seleccionado". "Mira la pantalla y hazlo más
        # formal" rewrites, which no plan can (D-125).
        if found is None:
            return None
        return unplanned(pointed(found, self._catalog), self._catalog)

    def _match(self, text: str, grammars: list[tuple[Language, Intents]]) -> Match | None:
        for lang, grammar in grammars:
            result = recognize(text, grammar, language=lang.value)
            if result is not None and (found := self._bound(result, lang)) is not None:
                return found
        return None

    def _match_dated(self, dated: Sequence[_Dated]) -> Match | None:
        """An intent without free text whose date slot takes a date said: "pon la tres
        para el viernes". The longest date first, exact and then folded."""
        for date in dated:
            for folded, grammars in ((False, self._grammars), (True, self._folded)):
                marked = date.folded if folded else date.marked
                for lang, grammar in grammars:
                    for result in recognize_all(marked, grammar, language=lang.value):
                        if not _marks(result):
                            continue
                        if (
                            found := self._bound(result, lang, date.said(folded=folded))
                        ) is not None:
                            return found
        return None

    def _match_free(
        self,
        text: str,
        grammars: list[tuple[Language, Intents]],
        said: Callable[[MatchEntity], object] = _value,
        dated: Sequence[_Dated] = (),
        *,
        folded: bool = False,
    ) -> Match | None:
        """Of every reading, the one that leaves the least to the text slots: Hassil
        gives "busca recetas en google" to "busca {query}" before "busca {query} en
        google". A reading whose text holds a second action is none (D-131): "busca la
        web oficial de Hyprland y ábrela" is a plan for the slot LLM to route. A link
        that is no link ("abre firefox en el 3") is none either (D-135).

        The readings with a date said in a date slot (D-205) compete too, its words left
        out of the count, as a date's phrases always were; on a tie, the reading without
        one: "recuérdame en dos horas llamar" stays the reminder's."""
        for lang, grammar in grammars:
            readings = [(r, said) for r in recognize_all(text, grammar, language=lang.value)]
            for date in dated:
                marked = date.folded if folded else date.marked
                readings.extend(
                    (r, date.said(folded=folded))
                    for r in recognize_all(marked, grammar, language=lang.value)
                    if _marks(r)
                )
            found = [
                m
                for r, read in readings
                if (m := self._bound(r, lang, read)) is not None
                and not compound(m)
                and not unlinked(m)
            ]
            if found:
                return min(found, key=_text_length)
        return None

    def _match_free_folded(self, text: str, dated: Sequence[_Dated]) -> Match | None:
        """For "buscame recetas": STT drops accents as often as it adds them (D-045). The
        wildcard's span in the folded text is mapped back to the transcript, so the
        query keeps the accents that were said."""
        folded, origin = _fold_tracked(text)
        return self._match_free(
            folded, self._free_folded, _as_said(text, origin, folded), dated, folded=True
        )

    def _bound(
        self,
        result: RecognizeResult,
        lang: Language,
        said: Callable[[MatchEntity], object] = _value,
    ) -> Match | None:
        intent = self._catalog.get(result.intent.name)
        try:
            slots = intent.bind({name: said(e) for name, e in result.entities.items()})
        except SlotValueError:
            return None
        return Match(intent=intent, slots=slots, language=lang.value)


@dataclass(frozen=True, slots=True)
class _Dated:
    """`text` with the date said at `start`:`end` replaced by the mark, as said and
    folded, and where each of their characters came from in `text`."""

    text: str
    words: str
    marked: str
    origin: tuple[int, ...]
    folded: str
    folded_origin: tuple[int, ...]

    @classmethod
    def of(cls, text: str, start: int, end: int) -> _Dated:
        marked = text[:start] + _DATE_MARK + text[end:]
        origin = (*range(start), *([start] * len(_DATE_MARK)), *range(end, len(text)))
        folded, through = _fold_tracked(marked)
        return cls(text, text[start:end], marked, origin, folded, tuple(origin[i] for i in through))

    def said(self, *, folded: bool) -> Callable[[MatchEntity], object]:
        """Each entity's value as `text` said it: the mark's, the date's words."""
        wild = (
            _as_said(self.text, self.folded_origin, self.folded)
            if folded
            else _as_said(self.text, self.origin, self.marked)
        )

        def said(entity: MatchEntity) -> object:
            return self.words if _value(entity) == _DATE_MARK else wild(entity)

        return said


def _marks(result: RecognizeResult) -> bool:
    """Whether a date slot took the mark: else a wildcard swallowed it, or nothing."""
    return any(_value(entity) == _DATE_MARK for entity in result.entities.values())


def _as_said(
    text: str, origin: Sequence[int] | None = None, matched: str | None = None
) -> Callable[[MatchEntity], object]:
    """A wildcard's value as `text` has it, from the span Hassil matched: Hassil's own
    value drops the punctuation inside it, and a link said whole ("https://hyprland.org",
    D-127) needs its colon. `origin` maps a folded text's characters back to `text`, and
    `matched` is the folded text Hassil was given.

    Hassil's span is off by a few characters after a number word it read as a number
    ("en dos minutos sacar la ropa" spans "ar la ropa"): a span whose words are not the
    value's is found again where the value is said, once, or else the value is taken."""
    searched = text if matched is None else matched

    def said(entity: MatchEntity) -> object:
        if not entity.is_wildcard or entity.text_span is None:
            return _value(entity)
        start, end = entity.text_span
        if _words(searched[start:end]) != _words(entity.text):
            if searched.count(entity.text) != 1:
                return _value(entity)
            start = searched.index(entity.text)
            end = start + len(entity.text)
        if start >= end:
            return ""
        if origin is None:
            return text[start:end]
        return text[origin[start] : origin[end - 1] + 1]

    return said


def _words(text: str) -> str:
    """`text`'s letters and digits alone, folded: what a span and a value must share."""
    return "".join(c for c in _fold(text) if c.isalnum())


def _has_text(intent: Intent) -> bool:
    return any(isinstance(spec, TextSlot) for spec in intent.slots.values())


def _text_length(match: Match) -> int:
    return sum(
        len(str(value))
        for name, value in match.slots.items()
        if isinstance(match.intent.slots[name], TextSlot)
    )


def _fold(text: str) -> str:
    """Lowercase without accents: "Ábreme" -> "abreme"."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _fold_tracked(text: str) -> tuple[str, list[int]]:
    """`_fold`, and for each folded character the index of the one it came from:
    folding drops marks and may grow a character ("ß" -> "ss")."""
    folded: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(text):
        for piece in _fold(char):
            folded.append(piece)
            origin.append(index)
    return "".join(folded), origin


def _same(text: str) -> str:
    return text


def _grammar(
    catalog: Sequence[Intent],
    lang: Language,
    dynamic: Dynamic,
    *,
    fold: Callable[[str], str] = _same,
) -> Intents:
    intents: dict[str, object] = {}
    lists: dict[str, object] = {}
    for intent in catalog:
        sentences = intent.templates.get(lang, ())
        if not sentences:
            continue
        # Hassil lists are global per grammar: qualify each by intent so two intents
        # may declare a slot of the same name with different types.
        qualified = {name: f"{intent.id}.{name}" for name in intent.slots}
        for name, spec in intent.slots.items():
            if (slot_list := _slot_list(spec, lang, dynamic, fold)) is not None:
                lists[qualified[name]] = slot_list
        intents[intent.id] = {
            "data": [{"sentences": [_qualify(fold(s), qualified) for s in sentences]}]
        }
    return Intents.from_dict({"language": lang.value, "intents": intents, "lists": lists})


def _qualify(sentence: str, qualified: dict[str, str]) -> str:
    """`{ws}` -> `{window_move_ws.ws:ws}`: list name, then the entity name it yields."""
    for name, list_name in qualified.items():
        sentence = sentence.replace(f"{{{name}}}", f"{{{list_name}:{name}}}")
    return sentence


def _slot_list(
    spec: SlotSpec, lang: Language, dynamic: Dynamic, fold: Callable[[str], str]
) -> dict[str, object] | None:
    """The Hassil list of a slot a template may hold; None for one only a model fills
    (D-178)."""
    match spec:
        case IntSlot(minimum=low, maximum=high):
            return {"range": {"from": low, "to": high}}
        case ChoiceSlot():
            # D-042: a phrase of the other language is not offered in this grammar.
            return _values(spec.spoken(lang), fold)
        case DynamicSlot(source=source):
            return _values(dynamic.get(source, {}), fold)
        case TextSlot():
            return {"wildcard": True}
        case DateSlot():
            return {"values": [{"in": _DATE_MARK, "out": _DATE_MARK}]}
        case BoolSlot() | NumberSlot() | RefSlot():
            return None


def _values(values: Mapping[str, str], fold: Callable[[str], str]) -> dict[str, object]:
    return {"values": [{"in": fold(spoken), "out": value} for spoken, value in values.items()]}
