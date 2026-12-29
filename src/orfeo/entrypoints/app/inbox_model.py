"""*Bandeja* without a widget (D-216): what is held for the user, as `inbox` and its event
give it, read without trusting their shape; the filter by source; what each card says
and which buttons it has; when a button may be pressed; and the requests a press sends.
The daemon decides everything: a button only sends `confirm` or `cancel` naming the item,
and a click too soon after the hold is refused there, whatever the app showed."""

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from orfeo.adapters.ipc.async_client import Connected, Disconnected, Event, StreamItem
from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.domain.inbox import CLICK_GRACE
from orfeo.entrypoints.app.answers import Answer, flag, items, table, text, texts
from orfeo.entrypoints.app.strings import Strings

APPEAR_GRACE = CLICK_GRACE.total_seconds()
"""A card's buttons wake this long after it appears: a double click that opened the
window cannot press one. The daemon holds its own rule from the hold, D-212."""


class Asks(Protocol):
    async def ask(
        self, request: dict[str, Json], *, within: float | None = None
    ) -> dict[str, object] | Failure: ...


class Filter(StrEnum):
    ALL = "all"
    ORFEO = "orfeo"
    CLAUDE = "claude"
    PLUGINS = "plugins"


_FILTERED: dict[Filter, str] = {
    Filter.ORFEO: "orfeo",
    Filter.CLAUDE: "session",
    Filter.PLUGINS: "mcp",
}


class Buttons(StrEnum):
    """What a card can be answered with."""

    CONFIRM = "confirm"
    """«Confirmo» / «No»: Orfeo's red action, or a plan's look."""
    PERMIT = "permit"
    """«Permitir» / «Denegar»: a voice session's tool call."""
    OPTIONS = "options"
    """One button per option, and «No»: a choice, or the agent's question."""
    SIGN_IN = "sign_in"
    """The command that signs in, to copy: nothing is confirmed here."""


_ICONS: dict[str, str] = {
    "orfeo": "audio-input-microphone-symbolic",
    "session": "utilities-terminal-symbolic",
    "mcp": "application-x-addon-symbolic",
}


@dataclass(frozen=True, slots=True)
class Card:
    """One held item, as the daemon listed it."""

    id: str
    source: str
    kind: str
    title: str
    detail: str
    risk: str | None = None
    seconds_left: float | None = None
    options: tuple[str, ...] = ()
    session: str | None = None
    background: bool = False
    asked: bool = True
    """A tool call is asked, or queued behind the one asked; Orfeo's question is asked."""
    tool: str | None = None
    plugin: str | None = None

    @property
    def buttons(self) -> Buttons:
        match self.kind:
            case "tool":
                return Buttons.PERMIT
            case "choice" | "question":
                return Buttons.OPTIONS
            case "sign_in":
                return Buttons.SIGN_IN
            case _:
                return Buttons.CONFIRM

    @property
    def icon(self) -> str:
        return _ICONS.get(self.source, "dialog-question-symbolic")

    @property
    def pickable(self) -> bool:
        """Its options can be clicked now: a queued question is answered in its turn."""
        return self.buttons is Buttons.OPTIONS and (self.source != "session" or self.asked)

    def source_line(self, strings: Strings) -> str:
        match self.source:
            case "session":
                key = "inbox.from.background" if self.background else "inbox.from.session"
                return strings.get(key, session=self.session or "?")
            case "mcp":
                return strings.get("inbox.from.plugin", plugin=self.plugin or "?")
            case _:
                return strings.get("inbox.from.orfeo")

    def chip(self, strings: Strings) -> tuple[str, str]:
        """The chip's words, and its colour: the risk, or what kind of wait it is."""
        match self.kind:
            case "tool":
                return strings.get("inbox.chip.permission"), "risk-red"
            case "question":
                return strings.get("inbox.chip.question"), "risk-red"
            case "sign_in":
                return strings.get("inbox.chip.sign_in"), "risk-none"
            case "choice":
                return strings.get("inbox.chip.choice"), f"risk-{self.risk or 'none'}"
            case _:
                if self.risk == "red":
                    return strings.get("inbox.chip.red"), "risk-red"
                return strings.get("inbox.chip.look"), "risk-yellow"

    def why(self, strings: Strings) -> str:
        match self.kind:
            case "tool":
                return strings.get("inbox.why.tool", tool=self.tool or "?")
            case "question" if not self.asked:
                return strings.get("inbox.why.queued")
            case "question" | "choice" | "sign_in" | "look":
                return strings.get(f"inbox.why.{self.kind}")
            case _:
                return strings.get("inbox.why.confirm")


def card_of(raw: object) -> Card | None:
    """An item of `inbox`, or None when it lacks what a card needs: an id and a source."""
    found = table(raw)
    held_id, source = text(found.get("id")), text(found.get("source"))
    if held_id is None or source is None:
        return None
    kind = text(found.get("kind")) or "confirm"
    title = next(
        (said for key in ("label", "ask", "intent", "tool") if (said := text(found.get(key)))),
        held_id,
    )
    left = found.get("seconds_left")
    asked = found.get("asked")
    return Card(
        id=held_id,
        source=source,
        kind=kind,
        title=title,
        detail=text(found.get("detail")) or "",
        risk=text(found.get("risk")),
        seconds_left=float(left) if isinstance(left, int | float) else None,
        options=tuple(texts(found.get("options"))),
        session=text(found.get("session")),
        background=flag(found.get("background")),
        asked=asked is not False,
        tool=text(found.get("tool")),
        plugin=text(found.get("plugin")),
    )


def cards_of(value: object) -> tuple[Card, ...]:
    return tuple(card for raw in items(value) if (card := card_of(raw)) is not None)


def shown(cards: Iterable[Card], picked: Filter) -> tuple[Card, ...]:
    if picked is Filter.ALL:
        return tuple(cards)
    return tuple(card for card in cards if card.source == _FILTERED[picked])


@dataclass(frozen=True, slots=True)
class DecidedCard:
    """A held item decided today, as `inbox` keeps it (D-216)."""

    id: str
    source: str
    title: str
    detail: str
    decision: str
    via: str | None = None
    answer: str | None = None
    session: str | None = None
    at: datetime | None = None

    def line(self, strings: Strings) -> str:
        """What came of it, how, and when: "Denegada con un clic · 10:42"."""
        if self.decision == "answered" and self.answer is not None:
            decision = strings.get("inbox.decision.answered_with", answer=self.answer)
        else:
            decision = strings.get(f"inbox.decision.{self.decision}")
        via = "" if self.via is None else " " + strings.get(f"inbox.via.{self.via}")
        when = "" if self.at is None else " · " + self.at.strftime("%H:%M")
        return f"{decision}{via}{when}"


_DECISIONS = frozenset({"confirmed", "denied", "answered", "expired", "dropped"})
_VIAS = frozenset({"voice", "typed", "click", "request"})


def decided_of(value: object) -> tuple[DecidedCard, ...]:
    """`inbox`'s `decided`: an entry with a decision or a way the app has no words for
    is left out, never shown half."""
    found: list[DecidedCard] = []
    for raw in items(value):
        entry = table(raw)
        held_id, decision = text(entry.get("id")), text(entry.get("decision"))
        via = text(entry.get("via"))
        if held_id is None or decision not in _DECISIONS or (via is not None and via not in _VIAS):
            continue
        at = text(entry.get("at"))
        try:
            when = None if at is None else datetime.fromisoformat(at)
        except ValueError:
            when = None
        found.append(
            DecidedCard(
                id=held_id,
                source=text(entry.get("source")) or "orfeo",
                title=text(entry.get("title")) or held_id,
                detail=text(entry.get("detail")) or "",
                decision=decision,
                via=via,
                answer=text(entry.get("answer")),
                session=text(entry.get("session")),
                at=when,
            )
        )
    return tuple(found)


class Appeared:
    """When each card first appeared, by a monotonic clock: its buttons wake
    `APPEAR_GRACE` after."""

    def __init__(self) -> None:
        self._at: dict[str, float] = {}

    def saw(self, held_ids: Iterable[str], now: float) -> None:
        """The cards shown now: a new one starts its wait, a gone one is forgotten, so
        one held again waits again."""
        ids = set(held_ids)
        self._at = {held_id: self._at.get(held_id, now) for held_id in ids}

    def wait(self, held_id: str, now: float) -> float:
        """Seconds until the card's buttons wake; 0 once they have."""
        since = self._at.get(held_id)
        return APPEAR_GRACE if since is None else wake_in(since, now)


def wake_in(shown: float, now: float) -> float:
    """Seconds until the buttons of a card that showed at `shown` wake (D-210), in the
    bandeja and in the chat alike; 0 once they have."""
    return max(0.0, shown + APPEAR_GRACE - now)


def confirm_request(held_id: str, option: int | None = None) -> dict[str, Json]:
    """«Confirmo», «Permitir» or an option clicked, here or in the chat: always a click,
    always by the id `inbox` gave the item."""
    request: dict[str, Json] = {"cmd": "confirm", "held": held_id, "click": True}
    if option is not None:
        request["option"] = option
    return request


def cancel_request(held_id: str) -> dict[str, Json]:
    return {"cmd": "cancel", "held": held_id, "click": True}


def refusal(error: str, strings: Strings) -> str:
    """The daemon's refusal in the app's words: too soon and gone are expected."""
    match error:
        case "too soon":
            return strings.get("inbox.too_soon")
        case "nothing held with that id":
            return strings.get("inbox.gone")
        case _:
            return strings.get("inbox.refused", error=error)


class Inbox:
    """What is held and what was decided today, kept from `inbox` and its event; a
    press sent, then the list asked again. `tell` is called on each change."""

    def __init__(
        self, client: Asks, tell: Callable[[], None], clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._client: Asks = client
        self._tell: Callable[[], None] = tell
        self._clock: Callable[[], float] = clock
        self.cards: tuple[Card, ...] = ()
        self.decided: tuple[DecidedCard, ...] = ()
        self.error: str | None = None
        self.appeared: Appeared = Appeared()
        self._received: float = clock()

    @property
    def count(self) -> int:
        """The sidebar's badge: every item held."""
        return len(self.cards)

    def now(self) -> float:
        return self._clock()

    def left(self, card: Card) -> float | None:
        """Seconds left now, counted down from when the list came."""
        if card.seconds_left is None:
            return None
        return max(0.0, card.seconds_left - (self._clock() - self._received))

    async def refresh(self) -> None:
        answer = await self._client.ask({"cmd": "inbox"})
        if isinstance(answer, Failure):
            self._lost(answer.message)
        elif answer.get("ok") is not True:
            self._lost(text(answer.get("error")) or "the daemon refused the request")
        else:
            self._took(answer)

    def _took(self, answer: Answer) -> None:
        self.cards = cards_of(answer.get("items"))
        if "decided" in answer:
            self.decided = decided_of(answer.get("decided"))
        self.error = None
        self._received = self._clock()
        self.appeared.saw((card.id for card in self.cards), self._received)
        self._tell()

    def _lost(self, reason: str) -> None:
        self.cards, self.error = (), reason
        self.appeared.saw((), self._clock())
        self._tell()

    async def heard(self, item: StreamItem) -> None:
        match item:
            case Connected():
                await self.refresh()
            case Disconnected(reason=reason):
                self._lost(reason)
            case Event(name="inbox", body=body):
                self._took(body)
            case Event():
                pass

    async def confirm(self, card: Card, option: int | None = None) -> str | None:
        """Why the daemon refused, as it said it (`refusal` words it), or None once done."""
        return await self._press(confirm_request(card.id, option))

    async def cancel(self, card: Card) -> str | None:
        return await self._press(cancel_request(card.id))

    async def _press(self, request: dict[str, Json]) -> str | None:
        answer = await self._client.ask(request)
        if isinstance(answer, Failure):
            return answer.message
        await self.refresh()
        if answer.get("ok") is True:
            return None
        return text(answer.get("error")) or "the daemon refused the request"
