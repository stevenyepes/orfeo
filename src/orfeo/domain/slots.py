import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import cast

from orfeo.domain.dates import DATE_MAX_LENGTH, SpanQuery, says_date
from orfeo.domain.errors import SlotValueError
from orfeo.domain.items import ITEMS_LIMIT, is_qualified, item_id_problem, kind_problem
from orfeo.domain.language import Language

type SlotValue = bool | int | float | str | tuple[str, ...]
"""`bool` and `float` from a `bool` or `number` slot, a tuple of item ids from a
multiple `ref` slot (D-178)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class IntSlot:
    name: str
    minimum: int
    maximum: int

    def coerce(self, raw: object) -> int:
        # Hassil yields float for digits ("3" -> 3.0) and int for words ("tres" -> 3).
        match raw:
            case bool():
                raise SlotValueError(f"{self.name}: expected a number, got {raw!r}")
            case int():
                value = raw
            case float() if raw.is_integer():
                value = int(raw)
            case str() if raw.strip().lstrip("-").isdigit():
                value = int(raw)
            case _:
                raise SlotValueError(f"{self.name}: expected an integer, got {raw!r}")
        if not self.minimum <= value <= self.maximum:
            raise SlotValueError(
                f"{self.name}: {value} is outside [{self.minimum}, {self.maximum}]"
            )
        return value


@dataclass(frozen=True, slots=True, kw_only=True)
class ChoiceSlot:
    """Spoken phrases mapped to the value the command receives.

    Usually identical ("spotify" -> "spotify"); a verb can map to an argv token
    ("sube" -> "+") so one intent covers both directions. `values` holds phrases
    that work in every language; `phrases` holds those of one language only, so
    "up" is neither offered nor accepted in Spanish (D-042).
    """

    name: str
    values: Mapping[str, str] = field(default_factory=dict[str, str])
    phrases: Mapping[Language, Mapping[str, str]] = field(
        default_factory=dict[Language, Mapping[str, str]]
    )

    def spoken(self, language: Language) -> dict[str, str]:
        """Every phrase recognized in `language`, its own phrases first, mapped to values."""
        return {**self.phrases.get(language, {}), **self.values}

    def allowed(self) -> set[str]:
        return {value for lang in Language for value in self.spoken(lang).values()}

    def problems(self) -> list[str]:
        """What breaks the slot's invariants; `Intent` reports these with its own."""
        if not self.values and not any(self.phrases.values()):
            return [f"slot {self.name!r} has no phrases"]
        if not self.phrases:
            return []
        problems: list[str] = []
        # D-003: mirrors the templates rule; a language with phrases needs the other too.
        missing = sorted(lang for lang in Language if not self.phrases.get(lang))
        if missing:
            problems.append(f"slot {self.name!r} has no phrases for {', '.join(missing)}")
        problems.extend(
            f"slot {self.name!r}: {phrase!r} is in both 'values' and the {lang} phrases"
            for lang, spoken in self.phrases.items()
            for phrase in sorted(spoken.keys() & self.values.keys())
        )
        problems.extend(
            f"slot {self.name!r}: value {value!r} has no {lang} phrase"
            for lang in Language
            if lang not in missing
            for value in sorted(self.allowed() - set(self.spoken(lang).values()))
        )
        return problems

    def coerce(self, raw: object) -> str:
        allowed = sorted(self.allowed())
        if isinstance(raw, str) and raw in allowed:
            return raw
        raise SlotValueError(f"{self.name}: {raw!r} is not one of {allowed}")


@dataclass(frozen=True, slots=True, kw_only=True)
class DynamicSlot:
    """Values come at runtime from the named `source` (e.g. installed apps).

    The source maps spoken phrases to values, like a mapped `ChoiceSlot`; the
    matcher only recognizes phrases the source offers, so the domain trusts any
    non-empty string it is handed.
    """

    name: str
    source: str

    def coerce(self, raw: object) -> str:
        if isinstance(raw, str) and raw:
            return raw
        raise SlotValueError(f"{self.name}: expected a value from {self.source!r}, got {raw!r}")


TEXT_MAX_LENGTH = 200
"""The longest free text a slot takes, in characters, unless it says otherwise: a spoken
search, not a dictation."""
TEXT_LIMIT = 2000
"""The most a text slot may ask for (D-091): what 30 s of speech holds, with room."""
_TEXT_EDGES = " \t\n.,;:!?¡¿…\"'«»“”"


@dataclass(frozen=True, slots=True, kw_only=True)
class TextSlot:
    """Free text, as said: Hassil's wildcard, or words the slot LLM copied from the
    utterance (D-081). Only a handler may use it, never an argv (`Intent` checks).

    Whitespace runs become one space, and the punctuation speech recognition puts at
    the edges ("recetas de pasta.") is dropped. `max_length` is 200 characters, a
    spoken search; a slot that holds a dictation (`translate_type`) may ask for more,
    up to `TEXT_LIMIT` (D-091). A `private` one holds words meant for someone else (a
    reply's body, D-206), kept out of every record as a dictation is."""

    name: str
    max_length: int = TEXT_MAX_LENGTH
    private: bool = False

    def problems(self) -> list[str]:
        """What breaks the slot's invariants; `Intent` reports these with its own."""
        if 1 <= self.max_length <= TEXT_LIMIT:
            return []
        return [
            f"slot {self.name!r}: max_length must be from 1 to {TEXT_LIMIT}, not {self.max_length}"
        ]

    def coerce(self, raw: object) -> str:
        if not isinstance(raw, str):
            raise SlotValueError(f"{self.name}: expected text, got {raw!r}")
        text = " ".join(raw.split()).strip(_TEXT_EDGES)
        if not text:
            raise SlotValueError(f"{self.name}: the text is empty")
        if len(text) > self.max_length:
            raise SlotValueError(
                f"{self.name}: {len(text)} characters exceed the limit of {self.max_length}"
            )
        return text


@dataclass(frozen=True, slots=True, kw_only=True)
class DateSlot:
    """A date, a time or both, as said (D-205): "el 15 de diciembre a las 3", "tomorrow
    morning", "en dos horas"; with `span`, a stretch of days instead: "esta semana",
    "desde el lunes", "del 1 al 5 de diciembre".

    Its value is the words, cleaned as text is, read by `dates` to check them: words
    that say no date are no value, so a template with one never takes a phrase that has
    none. They are resolved only when used, against the time then. Like text, only a
    handler or an MCP argument may take it, never an argv; as an argument, a span is
    written by its `query`, from its dates alone. With `repeat`, a moment or how often it
    comes back: "cada martes a las 8", "todos los días" (D-208)."""

    name: str
    span: bool = False
    query: SpanQuery | None = None
    repeat: bool = False

    def problems(self) -> list[str]:
        """What breaks the slot's invariants; `Intent` reports these with its own."""
        if self.repeat and self.span:
            return [f"slot {self.name!r}: a repeat is a moment's, not a span's"]
        if self.query is None:
            return []
        if not self.span:
            return [f"slot {self.name!r}: a query is only for a span"]
        return [f"slot {self.name!r}: {problem}" for problem in self.query.problems()]

    def coerce(self, raw: object) -> str:
        if not isinstance(raw, str):
            raise SlotValueError(f"{self.name}: expected the words of a date, got {raw!r}")
        words = " ".join(raw.split()).strip(_TEXT_EDGES)
        if len(words) > DATE_MAX_LENGTH:
            raise SlotValueError(
                f"{self.name}: {len(words)} characters exceed the limit of {DATE_MAX_LENGTH}"
            )
        if not says_date(words, span=self.span, repeat=self.repeat):
            kind = "span of days" if self.span else "date or time"
            raise SlotValueError(f"{self.name}: {words!r} says no {kind}")
        return words


@dataclass(frozen=True, slots=True, kw_only=True)
class BoolSlot:
    """True or false, as a model reads the request (D-178): never in a template, since
    the words that say it are the intent's own ("con sonido", "notify them"), which a
    choice slot maps to a value. A tool's flag, offered by examples."""

    name: str

    def coerce(self, raw: object) -> bool:
        if isinstance(raw, bool):
            return raw
        raise SlotValueError(f"{self.name}: expected true or false, got {raw!r}")


@dataclass(frozen=True, slots=True, kw_only=True)
class NumberSlot:
    """A number that may have a fraction ("2.5"), from a model, never a template: Hassil
    only counts whole numbers, which an `int` slot takes (D-178). `minimum` and
    `maximum` are optional and checked here, never in the model's schema (D-068)."""

    name: str
    minimum: float | None = None
    maximum: float | None = None

    def problems(self) -> list[str]:
        """What breaks the slot's invariants; `Intent` reports these with its own."""
        bounds = [b for b in (self.minimum, self.maximum) if b is not None]
        if any(not math.isfinite(b) for b in bounds):
            return [f"slot {self.name!r}: min and max must be finite"]
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            return [f"slot {self.name!r}: min {self.minimum:g} is more than max {self.maximum:g}"]
        return []

    def coerce(self, raw: object) -> float:
        match raw:
            case bool():
                raise SlotValueError(f"{self.name}: expected a number, got {raw!r}")
            case int() | float():
                value = _finite(raw)
            case _:
                value = None
        if value is None:
            raise SlotValueError(f"{self.name}: expected a number, got {raw!r}")
        if self.minimum is not None and value < self.minimum:
            raise SlotValueError(f"{self.name}: {value:g} is less than {self.minimum:g}")
        if self.maximum is not None and value > self.maximum:
            raise SlotValueError(f"{self.name}: {value:g} is more than {self.maximum:g}")
        return value


def _finite(raw: float) -> float | None:
    """`raw` as a float, None past what a float holds: a JSON integer may be any size."""
    try:
        value = float(raw)
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


@dataclass(frozen=True, slots=True, kw_only=True)
class RefSlot:
    """An item of an earlier step's result, in a plan (D-178): the model names it by
    its number in the list it was shown, and Orfeo maps the number to the item's id,
    which is what the slot holds. One id, or with `multiple` up to `maximum` of them.

    Only a handler may use it, never an argv or a template (`Intent` checks), and only
    a plan can fill it (`read_slots`). It picks only items of its `kind`, bare as a
    manifest says it, qualified with its plugin once loaded (D-182)."""

    name: str
    kind: str = ""
    multiple: bool = False
    maximum: int = 1

    def problems(self) -> list[str]:
        """What breaks the slot's invariants; `Intent` reports these with its own."""
        if self.kind and not is_qualified(self.kind) and (problem := kind_problem(self.kind)):
            return [f"slot {self.name!r}: kind {problem}"]
        if not self.multiple and self.maximum != 1:
            return [f"slot {self.name!r}: max is only for a multiple ref slot"]
        if not 1 <= self.maximum <= ITEMS_LIMIT:
            return [f"slot {self.name!r}: max must be from 1 to {ITEMS_LIMIT}, not {self.maximum}"]
        return []

    def coerce(self, raw: object) -> str | tuple[str, ...]:
        if not self.multiple:
            return self._id(raw)
        if not isinstance(raw, list | tuple) or not raw:
            raise SlotValueError(f"{self.name}: expected a list of item ids, got {raw!r}")
        ids = tuple(self._id(one) for one in cast("list[object] | tuple[object, ...]", raw))
        if len(set(ids)) != len(ids):
            raise SlotValueError(f"{self.name}: an item is named twice")
        if len(ids) > self.maximum:
            raise SlotValueError(f"{self.name}: {len(ids)} items, more than {self.maximum}")
        return ids

    def _id(self, raw: object) -> str:
        if not isinstance(raw, str):
            raise SlotValueError(f"{self.name}: expected an item id, got {raw!r}")
        if (problem := item_id_problem(raw)) is not None:
            raise SlotValueError(f"{self.name}: the item id {problem}")
        return raw


type SlotSpec = (
    IntSlot | ChoiceSlot | DynamicSlot | TextSlot | DateSlot | BoolSlot | NumberSlot | RefSlot
)
