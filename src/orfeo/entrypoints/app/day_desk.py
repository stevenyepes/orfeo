"""What *Inicio*, *Tareas* and *Recordatorios* show and do, without a widget (D-214):
the daemon's state, what was said, the to-dos as a listing, the timers, what waits.
Every read and change is a socket request, every change to a to-do is the phrase the
daemon built for it, sent as a button's (D-148, D-201); the pages only draw this."""

import asyncio
import time
import weakref
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum

from orfeo.adapters.ipc.async_client import Connected, Disconnected, Event, StreamItem
from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.entrypoints.app.answers import Answer, checked, table, text
from orfeo.entrypoints.app.desk import Asker, Desk
from orfeo.entrypoints.app.home_model import Said, Waiting, said_of, waiting_of
from orfeo.entrypoints.app.reminders_model import Timers, timers_of
from orfeo.entrypoints.app.strings import Strings
from orfeo.entrypoints.app.todos_model import ToDoListing, listing_answer, listing_of

HISTORY_SHOWN = 8
PRESS_SECONDS = 3.0
"""How long after a press a failure the daemon publishes is the press's: its `say` is
shown, as the OSD's card shows it (D-201)."""

OUTCOMES = frozenset(
    {
        "ran",
        "handled",
        "failed",
        "refused",
        "answered",
        "confirmed",
        "cancelled",
        "undone",
        "no_match",
        "plan_done",
    }
)
TODO_INTENTS = frozenset(
    {
        "todo_add",
        "todo_done",
        "todo_later",
        "todo_stop",
        "later",
        "mail_later",
        "item_act",
        "focus_act",
        "undo",
    }
)
TIMER_INTENTS = frozenset({"timer_set", "remind", "timer_cancel", "undo"})
STATUS_EVENTS = frozenset({"wake_word", "profile", "audio", "voice", "sounds", "reloaded"})


class Read(StrEnum):
    """A part of the day's state a shown page asks for, and keeps asking for after the
    daemon comes back."""

    STATUS = "status"
    HISTORY = "history"
    TODOS = "todos"
    TIMERS = "timers"
    INBOX = "inbox"


HOME = (Read.STATUS, Read.HISTORY, Read.TODOS, Read.INBOX)


class DayChanged(StrEnum):
    STATUS = "status"
    HISTORY = "history"
    TODOS = "todos"
    TIMERS = "timers"
    INBOX = "inbox"
    UNDO = "undo"
    NOTICE = "notice"


type DayListener = Callable[[DayChanged], None]


@dataclass(frozen=True, slots=True)
class TypedUndo:
    """The to-do just typed, which «Deshacer» may take back until `until` (D-207)."""

    todo: int
    title: str
    until: float


class DayDesk:
    def __init__(self, client: Asker, strings: Strings, clock: Callable[[], float]) -> None:
        self.client: Asker = client
        self.strings: Strings = strings
        self.clock: Callable[[], float] = clock
        self.status: Answer | None = None
        self.status_error: str | None = None
        self.said: list[Said] = []
        self.said_error: str | None = None
        self.listing: ToDoListing | None = None
        self.listing_error: str | None = None
        self.stale: bool = False
        """Another listing replaced the one shown: a press asks for the to-dos again."""
        self.timers: Timers | None = None
        self.timers_error: str | None = None
        self.waiting: Waiting = Waiting(0, 0, None)
        self.undo: TypedUndo | None = None
        self.notice: str = ""
        self._wanted: set[Read] = set()
        self._pressed: float | None = None
        self._listeners: list[DayListener] = []

    @property
    def lang(self) -> str:
        return self.strings.lang.value

    def listen(self, listener: DayListener) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _tell(self, changed: DayChanged) -> None:
        for listener in list(self._listeners):
            listener(changed)

    def _say(self, notice: str) -> None:
        self.notice = notice
        self._tell(DayChanged.NOTICE)

    # --- reading -----------------------------------------------------------------

    async def want(self, reads: Iterable[Read]) -> None:
        """A page shown: what it needs, read now and again once the daemon is back."""
        wanted = set(reads)
        self._wanted |= wanted
        await self.refresh(wanted)

    async def refresh(self, reads: Iterable[Read]) -> None:
        readers = {
            Read.STATUS: self.refresh_status,
            Read.HISTORY: self.refresh_said,
            Read.TODOS: self.refresh_todos,
            Read.TIMERS: self.refresh_timers,
            Read.INBOX: self.refresh_inbox,
        }
        _ = await asyncio.gather(*(readers[read]() for read in sorted(set(reads))))

    async def refresh_status(self) -> None:
        answer = checked(await self.client.ask({"cmd": "status"}))
        if isinstance(answer, Failure):
            self.status, self.status_error = None, answer.message
        else:
            self.status, self.status_error = answer, None
        self._tell(DayChanged.STATUS)

    async def refresh_said(self) -> None:
        found = said_of(await self.client.ask({"cmd": "history", "limit": HISTORY_SHOWN}))
        if isinstance(found, Failure):
            self.said_error = found.message
        else:
            self.said, self.said_error = found, None
        self._tell(DayChanged.HISTORY)

    async def refresh_todos(self) -> None:
        """The to-dos as the daemon lists them (D-214); kept as its last listing unless
        the voice still has another open, which then comes back unkept."""
        found = listing_answer(await self.client.ask({"cmd": "todos", "lang": self.lang}))
        if isinstance(found, Failure):
            self.listing_error = found.message
        else:
            self.listing, self.listing_error, self.stale = found, None, False
        self._tell(DayChanged.TODOS)

    async def refresh_timers(self) -> None:
        found = timers_of(await self.client.ask({"cmd": "timers", "lang": self.lang}))
        if isinstance(found, Failure):
            self.timers_error = found.message
        else:
            self.timers, self.timers_error = found, None
        self._tell(DayChanged.TIMERS)

    async def refresh_inbox(self) -> None:
        answer = checked(await self.client.ask({"cmd": "inbox"}))
        if not isinstance(answer, Failure):
            self.waiting = waiting_of(answer.get("items"))
            self._tell(DayChanged.INBOX)

    # --- the to-dos --------------------------------------------------------------

    async def press(self, n: int, take: str) -> None:
        """The action whose phrase is `take` on the to-do numbered `n`, as a button's
        phrase naming the listing it came from (D-201). A listing the daemon did not
        keep, or one replaced since, is asked for again first; if its to-do `n` is no
        longer the same, nothing is sent and the page shows the to-dos as they are."""
        listing = self.listing
        if listing is None:
            return
        if not listing.kept or self.stale:
            before = listing.row(n)
            await self.refresh_todos()
            listing = self.listing
            if listing is None or not listing.kept:
                self._say(self.strings.get("todos.busy"))
                return
            now = listing.row(n)
            # Its phrase names the number: the same only while the same to-do has it.
            if before is None or now is None or now.label != before.label:
                self._say(self.strings.get("todos.changed"))
                return
        request: dict[str, Json] = {
            "cmd": "transcript",
            "text": take,
            "button": True,
            "listing": listing.id,
        }
        await self._send(request)

    async def _send(self, request: dict[str, Json]) -> Answer | None:
        """A button's phrase sent; a failure the daemon words arrives as its event."""
        self._pressed = self.clock()
        answer = await self.client.ask(request)
        if isinstance(answer, Failure):
            self._say(self.strings.get("error.daemon", error=answer.message))
            return None
        if answer.get("ok") is not True:
            error = text(answer.get("error")) or "?"
            self._say(self.strings.get("error.daemon", error=error))
            return None
        if answer.get("outcome") == "failed" and Read.TODOS in self._wanted:
            await self.refresh_todos()
        return answer

    async def add(self, title: str) -> str | None:
        """A to-do typed (D-201, D-205): kept as typed, a date at its end its due time.
        None once kept; else the daemon's reason, the field keeping the text."""
        request: dict[str, Json] = {"cmd": "todo_add", "title": title, "lang": self.lang}
        if self.listing is not None and self.listing.kept and not self.stale:
            request["listing"] = self.listing.id
        answer = checked(await self.client.ask(request))
        if isinstance(answer, Failure):
            return answer.message
        todo, seconds = answer.get("todo"), answer.get("undo_seconds")
        kept = text(answer.get("title")) or title
        if isinstance(todo, int) and isinstance(seconds, int):
            self.undo = TypedUndo(todo, kept, self.clock() + seconds)
            self._tell(DayChanged.UNDO)
        self._say(self.strings.get("todos.added", title=kept))
        await self.refresh_todos()
        return None

    def undoable(self) -> TypedUndo | None:
        undo = self.undo
        return undo if undo is not None and self.clock() < undo.until else None

    async def take_back(self) -> None:
        """«Deshacer»: the to-do just typed forgotten (D-207); the daemon decides."""
        undo, self.undo = self.undoable(), None
        self._tell(DayChanged.UNDO)
        if undo is None:
            return
        request: dict[str, Json] = {"cmd": "todo_undo", "todo": undo.todo}
        if self.listing is not None and self.listing.kept and not self.stale:
            request["listing"] = self.listing.id
        answer = checked(await self.client.ask(request))
        if isinstance(answer, Failure):
            self._say(self.strings.get("error.daemon", error=answer.message))
        else:
            self._say(self.strings.get("todos.undone", title=undo.title))
        await self.refresh_todos()

    async def typed(self, line: str) -> None:
        """A line the user typed, as the chat sends one (D-212): heard as words are.
        Used to put the picked to-do off to a date said in words."""
        await self._send({"cmd": "transcript", "text": line, "typed": True})

    async def pick_and_say(self, n: int, pick: str, line: str) -> None:
        """«Cambiar fecha»: the to-do picked by its button, so it is the focus item and
        its listing current (D-201), then what was typed, heard as words (D-212)."""
        await self.press(n, pick)
        await self.typed(line)

    # --- what was said, timers, talking -------------------------------------------

    async def repeat(self, at: str) -> None:
        """«Repetir» on an entry (D-146): risk checked anew; red is held for «confirmo»."""
        self._pressed = self.clock()
        answer = checked(await self.client.ask({"cmd": "repeat", "at": at}))
        if isinstance(answer, Failure):
            self._say(self.strings.get("error.daemon", error=answer.message))

    async def cancel_timers(self, phrase: str) -> None:
        """The daemon's own phrase that cancels the newest timer or every one."""
        await self._send({"cmd": "transcript", "text": phrase, "button": True})
        await self.refresh_timers()

    async def talk(self, *, down: bool) -> None:
        """«Hablar» held: a command press, as the push-to-talk key makes (D-051)."""
        request: dict[str, Json] = (
            {"cmd": "ptt_down", "mode": "command"} if down else {"cmd": "ptt_up"}
        )
        answer = checked(await self.client.ask(request))
        if isinstance(answer, Failure):
            self._say(self.strings.get("home.talk.failed", error=answer.message))

    # --- the event stream --------------------------------------------------------

    async def heard(self, item: StreamItem) -> None:
        match item:
            case Connected():
                await self.refresh(self._wanted)
            case Disconnected():
                pass
            case Event(name="listing"):
                self._listed(item.body.get("listing"))
            case Event(name="inbox"):
                self.waiting = waiting_of(item.body.get("items"))
                self._tell(DayChanged.INBOX)
            case Event(name="timer_fired"):
                await self._again(Read.TIMERS, Read.STATUS)
                if item.body.get("kind") == "todo":
                    await self._again(Read.TODOS)
            case Event(name=name) if name in OUTCOMES:
                await self._outcome(item.body)
            case Event(name=name) if name in STATUS_EVENTS:
                await self._again(Read.STATUS)
            case Event():
                pass

    async def _outcome(self, body: dict[str, object]) -> None:
        listing = body.get("listing")
        if listing is not None:
            self._listed(listing)
        panel = table(body.get("panel"))
        if panel.get("kind") == "list":
            self._listed(panel.get("listing"))
        pressed = self._pressed
        said = text(body.get("say"))
        if (
            body.get("event") in {"failed", "refused"}
            and said is not None
            and pressed is not None
            and self.clock() - pressed < PRESS_SECONDS
        ):
            self._say(said)
        intent = text(body.get("intent")) or ""
        await self._again(Read.HISTORY, Read.STATUS)
        if intent in TIMER_INTENTS:
            await self._again(Read.TIMERS)
        if intent in TODO_INTENTS and listing is None:
            await self._again(Read.TODOS)

    def _listed(self, body: object) -> None:
        """A listing the daemon sent: the to-dos as they are now, or another kind that
        replaced the to-dos as the last listing. A session numbers its listings in
        order (D-201), so one older than the listing held is an event that came after
        the `todos` answer that read a newer one: it is left out."""
        sent = table(body).get("id")
        held = self.listing
        if held is not None and isinstance(sent, int) and 0 < sent < held.id:
            return
        found = listing_of(body)
        if found is not None:
            self.listing, self.stale = found, False
            self._tell(DayChanged.TODOS)
        elif self.listing is not None and self.listing.kept and not self.stale:
            self.stale = True
            self._tell(DayChanged.TODOS)

    async def _again(self, *reads: Read) -> None:
        await self.refresh(read for read in reads if read in self._wanted)


_DAYS: weakref.WeakKeyDictionary[Desk, DayDesk] = weakref.WeakKeyDictionary()


def day_of(desk: Desk) -> DayDesk:
    """The one day desk of a window's desk, made the first time a page asks, and fed
    the window's event stream from then on."""
    found = _DAYS.get(desk)
    if found is None:
        found = DayDesk(desk.client, desk.strings, time.monotonic)
        desk.watch(found.heard)
        _DAYS[desk] = found
    return found
