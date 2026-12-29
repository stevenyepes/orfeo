"""The chat and the quick bar's conversation with the daemon, without a widget (D-215):
a typed line sent as the voice's words are, the buttons of a card sent as the phrases
the daemon gave for them, a red question confirmed by click by the id `inbox` gave it,
and, for each turn, who saw it and how far that is.

Nothing is decided here: a typed line is routed, risk-checked and recorded by the
daemon; the app shows what its events say."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from orfeo.adapters.ipc.async_client import Connected, Disconnected, Event, StreamItem
from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.entrypoints.app.answers import Answer, items, table, text, texts
from orfeo.entrypoints.app.chat_model import Choice, Question, Said, Thread, Turn, Via
from orfeo.entrypoints.app.desk import Desk
from orfeo.entrypoints.app.inbox_model import cancel_request, confirm_request, refusal
from orfeo.entrypoints.app.settings_model import DEFAULT_PROFILE, Draft, shown
from orfeo.entrypoints.app.strings import Lang, Strings

SEND_WITHIN = 180.0
"""A typed line may start a plan of several steps, each a model's turn."""
HISTORY_LIMIT = 200
LINK = "<url>"
QUESTION = "<question>"
GONE = "nothing held with that id"
"""The daemon's words for an item no longer held, which the app words as `inbox` does."""
HELD_KINDS: dict[type[Question | Choice], frozenset[str]] = {
    Question: frozenset({"confirm", "look"}),
    Choice: frozenset({"choice"}),
}
"""The kinds of Orfeo's own held item, in `inbox`, that each card answers."""


class Attach(StrEnum):
    """The data kinds a typed question may take along (D-210): a screenshot of the
    focused window, or the selected text. A file is not one."""

    SCREEN = "screen"
    SELECTION = "selection"


ATTACHED: dict[Attach, tuple[str, str, str]] = {
    Attach.SCREEN: ("ask_screen", "vision", "screenshot"),
    Attach.SELECTION: ("ask_selection", "agent", "clipboard"),
}
"""Each attachment's intent, the layer that sees it, and the privacy data kind that
caps that layer for it."""

ANSWERED_BY: dict[str, str] = {
    "ask_general": "agent",
    "ask_detail": "agent",
    "ask_more": "agent",
    "ask_selection": "agent",
    "ask_web": "agent",
    "ask_screen": "vision",
    "session_open": "session",
}
"""The layer each answering intent's answer comes from (D-070, D-111, D-127, D-169)."""


class Talked(StrEnum):
    THREAD = "thread"
    PRESENCE = "presence"
    READY = "ready"
    """The history and the cheat sheet were read."""
    DRAFT = "draft"
    """A line to put in the chat's field, unsent: the quick bar's Ctrl+Enter."""


type TalkListener = Callable[[Talked], None]


@dataclass(frozen=True, slots=True)
class Reach:
    """Who saw a turn, and how far that is: a model layer (its model when the settings
    name it), the search, a plugin, a voice session."""

    kind: str
    """`layer`, `search`, `plugin`, `session` or `look` (a plan's look)."""
    name: str
    trust: str | None
    model: str | None = None


@dataclass(frozen=True, slots=True)
class Ledgered:
    turn: Turn
    reaches: tuple[Reach, ...]


@dataclass(frozen=True, slots=True)
class Bound:
    """How far an attachment would go: the layer that would see it, its model and
    provider, its trust, and what the privacy policy caps that data at; `read` false
    while the settings are not read."""

    layer: str
    model: str | None
    provider: str | None
    trust: str | None
    cap: str
    read: bool = True

    @property
    def off(self) -> bool:
        return self.provider is None or self.trust is None


_TRUSTS = frozenset({"local", "lan", "cloud"})


def bound_text(bound: Bound, strings: Strings) -> str:
    """How far an attachment would go, said before it is sent (D-210)."""
    layer = strings.get(f"layer.{bound.layer}")
    if not bound.read:
        return strings.get("chat.attach.unread")
    if bound.off:
        return strings.get("chat.attach.off", layer=layer)
    trust = strings.get(f"trust.{bound.trust}") if bound.trust in _TRUSTS else bound.trust
    cap = strings.get(f"trust.{bound.cap}") if bound.cap in _TRUSTS else bound.cap
    return strings.get(
        "chat.attach.goes",
        layer=layer,
        model=bound.model or strings.get("chat.model.unknown"),
        provider=bound.provider,
        trust=trust,
        cap=cap,
    )


@dataclass(frozen=True, slots=True)
class Phrases:
    """The cheat sheet of one language: each intent's phrases, in `help`'s order."""

    by_intent: dict[str, tuple[str, ...]]

    def first(self, intent: str, *, holding: str | None = None) -> str | None:
        for phrase in self.by_intent.get(intent, ()):
            if holding is None and "<" not in phrase:
                return phrase
            if holding is not None and holding in phrase:
                return phrase
        return None

    def all(self) -> list[str]:
        return [phrase for phrases in self.by_intent.values() for phrase in phrases]


def phrases_of(answer: Answer | Failure) -> Phrases:
    if isinstance(answer, Failure) or answer.get("ok") is not True:
        return Phrases({})
    found: dict[str, tuple[str, ...]] = {}
    for intent in map(table, items(answer.get("intents"))):
        if (intent_id := text(intent.get("id"))) is not None:
            found[intent_id] = tuple(texts(intent.get("phrases")))
    return Phrases(found)


class Talk:
    def __init__(
        self,
        desk: Desk,
        *,
        clock: Callable[[], datetime] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.desk: Desk = desk
        self.strings: Strings = desk.strings
        self.thread: Thread = Thread()
        self.phrases: dict[str, Phrases] = {}
        self.history: list[object] = []
        self.connected: bool = False
        self.ready: bool = False
        self._clock: Callable[[], datetime] = clock or (lambda: datetime.now().astimezone())
        self._monotonic: Callable[[], float] = monotonic
        self._presence: set[str] = set()
        self._draft: str | None = None
        self._listeners: list[TalkListener] = []

    def listen(self, listener: TalkListener) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _tell(self, changed: Talked) -> None:
        for listener in list(self._listeners):
            listener(changed)

    def now(self) -> float:
        return self._monotonic()

    # --- whether the app counts as a feedback UI ---------------------------------

    @property
    def ui_wanted(self) -> bool:
        """`subscribe` with `ui:true` while the chat or the quick bar is on screen: the
        app then shows the answers, so the daemon's toasts would only repeat them
        (D-055); with neither shown, the toasts are the user's feedback again."""
        return bool(self._presence)

    def shown(self, who: str, *, visible: bool) -> None:
        before = self.ui_wanted
        if visible:
            self._presence.add(who)
        else:
            self._presence.discard(who)
        if self.ui_wanted != before:
            self._tell(Talked.PRESENCE)

    def offer_draft(self, line: str) -> None:
        """A line for the chat's field, not sent: the quick bar's «Abrir en el chat»."""
        self._draft = line
        self._tell(Talked.DRAFT)

    def take_draft(self) -> str | None:
        line, self._draft = self._draft, None
        return line

    # --- reading -----------------------------------------------------------------

    async def load(self) -> None:
        """The history (today's turns seed the thread, its texts the bar's recents) and
        the cheat sheet in both languages (the phrases buttons send)."""
        client = self.desk.client
        history = await client.ask({"cmd": "history", "limit": HISTORY_LIMIT})
        for lang in Lang:
            self.phrases[lang.value] = phrases_of(
                await client.ask({"cmd": "help", "lang": lang.value})
            )
        if not isinstance(history, Failure) and history.get("ok") is True:
            self.history = items(history.get("entries"))
            if not self.ready:
                self.thread.seed(self.history, self._clock().date())
        self.ready = True
        self._tell(Talked.READY)
        self._tell(Talked.THREAD)

    async def refresh_history(self) -> None:
        """The history again, for the quick bar's recent lines; the thread is kept."""
        history = await self.desk.client.ask({"cmd": "history", "limit": HISTORY_LIMIT})
        if not isinstance(history, Failure) and history.get("ok") is True:
            self.history = items(history.get("entries"))

    def phrases_in(self, lang: str | None) -> Phrases:
        """The cheat sheet in `lang`, else in the app's language, else none."""
        for key in (lang, self.strings.lang.value):
            found = self.phrases.get(key or "")
            if found is not None and found.by_intent:
                return found
        return Phrases({})

    async def heard(self, item: StreamItem) -> None:
        match item:
            case Connected():
                self.connected = True
                await self.load()
            case Disconnected():
                self.connected = False
                self._tell(Talked.THREAD)
            case Event(body=body):
                if self.thread.event(body, self._clock(), self.now()):
                    if body.get("event") in {"pending", "choice"}:
                        await self._find_held()
                    self._tell(Talked.THREAD)
                if body.get("event") == "inbox":
                    self._held_from(items(body.get("items")))

    async def _find_held(self) -> None:
        answer = await self.desk.client.ask({"cmd": "inbox"})
        if not isinstance(answer, Failure) and answer.get("ok") is True:
            self._held_from(items(answer.get("items")))

    def _held_from(self, held: list[object]) -> None:
        """The open question's or choice's id, from what `inbox` lists: Orfeo's own
        held item."""
        question = self.thread.asking()
        if question is None:
            return
        kinds = HELD_KINDS[type(question)]
        for raw in map(table, held):
            if raw.get("source") == "orfeo" and raw.get("kind") in kinds:
                found = text(raw.get("id"))
                if found is not None and found != question.held:
                    question.held = found
                    self._tell(Talked.THREAD)
                return

    # --- sending -----------------------------------------------------------------

    async def send(
        self,
        line: str,
        attach: Attach | None = None,
        *,
        made: Callable[[Turn], None] | None = None,
    ) -> str | None:
        """A typed line, as the voice's words are (D-212); with an attachment, as the
        phrase that asks its intent. None once sent, else why it was not; `made` is
        given the turn as soon as it shows."""
        said = line.strip()
        if attach is not None:
            composed = await self.compose(said, attach)
            if isinstance(composed, Failure):
                return composed.message
            said = composed
        if not said:
            return None
        turn = self.thread.expect(said, self._clock())
        if made is not None:
            made(turn)
        self._tell(Talked.THREAD)
        answer = await self.desk.client.ask(
            {"cmd": "transcript", "text": said, "typed": True}, within=SEND_WITHIN
        )
        error = _error_of(answer)
        if error is not None:
            self.thread.unsent(turn, error)
        elif not self.connected and not isinstance(answer, Failure):
            self.thread.answered(turn, answer, self._clock(), self.now())
        self._tell(Talked.THREAD)
        return error

    async def compose(self, said: str, attach: Attach) -> str | Failure:
        """The line that asks the attachment's intent: its cheat sheet phrase with the
        question in its slot, or its plain phrase with no question; checked with
        `match` to reach that intent, so nothing else is sent in its place."""
        intent = ATTACHED[attach][0]
        phrases = self.phrases_in(None)
        if not said:
            plain = phrases.first(intent)
            if plain is None:
                return Failure(self.strings.get("chat.attach.unknown"))
            return plain
        frame = phrases.first(intent, holding=QUESTION)
        if frame is None:
            return Failure(self.strings.get("chat.attach.unknown"))
        line = frame.replace(QUESTION, said)
        reading = await self.desk.client.ask(
            {"cmd": "match", "text": line, "lang": self.strings.lang.value}
        )
        if isinstance(reading, Failure) or reading.get("intent") != intent:
            return Failure(self.strings.get("chat.attach.missed", phrase=frame))
        return line

    async def say(self, phrase: str, listing: int | None = None) -> str | None:
        """A button's phrase (D-148): heard and recorded as words are, never a voice
        session's turn; with the listing it came from (D-201)."""
        if not phrase:
            return None
        self.thread.expect_button(phrase)
        request: dict[str, Json] = {"cmd": "transcript", "text": phrase, "button": True}
        if listing is not None:
            request["listing"] = listing
        return _error_of(await self.desk.client.ask(request, within=SEND_WITHIN))

    async def undo(self, lang: str | None) -> str | None:
        """«Deshacer»: `undo`'s phrase, as the DMS card sends it."""
        phrase = self.phrases_in(lang).first("undo")
        if phrase is None:
            return self.strings.get("chat.undo.unknown")
        return await self.say(phrase)

    async def open_source(self, url: str, lang: str | None) -> str | None:
        """A source, opened as "abre el enlace …" would: the daemon's `open_link`
        decides, http and https only (D-127, D-141)."""
        frame = self.phrases_in(lang).first("open_link", holding=LINK)
        link = url.strip()
        if frame is None or not link.startswith(("http://", "https://")) or " " in link:
            return self.strings.get("chat.link.refused")
        return await self.say(frame.replace(LINK, link))

    async def confirm(self, question: Question) -> str | None:
        """«Confirmo» by click (D-210, D-212): the daemon refuses one within 0.5 s of
        the hold, and the card stays with its refusal."""
        return await self._click(question, None)

    async def choose(self, choice: Choice, option: int) -> str | None:
        """An option of a choice by click (D-216): `confirm` with its number, heard as
        the number said; refused, as «Confirmo» is, the card stays with the refusal."""
        error = await self._click(choice, option)
        if error is None:
            choice.picked = option
        return error

    async def _click(self, question: Question | Choice, option: int | None) -> str | None:
        if question.held is None:
            await self._find_held()
        if question.held is None:
            question.error = refusal(GONE, self.strings)
            self._tell(Talked.THREAD)
            return question.error
        answer = await self.desk.client.ask(
            confirm_request(question.held, option), within=SEND_WITHIN
        )
        error = _error_of(answer)
        question.error = None if error is None else refusal(error, self.strings)
        self._tell(Talked.THREAD)
        return question.error

    async def cancel(self, question: Question | Choice) -> str | None:
        request: dict[str, Json] = (
            {"cmd": "cancel"} if question.held is None else cancel_request(question.held)
        )
        error = _error_of(await self.desk.client.ask(request))
        question.error = None if error is None else refusal(error, self.strings)
        self._tell(Talked.THREAD)
        return question.error

    # --- who saw what ------------------------------------------------------------

    def profile(self) -> str:
        return self.desk.profiles.active or DEFAULT_PROFILE

    def layer_model(self, layer: str) -> tuple[str | None, str | None, str | None]:
        """A layer's provider, model and the provider's trust in the profile in force,
        as the settings name them; Nones when the settings are not read or name none."""
        snapshot = self.desk.snapshot
        if snapshot is None:
            return None, None, None
        profile = self.profile()
        provider = shown(snapshot, Draft(), profile, layer, "provider").value
        model = shown(snapshot, Draft(), profile, layer, "model").value
        enabled = shown(snapshot, Draft(), profile, layer, "enabled").value
        name = provider if isinstance(provider, str) and enabled is not False else None
        found = snapshot.providers().get(name or "")
        return (
            name,
            model if isinstance(model, str) and name else None,
            found.trust if found is not None and found.trust else None,
        )

    def bound(self, attach: Attach) -> Bound:
        _, layer, kind = ATTACHED[attach]
        provider, model, trust = self.layer_model(layer)
        snapshot = self.desk.snapshot
        cap = None if snapshot is None else snapshot.value(f"privacy.max_trust.{kind}")
        cap = cap if isinstance(cap, str) else "local"
        return Bound(layer, model, provider, trust, cap, read=snapshot is not None)

    def plugin_of(self, intent: str) -> tuple[str, str | None] | None:
        for plugin in self.desk.plugins:
            if any(found.id == intent for found in plugin.intents):
                return plugin.name, plugin.reaches
        return None

    def answerer(self, said: Said) -> Reach | None:
        """Who answered: the layer of its intent (the model named when the trust it
        reached is that model's provider's), a plugin, or none for Orfeo itself."""
        if (plugin := self.plugin_of(said.intent)) is not None:
            return Reach("plugin", plugin[0], plugin[1])
        layer = ANSWERED_BY.get(said.intent)
        if layer is None:
            return None
        if layer == "session":
            return Reach("session", layer, None)
        _, model, trust = self.layer_model(layer)
        known = model if trust is not None and trust == said.trust else None
        return Reach("layer", layer, said.trust or trust, known)

    def reaches(self, turn: Turn) -> tuple[Reach, ...]:
        """Every layer, search, look, plugin or session a turn reached, each once; never
        any of its words."""
        found: list[Reach] = []

        def add(reach: Reach) -> None:
            if all((r.kind, r.name) != (reach.kind, reach.name) for r in found):
                found.append(reach)

        for thought in turn.thoughts:
            if thought.layer.startswith("look:"):
                add(Reach("look", thought.layer.removeprefix("look:"), thought.trust))
            elif thought.layer == "search":
                add(Reach("search", "search", thought.trust))
            elif thought.layer == "session":
                add(Reach("session", "session", None))
            else:
                _, model, _trust = self.layer_model(thought.layer)
                add(Reach("layer", thought.layer, thought.trust, model))
        if turn.routed:
            _, model, trust = self.layer_model("slot")
            add(Reach("layer", "slot", trust, model))
        for card in turn.cards:
            if isinstance(card, Said) and (who := self.answerer(card)) is not None:
                add(who)
        for intent in turn.intents:
            if (plugin := self.plugin_of(intent)) is not None:
                add(Reach("plugin", plugin[0], plugin[1]))
        return tuple(found)

    def ledger(self) -> tuple[list[Ledgered], int]:
        """What left this conversation, turn by turn, newest first, and how many turns
        reached nothing past this machine's templates."""
        reached: list[Ledgered] = []
        stayed = 0
        for turn in reversed(self.thread.turns):
            found = self.reaches(turn)
            if found:
                reached.append(Ledgered(turn, found))
            elif turn.via is not Via.SYSTEM:
                stayed += 1
        return reached, stayed


def _error_of(answer: Answer | Failure) -> str | None:
    if isinstance(answer, Failure):
        return answer.message
    if answer.get("ok") is not True:
        return text(answer.get("error")) or "the daemon refused the request"
    return None
