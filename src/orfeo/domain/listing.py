"""Lists you can act on (D-201): a listing's items numbered, grouped in sections, each
with the actions that may run on it and the phrase that runs each, which a button sends
and a voice says. Pure: time is always passed in.

Numbers pick items, and an action is said after the number: "la tres hecha". The
numbers follow the sections as shown, so a UI's rows count up from 1 down the list."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum

from orfeo.domain.errors import OrfeoError
from orfeo.domain.focus import FOCUS_ITEM_WINDOW
from orfeo.domain.intent import Intent, Risk
from orfeo.domain.items import ASKS, ITEMS_SHOWN, Item, Need, Role
from orfeo.domain.language import Language
from orfeo.domain.offers import (
    Fit,
    ItemOffered,
    NeedsBy,
    Offer,
    OfferSet,
    OffersMade,
    fit,
    offerable,
    offers_made,
    standing,
)
from orfeo.domain.providers import Trust
from orfeo.domain.todos import TODO_ITEM_KIND

LISTING_WINDOW = FOCUS_ITEM_WINDOW
"""How long a listing's numbers can be said, renewed each time one is acted on: as long
as the focus item lasts, since a pick makes one."""

type Take = Callable[[int, Role], str | None]
"""The phrase that runs the action of a role on the item of that number, None when
nothing would route it."""

type Pick = Callable[[int], str | None]
"""The phrase that picks the item of that number, None when nothing would route it."""


class ListingError(OrfeoError):
    """A listing that is internally inconsistent."""


class Section(StrEnum):
    """Where an item is shown: a to-do by when it is due, another item by what it
    needs, else all in one."""

    OVER = "over"
    TODAY = "today"
    TOMORROW = "tomorrow"
    WEEK = "week"
    LATER = "later"
    UNDATED = "none"
    ASKS = "asks"
    READ = "read"
    NOTICE = "notice"
    ALL = "all"


_ORDER = tuple(Section)
_LABELS: Mapping[Language, Mapping[Section, str]] = {
    Language.ES: {
        Section.OVER: "Vencidos",
        Section.TODAY: "Hoy",
        Section.TOMORROW: "Mañana",
        Section.WEEK: "Esta semana",
        Section.LATER: "Más adelante",
        Section.UNDATED: "Sin fecha",
        Section.ASKS: "Te piden algo",
        Section.READ: "Para leer",
        Section.NOTICE: "Avisos",
        Section.ALL: "Todos",
    },
    Language.EN: {
        Section.OVER: "Overdue",
        Section.TODAY: "Today",
        Section.TOMORROW: "Tomorrow",
        Section.WEEK: "This week",
        Section.LATER: "Later",
        Section.UNDATED: "No date",
        Section.ASKS: "Asking you",
        Section.READ: "To read",
        Section.NOTICE: "Notices",
        Section.ALL: "All",
    },
}
_WEEK = 7


def section_label(section: Section, language: Language) -> str:
    return _LABELS[language][section]


@dataclass(frozen=True, slots=True)
class ItemAction:
    """`intent`, in its `role`, on one listed item: `label` is its button, `say` the
    word that says it once the item is picked, `take` the phrase that runs it in one go.
    `suggested` marks the one the offers' ranking would pick for the item."""

    role: Role
    intent: str
    label: str
    say: str
    take: str
    risk: Risk
    suggested: bool = False


@dataclass(frozen=True, slots=True)
class Listed:
    """The item numbered `n` in its listing, in `section`, with what may act on it.
    `acted` is the role last carried out on it from the listing, marked in place where
    the listing is not made again (D-201). `pick` is the phrase that makes it the focus
    item, "la tres", which a press on its row sends."""

    n: int
    item: Item
    section: Section
    actions: tuple[ItemAction, ...] = ()
    acted: Role | None = None
    pick: str | None = None

    def __post_init__(self) -> None:
        roles = [action.role for action in self.actions]
        if len(set(roles)) != len(roles):
            raise ListingError("one action per role on an item")
        if sum(action.suggested for action in self.actions) > 1:
            raise ListingError("at most one action suggested on an item")

    def action(self, role: Role) -> ItemAction | None:
        return next((action for action in self.actions if action.role is role), None)

    @property
    def suggested(self) -> ItemAction | None:
        return next((action for action in self.actions if action.suggested), None)


@dataclass(frozen=True, slots=True, kw_only=True)
class Listing:
    """The items `listing` (an intent id) numbered at `made`, of `count` it found, in
    `language`; usable until `LISTING_WINDOW` after `seen`, which acting on one renews.
    `trust` is how far the listing's reply went, which an action taken from it goes
    too. `id` tells listings apart for a UI, 0 until a session holds it. `panel` is the
    phrase that shows every item in the panel ("muéstralos todos"). Only a listing
    listed again (`emptied`) may number no item: what was listed is gone."""

    listing: str
    items: tuple[Listed, ...]
    count: int
    language: Language
    made: datetime
    seen: datetime
    trust: Trust | None = None
    needs_by: NeedsBy = NeedsBy.DATA
    id: int = 0
    panel: str | None = None

    def __post_init__(self) -> None:
        problems: list[str] = []
        if len(self.items) > ITEMS_SHOWN:
            problems.append(f"a listing numbers at most {ITEMS_SHOWN} items")
        if [listed.n for listed in self.items] != list(range(1, len(self.items) + 1)):
            problems.append("items are numbered from 1 in order")
        if self.count < len(self.items):
            problems.append("count is at least the items numbered")
        order = [_ORDER.index(listed.section) for listed in self.items]
        if order != sorted(order):
            problems.append("items are numbered down the sections in order")
        if self.id < 0:
            problems.append("id must not be negative")
        if problems:
            raise ListingError("; ".join(problems))

    @property
    def sections(self) -> tuple[Section, ...]:
        """The sections that hold an item, in the order shown."""
        return tuple(dict.fromkeys(listed.section for listed in self.items))

    def current(self, now: datetime, window: timedelta = LISTING_WINDOW) -> bool:
        return now - self.seen < window

    def renewed(self, now: datetime) -> Listing:
        return replace(self, seen=now)

    def numbered(self, n: int) -> Listed | None:
        """The item said as `n`, counted from 1."""
        return self.items[n - 1] if 1 <= n <= len(self.items) else None

    def emptied(self, now: datetime) -> Listing:
        """The listing with nothing left in it, as a UI showing it should now: every
        item it listed is gone (D-201)."""
        return replace(self, items=(), count=0, made=now, seen=now)

    def marked(self, n: int, role: Role, now: datetime) -> Listing:
        """The listing with its item `n` marked as acted on in `role`, renewed: what a
        UI shows of an item it cannot list again, as a mail read or kept."""
        items = tuple(
            replace(listed, acted=role) if listed.n == n else listed for listed in self.items
        )
        return replace(self, items=items, seen=now)

    def lists_alike(self, other: Listing) -> bool:
        """Whether `other` numbers the same items in the same sections, of as many found:
        shown, it would read as this one does."""
        return self.count == other.count and [
            (listed.item, listed.section) for listed in self.items
        ] == [(listed.item, listed.section) for listed in other.items]

    def number_of(self, item: Item) -> int | None:
        """The number `item` was given, found by its id and kind."""
        return next(
            (
                listed.n
                for listed in self.items
                if listed.item.id == item.id and listed.item.kind == item.kind
            ),
            None,
        )


def listing_for(  # noqa: PLR0913 - the listing, its items, what acts on them, and when
    listing: str,
    items: Sequence[Item],
    intents: Iterable[Intent],
    *,
    taken: Mapping[tuple[str, Role], int],
    language: Language,
    now: datetime,
    take: Take,
    pick: Pick | None = None,
    panel: str | None = None,
    trust: Trust | None = None,
    needs_by: NeedsBy = NeedsBy.DATA,
) -> Listing | None:
    """The first `ITEMS_SHOWN` of `items`, numbered down their sections, each with every
    runnable intent of its kind that may be offered (`offerable`: red never), one per
    role, ranked as offers are (`standing`): a need served first, then an unknown one,
    then the lower risk, then the more often taken, then reading before the rest
    (D-206). The first is suggested unless the
    item's need is known and it serves another. An action no phrase would route is left
    out. `pick` gives each item the phrase that picks it, `panel` the listing the one
    that shows it all. None when there are no items."""
    shown = items[:ITEMS_SHOWN]
    if not shown:
        return None
    acting = [intent for intent in intents if intent.role is not None and offerable(intent)]
    by_need = any(item.need is not None for item in shown)
    placed = sorted(
        ((_section(item, now, by_need=by_need), item) for item in shown),
        key=lambda placed: _ORDER.index(placed[0]),
    )
    numbered = tuple(
        Listed(
            n,
            item,
            section,
            _actions(n, item, acting, taken=taken, language=language, take=take),
            pick=None if pick is None else pick(n),
        )
        for n, (section, item) in enumerate(placed, start=1)
    )
    return Listing(
        listing=listing,
        items=numbered,
        count=len(items),
        language=language,
        made=now,
        seen=now,
        trust=trust,
        needs_by=needs_by,
        panel=panel,
    )


def _section(item: Item, now: datetime, *, by_need: bool) -> Section:
    if item.kind == TODO_ITEM_KIND:
        return _due_section(item.due_at, now)
    if not by_need:
        return Section.ALL
    match item.need:
        case need if need in ASKS:
            return Section.ASKS
        case Need.READ:
            return Section.READ
        case _:
            return Section.NOTICE


def _due_section(due: datetime | None, now: datetime) -> Section:
    if due is None:
        return Section.UNDATED
    if due <= now:
        return Section.OVER
    days = (due.astimezone(now.tzinfo).date() - now.date()).days
    if days == 0:
        return Section.TODAY
    if days == 1:
        return Section.TOMORROW
    return Section.WEEK if days < _WEEK else Section.LATER


def _actions(  # noqa: PLR0913 - the item, what may act on it, and how each is said
    n: int,
    item: Item,
    acting: Sequence[Intent],
    *,
    taken: Mapping[tuple[str, Role], int],
    language: Language,
    take: Take,
) -> tuple[ItemAction, ...]:
    best: dict[Role, tuple[tuple[int, int, int, bool, str], Intent, Fit]] = {}
    for intent in acting:
        role = intent.role
        if role is None or intent.acts_on != item.kind:
            continue
        fits = fit(intent, item)
        rank = (*standing(intent, fits, taken), role is not Role.READ, intent.id)
        if role not in best or rank < best[role][0]:
            best[role] = (rank, intent, fits)
    ranked = sorted(best.items(), key=lambda found: found[1][0])
    actions: list[ItemAction] = []
    for role, (_, intent, fits) in ranked:
        phrase = take(n, role)
        if phrase is None:
            continue
        suggested = not actions and fits is not Fit.UNSERVED
        actions.append(
            ItemAction(
                role=role,
                intent=intent.id,
                label=intent.verb.get(language, role.value),
                say=intent.say.get(language, role.value),
                take=phrase,
                risk=intent.risk,
                suggested=suggested,
            )
        )
    return tuple(actions)


_OR = {Language.ES: "o", Language.EN: "or"}


def pick_said(listed: Listed, language: Language) -> str:
    """What a pick says back (D-201): the item, and the words that act on it now,
    "«Comprar leche». ¿Hecho o mañana?"."""
    label = " ".join(listed.item.label.split())
    words = [action.say for action in listed.actions]
    if not words:
        return f"«{label}»."
    said = words[0] if len(words) == 1 else f"{', '.join(words[:-1])} {_OR[language]} {words[-1]}"
    said = said[:1].upper() + said[1:]
    return f"«{label}». ¿{said}?" if language is Language.ES else f"«{label}». {said}?"


def taken_by_number(offers: OfferSet, listing: Listing) -> OfferSet | None:
    """`offers`, each taken by the phrase of the same action on its item in `listing`
    (D-201): a number picks an item, so an offer is said as its item's number and its
    verb. An offer the listing gives no such action for is dropped, since no phrase
    would take it; None when none is left."""
    kept: list[Offer] = []
    for offer in offers.offers:
        n = listing.number_of(offer.item)
        listed = None if n is None else listing.numbered(n)
        action = None if listed is None else listed.action(offer.role)
        if action is not None and action.intent == offer.intent:
            kept.append(replace(offer, take=action.take))
    return replace(offers, offers=tuple(kept)) if kept else None


def listing_made(listing: Listing, offers: OfferSet | None) -> OffersMade:
    """What the log keeps of `listing` and the offers made with it (D-194, D-201): of
    each item its kind, need, whether important, its section, the roles that could act
    on it and the one suggested. No id, label, glance or utterance."""
    items = tuple(
        ItemOffered(
            kind=listed.item.kind,
            need=listed.item.need,
            important=listed.item.important,
            section=listed.section.value,
            roles=tuple(action.role for action in listed.actions),
            suggested=None if (suggested := listed.suggested) is None else suggested.role,
        )
        for listed in listing.items
    )
    if offers is not None:
        return replace(offers_made(offers), items=items)
    return OffersMade(
        at=listing.made,
        listing=listing.listing,
        language=listing.language,
        needs=tuple((listed.item.need, listed.item.important) for listed in listing.items),
        offers=(),
        needs_by=listing.needs_by,
        items=items,
    )


def acts(listing: Listing) -> bool:
    """Whether anything may act on an item of `listing`: else it is not logged."""
    return any(listed.actions for listed in listing.items)


_DAYS = {
    Language.ES: ("lun", "mar", "mié", "jue", "vie", "sáb", "dom"),
    Language.EN: ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
}
_MONTHS = {
    Language.ES: (
        "ene",
        "feb",
        "mar",
        "abr",
        "may",
        "jun",
        "jul",
        "ago",
        "sep",
        "oct",
        "nov",
        "dic",
    ),
    Language.EN: (
        "Jan",
        "Feb",
        "Mar",
        "Apr",
        "May",
        "Jun",
        "Jul",
        "Aug",
        "Sep",
        "Oct",
        "Nov",
        "Dec",
    ),
}
_NEAR = {
    -1: {Language.ES: "ayer", Language.EN: "yesterday"},
    1: {Language.ES: "mañana", Language.EN: "tomorrow"},
}


def due_short(due: datetime, now: datetime, language: Language) -> str:
    """When a to-do is due, short: "10:00" today, "mañana 9:00", "ayer 9:00", "vie 9:00"
    within the week, else "12 dic" / "Dec 12", the year when it is another, in the zone
    `now` is in. A row may stand where no section heading names its day (the OSD's
    card), so only today goes without one."""
    due = due.astimezone(now.tzinfo)
    clock = f"{due.hour}:{due.minute:02d}"
    days = (due.date() - now.date()).days
    if days == 0:
        return clock
    if near := _NEAR.get(days):
        return f"{near[language]} {clock}"
    if 1 < days < _WEEK:
        return f"{_DAYS[language][due.weekday()]} {clock}"
    month = _MONTHS[language][due.month - 1]
    day = f"{due.day} {month}" if language is Language.ES else f"{month} {due.day}"
    return day if due.year == now.year else f"{day} {due.year}"
