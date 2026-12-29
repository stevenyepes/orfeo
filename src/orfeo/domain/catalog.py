from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import cast

from orfeo.domain.errors import CatalogError
from orfeo.domain.intent import Intent
from orfeo.domain.providers import Trust
from orfeo.domain.slots import SlotValue

# D-023: the decision model answers intent as a single choice of at most 255 labels.
MAX_INTENTS = 255


class Catalog:
    """Every intent Orfeo can run, from all plugins, with unique ids.

    `idle` names the intents that load but cannot run: a plugin's whose handler is not
    enabled or not allowed (D-119, D-134). The templates still match them, to say why;
    no model is offered them, and the cheat sheet leaves them out (D-151). Given as a
    mapping, it says why each is idle (D-190); `why_idle` holds that, "" for no reason
    given."""

    def __init__(
        self, intents: Iterable[Intent], *, idle: Mapping[str, str] | Iterable[str] = ()
    ) -> None:
        ordered = tuple(intents)
        duplicates = sorted(i for i, n in Counter(x.id for x in ordered).items() if n > 1)
        if duplicates:
            raise CatalogError(f"duplicate intent ids: {', '.join(duplicates)}")
        if len(ordered) > MAX_INTENTS:
            raise CatalogError(f"{len(ordered)} intents exceed the limit of {MAX_INTENTS}")
        self._by_id: dict[str, Intent] = {intent.id: intent for intent in ordered}
        why: dict[str, str] = dict.fromkeys(idle, "")
        if isinstance(idle, Mapping):
            # isinstance narrows to Mapping[str, Unknown]; the annotation says str.
            why.update(cast("Mapping[str, str]", idle))
        self.why_idle: Mapping[str, str] = why
        self.idle: frozenset[str] = frozenset(self.why_idle)
        if unknown := sorted(self.idle - self._by_id.keys()):
            raise CatalogError(f"idle intents not in the catalog: {', '.join(unknown)}")

    def __len__(self) -> int:
        return len(self._by_id)

    def __iter__(self) -> Iterator[Intent]:
        return iter(self._by_id.values())

    def __contains__(self, intent_id: object) -> bool:
        return intent_id in self._by_id

    def get(self, intent_id: str) -> Intent:
        return self._by_id[intent_id]

    def runnable(self) -> Iterator[Intent]:
        """Every intent but the idle ones: what a model or the cheat sheet may offer."""
        return (intent for intent in self._by_id.values() if intent.id not in self.idle)


class Layer(StrEnum):
    """Which router layer resolved a match (D-007)."""

    TEMPLATE = "template"
    LLM = "llm"
    AGENT = "agent"
    """A step of the agent's plan (D-116): no router heard it, the agent chose it."""
    FORM = "form"
    """The held form's field named first, then its value (D-226): after the templates,
    before the slot LLM, and only while a form is held."""


@dataclass(frozen=True, slots=True)
class Match:
    """A transcript resolved to one intent with typed slot values."""

    intent: Intent
    slots: Mapping[str, SlotValue]
    language: str
    layer: Layer = Layer.TEMPLATE
    trust: Trust | None = field(default=None, compare=False)
    """How far the provider that resolved it is, for an LLM match (D-095): what a UI
    shows, not part of what was matched, so it takes no part in equality."""


@dataclass(frozen=True, slots=True)
class Choice:
    """A transcript the router could read as either of two intents: the user picks one
    by saying "uno" or "dos" (D-069). `options` is in the router's order of preference."""

    options: tuple[Match, Match]

    def __post_init__(self) -> None:
        first, second = self.options
        if first.intent.id == second.intent.id:
            raise CatalogError(f"a choice needs two intents, not {first.intent.id} twice")

    def option(self, number: str) -> Match | None:
        """The option a spoken "1" or "2" names; None for anything else."""
        index = {"1": 0, "2": 1}.get(number)
        return None if index is None else self.options[index]

    def other(self, chosen: Match) -> Match:
        first, second = self.options
        return second if chosen is first else first
