from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.language import Language
from orfeo.domain.slots import ChoiceSlot, IntSlot, SlotSpec, SlotValue, TextSlot

_CLOSERS = {"(": ")", "[": "]"}


@dataclass(frozen=True, slots=True)
class CheatSheetEntry:
    intent_id: str
    phrases: tuple[str, ...]


def cheat_sheet(catalog: Catalog, language: Language) -> list[CheatSheetEntry]:
    """One example phrase per template of each intent, then its examples, sorted by
    intent id.

    Intents with neither in `language` are left out: nothing shows how to say them. So
    are the idle ones, which cannot run (D-151).
    """
    entries: list[CheatSheetEntry] = []
    for intent in sorted(catalog.runnable(), key=lambda i: i.id):
        templates = intent.templates.get(language, ())
        phrases = dict.fromkeys(example_phrase(t, intent.slots, language) for t in templates)
        phrases.update(dict.fromkeys(intent.examples.get(language, ())))
        if phrases := tuple(p for p in phrases if p):
            entries.append(CheatSheetEntry(intent.id, phrases))
    return entries


def format_cheat_sheet(entries: Iterable[CheatSheetEntry]) -> str:
    rows = list(entries)
    width = max((len(e.intent_id) for e in rows), default=0)
    return "\n".join(f"{e.intent_id:<{width}}  {' · '.join(e.phrases)}" for e in rows)


def format_cheat_sheet_toast(entries: Iterable[CheatSheetEntry]) -> str:
    """One phrase per intent, one per line: a notification, not a reference page."""
    return "\n".join(entry.phrases[0] for entry in entries)


def example_phrase(template: str, slots: Mapping[str, SlotSpec], language: Language) -> str:
    """Expand the Hassil subset used by manifests into one plain sentence.

    `(a|b)` keeps its first alternative, `[optional]` is dropped, `{slot}` becomes a
    sample value. Done by hand rather than through Hassil, which the application layer
    may not import; anything unbalanced is read leniently rather than rejected, since
    the manifest loader and the matcher already own validation.
    """
    samples = {name: _sample(spec, language) for name, spec in slots.items()}
    text, _ = _sequence(template, 0, "", samples)
    return " ".join(text.split())


def said_as(match: Match) -> str | None:
    """What `match` does, in words a UI shows (D-139): its intent's first template in
    the match's language with the values it was matched with, as `example_phrase`
    expands it. Free text is left out, as `…`: it may be dictated words, which stay out
    of every record. None when the intent has no template in that language."""
    language = Language(match.language)
    templates = match.intent.templates.get(language, ())
    if not templates:
        return None
    values = {
        name: _said_value(spec, match.slots.get(name), language)
        for name, spec in match.intent.slots.items()
    }
    text, _ = _sequence(templates[0], 0, "", values)
    return " ".join(text.split()) or None


def _said_value(spec: SlotSpec, value: SlotValue | None, language: Language) -> str:
    match spec, value:
        case _, None:
            return ""
        case TextSlot(), _:
            return "…"
        case ChoiceSlot(), str():
            spoken = spec.spoken(language)
            return next((phrase for phrase, meant in spoken.items() if meant == value), value)
        case _:
            return str(value)


def _sequence(template: str, pos: int, closer: str, samples: Mapping[str, str]) -> tuple[str, int]:
    """Read up to `closer` (or the end); keep the first `|` alternative only."""
    first: list[str] = []
    out: list[str] | None = first
    while pos < len(template):
        char = template[pos]
        if char == closer:
            return "".join(first), pos + 1
        if char in _CLOSERS:
            inner, pos = _sequence(template, pos + 1, _CLOSERS[char], samples)
            piece = f" {inner} " if char == "(" else " "
        elif char == "{":
            end = template.find("}", pos)
            end = len(template) if end == -1 else end
            name = template[pos + 1 : end]
            piece, pos = samples.get(name, f"<{name}>"), end + 1
        elif char == "|":
            out, piece, pos = None, "", pos + 1
        else:
            # `;` separates Hassil permutation items; their written order is fine.
            piece, pos = (" " if char == ";" else char), pos + 1
        if out is not None:
            out.append(piece)
    return "".join(first), pos


def _sample(spec: SlotSpec, language: Language) -> str:
    match spec:
        case IntSlot(minimum=low, maximum=high):
            return str((low + high) // 2)
        case ChoiceSlot() if spoken := spec.spoken(language):
            return next(iter(spoken))
        case _:
            return f"<{spec.name}>"
