"""Fakes for the ports. Each answers only what it was set up with."""

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import pytest

from orfeo.application.chain import Link, ModelChain
from orfeo.application.ports import (
    Answer,
    ChatModel,
    ClipboardContents,
    Failure,
    Fill,
    Json,
    Press,
    Reply,
    Rewritten,
    SignInNeeded,
    Steps,
    Working,
    WrittenNote,
)
from orfeo.domain.answer import Exchange
from orfeo.domain.apps import App, Window
from orfeo.domain.audio import Span
from orfeo.domain.capture import Capture
from orfeo.domain.catalog import Choice, Match
from orfeo.domain.clipboard import Copied
from orfeo.domain.controls import Pressable
from orfeo.domain.dictation import Key
from orfeo.domain.feedback import Earcon
from orfeo.domain.history import HistoryEntry, Misroute, Pick
from orfeo.domain.items import Role
from orfeo.domain.language import Language
from orfeo.domain.mcp import Json as McpJson
from orfeo.domain.mcp import ToolResult, ToolSpec
from orfeo.domain.media import NowPlaying
from orfeo.domain.memory import Episode
from orfeo.domain.notes import Note, NotesFound
from orfeo.domain.offers import OffersMade, Taken
from orfeo.domain.outputs import Output
from orfeo.domain.pressing import ChoiceKind, KeptChoice
from orfeo.domain.providers import Trust
from orfeo.domain.repeats import Recurrence
from orfeo.domain.system import ProcessSample, SystemStatus
from orfeo.domain.timers import TimerBook
from orfeo.domain.todos import Status, ToDo, ToDoLink, listed
from orfeo.domain.voice import Sound

FIREFOX = App(desktop_id="firefox.desktop", name="Firefox")
KITTY = App(desktop_id="kitty.desktop", name="kitty")
NAUTILUS = App(desktop_id="org.gnome.Nautilus.desktop", name="Files", wm_class="nautilus")


class FixedApps:
    """A fixed set of apps, spoken by their lowercased name unless `phrases` says otherwise."""

    def __init__(self, *apps: App, phrases: Mapping[str, str] | None = None) -> None:
        self._apps: dict[str, App] = {app.desktop_id: app for app in apps}
        self._phrases: dict[str, str] = (
            dict(phrases)
            if phrases is not None
            else {app.name.lower(): app.desktop_id for app in apps}
        )

    def values(self) -> Mapping[str, str]:
        return self._phrases

    def app(self, desktop_id: str) -> App | None:
        return self._apps.get(desktop_id)


class FixedBrowser:
    """Always the same default browser, or none; `calls` counts how often it was asked."""

    def __init__(self, app: App | None) -> None:
        self._app: App | None = app
        self.calls: int = 0

    def browser(self) -> App | None:
        self.calls += 1
        return self._app


class FixedValues:
    """A value source with a fixed answer."""

    def __init__(self, values: Mapping[str, str]) -> None:
        self._values: Mapping[str, str] = values

    def values(self) -> Mapping[str, str]:
        return self._values


class SpelledNumbers:
    """A `NumberWords` that knows only the numbers it was given; any other is a test error."""

    def __init__(self, spellings: Mapping[int, Sequence[str]] | None = None) -> None:
        self._spellings: Mapping[int, Sequence[str]] = spellings or {}

    def spellings(self, value: int) -> frozenset[str]:
        if value not in self._spellings:
            pytest.fail(f"unexpected spellings({value})")
        return frozenset(self._spellings[value])


def open_windows(*classes: str) -> list[Window]:
    """One window per class, at addresses 0x1, 0x2, … in order."""
    return [Window(window_class=c, address=f"0x{i}") for i, c in enumerate(classes, start=1)]


class FixedWindows:
    """Always the same answer; `calls` counts how often it was asked."""

    def __init__(self, result: Sequence[Window] | Failure) -> None:
        self._result: Sequence[Window] | Failure = result
        self.calls: int = 0

    def windows(self) -> Sequence[Window] | Failure:
        self.calls += 1
        return self._result


class TurningWindows:
    """Each listing in turn, the last one staying; `calls` counts how often it was asked."""

    def __init__(self, *results: Sequence[Window] | Failure) -> None:
        self._results: list[Sequence[Window] | Failure] = list(results)
        self.calls: int = 0

    def windows(self) -> Sequence[Window] | Failure:
        self.calls += 1
        return self._results.pop(0) if len(self._results) > 1 else self._results[0]


class Time:
    """A clock only sleeping moves."""

    def __init__(self) -> None:
        self.now: float = 0.0

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def read(self) -> float:
        return self.now


class FixedPlayers:
    """Always the same media players; `calls` counts how often they were listed."""

    def __init__(self, result: list[NowPlaying] | Failure) -> None:
        self._result: list[NowPlaying] | Failure = result
        self.calls: int = 0

    def players(self) -> list[NowPlaying] | Failure:
        self.calls += 1
        return self._result


class FixedClipboard:
    """Always the same clipboard; `calls` counts how often it was read."""

    def __init__(self, result: Copied | Failure) -> None:
        self._result: Copied | Failure = result
        self.calls: int = 0

    def read(self) -> Copied | Failure:
        self.calls += 1
        return self._result


class NoClipboard:
    """For built-ins that must never read the clipboard."""

    def read(self) -> Copied | Failure:
        pytest.fail("unexpected read of the clipboard")


class NoPlayers:
    """For built-ins that must never list media players."""

    def players(self) -> list[NowPlaying] | Failure:
        pytest.fail("unexpected listing of media players")


class FixedOutputs:
    """Always the same audio outputs; `calls` counts how often they were listed."""

    def __init__(self, result: list[Output] | Failure) -> None:
        self._result: list[Output] | Failure = result
        self.calls: int = 0

    def outputs(self) -> list[Output] | Failure:
        self.calls += 1
        return self._result


class NoOutputs:
    """For built-ins that must never list audio outputs."""

    def outputs(self) -> list[Output] | Failure:
        pytest.fail("unexpected listing of audio outputs")


class NoWindows:
    """For cases that must decide without listing windows."""

    def windows(self) -> Sequence[Window] | Failure:
        pytest.fail("unexpected window listing")


class FixedSystem:
    """Always the same machine status; `calls` counts how often it was read."""

    def __init__(self, result: SystemStatus | Failure) -> None:
        self._result: SystemStatus | Failure = result
        self.calls: int = 0

    def status(self) -> SystemStatus | Failure:
        self.calls += 1
        return self._result


class FixedProcesses:
    """Always the same process sample; `calls` counts how often it was taken."""

    def __init__(self, result: ProcessSample | Failure) -> None:
        self._result: ProcessSample | Failure = result
        self.calls: int = 0

    def sample(self) -> ProcessSample | Failure:
        self.calls += 1
        return self._result


class NoSystem:
    """For built-ins that must never read the machine's status or its processes."""

    def status(self) -> SystemStatus | Failure:
        pytest.fail("unexpected reading of the system status")

    def sample(self) -> ProcessSample | Failure:
        pytest.fail("unexpected sample of the processes")


class ScriptedHandler:
    """Resolves to the given results in order; any other call fails the test."""

    def __init__(self, *results: tuple[str, ...] | Steps | Reply | Press | Fill | Failure) -> None:
        self._results: list[tuple[str, ...] | Steps | Reply | Press | Fill | Failure] = list(
            results
        )
        self.calls: list[Match] = []

    def resolve(self, match: Match) -> tuple[str, ...] | Steps | Reply | Press | Fill | Failure:
        if not self._results:
            pytest.fail(f"unexpected resolve of {match.intent.id}")
        self.calls.append(match)
        return self._results.pop(0)


class ScriptedRunner:
    """Answers only the calls it was given results for; any other call fails the test."""

    def __init__(self, *results: Failure | None) -> None:
        self._results: list[Failure | None] = list(results)
        self.calls: list[tuple[str, ...]] = []

    def run(self, argv: Sequence[str]) -> Failure | None:
        if not self._results:
            pytest.fail(f"unexpected run of {list(argv)}")
        self.calls.append(tuple(argv))
        return self._results.pop(0)


class ScriptedNotifier:
    """Answers only the toasts it was given results for; any other call fails the test."""

    def __init__(self, *results: Failure | None) -> None:
        self._results: list[Failure | None] = list(results)
        self.calls: list[tuple[str, str]] = []

    def notify(self, summary: str, body: str) -> Failure | None:
        if not self._results:
            pytest.fail(f"unexpected toast {summary!r}: {body!r}")
        self.calls.append((summary, body))
        return self._results.pop(0)


class TableMatcher:
    """Matches exactly the texts it was given; anything else is no match."""

    def __init__(self, table: Mapping[str, Match | Choice]) -> None:
        self._table: Mapping[str, Match | Choice] = table

    def match(self, text: str) -> Match | Choice | None:
        return self._table.get(text)


class MemoryHistory:
    """An in-memory log seeded oldest first; `append_error` / `read_error` make it fail."""

    def __init__(
        self,
        *seed: HistoryEntry,
        append_error: OSError | None = None,
        read_error: OSError | None = None,
    ) -> None:
        self.entries: list[HistoryEntry] = list(seed)
        self._append_error: OSError | None = append_error
        self._read_error: OSError | None = read_error

    def append(self, entry: HistoryEntry) -> None:
        if self._append_error is not None:
            raise self._append_error
        self.entries.append(entry)

    def recent(self, limit: int) -> list[HistoryEntry]:
        if self._read_error is not None:
            raise self._read_error
        return self.entries[::-1][:limit]


class RecordingMisroutes:
    """Keeps every label; `error` makes the write fail."""

    def __init__(self, error: OSError | None = None) -> None:
        self.labels: list[Misroute] = []
        self._error: OSError | None = error

    def append(self, misroute: Misroute) -> None:
        if self._error is not None:
            raise self._error
        self.labels.append(misroute)


class NoMisroutes:
    """For cases that must not write a label."""

    def append(self, misroute: Misroute) -> None:
        pytest.fail(f"unexpected misroute label for {misroute.entry.text!r}")


class RecordingPicks:
    """Keeps every pick; `error` makes the write fail."""

    def __init__(self, error: OSError | None = None) -> None:
        self.picks: list[Pick] = []
        self._error: OSError | None = error

    def append(self, pick: Pick) -> None:
        if self._error is not None:
            raise self._error
        self.picks.append(pick)


class NoPicks:
    """For cases that must not write a pick."""

    def append(self, pick: Pick) -> None:
        pytest.fail(f"unexpected pick label for {pick.chosen.text!r}")


class FakeOfferLog:
    """Keeps the offers made only with `offers`, those taken only with `takes`, and
    counts only when given `counts`; any other call fails the test. `error` makes a
    write fail."""

    def __init__(
        self,
        *,
        offers: bool = False,
        takes: bool = False,
        counts: Mapping[tuple[str, Role], int] | None = None,
        error: OSError | None = None,
    ) -> None:
        self.made: list[OffersMade] = []
        self.took: list[Taken] = []
        self._offers: bool = offers
        self._takes: bool = takes
        self._counts: Mapping[tuple[str, Role], int] | None = counts
        self._error: OSError | None = error

    def offered(self, record: OffersMade) -> None:
        if not self._offers:
            pytest.fail(f"unexpected offers logged for {record.listing}")
        if self._error is not None:
            raise self._error
        self.made.append(record)

    def taken(self, record: Taken) -> None:
        if not self._takes:
            pytest.fail(f"unexpected offer {record.offer} logged as taken")
        if self._error is not None:
            raise self._error
        self.took.append(record)

    def counts(self) -> Mapping[tuple[str, Role], int]:
        if self._counts is None:
            pytest.fail("unexpected read of the offers taken")
        return self._counts


START = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


class SteppingClock:
    """Starts at `START` and moves one second per reading, so entries are ordered."""

    def __init__(self) -> None:
        self._next: datetime = START

    def now(self) -> datetime:
        now, self._next = self._next, self._next + timedelta(seconds=1)
        return now


class ManualClock:
    """Starts at `START` and stands still until `advance` moves it."""

    def __init__(self) -> None:
        self.at: datetime = START

    def now(self) -> datetime:
        return self.at

    def advance(self, seconds: float) -> None:
        self.at += timedelta(seconds=seconds)


class ScriptedClock:
    """Tells the given times in order; one reading more than scripted fails the test."""

    def __init__(self, *times: datetime) -> None:
        self._times: list[datetime] = list(times)

    def now(self) -> datetime:
        if not self._times:
            pytest.fail("unexpected reading of the clock")
        return self._times.pop(0)


class ManualAlarm:
    def __init__(self, delay: timedelta, callback: Callable[[], None]) -> None:
        self.delay: timedelta = delay
        self.callback: Callable[[], None] = callback
        self.cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True


class ManualScheduler:
    """Keeps every alarm armed; nothing rings until `ring` says so, and never twice."""

    def __init__(self) -> None:
        self.alarms: list[ManualAlarm] = []

    def later(self, delay: timedelta, callback: Callable[[], None]) -> ManualAlarm:
        alarm = ManualAlarm(delay, callback)
        self.alarms.append(alarm)
        return alarm

    def ring(self, index: int = -1) -> None:
        alarm = self.alarms[index]
        if alarm.cancelled:
            pytest.fail("a cancelled alarm rang")
        alarm.cancelled = True
        alarm.callback()


class ScriptedTimerStore:
    """Loads what it was given, at most once; answers only the saves it was given
    results for, and keeps each book saved. Any other call fails the test."""

    def __init__(self, loaded: TimerBook | Failure | None = None, *saves: Failure | None) -> None:
        self._loaded: TimerBook | Failure | None = loaded
        self._saves: list[Failure | None] = list(saves)
        self.saved: list[TimerBook] = []

    def load(self) -> TimerBook | Failure:
        if self._loaded is None:
            pytest.fail("unexpected load of the timers")
        loaded, self._loaded = self._loaded, None
        return loaded

    def save(self, book: TimerBook) -> Failure | None:
        if not self._saves:
            pytest.fail(f"unexpected save of timers {[t.id for t in book.timers]}")
        self.saved.append(book)
        return self._saves.pop(0)


class ScriptedMemory:
    """Keeps an episode for each result it was given, in order, handing that result
    back; an episode more than scripted fails the test. So does any call about the
    user's choices unless `choices` says which are kept; then they are kept as the SQLite
    store does. `failing` names the methods about them that fail, each with why."""

    def __init__(
        self,
        *keeps: Failure | None,
        choices: Sequence[KeptChoice] | None = None,
        failing: Mapping[str, Failure] | None = None,
    ) -> None:
        self._keeps: list[Failure | None] = list(keeps)
        self.episodes: list[Episode] = []
        self._expects_choices: bool = choices is not None
        self.kept: dict[tuple[str, ChoiceKind], KeptChoice] = {
            (each.host, each.kind): each for each in choices or ()
        }
        self._failing: Mapping[str, Failure] = failing or {}

    def keep(self, episode: Episode) -> Failure | None:
        if not self._keeps:
            pytest.fail(f"unexpected episode kept of {episode.request!r} ({episode.end})")
        self.episodes.append(episode)
        return self._keeps.pop(0)

    def choice(self, host: str, kind: ChoiceKind) -> KeptChoice | Failure | None:
        return self._asked("choice") or self.kept.get((host, kind))

    def remember(self, choice: KeptChoice) -> Failure | None:
        if (failure := self._asked("remember")) is None:
            self.kept[choice.host, choice.kind] = choice
        return failure

    def choices(self) -> tuple[KeptChoice, ...] | Failure:
        return self._asked("choices") or tuple(self.kept.values())

    def forget(self, choice: KeptChoice) -> Failure | None:
        if (failure := self._asked("forget")) is None:
            _ = self.kept.pop((choice.host, choice.kind), None)
        return failure

    def _asked(self, method: str) -> Failure | None:
        if not self._expects_choices:
            pytest.fail(f"unexpected call of {method}")
        return self._failing.get(method)


class MemoryToDoStore:
    """A `ToDoStore` in memory, behaving as the SQLite one does. Answers only the
    methods it was told to expect, any number of times, and fails the test on any
    other; `fail` makes the next call of a method hand back a `Failure`. `todos` may
    be changed by a test, as another process writing the store would."""

    def __init__(self, *expected: str, todos: Sequence[ToDo] = ()) -> None:
        self._expected: frozenset[str] = frozenset(expected)
        self.todos: dict[int, ToDo] = {todo.id: todo for todo in todos}
        self._last_id: int = max(self.todos, default=0)
        self._postponed: dict[int, list[tuple[datetime | None, bool]]] = {}
        self._advanced: dict[int, list[tuple[datetime | None, bool]]] = {}
        self._failures: dict[str, list[Failure]] = {}
        self.calls: list[str] = []

    def fail(self, method: str, failure: Failure) -> None:
        self._failures.setdefault(method, []).append(failure)

    def add(
        self,
        title: str,
        language: Language,
        created: datetime,
        due: datetime | None = None,
        link: ToDoLink | None = None,
        *,
        repeat: Recurrence | None = None,
    ) -> ToDo | Failure:
        if (failure := self._call("add")) is not None:
            return failure
        self._last_id += 1
        todo = ToDo(self._last_id, title, created, language, due, link=link, repeat=repeat)
        self.todos[todo.id] = todo
        return todo

    def done(self, todo_id: int, at: datetime) -> ToDo | Failure | None:
        if (failure := self._call("done")) is not None:
            return failure
        todo = self.todos.get(todo_id)
        if todo is None or not todo.open:
            return None
        return self._put(replace(todo, status=Status.DONE, done_at=at))

    def reopen(self, todo_id: int) -> ToDo | Failure | None:
        if (failure := self._call("reopen")) is not None:
            return failure
        todo = self.todos.get(todo_id)
        if todo is None or todo.open:
            return None
        return self._put(replace(todo, status=Status.OPEN, done_at=None, stopped=False))

    def advance(self, todo_id: int, due: datetime, at: datetime) -> ToDo | Failure | None:
        del at
        if (failure := self._call("advance")) is not None:
            return failure
        todo = self.todos.get(todo_id)
        if todo is None or not todo.open or todo.repeat is None:
            return None
        self._advanced.setdefault(todo_id, []).append((todo.due, todo.rung))
        return self._put(replace(todo, due=due, rung=False))

    def unadvance(self, todo_id: int) -> ToDo | Failure | None:
        if (failure := self._call("unadvance")) is not None:
            return failure
        todo = self.todos.get(todo_id)
        before = self._advanced.get(todo_id)
        if todo is None or not todo.open or not before:
            return None
        due, rung = before.pop()
        return self._put(replace(todo, due=due, rung=rung))

    def stop(self, todo_id: int, at: datetime) -> ToDo | Failure | None:
        if (failure := self._call("stop")) is not None:
            return failure
        todo = self.todos.get(todo_id)
        if todo is None or not todo.open or todo.repeat is None:
            return None
        return self._put(replace(todo, status=Status.DONE, done_at=at, stopped=True))

    def repeating(self) -> tuple[ToDo, ...] | Failure:
        if (failure := self._call("repeating")) is not None:
            return failure
        return tuple(
            sorted(
                (t for t in self.todos.values() if t.open and t.rung and t.repeat is not None),
                key=lambda t: (t.due, t.id),
            )
        )

    def roll(
        self, todo_id: int, since: datetime, due: datetime, at: datetime
    ) -> ToDo | Failure | None:
        del at
        if (failure := self._call("roll")) is not None:
            return failure
        todo = self.todos.get(todo_id)
        if todo is None or not todo.open or todo.repeat is None or todo.due != since:
            return None
        return self._put(replace(todo, due=due, rung=True))

    def postpone(self, todo_id: int, due: datetime, at: datetime) -> ToDo | Failure | None:
        del at
        if (failure := self._call("postpone")) is not None:
            return failure
        todo = self.todos.get(todo_id)
        if todo is None or not todo.open:
            return None
        self._postponed.setdefault(todo_id, []).append((todo.due, todo.rung))
        return self._put(replace(todo, due=due, rung=False, postponed=todo.postponed + 1))

    def unpostpone(self, todo_id: int) -> ToDo | Failure | None:
        if (failure := self._call("unpostpone")) is not None:
            return failure
        todo = self.todos.get(todo_id)
        before = self._postponed.get(todo_id)
        if todo is None or not todo.open or not before:
            return None
        due, rung = before.pop()
        return self._put(replace(todo, due=due, rung=rung, postponed=todo.postponed - 1))

    def remove(self, todo_id: int) -> bool | Failure:
        if (failure := self._call("remove")) is not None:
            return failure
        _ = self._postponed.pop(todo_id, None)
        return self.todos.pop(todo_id, None) is not None

    def get(self, todo_id: int) -> ToDo | Failure | None:
        if (failure := self._call("get")) is not None:
            return failure
        return self.todos.get(todo_id)

    def pending(self) -> tuple[ToDo, ...] | Failure:
        if (failure := self._call("pending")) is not None:
            return failure
        return tuple(listed(t for t in self.todos.values() if t.open))

    def next_due(self) -> ToDo | Failure | None:
        if (failure := self._call("next_due")) is not None:
            return failure
        waiting = [t for t in self.todos.values() if t.open and t.due is not None and not t.rung]
        return min(waiting, key=lambda t: (t.due, t.id), default=None)

    def mark_rung(self, todo_id: int) -> bool | Failure:
        if (failure := self._call("mark_rung")) is not None:
            return failure
        todo = self.todos.get(todo_id)
        if todo is None or not todo.open or todo.rung or todo.due is None:
            return False
        _ = self._put(replace(todo, rung=True))
        return True

    def _put(self, todo: ToDo) -> ToDo:
        self.todos[todo.id] = todo
        return todo

    def _call(self, method: str) -> Failure | None:
        if method not in self._expected:
            pytest.fail(f"unexpected {method} on the to-do store")
        self.calls.append(method)
        failures = self._failures.get(method)
        return failures.pop(0) if failures else None


class ScriptedNoteStore:
    """A `NoteStore` that answers each call with the next result it was given for that
    method, keeping the notes written, the notes removed and the queries searched for;
    a call it has no result left for fails the test."""

    def __init__(
        self,
        *,
        writes: Sequence[WrittenNote | Failure] = (),
        removes: Sequence[Failure | None] = (),
        searches: Sequence[NotesFound | Failure] = (),
    ) -> None:
        self._writes: list[WrittenNote | Failure] = list(writes)
        self._removes: list[Failure | None] = list(removes)
        self._searches: list[NotesFound | Failure] = list(searches)
        self.written: list[Note] = []
        self.removed: list[WrittenNote] = []
        self.searched: list[tuple[str, int]] = []

    def write(self, note: Note) -> WrittenNote | Failure:
        if not self._writes:
            pytest.fail("unexpected note written")
        self.written.append(note)
        return self._writes.pop(0)

    def remove(self, written: WrittenNote) -> Failure | None:
        if not self._removes:
            pytest.fail(f"unexpected removal of {written.path}")
        self.removed.append(written)
        return self._removes.pop(0)

    def search(self, query: str, limit: int) -> NotesFound | Failure:
        if not self._searches:
            pytest.fail(f"unexpected search for {query!r}")
        self.searched.append((query, limit))
        return self._searches.pop(0)


# --- speech ----------------------------------------------------------------------------


def word(value: int, seconds: float = 0.2) -> bytes:
    """A stand-in for spoken audio: `seconds` of one non-zero sample, `value` 1-255.
    Silence is zero samples, so `LoudDetector` finds it and `ScriptedTranscriber` knows it."""
    assert 0 < value < 256
    return bytes((value, value)) * round(seconds * 16_000)


def silence(seconds: float) -> bytes:
    return bytes(round(seconds * 16_000) * 2)


class PushUsers:
    """The microphone's users, as the test says they change with `push`; `failure`
    makes `start` fail. A second `start` without a `stop` fails the test."""

    def __init__(self, failure: Failure | None = None) -> None:
        self._failure: Failure | None = failure
        self._sink: Callable[[tuple[Capture, ...]], None] | None = None
        self.stopped: bool = False

    def start(self, sink: Callable[[tuple[Capture, ...]], None]) -> Failure | None:
        assert self._sink is None, "already watching"
        if self._failure is None:
            self._sink = sink
        return self._failure

    @property
    def watching(self) -> bool:
        """The daemon starts the watch in a worker thread after audio is ready, so a
        test that pushes must wait for this first."""
        return self._sink is not None

    def stop(self) -> None:
        self.stopped = True
        self._sink = None

    def push(self, *captures: Capture) -> None:
        assert self._sink is not None, "the microphone's users were not watched"
        self._sink(captures)


class PushSource:
    """A microphone the test speaks into with `push`; `failure` makes `start` fail."""

    def __init__(self, failure: Failure | None = None) -> None:
        self._failure: Failure | None = failure
        self._sink: Callable[[bytes], None] | None = None
        self.stopped: bool = False
        self.starts: int = 0
        self.unplugged: bool = False
        """`start` works and the capture ends at once, as pw-record does with no source."""

    @property
    def running(self) -> bool:
        return self._sink is not None

    def start(self, sink: Callable[[bytes], None]) -> Failure | None:
        self.starts += 1
        if self._failure is None and not self.unplugged:
            self._sink = sink
        return self._failure

    def stop(self) -> None:
        self.stopped = True
        self._sink = None

    def die(self, then: Failure | None = None) -> None:
        """Stop capturing on its own, as pw-record does when PipeWire goes away; `then`
        makes the next `start` fail."""
        self._sink, self._failure = None, then

    def push(self, pcm: bytes) -> None:
        assert self._sink is not None, "the microphone was not started"
        self._sink(pcm)


class LoudDetector:
    """VAD that finds every run of non-zero samples; `calls` keeps each clip it saw."""

    def __init__(self) -> None:
        self.calls: list[bytes] = []

    def speech(self, pcm: bytes) -> Sequence[Span]:
        self.calls.append(pcm)
        samples = [pcm[i : i + 2] != b"\0\0" for i in range(0, len(pcm) - 1, 2)]
        spans: list[Span] = []
        start: int | None = None
        for index, loud in enumerate([*samples, False]):
            if loud and start is None:
                start = index
            elif not loud and start is not None:
                spans.append(Span(start, index))
                start = None
        return spans


class ScriptedTranscriber:
    """Knows the clips in `table`, keyed on their audio without the silence around it.

    Silence alone is a warm-up and is counted; any other clip fails the test.
    """

    def __init__(self, table: Mapping[bytes, str | Failure]) -> None:
        self._table: Mapping[bytes, str | Failure] = table
        self.heard: list[bytes] = []
        self.warm_ups: int = 0

    def transcribe(self, pcm: bytes) -> str | Failure:
        key = pcm.strip(b"\0")
        if not key:
            self.warm_ups += 1
            return ""
        if key not in self._table:
            pytest.fail(f"unexpected clip of {len(pcm)} bytes")
        self.heard.append(pcm)
        return self._table[key]


@dataclass(frozen=True, slots=True)
class Shifted:
    """A key pressed with Shift held."""

    key: Key
    times: int = 1


@dataclass(frozen=True, slots=True)
class Exact:
    """A key pressed `exact`: as named, whatever the window (D-104)."""

    key: Key
    times: int = 1


type Keystroke = str | tuple[Key, int] | Shifted | Exact


class ScriptedTyper:
    """Answers only the keystrokes it was given results for; anything else fails the test."""

    def __init__(self, *results: Failure | None) -> None:
        self._results: list[Failure | None] = list(results)
        self.calls: list[Keystroke] = []

    def type(self, text: str) -> Failure | None:
        return self._answer(text)

    def press(
        self, key: Key, times: int = 1, *, shift: bool = False, exact: bool = False
    ) -> Failure | None:
        if exact:
            assert not shift
            return self._answer(Exact(key, times))
        return self._answer(Shifted(key, times) if shift else (key, times))

    def _answer(self, call: Keystroke) -> Failure | None:
        if not self._results:
            pytest.fail(f"unexpected keystrokes {call!r}")
        self.calls.append(call)
        return self._results.pop(0)


class ScriptedClipboard:
    """Answers only the copies it was given results for; anything else fails the test."""

    def __init__(self, *results: Failure | None) -> None:
        self._results: list[Failure | None] = list(results)
        self.calls: list[str] = []

    def copy(self, text: str) -> Failure | None:
        if not self._results:
            pytest.fail(f"unexpected copy of {text!r}")
        self.calls.append(text)
        return self._results.pop(0)


class ScriptedClipboardStore:
    """A `ClipboardStore` whose saves find each scripted contents in turn and whose
    restores and clears give each scripted result in turn; a call with nothing scripted
    fails the test. `calls` keeps them in order, a restore with what it put back."""

    def __init__(
        self,
        *saves: ClipboardContents | Failure | None,
        puts: tuple[Failure | None, ...] = (),
    ) -> None:
        self._saves: list[ClipboardContents | Failure | None] = list(saves)
        self._puts: list[Failure | None] = list(puts)
        self.calls: list[tuple[str, ...] | tuple[str, ClipboardContents]] = []

    def save(self) -> ClipboardContents | Failure | None:
        if not self._saves:
            pytest.fail("unexpected save of the clipboard")
        self.calls.append(("save",))
        return self._saves.pop(0)

    def restore(self, contents: ClipboardContents) -> Failure | None:
        self.calls.append(("restore", contents))
        return self._put()

    def clear(self) -> Failure | None:
        self.calls.append(("clear",))
        return self._put()

    def _put(self) -> Failure | None:
        if not self._puts:
            pytest.fail(f"unexpected {self.calls[-1][0]} of the clipboard")
        return self._puts.pop(0)


class RecordingPlayer:
    """Remembers which earcons it was asked to play; plays nothing."""

    def __init__(self) -> None:
        self.played: list[Earcon] = []

    def play(self, earcon: Earcon) -> None:
        self.played.append(earcon)


class TriggerDetector:
    """A wake word detector that scores each chunk 1.0 if it holds a sample of value
    `trigger`, else 0.0, once per frame in `frames`. Feeding it before a `reset` fails
    the test: a listener must reset it whenever it starts listening again."""

    def __init__(self, trigger: int = 201, frames: int = 1) -> None:
        self._trigger: bytes = bytes((trigger, trigger))
        self._frames: int = frames
        self.fed: list[bytes] = []
        self.resets: int = 0

    def feed(self, pcm: bytes) -> Sequence[float]:
        if not self.resets:
            pytest.fail("fed before a reset")
        self.fed.append(pcm)
        return [1.0 if self._trigger in pcm else 0.0] * self._frames

    def reset(self) -> None:
        self.resets += 1


type Call = tuple[str, str, Mapping[str, Json]]


class ScriptedChat:
    """Answers each call with the next scripted answer; one call too many fails the test,
    as does free text asked of it where JSON was scripted. `timeouts` keeps the time each
    call was given."""

    def __init__(self, *answers: Json | Failure, warm: Failure | None = None) -> None:
        self._answers: list[Json | Failure] = list(answers)
        self._warm: Failure | None = warm
        self.calls: list[Call] = []
        self.timeouts: list[float] = []
        self.writes: list[tuple[str, str, float]] = []
        self.images: list[bytes] = []
        self.warmed: int = 0

    def complete(
        self, system: str, text: str, schema: Mapping[str, Json], *, timeout: float
    ) -> Json | Failure:
        self.calls.append((system, text, schema))
        self.timeouts.append(timeout)
        if not self._answers:
            pytest.fail(f"unexpected model call for {text!r}")
        return self._answers.pop(0)

    def see(self, system: str, text: str, image: bytes, *, timeout: float) -> str | Failure:
        """`write`, keeping the image in `images`."""
        self.images.append(image)
        return self.write(system, text, timeout=timeout)

    def write(self, system: str, text: str, *, timeout: float) -> str | Failure:
        self.writes.append((system, text, timeout))
        if not self._answers:
            pytest.fail(f"unexpected model call for {text!r}")
        answer = self._answers.pop(0)
        if not isinstance(answer, str | Failure):
            pytest.fail(f"free text asked for {text!r}, but JSON was scripted: {answer!r}")
        return answer

    def warm_up(self) -> Failure | None:
        self.warmed += 1
        return self._warm


def chain_of(
    *chats: ChatModel | Failure,
    trusts: Sequence[Trust] = (),
    budget: float = 3.0,
    clock: Callable[[], float] | None = None,
    log: Callable[[str], None] | None = None,
) -> ModelChain:
    """A chain over `chats` in order, named `p0:m0`, `p1:m1`…, each `local` unless
    `trusts` says otherwise; a `Failure` is an entry that cannot be built."""
    trust = [*trusts, *[Trust.LOCAL] * (len(chats) - len(trusts))]
    links = [(Link(f"p{i}", f"m{i}", trust[i]), _built(chat)) for i, chat in enumerate(chats)]
    return ModelChain(
        links,
        budget=budget,
        clock=ManualSeconds() if clock is None else clock,
        log=(lambda _: None) if log is None else log,
    )


def _built(chat: ChatModel | Failure) -> Callable[[], ChatModel | Failure]:
    return lambda: chat


class ManualSeconds:
    """A monotonic clock that moves only when told: `advance`, or `step` on every read."""

    def __init__(self, step: float = 0.0) -> None:
        self.now: float = 0.0
        self.step: float = step

    def __call__(self) -> float:
        now = self.now
        self.now += self.step
        return now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class ScriptedAnswers:
    """A `QuestionAnswerer` that gives each scripted answer in turn, short ones from
    `answers` and long ones from `explanations`; a question too many fails the test."""

    def __init__(
        self,
        *answers: str | Answer | Failure,
        explanations: Sequence[str | Answer | Failure] = (),
        abouts: Sequence[str | Answer | Failure] = (),
    ) -> None:
        self._answers: list[str | Answer | Failure] = list(answers)
        self._explanations: list[str | Answer | Failure] = list(explanations)
        self._abouts: list[str | Answer | Failure] = list(abouts)
        self.calls: list[tuple[str, Language]] = []
        self.explained: list[tuple[str, Language, Exchange | None]] = []
        self.asked_about: list[tuple[str, Language]] = []

    def answer(self, question: str, language: Language) -> Answer | Failure:
        self.calls.append((question, language))
        if not self._answers:
            pytest.fail(f"unexpected question {question!r}")
        answer = self._answers.pop(0)
        return Answer(answer, Trust.LOCAL) if isinstance(answer, str) else answer

    def explain(
        self, question: str, language: Language, earlier: Exchange | None = None
    ) -> Answer | Failure:
        self.explained.append((question, language, earlier))
        if not self._explanations:
            pytest.fail(f"unexpected long question {question!r}")
        answer = self._explanations.pop(0)
        return Answer(answer, Trust.LOCAL) if isinstance(answer, str) else answer

    def about(self, question: str, language: Language) -> Answer | Failure:
        self.asked_about.append((question, language))
        if not self._abouts:
            pytest.fail(f"unexpected question about the selection {question!r}")
        answer = self._abouts.pop(0)
        return Answer(answer, Trust.LOCAL) if isinstance(answer, str) else answer


class FixedSelection:
    """A `Selection` that gives the same text or failure; `grabs` counts the asks."""

    def __init__(self, result: str | Failure) -> None:
        self._result: str | Failure = result
        self.grabs: int = 0

    def grab(self) -> str | Failure:
        self.grabs += 1
        return self._result


class ScriptedScreen:
    """A `ScreenAnswerer` that gives each scripted answer in turn; a question too many
    fails the test."""

    def __init__(self, *answers: str | Answer | Failure) -> None:
        self._answers: list[str | Answer | Failure] = list(answers)
        self.calls: list[tuple[str, Language]] = []

    def answer(self, question: str, language: Language) -> Answer | Failure:
        self.calls.append((question, language))
        if not self._answers:
            pytest.fail(f"unexpected question about the screen {question!r}")
        answer = self._answers.pop(0)
        return Answer(answer, Trust.LOCAL) if isinstance(answer, str) else answer


class FixedCapture:
    """A `Screen` that gives the same image or failure; `captures` counts the asks."""

    def __init__(self, result: bytes | Failure) -> None:
        self._result: bytes | Failure = result
        self.captures: int = 0

    def capture(self) -> bytes | Failure:
        self.captures += 1
        return self._result


class FixedFocus:
    """Always the same focused window, none, or a failure; `calls` counts the asks."""

    def __init__(self, result: Window | Failure | None) -> None:
        self._result: Window | Failure | None = result
        self.calls: int = 0

    def focused(self) -> Window | Failure | None:
        self.calls += 1
        return self._result


class NoFocus:
    """For cases that must decide without looking at the focused window."""

    def focused(self) -> Window | Failure | None:
        pytest.fail("unexpected look at the focused window")


type Rewrite = tuple[str, ...]


class ScriptedRewriter:
    """A `Rewriter` that gives each scripted result in turn, whichever the request; one
    request too many fails the test. `calls` keeps each request as (kind, *arguments)."""

    def __init__(self, *results: str | Failure | Exception) -> None:
        self._results: list[str | Failure | Exception] = list(results)
        self.calls: list[Rewrite] = []

    def tidy(self, text: str) -> str | Failure:
        return self._answer(("tidy", text))

    def translate(self, text: str, target: str) -> str | Failure:
        return self._answer(("translate", text, target))

    def edit(self, text: str, instruction: str) -> str | Failure:
        return self._answer(("edit", text, instruction))

    def _answer(self, call: Rewrite) -> str | Failure:
        if not self._results:
            pytest.fail(f"unexpected rewrite {call!r}")
        self.calls.append(call)
        result = self._results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class ScriptedWriting:
    """A `Writing` that gives each scripted result in turn, whichever the request; one
    request too many fails the test. `calls` keeps each request as (kind, *arguments)."""

    def __init__(self, *results: Rewritten | Failure | None) -> None:
        self._results: list[Rewritten | Failure | None] = list(results)
        self.calls: list[Rewrite] = []

    def translate(self, text: str, target: str) -> Rewritten | Failure:
        result = self._answer(("translate", text, target))
        assert result is not None
        return result

    def edit(self, instruction: str, *, to_clipboard: bool = False) -> Rewritten | Failure:
        result = self._answer(("copy edit" if to_clipboard else "edit", instruction))
        assert result is not None
        return result

    def revert(self) -> Failure | None:
        return self._done(("revert",))

    def send(self) -> Failure | None:
        return self._done(("send",))

    def latch(self) -> Failure | None:
        return self._done(("latch",))

    def _done(self, call: Rewrite) -> Failure | None:
        result = self._answer(call)
        assert not isinstance(result, Rewritten)
        return result

    def _answer(self, call: Rewrite) -> Rewritten | Failure | None:
        if not self._results:
            pytest.fail(f"unexpected writing {call!r}")
        self.calls.append(call)
        return self._results.pop(0)


class ScriptedSelection:
    """A `Selection` that gives each scripted result in turn; one grab too many fails
    the test. `grabs` counts them."""

    def __init__(self, *results: str | Failure) -> None:
        self._results: list[str | Failure] = list(results)
        self.grabs: int = 0

    def grab(self) -> str | Failure:
        if not self._results:
            pytest.fail("unexpected grab of the selection")
        self.grabs += 1
        return self._results.pop(0)


class ScriptedVoices:
    """A `Synthesizer` that gives each scripted result in turn; one call too many fails
    the test. `gate`, when set, holds every synthesis until it is set."""

    def __init__(self, *results: Sound | Failure, gate: threading.Event | None = None) -> None:
        self._results: list[Sound | Failure] = list(results)
        self._gate: threading.Event | None = gate
        self.calls: list[tuple[str, Language, str]] = []
        self.loads: int = 0

    def synthesize(self, text: str, language: Language, voice: str) -> Sound | Failure:
        if not self._results:
            pytest.fail(f"unexpected synthesis of {text!r}")
        self.calls.append((text, language, voice))
        if self._gate is not None:
            assert self._gate.wait(5), "synthesis gate never opened"
        return self._results.pop(0)

    def load(self) -> Failure | None:
        self.loads += 1
        return None


class HeldVoices:
    """A `Synthesizer` that makes each scripted text when the test releases it, so a
    test sees which sentence is being made while another plays. A text not scripted,
    or made twice, fails the test."""

    def __init__(self, sounds: dict[str, Sound | Failure]) -> None:
        self._sounds: dict[str, Sound | Failure] = dict(sounds)
        self._asked: dict[str, threading.Event] = {text: threading.Event() for text in sounds}
        self._made: dict[str, threading.Event] = {text: threading.Event() for text in sounds}
        self._go: dict[str, threading.Event] = {text: threading.Event() for text in sounds}
        self.calls: list[tuple[str, Language, str]] = []

    def synthesize(self, text: str, language: Language, voice: str) -> Sound | Failure:
        if text not in self._sounds or self._asked[text].is_set():
            pytest.fail(f"unexpected synthesis of {text!r}")
        self.calls.append((text, language, voice))
        self._asked[text].set()
        assert self._go[text].wait(5), f"{text!r} was never released"
        self._made[text].set()
        return self._sounds[text]

    def load(self) -> Failure | None:
        pytest.fail("unexpected load")

    def asked(self, text: str) -> None:
        assert self._asked[text].wait(5), f"{text!r} was never asked for"

    def release(self, text: str) -> None:
        self._go[text].set()

    def made(self, text: str) -> bool:
        return self._made[text].is_set()

    def was_asked(self, text: str) -> bool:
        return self._asked[text].is_set()


class HeldPlayback:
    """Plays until `finish` (or `stop`) is called."""

    def __init__(self, sound: Sound, result: Failure | None) -> None:
        self.sound: Sound = sound
        self._result: Failure | None = result
        self._done: threading.Event = threading.Event()
        self.stopped: bool = False

    def wait(self) -> Failure | None:
        assert self._done.wait(5), "a playback was never finished nor stopped"
        return None if self.stopped else self._result

    def stop(self) -> None:
        self.stopped = True
        self._done.set()

    def finish(self) -> None:
        self._done.set()


class HeldOutput:
    """A `SoundOutput` whose sounds play until the test finishes or stops them. Each
    start takes the next scripted result: None plays, a `Failure` does not start, and a
    `("fails", Failure)` plays and then fails. One start too many fails the test."""

    def __init__(self, *results: Failure | tuple[str, Failure] | None) -> None:
        self._results: list[Failure | tuple[str, Failure] | None] = list(results)
        self.playbacks: list[HeldPlayback] = []
        self.started: threading.Semaphore = threading.Semaphore(0)

    def start(self, sound: Sound) -> HeldPlayback | Failure:
        if not self._results:
            pytest.fail("unexpected sound")
        result = self._results.pop(0)
        if isinstance(result, Failure):
            return result
        playback = HeldPlayback(sound, None if result is None else result[1])
        self.playbacks.append(playback)
        self.started.release()
        return playback


class RecordingProgress:
    """A `Progress` that keeps each layer it is told of, with what `probe` counts at that
    moment (a model fake's calls so far), so a test sees it came before the call."""

    def __init__(self, probe: Callable[[], int] = lambda: 0) -> None:
        self._probe: Callable[[], int] = probe
        self.seen: list[tuple[Working, int]] = []

    def thinking(self, working: Working) -> None:
        self.seen.append((working, self._probe()))


type Listed = Sequence[ToolSpec] | SignInNeeded | Failure
type Answered = ToolResult | SignInNeeded | Failure


class ScriptedServer:
    """An MCP server (D-181) that lists what `listings` say, one per `tools/list`, the
    last again once they run out; and answers each call with the next of `answers`. A
    call it has no answer for fails the test."""

    def __init__(self, *listings: Listed, answers: Sequence[Answered] = ()) -> None:
        self.listings: list[Listed] = list(listings)
        self.answers: list[Answered] = list(answers)
        self.calls: list[tuple[str, dict[str, McpJson]]] = []
        self.lists: int = 0

    def list_tools(self) -> Listed:
        self.lists += 1
        if not self.listings:
            raise AssertionError("tools/list with no listing set up")
        return self.listings.pop(0) if len(self.listings) > 1 else self.listings[0]

    def call_tool(self, name: str, arguments: Mapping[str, McpJson]) -> Answered:
        if not self.answers:
            raise AssertionError(f"called {name} with {dict(arguments)}, never set up")
        self.calls.append((name, dict(arguments)))
        return self.answers.pop(0)


class FixedPins:
    """A plugin's `mcp.lock.json` as it is; writing it fails the test."""

    def __init__(self, pins: Mapping[str, str] | Failure) -> None:
        self.pins: Mapping[str, str] | Failure = pins

    def read(self) -> Mapping[str, str] | Failure:
        return self.pins

    def write(self, pins: Mapping[str, str]) -> Failure | None:
        raise AssertionError(f"wrote pins {dict(pins)}")


class ScriptedResultAnswers:
    """The agent answering from a tool's result (D-181): each answer in turn, and what
    it was asked; a question past them fails the test."""

    def __init__(self, *answers: Answer | Failure) -> None:
        self.answers: list[Answer | Failure] = list(answers)
        self.asked: list[tuple[str, str, Language]] = []

    def from_result(self, question: str, result: str, language: Language) -> Answer | Failure:
        if not self.answers:
            raise AssertionError(f"asked {question!r} with no answer set up")
        self.asked.append((question, result, language))
        return self.answers.pop(0)


class ScriptedPresser:
    """Answers only the presses it was given results for; any other fails the test."""

    def __init__(self, *results: Failure | None) -> None:
        self._results: list[Failure | None] = list(results)
        self.calls: list[Pressable] = []

    def press(self, control: Pressable) -> Failure | None:
        if not self._results:
            pytest.fail(f"unexpected press of {control.name!r}")
        self.calls.append(control)
        return self._results.pop(0)


class ScriptedFiller:
    """Answers only the fills and restores it was given results for; any other call fails
    the test."""

    def __init__(
        self, fills: tuple[str | Failure, ...] = (), restores: tuple[Failure | None, ...] = ()
    ) -> None:
        self._fills: list[str | Failure] = list(fills)
        self._restores: list[Failure | None] = list(restores)
        self.filled: list[tuple[Pressable, str, bool]] = []
        self.restored: list[tuple[Pressable, str]] = []

    def fill(self, field: Pressable, text: str, *, append: bool) -> str | Failure:
        if not self._fills:
            pytest.fail(f"unexpected fill of {field.name!r}")
        self.filled.append((field, text, append))
        return self._fills.pop(0)

    def restore(self, field: Pressable, before: str) -> Failure | None:
        if not self._restores:
            pytest.fail(f"unexpected restore of {field.name!r}")
        self.restored.append((field, before))
        return self._restores.pop(0)


def returning[T](value: T) -> Callable[..., T]:
    """A builder that ignores what it is given and returns `value`: a stand-in for one
    that takes options a test does not care about."""

    def built(*_args: object, **_options: object) -> T:
        return value

    return built
