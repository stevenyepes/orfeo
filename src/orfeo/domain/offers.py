"""Offers (D-182): after a listing, a few numbered actions on its items, each taken
by saying its number or pressing it, and the log of what was offered and taken. Pure:
time is always passed in."""

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import IntEnum, StrEnum

from orfeo.domain.errors import OrfeoError
from orfeo.domain.focus import ref_slot
from orfeo.domain.intent import Intent, Risk
from orfeo.domain.items import ITEM_PLACEHOLDER, ITEMS_SHOWN, Item, Need, Role
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust

OFFERS_LIMIT = 3
"""Offers one listing makes: as many as a glance takes in."""
OFFER_WINDOW = timedelta(seconds=60)
"""How long a listing's offers can be taken."""
OFFERED_RISK = Risk.YELLOW
"""The riskiest intent offered: a red one is never a number away."""

type Needs = tuple[tuple[Need | None, bool], ...]
"""Of each item a listing showed, its need and whether it is important: what the log
keeps of a listing, with no id or label."""

NEED_PRIORITY = (Need.RESPOND, Need.DECIDE, Need.DO, Need.ATTEND, Need.READ, Need.NONE)
"""Which of the items an intent serves it is offered for first: what waits on the
user before what only informs."""


class NeedsBy(StrEnum):
    """Where a listing's needs came from: the reader (D-182) or the data itself."""

    READER = "reader"
    DATA = "data"


class OfferError(OrfeoError):
    """An offer set or a record of one is internally inconsistent."""


@dataclass(frozen=True, slots=True)
class Offer:
    """`intent`, in its `role`, on `item`, the `position`th of its listing: `text` is
    what is shown, `take` the phrase that takes it."""

    role: Role
    intent: str
    item: Item
    position: int
    text: str
    take: str
    risk: Risk


@dataclass(frozen=True, slots=True)
class OfferSet:
    """The offers `listing` made at `at`, numbered from 1 in order. `trust` is how far
    the listing's reply went, which a match taken from it went too."""

    offers: tuple[Offer, ...]
    listing: str
    language: Language
    at: datetime
    trust: Trust | None
    needs: Needs
    needs_by: NeedsBy = NeedsBy.DATA

    def __post_init__(self) -> None:
        if not 1 <= len(self.offers) <= OFFERS_LIMIT:
            raise OfferError(f"an offer set holds 1 to {OFFERS_LIMIT} offers")

    def current(self, now: datetime, window: timedelta = OFFER_WINDOW) -> bool:
        return now - self.at < window

    def numbered(self, n: int) -> Offer | None:
        """The offer said as `n`, counted from 1."""
        return self.offers[n - 1] if 1 <= n <= len(self.offers) else None


class Via(StrEnum):
    """How an offer was taken."""

    VOICE = "voice"
    BUTTON = "button"


@dataclass(frozen=True, slots=True, kw_only=True)
class ItemOffered:
    """Of one item a listing numbered (D-201), what the log keeps: its qualified kind,
    need, whether important, the section it was shown in, the roles that could act on
    it and the one suggested. No id, label or glance."""

    kind: str
    need: Need | None
    important: bool
    section: str
    roles: tuple[Role, ...]
    suggested: Role | None


@dataclass(frozen=True, slots=True, kw_only=True)
class OffersMade:
    """A record of an offer set, for the log: no id, label or utterance. Each offer is
    its role, intent, the item's qualified kind, the item's position and its risk.
    `needs_by` says whether the reader gave the needs, which a model learning from the
    choices weighs apart from needs the data states."""

    at: datetime
    listing: str
    language: Language
    needs: Needs
    offers: tuple[tuple[Role, str, str, int, Risk], ...]
    needs_by: NeedsBy = NeedsBy.DATA
    items: tuple[ItemOffered, ...] = ()
    """Each item as the listing numbered it (D-201); empty in lines older than it."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Taken:
    """A record of an action taken at `at` from the listing made at `offered_at`: its
    role on an item of qualified `kind`. `offer` is the offer's number when an offer
    took it, None when the item's number did (D-201); `position` the item's number in
    the listing, and `suggested` whether the action was the one suggested for it, both
    None in lines older than D-201."""

    at: datetime
    offered_at: datetime
    offer: int | None
    via: Via
    role: Role
    kind: str
    position: int | None = None
    suggested: bool | None = None


_RISKS = (Risk.GREEN, Risk.YELLOW, Risk.RED)
_ITEM = re.compile(re.escape(ITEM_PLACEHOLDER))


def offer_text(phrase: str, label: str) -> str:
    """`phrase` with its item named: by regex, never `str.format`, since a label is
    what a third party wrote and the phrase a plugin's (AGENTS.md §2)."""
    named = " ".join(label.split())
    return _ITEM.sub(lambda _: named, phrase)


def offerable(intent: Intent) -> bool:
    """Whether `intent` may be offered at all: an acting role, an offer phrase, at most
    yellow, and nothing to fill but the item."""
    if intent.role in {None, Role.LIST} or not intent.offer:
        return False
    if _RISKS.index(intent.risk) > _RISKS.index(OFFERED_RISK):
        return False
    ref = ref_slot(intent)
    return ref is not None and all(
        name == ref.name or name in intent.optional for name in intent.slots
    )


def offers_for(  # noqa: PLR0913 - the listing, its items, what could act on them, and when
    listing: str,
    items: Sequence[Item],
    intents: Iterable[Intent],
    *,
    taken: Mapping[tuple[str, Role], int],
    language: Language,
    at: datetime,
    trust: Trust | None = None,
    takes: Sequence[str] = (),
    needs_by: NeedsBy = NeedsBy.DATA,
) -> OfferSet | None:
    """What `listing` offers to do next with `items`, or None when nothing fits.

    Of the items a model would be shown, each runnable intent of their kind that may be
    offered targets the item whose need it serves first in `NEED_PRIORITY`, the
    important first among those, then the earlier; else the first whose need is
    unknown, the important first; an item whose need is known and not served is never
    its target. One offer per role, ranked by a need served over an unknown one, then
    the lower risk, then how often it was taken, then the earlier item, then reading
    before any other role (D-206); at most `OFFERS_LIMIT`. `takes` are the phrases that
    take the first, second and third; `needs_by` where the items' needs came from.
    """
    shown = items[:ITEMS_SHOWN]
    order = sorted(range(len(shown)), key=lambda n: not shown[n].important)
    best: dict[Role, tuple[tuple[int, int, int, int, bool, str], Intent, int]] = {}
    for intent in intents:
        role = intent.role
        if role is None or not offerable(intent):
            continue
        target = _target(intent, shown, order)
        if target is None:
            continue
        position, served = target
        fits = Fit.SERVED if served else Fit.UNKNOWN
        rank = (*standing(intent, fits, taken), position, role is not Role.READ, intent.id)
        if role not in best or rank < best[role][0]:
            best[role] = (rank, intent, position)
    chosen = sorted(best.items(), key=lambda found: found[1][0])[:OFFERS_LIMIT]
    if not chosen:
        return None
    offers = tuple(
        Offer(
            role=role,
            intent=intent.id,
            item=shown[position],
            position=position,
            text=offer_text(intent.offer[language], shown[position].label),
            take=takes[n] if n < len(takes) else str(n + 1),
            risk=intent.risk,
        )
        for n, (role, (_, intent, position)) in enumerate(chosen)
    )
    needs = tuple((item.need, item.important) for item in shown)
    return OfferSet(offers, listing, language, at, trust, needs, needs_by)


class Fit(IntEnum):
    """How an intent suits an item, best first: it serves the item's need, the need is
    unknown, or the need is known and it serves another."""

    SERVED = 0
    UNKNOWN = 1
    UNSERVED = 2


def fit(intent: Intent, item: Item) -> Fit:
    """How `intent` suits `item`, of its kind."""
    if item.need is None:
        return Fit.UNKNOWN
    return Fit.SERVED if item.need in intent.serves else Fit.UNSERVED


def standing(
    intent: Intent, fits: Fit, taken: Mapping[tuple[str, Role], int]
) -> tuple[int, int, int]:
    """Where `intent` ranks among those that may act on an item, lowest first: a need
    served over an unknown one, then the lower risk, then how often its role on its kind
    was taken (D-194)."""
    role = intent.role
    count = 0 if role is None else taken.get((intent.acts_on, role), 0)
    return (fits, _RISKS.index(intent.risk), -count)


def _target(intent: Intent, shown: Sequence[Item], order: Sequence[int]) -> tuple[int, bool] | None:
    """The position of the item `intent` is offered for, and whether it serves its
    need; None when no item of its kind fits. `order` is the important first."""
    served = [
        n for n in order if shown[n].kind == intent.acts_on and fit(intent, shown[n]) is Fit.SERVED
    ]
    if served:
        return min(served, key=lambda n: _priority(shown[n].need)), True
    unknown = (n for n in order if shown[n].kind == intent.acts_on and shown[n].need is None)
    first = next(unknown, None)
    return None if first is None else (first, False)


def _priority(need: Need | None) -> int:
    return len(NEED_PRIORITY) if need is None else NEED_PRIORITY.index(need)


def offers_made(offers: OfferSet) -> OffersMade:
    """What the log keeps of `offers`: no id, label or utterance."""
    return OffersMade(
        at=offers.at,
        listing=offers.listing,
        language=offers.language,
        needs=offers.needs,
        needs_by=offers.needs_by,
        offers=tuple(
            (offer.role, offer.intent, offer.item.kind, offer.position, offer.risk)
            for offer in offers.offers
        ),
    )
