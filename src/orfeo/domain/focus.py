"""The focus item (D-182): the one item last read or picked, which "léeme ese correo"
acts on without naming it again. Pure: time is always passed in."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from orfeo.domain.catalog import Match
from orfeo.domain.errors import OrfeoError
from orfeo.domain.intent import Intent
from orfeo.domain.items import Item, bare, is_qualified
from orfeo.domain.providers import Trust
from orfeo.domain.slots import RefSlot, SlotValue

FOCUS_ITEM_WINDOW = timedelta(minutes=5)
"""How long the focus item lasts; acting on it again renews it."""


class FocusError(OrfeoError):
    """A focus item whose kind names no plugin."""


@dataclass(frozen=True, slots=True)
class FocusItem:
    """`item`, focused at `at`. `trust` is how far the reply that listed it went: a
    match filled from it went that far too."""

    item: Item
    at: datetime
    trust: Trust | None = None

    def __post_init__(self) -> None:
        if not is_qualified(self.item.kind):
            raise FocusError(f"a focus item needs a qualified kind, not {self.item.kind!r}")

    def current(self, now: datetime, window: timedelta = FOCUS_ITEM_WINDOW) -> bool:
        return now - self.at < window


@dataclass(frozen=True, slots=True)
class HeldAction:
    """`match`, an action carried out at `at` on an item the session held, by an
    utterance its history entry is recorded under ("¿y qué dice ese?", "hecho", a "sí"):
    that entry keeps no item, so "otra vez" finds the item here, for as long as a focus
    item lasts (D-203). Kept in memory only."""

    match: Match
    at: datetime

    def current(self, now: datetime, window: timedelta = FOCUS_ITEM_WINDOW) -> bool:
        return now - self.at < window


def ref_slot(intent: Intent) -> RefSlot | None:
    """The ref slot an item fills: the intent's one required ref slot, of a kind, that
    takes a single item. None when it has no such slot, or more than one ref slot."""
    refs = [
        spec
        for spec in intent.slots.values()
        if isinstance(spec, RefSlot) and spec.name not in intent.optional
    ]
    if len(refs) != 1:
        return None
    [ref] = refs
    return ref if ref.kind and not ref.multiple else None


def fill_ref(intent: Intent, item: Item) -> dict[str, SlotValue] | str:
    """The slot values that point `intent` at `item`, or why it cannot act on it."""
    ref = ref_slot(intent)
    if ref is None:
        return f"{intent.id} acts on no single item"
    if item.kind == ref.kind:
        return {ref.name: item.id}
    if bare(item.kind) == bare(ref.kind):
        return (
            f"{intent.id} acts on a {bare(ref.kind)} {_lister(ref.kind)} listed, not one"
            + f" {_lister(item.kind)} did"
        )
    return f"{intent.id} acts on a {bare(ref.kind)}, not a {bare(item.kind)}"


def _lister(kind: str) -> str:
    """The plugin that lists items of `kind`."""
    return kind.partition("@")[2]


def acted_on(match: Match, pool: Sequence[Item]) -> Item | None:
    """The item of `pool` that `match`'s ref slot names, by id and kind; None when it
    names none, or several."""
    ref = ref_slot(match.intent)
    if ref is None:
        return None
    value = match.slots.get(ref.name)
    if not isinstance(value, str):
        return None
    return next((item for item in pool if item.id == value and item.kind == ref.kind), None)


def said_back(text: str, item: Item) -> str:
    """`text`, with the item it is about named first: an item reached without its name
    is said back."""
    return f"«{' '.join(item.label.split())}». {text}"
