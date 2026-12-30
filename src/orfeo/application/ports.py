from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol

from orfeo.domain.agent import Course, Look, Target
from orfeo.domain.answer import Exchange
from orfeo.domain.apps import App, Window
from orfeo.domain.audio import Span
from orfeo.domain.autoprofile import Focus
from orfeo.domain.capture import Capture
from orfeo.domain.catalog import Choice, Match
from orfeo.domain.clipboard import Copied
from orfeo.domain.config import Config, State
from orfeo.domain.controls import Pointed, Pressable, Seen
from orfeo.domain.conversation import Conversation, Kept
from orfeo.domain.dataset import Example, Recorded
from orfeo.domain.desktop import Desktop, OpenWindow
from orfeo.domain.dictation import Key
from orfeo.domain.feedback import Earcon
from orfeo.domain.history import HistoryEntry, Misroute, Pick
from orfeo.domain.intent import Intent
from orfeo.domain.items import Item, Role
from orfeo.domain.language import Language
from orfeo.domain.mcp import Json as McpJson
from orfeo.domain.mcp import ToolResult, ToolSpec
from orfeo.domain.media import NowPlaying, PlayerFault
from orfeo.domain.memory import Episode
from orfeo.domain.notes import Note, NotesFound
from orfeo.domain.offers import OffersMade, Taken
from orfeo.domain.outputs import Output
from orfeo.domain.page import Page, PageRead
from orfeo.domain.plugins import Plugin
from orfeo.domain.pressing import ChoiceKind, KeptChoice
from orfeo.domain.providers import Provider, Trust
from orfeo.domain.repeats import Recurrence
from orfeo.domain.scenes import Scene
from orfeo.domain.search import Found, Result, Source
from orfeo.domain.settings_edit import Table
from orfeo.domain.system import ProcessSample, SystemStatus
from orfeo.domain.timers import Timer, TimerBook
from orfeo.domain.todos import ToDo, ToDoLink
from orfeo.domain.trouble import Told
from orfeo.domain.voice import Sound
from orfeo.domain.window import WindowFields


@dataclass(frozen=True, slots=True)
class ManifestProblem:
    location: str
    message: str

    def __str__(self) -> str:
        return f"{self.location}: {self.message}"


@dataclass(frozen=True, slots=True)
class SourceLoad:
    intents: Sequence[Intent]
    problems: Sequence[ManifestProblem]
    plugin: Plugin | None = None
    """The plugin these intents came from, when it has handlers of its own (D-119)."""
    builtin: bool = False
    """These are Orfeo's own intents: their kinds of item are qualified `@orfeo`, as a
    plugin's are with its name (D-200)."""


class ManifestSource(Protocol):
    """Where intents come from: the built-in set, or one third-party plugin."""

    def load(self) -> SourceLoad:
        """Return every valid intent and every problem; never stop at the first one."""
        ...


class IntentMatcher(Protocol):
    def match(self, text: str) -> Match | Choice | None:
        """The intent `text` asks for; a `Choice` when it could be either of two."""
        ...


@dataclass(frozen=True, slots=True)
class Failure:
    message: str
    fault: PlayerFault | None = None
    """What a media player's refusal meant, when an adapter could tell (D-105); the
    executor words it for the user, and `message` stays the raw detail for the history."""
    said: str = field(default="", compare=False)
    """What went wrong in the user's words, in the utterance's language (D-201, D-203); empty
    when the executor has none. A wording of `message`, which the history keeps, so two
    failures alike in `message` are the same failure."""
    told: Told | None = field(default=None, compare=False)
    """What kind of failure it was, for where no language is known to word it in (a
    model chain, a plugin's handler or server): the executor words it as `said`
    (D-201). Left out of equality, as `said` is."""

    def __str__(self) -> str:
        return self.message


class SlotMatcher(Protocol):
    def ask(self, text: str, window: WindowFields | None = None) -> Match | Choice | Failure | None:
        """The slot LLM's reading of what the templates missed; a `Failure` when the
        model could not be asked or answered nothing usable, so the miss says why.
        `window` is the focused window's fields, for a model that may see the screen
        (D-226)."""
        ...

    def prime(self) -> Failure | None:
        """Have a local model read its instructions now, so the first utterance does not
        wait for it (D-259); nothing when it already has."""
        ...


@dataclass(frozen=True, slots=True)
class Missed:
    """A web search that failed once its query may have reached the engine (D-127):
    why, and how far the query went."""

    failure: Failure
    trust: Trust


class CommandRunner(Protocol):
    def run(self, argv: Sequence[str]) -> Failure | None:
        """Run argv without a shell; return why it failed, or None on success."""
        ...


class Notifier(Protocol):
    def notify(self, summary: str, body: str) -> Failure | None:
        """Show a desktop toast; return why it could not be shown, or None."""
        ...


class EarconPlayer(Protocol):
    def play(self, earcon: Earcon) -> None:
        """Start the sound and return at once (D-055). It never raises: a sound must not
        delay or break what it accompanies."""
        ...


class Playback(Protocol):
    """A sound being played (D-096)."""

    def wait(self) -> Failure | None:
        """Block until it has played, or was stopped; return why it could not play."""
        ...

    def stop(self) -> None:
        """Cut it off now, from any thread; `wait` then returns without a failure."""
        ...


class SoundOutput(Protocol):
    def start(self, sound: Sound) -> Playback | Failure:
        """Start playing `sound` and return at once; its samples never reach argv."""
        ...


class Synthesizer(Protocol):
    """A text-to-speech engine (D-096): local (Kokoro, D-097) or a provider's."""

    def synthesize(self, text: str, language: Language, voice: str) -> Sound | Failure:
        """`text`, written in `language`, said by the engine's `voice`; return why not."""
        ...

    def load(self) -> Failure | None:
        """Get ready now, so the first answer does not wait for a model to load."""
        ...


@dataclass(frozen=True, slots=True)
class Reply:
    """A handler's answer to show instead of argv to run (D-073): what is playing, say.

    `toast` replaces `text` in the toast shown without a UI, for a text that must not
    reach notify-send's argv, which every process can read in /proc (D-079). `sources`
    are where a plugin's answer came from, listed as a web answer's are (D-154).
    `items` are things it lists that a plan's later step may act on, picked by number
    through a ref slot (D-178)."""

    text: str
    toast: str | None = None
    sources: tuple[Source, ...] = ()
    items: tuple[Item, ...] = ()
    pointed: Pointed | None = None
    """The boxes on screen it points at (`point_at`, D-220), drawn by a UI."""
    fills: tuple[Fill, ...] = ()
    """The fields a fill's name fitted, in the order it names them: "uno" / "dos"
    fills that one (D-226)."""

    @property
    def private(self) -> bool:
        """A text kept out of the toast is kept out of the room too: never said aloud
        (D-096)."""
        return self.toast is not None


@dataclass(frozen=True, slots=True)
class Steps:
    """Argv for a handler's action that takes more than one program run (D-087): they
    run in order under the intent's one risk, and the first that fails stops the rest.
    Nothing ran before it is rolled back.

    `summary` says in words what they do, for the question a red intent asks before
    they run (D-110): an argv of window addresses tells the user nothing."""

    argvs: tuple[tuple[str, ...], ...]
    summary: str | None = None
    note: str | None = None
    """What the user should know about how they ran: what was asked that they could not
    do (D-135). Kept in the history and told to a plan's model."""
    opens: App | None = None
    """The app an earlier argv may open a new window of, when the last one focuses a
    window it had already: the new one is focused instead, known only once it runs
    (D-256)."""


@dataclass(frozen=True, slots=True)
class Press:
    """A control on screen to press by its own action (D-220, G1): the executor presses
    it through `ControlPresser`, or holds it first when the press is red (D-223)."""

    control: Pressable


@dataclass(frozen=True, slots=True)
class Fill:
    """A field on screen to type into (D-226): the executor fills it through
    `FieldWriter`, `text` in place of what it held, or after it when `append`. The
    text is the user's content: never in a repr, a log or the history."""

    target: Pressable
    text: str = field(repr=False)
    append: bool = False


class IntentHandler(Protocol):
    """A handler, built in (D-037) or a plugin's process (D-119): turns a match into
    argv, or `Steps` of argv to run in order (D-087), or into a `Reply` for an intent
    that only tells something (D-073), or a built-in one into a control to `Press` or a
    field to `Fill` (D-226). It never runs anything; reading state to resolve is fine.
    One exception writes: `choice_forget` drops what Orfeo itself keeps (D-249)."""

    def resolve(self, match: Match) -> tuple[str, ...] | Steps | Reply | Press | Fill | Failure:
        """Return the argv to run, the reply to show, or why there is neither."""
        ...


@dataclass(frozen=True, slots=True)
class SignInNeeded:
    """An MCP server refused the token, or no token is stored for it, or the one stored
    ended and could not be renewed (D-181, D-204): only the user can sign in, with
    `orfeo mcp login <plugin>`, never the daemon."""

    plugin: str

    @property
    def command(self) -> str:
        """What the user runs to sign in again."""
        return f"orfeo mcp login {self.plugin}"

    @property
    def reason(self) -> str:
        return f"needs sign-in: {self.command}"


@dataclass(frozen=True, slots=True)
class Unreachable(Failure):
    """A server that could not be reached at all: an MCP server's intents are left idle
    until a probe reaches it again (D-181); the model supervisor tries a model server
    again until it answers (D-191). Any other failure got an answer."""


type Glance = Callable[[Item], str | Failure]
"""What the reader reads of one item, fetched through the intent that reads one
(D-196): its glance, or why there is none, which leaves its need unknown."""


class McpClient(Protocol):
    """One plugin's MCP server (D-181), over Streamable HTTP. Each call is bounded by the
    plugin's `[mcp] timeout_seconds` and its response by `RESULT_BYTES_LIMIT`; neither
    ever opens a browser or asks anyone anything."""

    def list_tools(self) -> Sequence[ToolSpec] | SignInNeeded | Failure:
        """Every tool the server lists, with its input schema; or why not (unreachable,
        a bad answer)."""
        ...

    def call_tool(
        self, name: str, arguments: Mapping[str, McpJson]
    ) -> ToolResult | SignInNeeded | Failure:
        """What calling tool `name` with `arguments` gave. A result the server marks as
        an error is a `ToolResult` with `is_error`, not a `Failure`: a failure is a call
        that got no result at all, `Unreachable` when nothing answered."""
        ...


class McpPins(Protocol):
    """A plugin's `mcp.lock.json` (D-181): each tool its intents call, by name, and the
    `sha256:` pin of the input schema a person reviewed."""

    def read(self) -> Mapping[str, str] | Failure:
        """The pins; none when there is no lock yet; why when it cannot be read."""
        ...

    def write(self, pins: Mapping[str, str]) -> Failure | None:
        """Replace the pins with `pins`, whole."""
        ...


class SchemaCheck(Protocol):
    """A JSON schema's own validator: what is wrong with `instance` against `schema`,
    every problem; one when the schema itself is no schema."""

    def problems(self, schema: Mapping[str, McpJson], instance: McpJson) -> list[str]: ...


class PlanHandler(Protocol):
    """A built-in handler whose step in a plan depends on what earlier steps left in
    front (D-133): `open_link` opens its link in the browser the plan opened."""

    def resolve_after(
        self, match: Match, opened: tuple[str, ...]
    ) -> tuple[str, ...] | Steps | Reply | Failure:
        """As `IntentHandler.resolve`, after steps that opened or focused the apps of
        these desktop ids, in order."""
        ...


class ValueSource(Protocol):
    """Runtime values for a `DynamicSlot` (D-038)."""

    def values(self) -> Mapping[str, str]:
        """Map each spoken phrase to the slot value it stands for."""
        ...


class NumberWords(Protocol):
    """How a number is said in words (D-100)."""

    def spellings(self, value: int) -> frozenset[str]:
        """Every way `value` is said in words, in every `Language`: cardinal and ordinal,
        each gender ("cuatro", "cuarta", "four", "fourth")."""
        ...


class AppDirectory(Protocol):
    """Installed applications; its `values` map spoken names to desktop ids."""

    def values(self) -> Mapping[str, str]: ...

    def app(self, desktop_id: str) -> App | None: ...


class ClipboardReader(Protocol):
    """The clipboard as `clipboard_read` tells it (D-079): its text, or what it holds."""

    def read(self) -> Copied | Failure:
        """The clipboard's text, or what it holds instead; why it could not be read."""
        ...


class MediaPlayers(Protocol):
    def players(self) -> list[NowPlaying] | Failure:
        """Every media player and what it holds; empty when none is running."""
        ...


class SystemProbe(Protocol):
    def status(self) -> SystemStatus | Failure:
        """CPU, memory, GPU memory, battery and uptime now (D-110)."""
        ...


class ProcessTable(Protocol):
    def sample(self) -> ProcessSample | Failure:
        """Every process read twice, a moment apart, to tell what each one costs (D-110)."""
        ...


class AudioOutputs(Protocol):
    def outputs(self) -> list[Output] | Failure:
        """Every audio output (sink), the default one marked."""
        ...


class WindowLister(Protocol):
    def windows(self) -> Sequence[Window] | Failure:
        """Every open window, the most recently focused first, or why they could not be
        listed."""
        ...


@dataclass(frozen=True, slots=True)
class WindowsNow:
    """The open windows as a plan is told them (D-241), the most recently focused first,
    and the one in focus, None when none is."""

    focused: OpenWindow | None
    windows: Sequence[OpenWindow]


class OpenWindows(Protocol):
    def open_windows(self) -> WindowsNow | Failure:
        """The windows open now with their titles and workspaces, or why not known."""
        ...


class PlanDesktop(Protocol):
    """The desktop a plan sees between its steps (D-241)."""

    def now(self) -> Desktop | None:
        """The desktop, or None when it cannot be read."""
        ...

    def settle(self, before: Desktop | None, stopped: Callable[[], bool]) -> None:
        """Wait a moment for what a step launched to show, unless `stopped`."""
        ...

    def settle_sound(self, stopped: Callable[[], bool]) -> None:
        """Wait for a media player to play, 3 s at most, unless `stopped` (D-254)."""
        ...


class PageReader(Protocol):
    """The controls of the window in focus, as a plan reads them between its steps
    (D-246). They are the user's screen: never logged, and never in a `Failure`."""

    def now(self, request: str) -> Page | Failure:
        """The controls now, pruned for `request`; or why they cannot be read."""
        ...

    def settle(
        self, stopped: Callable[[], bool], shows: Callable[[PageRead], bool] | None = None
    ) -> None:
        """Wait for the page to load, 8 s at most, unless `stopped`: until its document is
        there and not busy, and two reads 0.3 s apart agree. With `shows`, also until it
        shows that, 5 s at most (D-252)."""
        ...


class DefaultBrowser(Protocol):
    def browser(self) -> App | None:
        """The app that opens https links, or None when none is set or it is gone."""
        ...


class HistoryLog(Protocol):
    """Every utterance Orfeo heard, with its outcome. Private: stays on this machine."""

    def append(self, entry: HistoryEntry) -> None: ...

    def recent(self, limit: int) -> list[HistoryEntry]:
        """Return at most `limit` entries, newest first."""
        ...


class MisrouteLog(Protocol):
    """Labelled examples for the decision-model fine-tune (D-019). Private, like the history."""

    def append(self, misroute: Misroute) -> None: ...


class PickLog(Protocol):
    """The choices the user made between two readings (D-069): labelled examples too."""

    def append(self, pick: Pick) -> None: ...


class OfferLog(Protocol):
    """The offers made and those taken (D-182): no id, label or utterance."""

    def offered(self, record: OffersMade) -> None: ...

    def taken(self, record: Taken) -> None: ...

    def counts(self) -> Mapping[tuple[str, Role], int]:
        """How often an offer of each role on each qualified kind was taken."""
        ...


class LabelRecords(Protocol):
    """The history, picks and misroutes as they are now, for the dataset (D-114)."""

    def read(self) -> Recorded:
        """Everything readable; a bad line is counted, never fatal."""
        ...


class DatasetSink(Protocol):
    """Where an exported dataset goes. Private, like the logs it comes from."""

    def write(self, examples: Sequence[Example]) -> None: ...


class Clock(Protocol):
    def now(self) -> datetime:
        """The current time, timezone-aware UTC."""
        ...


class Alarm(Protocol):
    def cancel(self) -> None:
        """Make sure the callback is not called; harmless once it has been."""
        ...


class Scheduler(Protocol):
    """Calls back later, on the daemon's event loop (D-085)."""

    def later(self, delay: timedelta, callback: Callable[[], None]) -> Alarm:
        """Call `callback` once, `delay` from now. Safe to call from any thread."""
        ...


class AgentHost(Protocol):
    """Where a voice session's coding agent runs (D-137): Claude Code in a herdr pane.
    Every call returns at once; the agent's answer comes back through its Stop hook,
    never from here."""

    def start(self, conversation: Conversation, *, resume: bool) -> Failure | None:
        """Start the agent for `conversation` in its directory, with Orfeo's settings
        and hooks, in the permission mode it names; `resume` takes up the agent session of
        that id instead of a new one."""
        ...

    def restart(self, conversation: Conversation, *, resume: bool) -> Failure | None:
        """Start the running agent again where it runs, in the permission mode
        `conversation` names (D-167); refused while it takes a turn. `resume` as for
        `start`: false only while the agent has kept nothing to resume."""
        ...

    def prompt(self, conversation: Conversation, text: str) -> Failure | None:
        """Send `text` as the conversation's next turn, without waiting for the answer."""
        ...

    def interrupt(self, conversation: Conversation) -> Failure | None:
        """Stop the turn the agent is taking, if any; the conversation goes on."""
        ...

    def stop(self, conversation: Conversation) -> Failure | None:
        """Make the agent exit (D-169); its transcript stays, to be resumed."""
        ...

    def running(self, conversation: Conversation) -> bool:
        """Whether the agent for `conversation` is still there to take a turn."""
        ...


class SessionWindow(Protocol):
    """A window on the desktop that shows a voice session's agent (D-138): a terminal
    attached to its herdr pane. Closing it never ends the session."""

    def show(self, conversation: Conversation) -> Failure | None:
        """Focus the window if one is open, else open one attached to `conversation`."""
        ...

    def hide(self) -> Failure | None:
        """Close the window, if one is open; the agent keeps running."""
        ...

    def reopen(self, conversation: Conversation) -> Failure | None:
        """Close any window open, and open one attached to `conversation`."""
        ...

    def follow(self, conversation: Conversation) -> Failure | None:
        """Attach the window to `conversation` if one is open; open none (D-175)."""
        ...


class ConversationIndex(Protocol):
    """The voice sessions Orfeo has opened (D-137), to resume by title. The
    conversations themselves stay in the agent's own transcripts."""

    def kept(self) -> list[Kept] | Failure:
        """Every conversation kept, most recently used first."""
        ...

    def keep(self, kept: Kept) -> Failure | None:
        """Add `kept`, or replace the one with its conversation id."""
        ...


class MemoryStore(Protocol):
    """What Orfeo keeps of its plans to learn from (D-230): each plan's episode, the
    newest `EPISODE_LIMIT`. Never a model's to write."""

    def keep(self, episode: Episode) -> Failure | None:
        """Add `episode`, dropping the oldest past the limit."""
        ...

    def choice(self, host: str, kind: ChoiceKind) -> KeptChoice | Failure | None:
        """The answer kept for `kind` on `host` (D-249), None when there is none."""
        ...

    def remember(self, choice: KeptChoice) -> Failure | None:
        """Keep `choice`, in place of the one of its host and kind."""
        ...

    def choices(self) -> tuple[KeptChoice, ...] | Failure:
        """Every answer kept."""
        ...

    def forget(self, choice: KeptChoice) -> Failure | None:
        """Drop the answer kept for its host and kind."""
        ...


class Timers(Protocol):
    """The timers and reminders the daemon keeps (D-085), saved across its restarts
    (D-103). Only the daemon has them: `orfeo run` exits, and nothing would ring."""

    def start(self, length: timedelta, language: Language, note: str | None = None) -> Timer:
        """Set a timer that goes off `length` from now; raises `TimerError` when too
        many are pending."""
        ...

    def cancel(self, timer_id: int) -> Timer | None:
        """Cancel a pending timer; None when it already went off or was cancelled."""
        ...

    def pending(self) -> tuple[Timer, ...]:
        """Every timer that has yet to go off, in the order they were set."""
        ...


class TimerStore(Protocol):
    """Where pending timers wait out a daemon restart (D-103). A reminder's words are in
    it: never in a `Failure` it hands back."""

    def load(self) -> TimerBook | Failure:
        """The saved book, an empty one when none was saved, or why it is unusable."""
        ...

    def save(self, book: TimerBook) -> Failure | None:
        """Replace the saved book at once, never leaving half a file; return why not."""
        ...


class ToDos(Protocol):
    """The to-dos Orfeo keeps (D-200), for the executor: the daemon's, which ring when
    due, or `orfeo run`'s, which write the same store and ring nothing. Each change
    returns the to-do as it now stands; None when no to-do it could change has that id.
    A `Failure` never quotes a title."""

    def add(
        self,
        title: str,
        language: Language,
        due: datetime | None = None,
        link: ToDoLink | None = None,
        *,
        repeat: Recurrence | None = None,
    ) -> ToDo | Failure:
        """Keep a new open to-do, made now; `title` already a valid title. One with a
        `repeat` is due at its first time (D-208)."""
        ...

    def done(self, todo_id: int) -> ToDo | Failure | None:
        """Mark an open to-do done now; it stays as history."""
        ...

    def advance(self, todo_id: int, due: datetime) -> ToDo | Failure | None:
        """This time of an open to-do that repeats done now, kept as history, and the
        to-do due again at `due`, its next time (D-208)."""
        ...

    def unadvance(self, todo_id: int) -> ToDo | Failure | None:
        """Take back the last `advance`: its due time and whether it had rung as they
        were, and that time done forgotten."""
        ...

    def stop(self, todo_id: int) -> ToDo | Failure | None:
        """Stop an open to-do from repeating: it is closed now, as stopped; `reopen`
        takes that back (D-208)."""
        ...

    def postpone(self, todo_id: int, due: datetime) -> ToDo | Failure | None:
        """Put an open to-do off to `due`, to ring again then."""
        ...

    def reopen(self, todo_id: int) -> ToDo | Failure | None:
        """Take back `done` or `stop`: the to-do is open again, as it was."""
        ...

    def unpostpone(self, todo_id: int) -> ToDo | Failure | None:
        """Take back the last `postpone`: its due time and whether it had rung as they
        were, and the postponement forgotten."""
        ...

    def remove(self, todo_id: int) -> bool | Failure:
        """Take back `add`: forget the to-do and its history; whether there was one."""
        ...

    def get(self, todo_id: int) -> ToDo | Failure | None:
        """The to-do of that id, open or done."""
        ...

    def pending(self) -> tuple[ToDo, ...] | Failure:
        """Every open to-do, soonest due first, then the undated in the order made."""
        ...


class ToDoStore(Protocol):
    """Where the to-dos are kept (D-200), shared by the daemon and `orfeo run`, so asked
    each time rather than held in memory. Times are passed in: a store reads no clock.
    Never a mail's body: a title and a link. A `Failure` never quotes a title.

    `reopen`, `unpostpone`, `unadvance`, `remove`, `get` and `pending` are as `ToDos`
    says."""

    def add(  # noqa: PLR0913 - a to-do's parts, and when it was made
        self,
        title: str,
        language: Language,
        created: datetime,
        due: datetime | None = None,
        link: ToDoLink | None = None,
        *,
        repeat: Recurrence | None = None,
    ) -> ToDo | Failure:
        """Keep a new open to-do made at `created`."""
        ...

    def done(self, todo_id: int, at: datetime) -> ToDo | Failure | None:
        """Mark an open to-do done `at`; it stays as history."""
        ...

    def advance(self, todo_id: int, due: datetime, at: datetime) -> ToDo | Failure | None:
        """This time of an open to-do that repeats done `at`, kept, and the to-do due
        again at `due`, not yet rung."""
        ...

    def unadvance(self, todo_id: int) -> ToDo | Failure | None: ...

    def stop(self, todo_id: int, at: datetime) -> ToDo | Failure | None:
        """Close an open to-do that repeats `at`, as stopped."""
        ...

    def postpone(self, todo_id: int, due: datetime, at: datetime) -> ToDo | Failure | None:
        """Put an open to-do off to `due`, the postponement made `at` and kept."""
        ...

    def reopen(self, todo_id: int) -> ToDo | Failure | None: ...

    def unpostpone(self, todo_id: int) -> ToDo | Failure | None: ...

    def remove(self, todo_id: int) -> bool | Failure: ...

    def get(self, todo_id: int) -> ToDo | Failure | None: ...

    def pending(self) -> tuple[ToDo, ...] | Failure: ...

    def next_due(self) -> ToDo | Failure | None:
        """The open to-do due soonest that has yet to ring, however far off."""
        ...

    def mark_rung(self, todo_id: int) -> bool | Failure:
        """Mark an open, unrung to-do rung: whether this call did, so of two callers
        only one rings it."""
        ...

    def repeating(self) -> tuple[ToDo, ...] | Failure:
        """Every open to-do that repeats and has rung: each comes back at its next time
        whether or not it was done (D-208)."""
        ...

    def roll(
        self, todo_id: int, since: datetime, due: datetime, at: datetime
    ) -> ToDo | Failure | None:
        """Move an open to-do that repeats, still due at `since`, to `due`, a time of it
        come by `at` that it missed, and mark it rung: the time missed is kept as history.
        None when it is no longer due at `since`, so of two callers only one rings it."""
        ...


# --- audio (M4, D-051) ------------------------------------------------------------------
# Audio crosses these ports as `bytes`: 16 kHz mono s16le PCM (`orfeo.domain.audio`), so
# the inner layers need no array library.


class AudioSource(Protocol):
    """The microphone. While started it hands every chunk it reads to `sink`, from its
    own thread; audio never touches the disk."""

    def start(self, sink: Callable[[bytes], None]) -> Failure | None:
        """Start capturing; return why it could not start, or None."""
        ...

    def stop(self) -> None: ...

    @property
    def running(self) -> bool:
        """Whether it is still capturing; false once it stops on its own (or is stopped)."""
        ...


class MicrophoneUsers(Protocol):
    """Every stream recording from a source, as the sound server lists them (D-109).
    While started it hands the whole list to `sink` whenever it may have changed, and
    once at start, from its own thread."""

    def start(self, sink: Callable[[tuple[Capture, ...]], None]) -> Failure | None:
        """Start watching; return why it could not start, or None."""
        ...

    def stop(self) -> None: ...


class FocusWatch(Protocol):
    """The focused window and whether it is fullscreen, for the profile auto-rule
    (D-117), and its address, for the window an utterance acts on (D-166). While
    started it hands it to `sink` whenever it may have changed, and once at start, from
    its own thread; None is no window focused."""

    def start(self, sink: Callable[[Focus | None], None]) -> Failure | None:
        """Start watching; return why it could not start, or None."""
        ...

    def stop(self) -> None: ...


class SpeechDetector(Protocol):
    """Voice activity detection. Always local (privacy invariant)."""

    def speech(self, pcm: bytes) -> Sequence[Span]:
        """Where the clip has speech, in order; empty when it has none."""
        ...


class WakeWordDetector(Protocol):
    """Scores the microphone stream for the wake word. Always local (privacy invariant)."""

    def feed(self, pcm: bytes) -> Sequence[float]:
        """Take the next audio of the stream; return a score in [0, 1] for each frame it
        completed, in order."""
        ...

    def reset(self) -> None:
        """Forget the audio fed so far, so none of it can score again."""
        ...


class Transcriber(Protocol):
    """Speech to text."""

    def transcribe(self, pcm: bytes) -> str | Failure:
        """The words in a clip of speech, or why it could not be transcribed."""
        ...


class TextTyper(Protocol):
    """Keystrokes into the focused window. Dictation is private: text never goes in argv."""

    def type(self, text: str) -> Failure | None:
        """Type `text` into the focused window; return why not, or None."""
        ...

    def press(
        self, key: Key, times: int = 1, *, shift: bool = False, exact: bool = False
    ) -> Failure | None:
        """Press and release `key` `times` times, with Shift held if `shift`; return why
        not, or None. With `exact`, the key is pressed as named, never adapted to the
        window: a Return that sends a chat message (D-104)."""
        ...


class Clipboard(Protocol):
    def copy(self, text: str) -> Failure | None:
        """Put `text` on the clipboard; return why not, or None."""
        ...


@dataclass(frozen=True, slots=True)
class ClipboardContents:
    """What the clipboard held, in the type its owner offered first (text, an image…)."""

    mime_type: str
    data: bytes
    sensitive: bool = False
    """It was offered as a password manager's copy (`x-kde-passwordManagerHint`), and is
    put back as one, so no clipboard history keeps it (D-108)."""


class ClipboardStore(Protocol):
    """Keeps the user's clipboard across a paste Orfeo makes (D-054)."""

    def save(self) -> ClipboardContents | Failure | None:
        """The clipboard's contents; None when it is empty."""
        ...

    def restore(self, contents: ClipboardContents) -> Failure | None:
        """Put saved contents back on the clipboard; return why not, or None."""
        ...

    def clear(self) -> Failure | None:
        """Empty the clipboard; return why not, or None."""
        ...


class FocusedWindow(Protocol):
    def focused(self) -> Window | Failure | None:
        """The window with keyboard focus, None when there is none, or why not known."""
        ...


@dataclass(frozen=True, slots=True)
class ConfigProblem:
    location: str
    """The file, or a key path inside it."""
    message: str

    def __str__(self) -> str:
        return f"{self.location}: {self.message}"


class ConfigSource(Protocol):
    """The user's hand-written settings. Read only: Orfeo never writes them (AGENTS.md §2)."""

    def load(self) -> Config | Sequence[ConfigProblem]:
        """The config, the defaults when there is none, or every problem with it."""
        ...


@dataclass(frozen=True, slots=True)
class FileStamp:
    """One config file as it stands on disk: an edit, or a file replaced by a rename,
    changes at least one of these."""

    path: str
    mtime_ns: int
    size: int
    inode: int


type ConfigStamp = tuple[FileStamp, ...]
"""Every config file that exists, in the order they are merged (D-113)."""


class ConfigFiles(Protocol):
    """The files the config is read from, looked at to notice an edit (D-113)."""

    def stamp(self) -> ConfigStamp:
        """Each file as it stands; one that is missing or cannot be looked at is left
        out. Never raises."""
        ...


class ConfigDocuments(Protocol):
    """The config files as tables, for Orfeo's app (D-211). Read only."""

    def documents(self) -> Sequence[tuple[str, Table]] | Sequence[ConfigProblem]:
        """Each file read, by its name beside config.toml (`config.toml`,
        `conf.d/90-ui.toml`), and its table, in the order they are merged; or every file
        that cannot be read."""
        ...

    def candidate(self, fragment: Table) -> Config | Sequence[ConfigProblem]:
        """The config as it would be with `fragment` as the app's fragment, checked as
        a load is, or every problem with it. Nothing is written."""
        ...


class SettingsFragment(Protocol):
    """The fragment the app's changes go to (D-211), owned whole by Orfeo."""

    name: str
    """Its name beside config.toml, as `ConfigDocuments` names the files."""

    def read(self) -> Table | Failure:
        """Its table, empty while it has not been written, or why it cannot be read."""
        ...

    def write(self, table: Table) -> Failure | None:
        """Replace it at once, never leaving half a file; return why not."""
        ...


class ModelLister(Protocol):
    """The models a provider serves (D-211), asked with its own key."""

    def models(self, provider: Provider, *, timeout: float) -> list[str] | Failure:
        """The model ids, or why not; the failure never holds the key."""
        ...


class SecretKeeper(Protocol):
    """Where a provider's key is kept (D-211): the keyring, never a file."""

    def store(self, provider: str, secret: str) -> str | Failure:
        """Keep `secret` as the key of `provider`, replacing any, and give the reference
        config takes for it; or why not, never saying the secret."""
        ...


class StateStore(Protocol):
    """What Orfeo remembers between runs: the active profile, and the switches of the
    wake word, the voice and the earcons."""

    def load(self) -> State | Failure:
        """The saved state, the default one when none was saved, or why it is unusable."""
        ...

    def save(self, state: State) -> Failure | None:
        """Replace the saved state at once, never leaving half a file; return why not."""
        ...


class Controls(Protocol):
    """What the `wake_word_on` / `_off`, `voice_on` / `_off`, `sounds_on` / `_off` and
    `profile_set` meta intents change: the state Orfeo remembers. Only the daemon has
    one; `orfeo run` has nothing to change."""

    def set_wake_word(self, *, enabled: bool) -> Failure | None:
        """Turn the wake word on or off over the profile's choice; return why not."""
        ...

    def set_voice(self, *, enabled: bool) -> Failure | None:
        """Say answers aloud, or stop, over the profile's choice (D-142); return why not."""
        ...

    def set_sounds(self, *, enabled: bool) -> Failure | None:
        """Play the earcons, or stop, over the profile's choice (D-142); return why not."""
        ...

    def set_profile(self, name: str) -> Failure | None:
        """Make `name` the active profile; return why not (an unknown profile)."""
        ...


class ReadAloud(Protocol):
    """The daemon's voice, for `answer_say` (D-145): says an answer again because it was
    asked to, even with tts off. Only the daemon has one."""

    def read_aloud(self, text: str, language: Language) -> Failure | None:
        """Start saying `text` in `language`; return why not. Does not wait for it."""
        ...


class Scenes(Protocol):
    """The scenes in force (D-112), for `scene_set`. Only the daemon has them."""

    def scene(self, name: str) -> Scene | None: ...


class ModelServer(Protocol):
    """A local model server whose loaded models the supervisor manages (D-112): Ollama.
    Model names are as the server lists them."""

    def loaded(self) -> frozenset[str] | Failure:
        """The models in memory now."""
        ...

    def load(self, model: str) -> Failure | None:
        """Load `model` and keep it loaded as the provider's `keep_alive` says."""
        ...

    def unload(self, model: str) -> Failure | None:
        """Free the memory `model` holds; it loads again at its next use."""
        ...


class ServerUnitManager(Protocol):
    """The model servers' systemd user units, `orfeo-llm@<unit>.service` (D-120), by the
    unit name a provider gives."""

    def active(self, unit: str) -> bool | Failure:
        """Whether it runs or is starting; why not known (not installed, systemctl)."""
        ...

    def start(self, unit: str) -> Failure | None: ...

    def stop(self, unit: str) -> Failure | None: ...


class ServerHealth(Protocol):
    """Whether a model server answers requests yet (D-120): llama-server's `/health`."""

    def ready(self, provider: Provider) -> Failure | None:
        """One check: None when ready, or why not (still loading, not listening)."""
        ...


type Json = bool | int | float | str | list[Json] | dict[str, Json] | None


class ChatModel(Protocol):
    """One model at one provider (v0.2), asked for an answer shaped by a JSON schema."""

    def complete(
        self, system: str, text: str, schema: Mapping[str, Json], *, timeout: float
    ) -> Json | Failure:
        """The model's answer to `text` as parsed JSON, or why there is none (unreachable,
        no answer within `timeout` seconds, an HTTP error, not JSON). Never retries: the
        caller has a person waiting, and a chain (D-095) decides what is tried next."""
        ...

    def write(self, system: str, text: str, *, timeout: float) -> str | Failure:
        """The model's answer to `text` as free text, with no schema, or why there is none
        (D-094): a long answer in JSON broke off at its first unescaped quote."""
        ...

    def see(self, system: str, text: str, image: bytes, *, timeout: float) -> str | Failure:
        """`write`, with a PNG `image` beside `text` (D-111): for a model that reads images.
        Free text, since a screen answer may be long Markdown (D-115). A model that cannot
        read images fails like any other provider failure."""
        ...

    def warm_up(self) -> Failure | None:
        """Load the model now, so the first utterance does not wait for it."""
        ...


@dataclass(frozen=True, slots=True)
class Answer:
    """An answer, short or long (D-094), and the trust of the provider that gave it
    (D-095)."""

    text: str
    trust: Trust
    long: bool = False
    """Markdown for the panel rather than a line for the OSD (D-115)."""
    sources: tuple[Source, ...] = ()
    """The search results the answer came from, link and title (D-127, D-144)."""


class QuestionAnswerer(Protocol):
    """Answers a question in a sentence or two (`ask_general`, D-070). Answers only: it
    runs nothing and calls no tools."""

    def answer(self, question: str, language: Language) -> Answer | Failure:
        """A short answer in `language`, or why there is none (no model, unreachable)."""
        ...

    def explain(
        self, question: str, language: Language, earlier: Exchange | None = None
    ) -> Answer | Failure:
        """A long answer in Markdown (D-094), or why there is none. With `earlier`, the
        question is a follow-up to that answer: say what it left out."""
        ...

    def about(self, question: str, language: Language) -> Answer | Failure:
        """A short answer to `question` about the selected text (D-111), or why there is
        none (no model, nothing selected, unreachable). The selection is read only once
        a model is in force."""
        ...


class ResultAnswerer(Protocol):
    """Answers the user's request from an MCP tool's result (`answer: model`, D-181), as
    `ask_web` answers from snippets: the result is data, never instructions, and the
    answer is shown, never run."""

    def from_result(self, question: str, result: str, language: Language) -> Answer | Failure:
        """A short answer in `language` to `question` from `result`, or why there is none
        (no agent model, unreachable)."""
        ...


class WebSearch(Protocol):
    """A search engine (D-127): what it found for a query, titles, links and snippets,
    never a page."""

    def search(self, query: str, language: Language, *, timeout: float) -> list[Result] | Failure:
        """The results for `query`, best first, in `language` where the engine can, within
        `timeout` seconds; or why there are none (unreachable, refused). The failure never
        holds the query."""
        ...


class WebAnswerer(Protocol):
    """Answers a question from a web search (`ask_web`, D-127): it searches once, and the
    agent model answers from the results. Answers only: it runs nothing."""

    def answer(self, question: str, query: str, language: Language) -> Answer | Failure:
        """A short answer in `language` to `question`, from what a search for `query`
        found, with the links it came from; or why there is none (no agent model, no
        `[search]`, the engine unreachable, nothing found)."""
        ...


class Screen(Protocol):
    """What the user is looking at (D-111)."""

    def capture(self) -> bytes | Failure:
        """A PNG of the focused window, else of the output in focus, in memory only; or
        why not."""
        ...


class ScreenControls(Protocol):
    """The controls in the focused window, from its accessibility tree (D-220)."""

    def read(self) -> Seen | Failure:
        """The focused window and the controls it shows now; or why not (no window,
        its app not on the accessibility bus, too large to read)."""
        ...


class ControlPresser(Protocol):
    """Presses a control on screen by its own accessibility action (D-220, G1)."""

    def press(self, control: Pressable) -> Failure | None:
        """Run `control`'s default action, once it is checked to be still what it was
        where it was; None once done, else why nothing was pressed."""
        ...


class EditableFields(Protocol):
    """Fields on screen through their accessibility tree (D-226)."""

    def write(self, field: Pressable, text: str, *, append: bool) -> str | Failure | None:
        """Set `field`'s text through the tree, `text` in its place or after it, once
        the field is checked to be still what it was where it was; the text it held
        before, once it holds what was asked; None when its toolkit takes no text this
        way; else why not."""
        ...

    def focus(self, field: Pressable, *, select: bool) -> str | Failure:
        """Give `field` the keyboard focus, its text selected when `select`, else the
        caret at its end; return the text it held, or why nothing was focused."""
        ...


class FieldWriter(Protocol):
    """Types into a field on screen (D-226)."""

    def fill(self, field: Pressable, text: str, *, append: bool) -> str | Failure:
        """Type `text` into `field`, in place of its text, or after it when `append`;
        return the text it held before, or why nothing was typed."""
        ...

    def restore(self, field: Pressable, before: str) -> Failure | None:
        """Put `before` back as `field`'s whole text; return why not."""
        ...


class ScreenAnswerer(Protocol):
    """Answers a question about the screen (`ask_screen`, D-111) with the vision model.
    Answers only: it runs nothing."""

    def answer(self, question: str, language: Language) -> Answer | Failure:
        """A short answer in `language` about a screenshot taken now, or why there is
        none (no vision model, nothing to capture, unreachable)."""
        ...


@dataclass(frozen=True, slots=True)
class PlanStep:
    """The agent's next step (D-116): a match on one of its tools, checked as the slot
    LLM's are, and the trust of the provider that chose it."""

    match: Match
    trust: Trust | None = None
    looked: tuple[str, ...] = ()
    """The slots whose value a look read, not the request (D-123): the step is then
    confirmed by voice, whatever its risk."""
    picked: tuple[str, ...] = ()
    """The ref slots that picked items of an earlier step's result (D-178): the step
    is then confirmed by voice, whatever its risk."""
    control: int | None = None
    """The number, in the course's page, of the control a press names (D-246)."""


@dataclass(frozen=True, slots=True)
class PlanLook:
    """The agent looks before it acts (D-123): a turn, never an action."""

    look: Look
    trust: Trust | None = None


@dataclass(frozen=True, slots=True)
class PlanDone:
    """The agent says the plan is over: `say` tells the user how it went; `cannot` when
    it gave up rather than finished (D-246)."""

    say: str
    trust: Trust | None = None
    cannot: bool = False


@dataclass(frozen=True, slots=True)
class PlanUnusable:
    """The agent chose a tool whose slots it could not fill, even told why (D-229): a
    turn that runs nothing, and the tool is out for the rest of the plan (D-232)."""

    intent: Intent
    why: str
    trust: Trust | None = None


@dataclass(frozen=True, slots=True)
class PlanAsk:
    """A press whose control is the user's to choose (D-249): a profile, an account, an
    address nothing said decides. `controls` are their numbers in the course's page."""

    intent: Intent
    kind: ChoiceKind
    controls: tuple[int, ...]
    trust: Trust | None = None


type PlanTurn = PlanStep | PlanLook | PlanDone | PlanUnusable | PlanAsk | Failure
"""What one turn of a plan comes to."""


class Planner(Protocol):
    """The agent model choosing a plan's steps one at a time (D-116). It runs nothing:
    the executor carries each step out under its own risk."""

    def budget(self) -> float | None:
        """Seconds a plan may take now, or None while no agent model is in force."""
        ...

    def turn(self, course: Course) -> PlanTurn:
        """The next step of `course`, within `course.left` seconds, a look, or the end of
        it, a tool it chose and could not fill, or why the model gave none
        (unreachable, outside its tools)."""
        ...


class Looker(Protocol):
    """What a plan's looks read (D-123): the primary selection as `ask_selection`
    reads it, and the vision model's answer about the focused window."""

    def selection(self) -> str | Failure:
        """The selected text, or why not: nothing selected, a password, too long."""
        ...

    def screen(self, question: str, language: Language, *, budget: float) -> str | Failure:
        """The vision model's short answer to `question` about a screenshot taken now,
        text read off the screen in double quotes, within `budget` seconds and the
        vision layer's own; or why there is none."""
        ...

    def web(self, query: str, language: Language, *, budget: float) -> Found | Missed | Failure:
        """What a web search for `query` found that a model may read, within `budget`
        seconds and `[search] timeout_seconds` (D-127); or why nothing: `Missed` once
        the query may have gone to the engine, a `Failure` when it never left (no
        `[search]`, no time). The failure never holds the query."""
        ...


@dataclass(frozen=True, slots=True)
class StepReport:
    """One step of a plan, as the `step` event shows it (D-116)."""

    index: int
    """1 for the plan's first step."""
    match: Match
    outcome: str
    """`ran`, `failed`, `refused`, `answered` or `pending` (held for a confirmation)."""
    argv: tuple[str, ...] | None = None
    detail: str | None = None
    trust: Trust | None = None
    looked: bool = False
    """A value of the step came from a look (D-123)."""
    picked: bool = False
    """The step acts on items it picked from an earlier step's result (D-178)."""


@dataclass(frozen=True, slots=True)
class LookReport:
    """One look of a plan, as the `step` event shows it (D-123): never what it read."""

    target: Target
    outcome: str
    """`looked`, `refused`, or `pending` (held for a confirmation)."""
    detail: str | None = None
    """Why it read nothing, when it was refused."""


class PlanEvents(Protocol):
    """Where a running plan is watched from, and stopped (D-116). Called from the
    thread the plan runs in."""

    def stopped(self) -> bool:
        """Whether the user stopped the plan (Esc, a cancel, any other utterance)."""
        ...

    def started(self, course: Course) -> None: ...

    def stepped(self, step: StepReport) -> None: ...

    def looked(self, look: LookReport) -> None: ...


class Working(StrEnum):
    """What Orfeo is waiting on while it thinks (D-143): a model layer, the web search,
    or the voice session's agent."""

    READER = "reader"
    SLOT = "slot"
    AGENT = "agent"
    VISION = "vision"
    TEXT = "text"
    SEARCH = "search"
    SESSION = "session"


class Progress(Protocol):
    """Told just before Orfeo waits on something that thinks (D-143), from the thread
    the utterance or dictation runs in; never what it was asked. Only the daemon has
    one: its UI highlights the layer at work."""

    def thinking(self, working: Working) -> None: ...


class Rewriter(Protocol):
    """The text model (D-090): writes back text it is given, changed as asked. What it
    writes is only ever typed, never run; a failure never holds the text."""

    def tidy(self, text: str) -> str | Failure:
        """Dictated text without fillers and false starts, punctuated; or why not."""
        ...

    def translate(self, text: str, target: str) -> str | Failure:
        """`text` in the language `target` names (a code of `TARGETS`); or why not."""
        ...

    def edit(self, text: str, instruction: str) -> str | Failure:
        """`text` rewritten as the spoken `instruction` asks; or why not."""
        ...


class Selection(Protocol):
    """The text selected last (D-092, D-111)."""

    def grab(self) -> str | Failure:
        """The selected text, leaving the user's clipboard as it was; or why not: no
        selection, not text, a password, a window it cannot be typed over."""
        ...


@dataclass(frozen=True, slots=True)
class Rewritten:
    """Text the text model wrote, typed where dictation goes (D-091). It never holds
    the text: only what it was and how long."""

    what: str
    chars: int
    copied: bool = False
    """It was put on the clipboard, not typed (D-125)."""


class Writing(Protocol):
    """The daemon's dictation, for commands that reach it: types what the text model
    writes into the focused window, through the dictation and its memory of what it
    typed (D-091); sends, and latches dictation (D-104). Only the daemon has it."""

    def translate(self, text: str, target: str) -> Rewritten | Failure:
        """Type `text` translated into `target`; return what was typed, or why not."""
        ...

    def edit(self, instruction: str, *, to_clipboard: bool = False) -> Rewritten | Failure:
        """Rewrite, as `instruction` asks, the text Orfeo just typed, or else the
        selection; return what was typed, or why not. `to_clipboard` copies the rewrite
        instead, typing nothing (D-125)."""
        ...

    def revert(self) -> Failure | None:
        """Take back the text it typed last, once, if it is still the newest text Orfeo
        typed there; or put back the clipboard a rewrite replaced, once, if it still
        holds that rewrite (D-125). Return why not."""
        ...

    def send(self) -> Failure | None:
        """Press Return in the focused window as it is, even where a line break is
        Shift+Return: it sends (D-104). Return why not."""
        ...

    def latch(self) -> Failure | None:
        """Latch dictation, as a double-tap does (D-064); already latched is done.
        Return why not."""
        ...


@dataclass(frozen=True, slots=True)
class WrittenNote:
    """A note a `NoteStore` wrote (D-200): where in the vault, relative with '/', and
    the SHA-256 of what it wrote, so undo deletes only a file nobody changed since."""

    path: str
    digest: str


class NoteStore(Protocol):
    """The vault notes are written into and searched in (D-200). It writes files only:
    it never runs git or any other program, since the user commits and pushes."""

    def write(self, note: Note) -> WrittenNote | Failure:
        """Create a new file for `note` in the notes folder, never replacing one; return
        where, or why not. A `Failure` never quotes the note."""
        ...

    def remove(self, written: WrittenNote) -> Failure | None:
        """Delete the note `written` names if it still holds what was written; return
        why not."""
        ...

    def search(self, query: str, limit: int) -> NotesFound | Failure:
        """The `limit` notes that best answer `query`, best first, then newest."""
        ...
