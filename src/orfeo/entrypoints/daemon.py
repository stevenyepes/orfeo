"""The Orfeo daemon (D-046): one catalog, one session, served over a Unix socket.

Utterances are carried out one at a time, under a lock, in a worker thread: commands
and the history are blocking I/O and must not stall the socket or the expiry timer.
With speech (D-051), push-to-talk clips are transcribed one at a time, in order, in a
worker thread too; a command press then takes the same path as a `transcript`. The
wake word (D-061) feeds the same queue: an utterance after it is a command or a
dictation like a press, through the same session. So do the segments of latched
dictation (D-064), which are only ever typed.
"""

import asyncio
import contextlib
import logging
import signal
import threading
import time
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path

import orfeo.domain.wake as phases
from orfeo.adapters.ipc.protocol import (
    CancelRequest,
    ClearOperation,
    ConfigCheckRequest,
    ConfigGetRequest,
    ConfigSetRequest,
    ConfirmRequest,
    HelpRequest,
    HistoryRequest,
    InboxRequest,
    Json,
    LatchRequest,
    MatchRequest,
    PluginsRequest,
    ProfileRequest,
    ProviderModelsRequest,
    PttCancelRequest,
    PttDownRequest,
    PttUpRequest,
    ReloadRequest,
    RepeatRequest,
    Request,
    SecretStoreRequest,
    SessionCloseRequest,
    SessionFocusRequest,
    SetOperation,
    StatusRequest,
    SubscribeRequest,
    TimersRequest,
    TodoAddRequest,
    TodosRequest,
    TodoUndoRequest,
    ToolRequest,
    TranscriptRequest,
    TurnAnsweredRequest,
)
from orfeo.adapters.ipc.server import Events, SocketServer, bind_socket
from orfeo.application.catalog import CatalogLoadError
from orfeo.application.cheatsheet import cheat_sheet, said_as
from orfeo.application.config import QUIET_SECONDS, EditWatch, Guarded, LiveSettings
from orfeo.application.dictate import (
    Copied,
    Dictated,
    Dictator,
    Lost,
    TextTools,
    Unerased,
    Wrote,
)
from orfeo.application.execute import (
    Acted,
    Answered,
    Asked,
    Cancelled,
    Dropped,
    Execution,
    Executor,
    Failed,
    Handled,
    Offered,
    Ran,
    Refused,
    Report,
    Ruled,
    Settled,
    Turned,
    describe,
    option_text,
    question_matches,
    question_text,
)
from orfeo.application.feedback import Presence, UnlessWatched
from orfeo.application.interpret import preview
from orfeo.application.latch import LatchedDictation, LatchEvent, Segment, Unlatched
from orfeo.application.listen import (
    Heard,
    Hearing,
    Recorder,
    Silence,
    Speech,
    SpeechFactory,
    hear,
    not_understood,
    warm_up,
)
from orfeo.application.mcp import McpChange, McpServers
from orfeo.application.ports import (
    ConfigFiles,
    EarconPlayer,
    Failure,
    FocusWatch,
    LookReport,
    MicrophoneUsers,
    Rewriter,
    Rewritten,
    Scheduler,
    SignInNeeded,
    StepReport,
    TimerStore,
    ToDoStore,
    WakeWordDetector,
    Working,
)
from orfeo.application.supervisor import Swap
from orfeo.application.timers import Timekeeper
from orfeo.application.todos import TodoKeeper
from orfeo.application.voice import Narrator, Said, Stopped
from orfeo.application.wake import (
    FollowUp,
    FollowUpEnded,
    GaveUp,
    Utterance,
    WakeEvent,
    WakeListener,
    Woke,
)
from orfeo.domain.agent import (
    Course,
    PlanEnd,
    look_question,
    plan_context,
    which_question,
)
from orfeo.domain.answer import Shown
from orfeo.domain.apps import Window
from orfeo.domain.audio import Device, Mode, levels
from orfeo.domain.autoprofile import Focus
from orfeo.domain.capture import Capture, holders, own_source
from orfeo.domain.catalog import Catalog, Choice, Layer, Match
from orfeo.domain.clip import MAX_PRESS_SECONDS, duration
from orfeo.domain.config import DEFAULT_PROFILE, Effective, Settings
from orfeo.domain.controls import POINTED_SECONDS, Pointed, press_question
from orfeo.domain.conversation import (
    AgentQuestion,
    Approving,
    ConversationError,
    question_aloud,
    question_shown,
)
from orfeo.domain.conversation import ToolRequest as ToolCall
from orfeo.domain.dictation import PressKey, TypeText
from orfeo.domain.execution import Ask, plan
from orfeo.domain.feedback import LATCHED, earcon_for
from orfeo.domain.focus import FocusItem
from orfeo.domain.history import HistoryEntry, repeatable
from orfeo.domain.inbox import (
    Decided,
    DecidedToday,
    DecidedVia,
    Decision,
    Held,
    HeldCall,
    HeldQuestion,
    Ruling,
    SignIn,
    Source,
    Unanswered,
    Unpicked,
    held,
    source,
    unruled,
)
from orfeo.domain.intent import SCENE_SLOT, Handler, Meta, MetaKind, Risk, ask_text
from orfeo.domain.language import Language
from orfeo.domain.latch import Reason, ends_latch, is_double_tap, is_tap
from orfeo.domain.listing import LISTING_WINDOW, Listed, Listing, due_short, section_label
from orfeo.domain.page import name_shown
from orfeo.domain.providers import LayerSettings, Privacy, Provider, Trust, farthest
from orfeo.domain.repeats import repeat_text
from orfeo.domain.session import (
    TYPED_UNDO_WINDOW,
    Choosing,
    Pending,
    Question,
    RunState,
    Selecting,
    Session,
    Unheard,
)
from orfeo.domain.timers import Timer, Which, clock_text, fired_text, missed_text, to_cancel
from orfeo.domain.todos import ToDo
from orfeo.domain.todos import fired_text as todo_fired_text
from orfeo.domain.todos import missed_many_text as todos_missed_text
from orfeo.domain.todos import missed_text as todo_missed_text
from orfeo.domain.transcript import (
    Addressed,
    Dictate,
    Unaddressed,
    near_wake,
    press_route,
    wake_route,
)
from orfeo.domain.transcript import Command as Spoken
from orfeo.domain.voice import aloud, speaks
from orfeo.entrypoints.settings_desk import SettingsDesk, SettingsPorts, refused

type ExecutorFactory = Callable[[], Executor]
type WakeWordFactory = Callable[[str], WakeWordDetector]
type WarmUp = Callable[[], Failure | None]
"""Loads the detector `wake_word.model` names; raises when it cannot."""
type Supervise = Callable[[frozenset[str] | None], Swap]
"""One pass of the model supervisor over the settings in force (D-112); given providers,
over those alone, as a retry of servers that were not reached (D-191)."""
type SchedulerFactory = Callable[[asyncio.AbstractEventLoop], Scheduler]
"""The timers' scheduler (D-085), on the loop the daemon serves on."""

_SWITCHES = {
    MetaKind.WAKE_WORD_ON: "voice",
    MetaKind.WAKE_WORD_OFF: "voice",
    MetaKind.VOICE_ON: "voice",
    MetaKind.VOICE_OFF: "voice",
    MetaKind.SOUNDS_ON: "voice",
    MetaKind.SOUNDS_OFF: "voice",
    MetaKind.PROFILE_SET: "profile",
    MetaKind.SCENE_SET: "scene",
}
"""The meta intents that change the settings in force, each with the `via` it logs."""


class Audio(StrEnum):
    OFF = "off"
    LOADING = "loading"
    READY = "ready"
    LISTENING = "listening"
    FAILED = "failed"


class Wakeness(StrEnum):
    """Whether the wake word is listening; `READY` shows as the listener's phase."""

    OFF = "off"
    LOADING = "loading"
    READY = "ready"
    PAUSED = "paused"
    """Another app records from a microphone (D-109)."""
    FAILED = "failed"


class DictationDesk:
    """The executor's `Writing` (D-091): the daemon's `Dictator`, which types dictation,
    once audio is ready; text the text model wrote joins what it typed. `latch` latches
    dictation from the executor's worker thread (D-104)."""

    def __init__(
        self, dictator: Callable[[], Dictator | None], latch: Callable[[], Failure | None]
    ) -> None:
        self._dictator: Callable[[], Dictator | None] = dictator
        self._latch: Callable[[], Failure | None] = latch

    def latch(self) -> Failure | None:
        return self._latch()

    def translate(self, text: str, target: str) -> Rewritten | Failure:
        dictator = self._dictator()
        if dictator is None:
            return _NO_DICTATION
        return dictator.translate(text, target)

    def edit(self, instruction: str, *, to_clipboard: bool = False) -> Rewritten | Failure:
        dictator = self._dictator()
        if dictator is None:
            return _NO_DICTATION
        return dictator.edit(instruction, to_clipboard=to_clipboard)

    def revert(self) -> Failure | None:
        dictator = self._dictator()
        if dictator is None:
            return _NO_DICTATION
        return dictator.revert()

    def send(self) -> Failure | None:
        dictator = self._dictator()
        if dictator is None:
            return _NO_DICTATION
        return dictator.send()


_NO_DICTATION = Failure("typing goes where dictation goes, and audio is not ready")


@dataclass(frozen=True, slots=True)
class Overrides:
    """Command-line flags, which win over config.toml (D-057)."""

    earcons: bool | None = None
    device: Device | None = None


NO_OVERRIDES = Overrides()


@dataclass(frozen=True, slots=True)
class _Woken:
    """Where a hands-free utterance came from, to tell it what came of it."""

    listener: WakeListener
    needs_wake_phrase: bool


@dataclass(slots=True, eq=False)
class _Clip:
    """A released press, or a hands-free utterance, on its way through the pipeline."""

    mode: Mode
    pcm: bytes
    dropped: bool = False
    acting: bool = False
    """Past transcription: what it says is being carried out and can no longer be dropped."""
    woken: _Woken | None = None
    addressed: bool = False
    latch: int | None = None
    """The latch session it is a segment of."""
    window: Window | None = None
    """The window focused as it began (D-166), which a window intent in it acts on."""

    @property
    def label(self) -> str:
        if self.woken is not None:
            return "wake"
        return LATCHED if self.latch is not None else self.mode


_log = logging.getLogger(__name__)

WATCH_SECONDS = 0.5
"""How often the config files are looked at (D-113). Polled: no dependency watches files,
and a stat of a few files twice a second costs nothing."""

MODELS_RETRY_SECONDS = 5.0
"""How soon a model server that was not reached is tried again (D-191): at login the
daemon may start seconds before Ollama does. Each wait after doubles, up to
`MODELS_RETRY_MOST_SECONDS`, and nothing gives up: a try is one refused connection."""
MODELS_RETRY_MOST_SECONDS = 60.0

MCP_PROBE_SECONDS = 60.0
"""How often a server with an idle intent is checked again (D-181): one that was down,
asked for a sign-in, or had a tool unpinned or changed."""

LEVEL_INTERVAL = 0.05
MICROPHONE_SETTLE_SECONDS = 0.5
"""How long a microphone started again has to give sound or stop: with no source to
record from, pw-record starts and then exits within a few tens of milliseconds."""
"""The least time between two `level` events (D-139): at most 20 a second, each with a
level per 50 ms of the chunk it measured, so a UI draws every level without the socket
carrying one line per level."""


def _timers_unsaved(failure: Failure) -> None:
    _log.warning("timers not saved, a restart would lose them: %s", failure)


def _todos_unkept(failure: Failure) -> None:
    _log.warning("to-dos not read, none rings until they are: %s", failure)


def _timer_name(timer: Timer) -> str:
    """How a log line names a timer: never by a reminder's words."""
    return f"{'reminder' if timer.reminder else 'timer'} {timer.id}"


class _PlanWatch:
    """The daemon's side of a running plan (D-116): its events, published on the loop,
    and its stop, a `threading.Event` set without the utterance lock."""

    def __init__(self, daemon: Daemon) -> None:
        self._daemon: Daemon = daemon

    def stopped(self) -> bool:
        return self._daemon.plan_stopped()

    def started(self, course: Course) -> None:
        self._daemon.plan_started()
        event: dict[str, Json] = {
            "event": "planning",
            "intent": course.act.intent.id,
            "budget": round(course.left, 1),
            "lang": course.act.language,
        }
        self._daemon.publish_threadsafe(event)

    def stepped(self, step: StepReport) -> None:
        found = step.match
        event: dict[str, Json] = {
            "event": "step",
            "kind": "action",
            "index": step.index,
            "intent": found.intent.id,
            "outcome": step.outcome,
        }
        if (label := said_as(found)) is not None:
            event["label"] = label
        if step.looked:
            event["looked"] = True
        if step.picked:
            event["picked"] = True
        if step.argv is not None:
            event["argv"] = list(step.argv)
        elif isinstance(found.intent.action, Handler):
            event["handler"] = found.intent.action.target
        if step.detail is not None:
            event["detail"] = step.detail
        if step.trust is not None:
            event["trust"] = step.trust.value
        self._daemon.publish_threadsafe(event)

    def looked(self, look: LookReport) -> None:
        """A look (D-123): what it looked at and how it went, never what it read."""
        event: dict[str, Json] = {
            "event": "step",
            "kind": "look",
            "target": look.target.shown,
            "outcome": look.outcome,
        }
        if look.detail is not None:
            event["detail"] = look.detail
        self._daemon.publish_threadsafe(event)


class _Progress:
    """The daemon's side of the layer at work (D-143): handed to the loop from the
    thread the utterance or dictation runs in."""

    def __init__(self, daemon: Daemon) -> None:
        self._daemon: Daemon = daemon

    def thinking(self, working: Working) -> None:
        self._daemon.thinking_threadsafe(working)


class _Aloud:
    """The daemon's voice for `answer_say` (D-145), from the executor's worker thread."""

    def __init__(self, daemon: Daemon) -> None:
        self._daemon: Daemon = daemon

    def read_aloud(self, text: str, language: Language) -> Failure | None:
        return self._daemon.read_from_thread(text, language)


class Daemon:
    """Answers protocol requests against one executor and one session.

    `factory` builds a fresh executor (catalog, matcher, adapters); it runs once at
    start, where a bad catalog is fatal, and again on `reload`, where it is not.
    `speech` builds the audio pieces; it loads models, so `start` runs it in the
    background. Without it, audio is off and push-to-talk requests are refused.

    Feedback (D-055): every event plays its earcon on `sounds`, if given and earcons are
    on, and the executor's toasts stay quiet while `presence` says a UI is watching.

    `settings` are config.toml and state.toml as they stand (D-057): profile switches,
    the wake-word switch and `reload` apply them at once. Without them the daemon runs
    on the defaults. `wakeword` loads the wake word's detector, only once it is on.

    Timers and reminders (D-085) live here, across reloads: `scheduler` rings them.
    Without it, the timer intents fail as they do in `orfeo run`. With `timer_store`
    they also survive a restart (D-103): what fell due while the daemon was down rings
    at `start`, as missed. With `todo_store` too, the to-dos ring when due (D-200), as
    reminders do, and those that fell due while it was down ring at `start`, as missed.

    `rewriter` is the text model (D-090): with it, dictation into the windows of
    `dictation.clean.classes` is tidied first.

    `voice` says answers, replies and timers going off aloud when `tts` is on (D-096).
    While it speaks the wake word hears nothing; a press, a latch or a cancel cuts it off.

    `config_files` are looked at every `watch_every` seconds (D-113): an edit that has
    settled for `quiet` seconds reloads, as the `reload` request does.

    `focus_watch` tells the settings which window has the focus, for the profile
    auto-rule (D-117); its switches are adopted as any other. Its last window's class is
    the `target` a press or a wake shows (D-143), settings or not.

    A model server the supervisor could not reach is tried again after `models_retry`
    seconds, then at doubling waits up to `models_retry_most`, until it answers (D-191);
    the next pass over the settings starts the waits over.

    `mcp` are the MCP servers the factory's executors call tools on (D-181): checked at
    `start` and after each reload, a server with an idle intent every `mcp_every`
    seconds. When which intents are idle changes, the executor is built anew, as a
    reload builds it; a server that has come to need a sign-in is told once.

    `app` are what Orfeo's app changes the settings through (D-211): with it, and the
    `settings`, the `config_*`, `provider_models` and `secret_store` requests work.
    """

    def __init__(  # noqa: PLR0913, PLR0915 - every piece but the first two is optional and named
        self,
        factory: ExecutorFactory,
        events: Events,
        speech: SpeechFactory | None = None,
        *,
        max_press: float = MAX_PRESS_SECONDS,
        sounds: EarconPlayer | None = None,
        settings: LiveSettings | None = None,
        wakeword: WakeWordFactory | None = None,
        overrides: Overrides = NO_OVERRIDES,
        warm_up: WarmUp | None = None,
        supervise: Supervise | None = None,
        scheduler: Scheduler | None = None,
        rewriter: Rewriter | None = None,
        voice: Narrator | None = None,
        timer_store: TimerStore | None = None,
        todo_store: ToDoStore | None = None,
        microphone_users: MicrophoneUsers | None = None,
        config_files: ConfigFiles | None = None,
        watch_every: float = WATCH_SECONDS,
        quiet: float = QUIET_SECONDS,
        focus_watch: FocusWatch | None = None,
        mcp: McpServers | None = None,
        mcp_every: float = MCP_PROBE_SECONDS,
        models_retry: float = MODELS_RETRY_SECONDS,
        models_retry_most: float = MODELS_RETRY_MOST_SECONDS,
        app: SettingsPorts | None = None,
    ) -> None:
        self.presence: Presence = Presence()
        self._desk: SettingsDesk | None = (
            None if app is None or settings is None else SettingsDesk(app, self._providers)
        )
        self._edit_watch: EditWatch | None = (
            None
            if settings is None or config_files is None
            else EditWatch(config_files.stamp(), quiet)
        )
        """The watch on the config files. Its first stamp is taken here, before the socket
        serves: one taken later would hold an edit made meanwhile as already read. A change
        the daemon wrote and reloaded itself is no edit for it to reload again."""
        self._models_retry: float = models_retry
        self._models_retry_most: float = models_retry_most
        self._unreached: frozenset[str] = frozenset()
        """The providers whose server the last pass could not reach, still to be tried."""
        self._retrying: asyncio.Task[None] | None = None
        self._mcp: McpServers | None = mcp
        self._mcp_every: float = mcp_every
        self._mcp_rebuilding: bool = False
        """A build for a change of the MCP intents is due: later changes wait for it."""
        self._focus_watch: FocusWatch | None = focus_watch
        self._focused: Focus | None = None
        """The window that last had the focus, while a watch tells it."""
        self._woke_on: Window | None = None
        """The window focused at the last wake, for the utterance it records (D-166)."""
        self._progress: _Progress = _Progress(self)
        self._rule_timer: asyncio.TimerHandle | None = None
        self._config_files: ConfigFiles | None = config_files
        self._watch_every: float = watch_every
        self._users: MicrophoneUsers | None = microphone_users
        self._captures: tuple[Capture, ...] = ()
        self._own_source: str | None = None
        """The source Orfeo's stream was last seen on, to say once when it changes."""
        self._scene: tuple[str, str] | None = None
        """The last scene `scene_set` applied and the profile it left in force, until
        another profile is (D-142). Memory only."""
        self._voice: Narrator | None = voice
        self._voice_error: str | None = None
        """Why the voice did not load the last time it was warmed, until it is again."""
        self._saying: int = 0
        """Voices spawned and not yet over: a hands-free outcome while one is pending
        opens its follow-up window when the last ends (D-106)."""
        self._rewriter: Rewriter | None = rewriter
        self._dictator: Dictator | None = None
        self._warm_up: WarmUp | None = warm_up
        self._supervise: Supervise | None = supervise
        self._models_lock: asyncio.Lock = asyncio.Lock()
        """One pass over the models at a time: a quick second switch waits for the first."""
        self._factory: ExecutorFactory = factory
        executor = factory()
        self._timers: Timekeeper | None = (
            None
            if scheduler is None
            else Timekeeper(executor.clock, scheduler, self._ring, timer_store, _timers_unsaved)
        )
        self._missed: tuple[Timer, ...] = self._restore_timers()
        """Timers that fell due while the daemon was down: `start` rings them."""
        self._todos: TodoKeeper | None = (
            None
            if scheduler is None or todo_store is None
            else TodoKeeper(executor.clock, scheduler, self._ring_todo, todo_store, _todos_unkept)
        )
        self._missed_todos: tuple[ToDo, ...] = self._restore_todos()
        """To-dos that fell due while the daemon was down: `start` rings them."""
        self._executor: Executor = self._wrap(executor)
        self._events: Events = events
        self._sounds: EarconPlayer | None = sounds
        self._session: Session = Session()
        self._lock: asyncio.Lock = asyncio.Lock()
        self._timer: asyncio.TimerHandle | None = None
        self._rulings: dict[str, asyncio.Future[_Ruling]] = {}
        self._sessions_shown: list[Json] = []
        """The running voice sessions as the last `sessions` event showed them (D-171)."""
        """The agent's tool calls held for "confirmo" (D-137), by call id: each hook waits
        on its future for the user's word."""
        self._inbox_shown: list[Json] = []
        """What is held, as the last `inbox` event showed it (D-212), without the time left."""
        self._inbox_cards: dict[str, tuple[dict[str, Json], datetime | None]] = {}
        """What is held as last shown, by id, with when each runs out (D-216): an item
        gone since is decided."""
        self._inbox_ruled: dict[str, Ruling] = {}
        """What the request or utterance being settled did to a held item, by id (D-216)."""
        self._decided: DecidedToday = DecidedToday()
        """Today's decided items (D-216), in memory only."""
        self._tasks: set[asyncio.Task[None]] = set()
        self._started: float = time.monotonic()
        self._speech_factory: SpeechFactory | None = speech
        self._speech: Speech | None = None
        self._audio: Audio = Audio.OFF if speech is None else Audio.LOADING
        self._audio_error: str | None = None
        self._microphone_lost: bool = False
        self._microphone_check: asyncio.Lock = asyncio.Lock()
        self._recorder: Recorder = Recorder()
        self._max_press: float = max_press
        self._pressed: Mode | None = None
        self._press_timer: asyncio.TimerHandle | None = None
        self._clips: list[_Clip] = []
        self._pipeline: asyncio.Lock = asyncio.Lock()
        self._settings: LiveSettings | None = settings
        self._applied: Effective = (
            Effective(DEFAULT_PROFILE, Settings()) if settings is None else settings.effective
        )
        self._speech_settings: Settings = self._applied.settings
        """What speech was built with: a change to these waits for a restart."""
        self._microphone: str | None = None if settings is None else settings.config.microphone
        """The source the microphone was built to record from (`[audio] source`)."""
        self._overrides: Overrides = overrides
        self._wakeword: WakeWordFactory | None = wakeword
        self._wake: Wakeness = Wakeness.OFF
        self._wake_error: str | None = None
        self._paused_by: tuple[str, ...] = ()
        self._wake_loading: str | None = None
        self._wake_load_error: tuple[str, str] | None = None
        self._detector: tuple[str, WakeWordDetector] | None = None
        self._listener: WakeListener | None = None
        self._listener_wake: phases.Wake | None = None
        self._listener_token: object = object()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._latch: LatchedDictation | None = None
        self._latched: int | None = None
        """The latch session in force."""
        self._latch_open: int | None = None
        """The latch session whose segments are still typed: the one in force or the last
        one, until a cancel or an end phrase closes it."""
        self._pressed_at: float = 0.0
        self._pressed_on: Window | None = None
        """The window focused at the press (D-166)."""
        self._tapped: float | None = None
        """When the last dictation tap was let go, in stream seconds."""
        self._swallow_up: bool = False
        """A press that latched or unlatched: its key-up is not a release."""
        self._halt: threading.Event = threading.Event()
        """Set, without the utterance lock, to stop the agent's plan under way (D-116):
        it stops between turns, so whatever set it gets the lock soon after."""
        self._planning: bool = False
        """A plan is under way: set from its thread, cleared when its utterance ends."""
        self._metered: float = -LEVEL_INTERVAL
        """When the microphone's level was last sent, on the microphone's thread (D-139)."""

    def start(self) -> None:
        """Load speech in the background; the socket is already serving."""
        self._loop = asyncio.get_running_loop()
        if self._speech_factory is not None:
            self._spawn(self._load(self._speech_factory))
        if self._edit_watch is not None and self._config_files is not None:
            self._spawn(self._watch_config(self._edit_watch, self._config_files))
        if self._focus_watch is not None:
            self._spawn(self._watch_focus(self._focus_watch))
        self._apply_wake("start")
        self._warm("start")
        self._check_voice("start")
        if self._mcp is not None:
            self._mcp.listen(self._mcp_heard)
            self._spawn(self._probe_mcp("start"))
            self._spawn(self._watch_mcp(self._mcp))
        missed, self._missed = self._missed, ()
        for timer in missed:
            self._ring(timer, missed=True)
        missed_todos, self._missed_todos = self._missed_todos, ()
        self._ring_missed(missed_todos)
        self._spawn(self._adopt_sessions())

    def _ring_missed(self, todos: tuple[ToDo, ...]) -> None:
        """The to-dos that fell due while the daemon was down (D-200): one rings as
        itself; more ring once, counted, since after a week away they could be dozens."""
        if len(todos) == 1:
            self._ring_todo(todos[0], missed=True)
        elif todos:
            first = todos[0]
            title, text = todos_missed_text(len(todos), first.language)
            self._fire(first.id, "todo", title, text, first.language, missed=True)

    async def _adopt_sessions(self) -> None:
        """Run again the voice sessions whose agents outlived the last daemon (D-174):
        herdr kept them, so they run in the background, unfocused, and their tool calls
        are asked again rather than refused as not Orfeo's."""
        conversations = self._executor.conversations
        if conversations is None:
            return
        found = await asyncio.to_thread(conversations.still_running)
        if isinstance(found, Failure):
            _log.warning("running sessions not adopted: %s", found)
            return
        if not found:
            return
        async with self._lock:
            self._settle(self._session.adopted(found, Language.ES))
        _log.info("adopted %d running session(s)", len(found))

    def _warm(self, via: str) -> None:
        """Load the LLM layers in the background (v0.2, D-070, D-090): a cold model
        takes seconds, more than an utterance may wait for it. The supervisor goes
        first (D-112): what the profile no longer uses is unloaded before anything
        loads, even when no layer is on, as in a gaming profile."""
        warm_up, supervise = self._warm_up, self._supervise
        if warm_up is None and supervise is None:
            return

        async def warm() -> None:
            async with self._models_lock:
                if supervise is not None:
                    swap = await asyncio.to_thread(supervise, None)
                    _log_swap(swap, via)
                    self._await_servers(frozenset(swap.unreachable))
                await self._warm_layers(via)

        self._spawn(warm())

    async def _warm_layers(self, via: str) -> None:
        warm_up = self._warm_up
        layers = self._applied.settings.model_layers.values()
        if warm_up is None or not any(layer.active for layer in layers):
            return
        failure = await asyncio.to_thread(warm_up)
        if failure is not None:
            _log.warning("LLM not loaded (%s): %s", via, failure)
        await self._prime(via)

    async def _prime(self, via: str) -> None:
        """Have the slot model read the catalog in force (D-259). Under `_models_lock`."""
        slot = self._executor.slot
        if self._warm_up is None or slot is None:
            return
        failure = await asyncio.to_thread(slot.prime)
        if failure is not None:
            _log.warning("slot LLM not primed (%s): %s", via, failure)

    async def _reprime(self, via: str) -> None:
        """A new executor may offer other intents, so other instructions."""
        async with self._models_lock:
            await self._prime(via)

    def _await_servers(self, unreached: frozenset[str]) -> None:
        """Wait anew for the servers a whole pass could not reach (D-191): whatever an
        earlier pass waited for, this one's settings are the ones in force."""
        self._unreached = unreached
        if self._retrying is not None:
            _ = self._retrying.cancel()
            self._retrying = None
        if unreached:
            _log.info(
                "waiting for %s to answer; trying again from %gs to every %gs",
                ", ".join(sorted(unreached)),
                self._models_retry,
                self._models_retry_most,
            )
            self._retrying = asyncio.create_task(self._retry_servers())
            self._tasks.add(self._retrying)
            self._retrying.add_done_callback(self._tasks.discard)

    async def _retry_servers(self) -> None:
        """Try each server not reached on its own until it answers, quietly: the pass
        that missed it said why, and one that answers says what it loaded. Units are
        not started again, nor anything else a pass failed at: only reaching a server
        is waited for."""
        supervise = self._supervise
        if supervise is None:
            return
        wait = self._models_retry
        while self._unreached:
            await asyncio.sleep(wait)
            wait = min(wait * 2, self._models_retry_most)
            async with self._models_lock:
                reached: set[str] = set()
                for name in sorted(self._unreached):
                    swap = await asyncio.to_thread(supervise, frozenset({name}))
                    if name in swap.unreachable:
                        continue
                    reached.add(name)
                    _log.info("%s answers now", name)
                    _log_swap(swap, "retry")
                self._unreached -= reached
                if reached:
                    await self._warm_layers("retry")
        self._retrying = None

    async def handle(self, request: Request) -> dict[str, Json]:
        match request:
            case TranscriptRequest(text=text, button=button, listing=listing, typed=typed):
                answer = self._transcript(text, button=button, shown=listing, typed=typed)
            case StatusRequest():
                answer = self._status()
            case HistoryRequest() | RepeatRequest():
                answer = self._of_history(request)
            case HelpRequest(lang=lang):
                answer = self._help(Language(lang))
            case SubscribeRequest():
                answer = _refuse("subscribe is handled by the connection")
            case PttDownRequest() | PttUpRequest() | PttCancelRequest() | LatchRequest():
                answer = self._push_to_talk(request)
            case ProfileRequest(name=name):
                answer = self._profile(name)
            case TodoAddRequest() | TodoUndoRequest() | TodosRequest() | TimersRequest():
                answer = self._of_todos(request)
            case (
                ReloadRequest()
                | ConfigGetRequest()
                | ConfigCheckRequest()
                | ConfigSetRequest()
                | ProviderModelsRequest()
                | SecretStoreRequest()
                | PluginsRequest()
            ):
                answer = self._of_settings(request)
            case (
                ToolRequest()
                | TurnAnsweredRequest()
                | SessionFocusRequest()
                | SessionCloseRequest()
            ):
                answer = self._of_sessions(request)
            case ConfirmRequest() | CancelRequest() | MatchRequest() | InboxRequest():
                answer = self._of_app(request)
        return await answer

    def _of_app(
        self, request: ConfirmRequest | CancelRequest | MatchRequest | InboxRequest
    ) -> Coroutine[None, None, dict[str, Json]]:
        """The desktop app's requests (D-212)."""
        match request:
            case ConfirmRequest(held=str() as held_id, option=int() as option):
                return self._answer_option(held_id, option)
            case ConfirmRequest(held=held_id, click=click):
                return self._confirm(held_id, click=click)
            case CancelRequest(held=held_id, click=click):
                if held_id is None:
                    return self._cancel()
                return self._cancel_held(held_id, click=click)
            case MatchRequest(text=text, lang=lang):
                return self._match(text, None if lang is None else Language(lang))
            case InboxRequest():
                return self._inbox()

    def _of_todos(
        self, request: TodoAddRequest | TodoUndoRequest | TodosRequest | TimersRequest
    ) -> Coroutine[None, None, dict[str, Json]]:
        match request:
            case TodosRequest(lang=lang):
                return self._todo_listing(Language(lang))
            case TimersRequest(lang=lang):
                return self._timer_list(Language(lang))
            case TodoAddRequest(title=title, lang=lang, listing=listing):
                return self._todo_add(title, None if lang is None else Language(lang), listing)
            case TodoUndoRequest(todo=todo, listing=listing):
                return self._todo_undo(todo, listing)

    # --- Orfeo's app: its settings (D-211) --------------------------------------------

    def _of_settings(
        self,
        request: ReloadRequest
        | ConfigGetRequest
        | ConfigCheckRequest
        | ConfigSetRequest
        | ProviderModelsRequest
        | SecretStoreRequest
        | PluginsRequest,
    ) -> Coroutine[None, None, dict[str, Json]]:
        desk = self._desk
        match request:
            case ReloadRequest():
                return self._reload("request")
            case _ if desk is None:
                return _refuse("this daemon has no settings to change")
            case ConfigSetRequest(edit=edit):
                return self._config_set(desk, edit)
            case PluginsRequest():
                return self._plugins(desk)
            case _:
                return desk.answer(request)

    async def _config_set(
        self, desk: SettingsDesk, edit: list[SetOperation | ClearOperation]
    ) -> dict[str, Json]:
        """Write the app's fragment, then reload as the `reload` request does; nothing is
        written when the edit has a problem. The watch is told, or it would reload the
        same change again."""
        async with desk.lock:
            checked = await desk.write(edit)
            if checked.fragment is None:
                return refused(checked)
            if self._edit_watch is not None and self._config_files is not None:
                self._edit_watch.taken(await asyncio.to_thread(self._config_files.stamp))
            return await self._reload("app")

    def _plugins(self, desk: SettingsDesk) -> Coroutine[None, None, dict[str, Json]]:
        """The plugins page's data (D-213): the config in force, what the catalog holds
        idle and why, and the MCP servers that need a sign-in."""
        config = None if self._settings is None else self._settings.config
        return desk.plugins(
            () if config is None else config.plugins,
            Privacy() if config is None else config.privacy,
            self._executor.catalog.why_idle,
            () if self._mcp is None else self._mcp.signed_out(),
        )

    def _providers(self) -> Mapping[str, Provider]:
        return {} if self._settings is None else self._settings.config.providers

    # ----------------------------------------------------------------------------------

    def _of_sessions(
        self,
        request: ToolRequest | TurnAnsweredRequest | SessionFocusRequest | SessionCloseRequest,
    ) -> Coroutine[None, None, dict[str, Json]]:
        match request:
            case ToolRequest():
                return self._tool(request)
            case TurnAnsweredRequest(session=session, answer=said):
                return self._turn_answered(session, said)
            case SessionFocusRequest(session=session):
                return self._clicked(session, close=False)
            case SessionCloseRequest(session=session):
                return self._clicked(session, close=True)

    def _of_history(
        self, request: HistoryRequest | RepeatRequest
    ) -> Coroutine[None, None, dict[str, Json]]:
        match request:
            case HistoryRequest(limit=limit):
                return self._history(limit)
            case RepeatRequest(at=at):
                return self._repeat(at)

    def _push_to_talk(
        self, request: PttDownRequest | PttUpRequest | PttCancelRequest | LatchRequest
    ) -> Coroutine[None, None, dict[str, Json]]:
        match request:
            case PttDownRequest(mode=mode):
                return self._ptt_down(Mode(mode))
            case PttUpRequest():
                return self._ptt_up()
            case PttCancelRequest():
                return self._ptt_cancel()
            case LatchRequest():
                return self._latch_request()

    async def close(self) -> None:
        for timer in (self._timer, self._press_timer, self._rule_timer):
            if timer is not None:
                timer.cancel()
        self._stop_timers()
        if self._todos is not None:
            self._todos.close()
        for task in list(self._tasks):
            _ = task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if self._speech is not None:
            await asyncio.to_thread(self._speech.source.stop)
            if self._users is not None:
                await asyncio.to_thread(self._users.stop)
        if self._focus_watch is not None:
            await asyncio.to_thread(self._focus_watch.stop)

    def _build(self) -> Executor:
        return self._wrap(self._factory())

    def _wrap(self, executor: Executor) -> Executor:
        controls = executor.controls
        if controls is not None:
            controls = Guarded(
                controls,
                self._no_microphone,
                voiceless=self._voiceless,
                soundless=self._soundless,
            )
        notifier = UnlessWatched(executor.notifier, self.presence)
        return replace(
            executor,
            notifier=notifier,
            controls=controls,
            timers=self._timers,
            todos=self._todos,
            writing=DictationDesk(lambda: self._dictator, self._latch_from_thread),
            plans=_PlanWatch(self),
            progress=self._progress,
            voice=_Aloud(self),
        )

    # --- timers and reminders (D-085) ---------------------------------------------

    def _ring(self, timer: Timer, *, missed: bool = False) -> None:
        """A timer went off, on the loop: its earcon and event now, its toast (only
        without a UI) in a thread, since notify-send is a process. A `missed` one fell
        due while the daemon was down, and says when it was due (D-103)."""
        if missed:
            title, text = missed_text(timer, self._executor.clock.now())
        else:
            title, text = fired_text(timer)
        kind = "reminder" if timer.reminder else "timer"
        self._fire(timer.id, kind, title, text, timer.language, missed=missed)

    def _fire(  # noqa: PLR0913 - what rang, and how it is shown and said
        self, ident: int, kind: str, title: str, text: str, language: Language, *, missed: bool
    ) -> None:
        event: dict[str, Json] = {
            "event": "timer_fired",
            "id": ident,
            "kind": kind,
            "title": title,
            "text": text,
            "lang": language.value,
        }
        if missed:
            event["missed"] = True
        self._publish(event)
        self._spawn(self._ring_toast(title, text))
        self._say(text, language)

    def _ring_todo(self, todo: ToDo, *, missed: bool = False) -> None:
        """A to-do fell due, on the loop: rung as a reminder is (D-200), and made the
        focus item, so "márcalo como hecho" or "más tarde" act on it."""
        now = self._executor.clock.now().astimezone()
        title, text = todo_missed_text(todo, now) if missed else todo_fired_text(todo)
        self._fire(todo.id, "todo", title, text, todo.language, missed=missed)
        self._spawn(self._focus_rung(todo))

    async def _focus_rung(self, todo: ToDo) -> None:
        async with self._lock:
            now = self._executor.clock.now()
            focused = FocusItem(todo.item(now.astimezone()), now)
            self._settle(self._session.focused_on(focused))

    def _restore_todos(self) -> tuple[ToDo, ...]:
        """Arm the to-dos' alarm; return those that fell due while the daemon was down,
        already marked rung (D-200)."""
        if self._todos is None:
            return ()
        missed = self._todos.restore()
        if isinstance(missed, Failure):
            _todos_unkept(missed)
            return ()
        return missed

    async def _pending_todos(self) -> int | None:
        """How many to-dos are open; None without them, or when they cannot be read."""
        todos = self._todos
        if todos is None:
            return None
        pending = await asyncio.to_thread(todos.pending)
        return None if isinstance(pending, Failure) else len(pending)

    async def _ring_toast(self, title: str, text: str) -> None:
        failure = await asyncio.to_thread(self._executor.notifier.notify, title, text)
        if failure is not None:
            _log.warning("timer toast not shown: %s", failure)

    def _restore_timers(self) -> tuple[Timer, ...]:
        """Pick up the timers a stopped daemon left (D-103); return the missed ones."""
        if self._timers is None:
            return ()
        resumed = self._timers.restore()
        if isinstance(resumed, Failure):
            _log.warning("no timers restored: %s", resumed)
            return ()
        if resumed.book.timers:
            _log.info("%d pending timer(s) restored", len(resumed.book.timers))
        if resumed.dropped:
            each = ", ".join(_timer_name(t) for t in resumed.dropped)
            _log.warning("timer(s) dropped, due more than a day ago: %s", each)
        return resumed.missed

    def _stop_timers(self) -> None:
        """Disarm the timers; say which wait for the next start (or, unsaved, are lost)."""
        if self._timers is None:
            return
        saved = self._timers.saves
        pending = self._timers.close()
        if not pending:
            return
        now = self._executor.clock.now()
        each = ", ".join(f"{_timer_name(t)} ({clock_text(t.left(now))} left)" for t in pending)
        if saved:
            _log.info("%d pending timer(s) kept for the next start: %s", len(pending), each)
        else:
            _log.warning("%d pending timer(s) lost, not saved: %s", len(pending), each)

    # --- the voice (D-096) ------------------------------------------------------------

    def _check_voice(self, via: str) -> None:
        """Load the voice in the background once tts is on, as the wake word is: a cold
        engine would make the first answer wait for a model. Off, it costs nothing."""
        voice = self._voice
        if not self._applied.settings.tts.enabled:
            self._voice_error = None
            return
        if voice is None:
            _log.warning("tts is on (%s), but there is no voice: answers are not said", via)
            return

        async def warm() -> None:
            failure = await asyncio.to_thread(voice.warm)
            if failure is None:
                self._voice_error = None
                return
            _log.warning("voice not loaded (%s): %s", via, failure)
            self._voice_error = str(failure)
            if self._applied.settings.tts.enabled:
                self._publish(
                    {
                        "event": "voice",
                        "enabled": True,
                        "state": "failed",
                        "via": via,
                        "detail": str(failure),
                    }
                )

        self._spawn(warm())

    def _voiceless(self, *, enabled: bool) -> str | None:
        """Why the voice cannot be turned on: no engine to say answers with (D-142). One
        that is there but fails to load says so once warmed, as `voice_error`."""
        if enabled and self._voice is None:
            return "no voice engine: this daemon has none to say answers with"
        return None

    def _soundless(self, *, enabled: bool) -> str | None:
        """Why the earcons cannot be switched: the command line pinned them the other
        way, which wins over a spoken switch (D-057), or none could be written."""
        forced = self._overrides.earcons
        if forced is not None and forced != enabled:
            flag = "--sounds" if forced else "--no-sounds"
            return f"sounds are pinned {'on' if forced else 'off'} by orfeo daemon {flag}"
        if enabled and self._sounds is None:
            return "no earcons: they could not be written at start"
        return None

    def _say(self, text: str, language: Language) -> None:
        """Say `text` aloud if the settings want it and nobody is talking to Orfeo: never
        over a press, latched dictation or a hands-free utterance being recorded. Not
        `Hearing`: that is the utterance this answers, handed over and awaiting its outcome."""
        voice = self._voice
        tts = self._applied.settings.tts
        if voice is None or not text.strip() or not speaks(tts, watched=self.presence.watched):
            return
        if self._talking() is not None:
            return
        self._saying += 1
        self._spawn(self._speak(voice, text, language))

    def _talking(self) -> str | None:
        """Why the voice must not speak now: someone is talking to Orfeo."""
        listener = self._listener
        if self._pressed is not None:
            return f"not while listening ({self._pressed})"
        if self._latched is not None:
            return "not while dictation is latched"
        if listener is not None and isinstance(listener.phase, phases.Listening):
            return "not while an utterance is being recorded"
        return None

    def read_from_thread(self, text: str, language: Language) -> Failure | None:
        """`answer_say` (D-145), from the executor's worker thread: say `text` on the
        loop, as asked, whatever `[tts]` says, and do not wait for the voice."""
        loop = self._loop
        if loop is None:
            return Failure("the daemon is not serving yet")
        return asyncio.run_coroutine_threadsafe(self._read_aloud(text, language), loop).result()

    async def _read_aloud(self, text: str, language: Language) -> Failure | None:
        voice = self._voice
        if voice is None:
            return Failure("no voice to read the answer with")
        if (talking := self._talking()) is not None:
            return Failure(talking)
        self._saying += 1
        self._spawn(self._speak(voice, text, language))
        return None

    async def _speak(self, voice: Narrator, text: str, language: Language) -> None:
        """Say `text`; once no other voice is pending, a follow-up window waiting for
        this one opens (D-106)."""
        try:
            self._publish({"event": "speaking", "state": "started", "lang": language.value})
            said = self._applied.settings.tts.voice(language)
            match await asyncio.to_thread(voice.say, text, language, said):
                case Said(seconds=seconds):
                    end: dict[str, Json] = {"state": "done", "seconds": round(seconds, 2)}
                case Stopped():
                    end = {"state": "stopped"}
                case failure:
                    _log.warning("answer not said: %s", failure)
                    end = {"state": "failed", "detail": str(failure)}
            self._publish({"event": "speaking", **end})
        finally:
            self._saying -= 1
            if self._saying == 0 and self._listener is not None:
                self._listener.voice_ended()

    def _hush(self, via: str) -> bool:
        """Cut the voice off; return whether one was heard."""
        if self._voice is None or not self._voice.stop():
            return False
        _log.debug("voice cut off by %s", via)
        return True

    def _no_microphone(self) -> str | None:
        match self._audio:
            case Audio.OFF:
                return "audio is off"
            case Audio.FAILED:
                return "audio failed"
            case _:
                return None

    def _publish(self, event: dict[str, Json]) -> None:
        self._events.publish(event)
        if self._sounds is None or not self._earcons():
            return
        name, detail = event.get("event"), event.get("outcome", event.get("state"))
        if name == "plan_done":
            detail = event.get("reason")
        mode = event.get("mode")
        if isinstance(name, str):
            earcon = earcon_for(
                name,
                detail if isinstance(detail, str) else None,
                mode if isinstance(mode, str) else None,
                background=event.get("background") is True,
            )
            if earcon is not None:
                self._sounds.play(earcon)

    def plan_stopped(self) -> bool:
        """Whether the plan under way was told to stop (D-116); from its thread."""
        return self._halt.is_set()

    def plan_started(self) -> None:
        """A plan is under way (D-116): a cancel or another utterance now stops it."""
        self._planning = True

    def publish_threadsafe(self, event: dict[str, Json]) -> None:
        """`_publish` from a worker thread: a plan's steps happen in one (D-116)."""
        loop = self._loop
        if loop is None:
            self._publish(event)
        else:
            _ = loop.call_soon_threadsafe(self._publish, event)

    def thinking_threadsafe(self, working: Working) -> None:
        """`thinking` from the worker thread that is about to wait on `working`."""
        loop = self._loop
        if loop is None:
            self._thinking(working)
        else:
            _ = loop.call_soon_threadsafe(self._thinking, working)

    def _thinking(self, working: Working) -> None:
        """Which layer is at work (D-143), to the feedback UIs only: a model layer only
        while the settings in force have it on, with its own provider's trust (which one
        answered is on the outcome); the search with `[search]`'s. Never what it was
        asked."""
        event: dict[str, Json] = {"event": "thinking", "layer": working.value}
        effective = self._applied
        if working is Working.SEARCH:
            if effective.search is not None:
                event["trust"] = effective.search.trust.value
        elif working is not Working.SESSION:
            layer = dict(_model_layers(effective.settings))[working.value]
            provider = effective.providers.get(layer.provider or "")
            if not layer.active or provider is None:
                return
            event["trust"] = provider.trust.value
        self._events.publish(event, ui_only=True)

    def _target(self) -> dict[str, Json]:
        """The focused window's class as a press or a wake starts (D-143), for display."""
        return {} if self._focused is None else {"target": self._focused.window_class}

    def _window(self) -> Window | None:
        """The window focused now, as the focus watch last told it (D-166)."""
        return None if self._focused is None else self._focused.window

    async def _transcript(  # noqa: PLR0913 - the text, and how it came
        self,
        text: str,
        *,
        hands_free: bool = False,
        button: bool = False,
        shown: int | None = None,
        window: Window | None = None,
        typed: bool = False,
    ) -> dict[str, Json]:
        executor = replace(self._executor, hands_free=True) if hands_free else self._executor
        if button:
            executor = replace(executor, button=True, shown=shown)
        if window is not None:
            executor = replace(executor, target=window)
        # Typed in a UI (D-212): heard as words are; its events and entries say so.
        marks: dict[str, Json] = {"typed": True} if typed else {}
        if typed:
            executor = replace(executor, typed=True)
        return await self._hear(text, lambda session: executor.run(text, session), marks)

    async def _todo_add(
        self, title: str, language: Language | None, shown: int | None = None
    ) -> dict[str, Json]:
        """A to-do typed in the list panel (D-201), kept as typed and never heard; the
        open listing of to-dos sent again with it."""
        async with self._lock:
            await self._expire_locked()
            typed = await asyncio.to_thread(
                self._executor.add_typed, title, language, self._session, shown
            )
            if isinstance(typed, Failure):
                return {"ok": False, "error": str(typed)}
            self._settle(typed.session)
        if typed.relisted is not None:
            self._publish({"event": "listing", "listing": listing_body(typed.relisted)})
        return {
            "ok": True,
            "todo": typed.todo.id,
            "title": typed.todo.title,
            "undo_seconds": int(TYPED_UNDO_WINDOW.total_seconds()),
        }

    async def _todo_listing(self, language: Language) -> dict[str, Json]:
        """The app's to-dos (D-214): the open ones as a listing, kept as the last one
        unless the voice still has another open; UIs are told when it replaced one."""
        async with self._lock:
            await self._expire_locked()
            shown = await asyncio.to_thread(self._executor.todos_listed, language, self._session)
            if isinstance(shown, Failure):
                return {"ok": False, "error": str(shown)}
            self._settle(shown.session)
        body = listing_body(shown.listing)
        if shown.relisted:
            self._publish({"event": "listing", "listing": body})
        return {"ok": True, "listing": body}

    async def _timer_list(self, language: Language) -> dict[str, Json]:
        """The app's reminders page (D-214): every pending timer, the one «cancela el
        temporizador» would cancel, and the phrases a button sends to cancel."""
        timers = self._timers
        if timers is None:
            return {"ok": False, "error": "no timers are kept here"}
        now = self._executor.clock.now()
        pending = timers.pending()
        newest = to_cancel(pending, Which.LAST)
        phrases = self._executor.timer_cancel_phrases(language)
        return {
            "ok": True,
            "timers": [_timer_body(timer, now) for timer in pending],
            "last": newest[0].id if newest else None,
            "cancel": {which.value: phrase for which, phrase in phrases.items()},
        }

    async def _todo_undo(self, todo: int, shown: int | None = None) -> dict[str, Json]:
        """The panel's undo of the to-do it just typed (D-201); refused for any other."""
        async with self._lock:
            await self._expire_locked()
            untyped = await asyncio.to_thread(self._executor.undo_typed, todo, self._session, shown)
            if isinstance(untyped, Failure):
                return {"ok": False, "error": str(untyped)}
            self._settle(untyped.session)
        if untyped.relisted is not None:
            self._publish({"event": "listing", "listing": listing_body(untyped.relisted)})
        return {"ok": True, "todo": untyped.todo}

    async def _repeat(self, at: datetime) -> dict[str, Json]:
        """A `repeat` request (D-146): heard as `repeat` is, the entry named by its time."""
        executor = self._executor
        repetition = await asyncio.to_thread(executor.repetition, at)
        if isinstance(repetition, Failure):
            return {"ok": False, "error": str(repetition)}
        return await self._hear(
            repetition.text, lambda session: executor.repeat(repetition, session)
        )

    async def _hear(
        self,
        text: str,
        hear: Callable[[Session], Report],
        marks: Mapping[str, Json] | None = None,
        *,
        refuse: Callable[[Session], Unanswered | Unpicked | None] | None = None,
    ) -> dict[str, Json]:
        # Any utterance stops a plan under way (D-116), then is heard as usual. A click
        # on an option (`refuse` set, D-216) is a request by id, which stops none.
        marks = marks or {}
        if refuse is None:
            self._stop_plan()
        async with self._lock:
            await self._expire_locked()
            if refuse is not None and (refused := refuse(self._session)) is not None:
                return {"ok": False, "error": refused.value}
            self._halt.clear()
            self._publish({"event": "heard", "text": text, **marks})
            held = self._session.question
            self._planning = _goes_on(held)
            try:
                report = await asyncio.to_thread(hear, self._session)
            finally:
                self._planning = False
            self._will_decide(report.ruled)
            ruled = report.execution if isinstance(report.execution, Ruled) else None
            if ruled is not None and ruled.further is None:
                answers = ruled.answers if ruled.allowed else {}
                self._rule(
                    ruled.approving.call,
                    allowed=ruled.allowed,
                    reason=ruled.reason,
                    answers=answers,
                )
            body: dict[str, Json] | None = None
            if ruled is None:
                self._settle(report.session)
            else:
                # Before the next call is asked: a UI closes its held card on this event.
                body = self._report(text, report, [], marks)
                self._settle(report.session, toast=ruled.next_toast, toasted=True)
            if ruled is not None and ruled.further is not None:
                self._announce(ruled.further)
            await self._plan_dropped(held, report.execution)
            restart = self._switched(report.execution)
        if body is None:
            body = self._report(text, report, restart, marks)
        self._listing_changed(report)
        if isinstance(answered := report.execution, Answered) and not answered.private:
            said = answered.spoken or aloud(answered.answer, long=answered.long)
            self._say(said, Language(answered.match.language))
        if isinstance(handled := report.execution, Handled) and handled.said:
            self._say(handled.said, handled.language or Language(handled.match.language))
        if isinstance(acted := report.execution, Acted) and acted.say:
            self._say(acted.say, Language(acted.match.language))
        return {"ok": True, **body}

    def _listing_changed(self, report: Report) -> None:
        """After what an utterance did to the open listing (D-201): the listing again,
        when an action changed it, then the item it picked or acted on, for a UI to
        show in place and highlight."""
        if report.relisted is not None:
            self._publish({"event": "listing", "listing": listing_body(report.relisted)})
        focused = focused_on(report.execution, report.session, self._executor.clock.now())
        if focused is not None:
            self._publish({"event": "focused", **focused})
        if isinstance(answered := report.execution, Answered) and answered.pointed is not None:
            self._publish({"event": "pointed", **pointed_body(answered.pointed)})

    def _report(
        self,
        text: str,
        report: Report,
        restart: list[str],
        marks: Mapping[str, Json] | None = None,
    ) -> dict[str, Json]:
        """Publish what an utterance came to, and return the response's fields."""
        body = outcome(report.execution)
        if restart:
            body["restart"] = list[Json](restart)
        question = report.session.question
        asks = isinstance(report.execution, Asked | Offered) or (
            isinstance(report.execution, Acted) and report.execution.selecting is not None
        )
        if asks and question is not None:
            left = question.left(self._executor.clock.now()).total_seconds()
            body["seconds_left"] = round(left, 1)
        if report.unrecorded is not None:
            body["warning"] = str(report.unrecorded)
        if report.missed is not None:
            body["detail"] = str(report.missed)
        # A UI shows "No entendí «text»" from the event alone, as the toast did.
        heard: dict[str, Json] = {"text": text} if report.execution is None else {}
        shown = ui_fields(report.execution, report.session) | self._pet(report.execution)
        event = {"event": event_name(report.execution), **body, **heard, **shown, **(marks or {})}
        self._publish(event)
        return body

    async def _confirm(self, held_id: str | None = None, *, click: bool = False) -> dict[str, Json]:
        """Confirm the red match held, or the item `held_id` names (D-212); a `click`
        too soon after the hold is refused, the item still held."""
        async with self._lock:
            await self._expire_locked()
            self._halt.clear()
            self._planning = _goes_on(self._session.question)
            try:
                settled: Settled = await asyncio.to_thread(
                    self._executor.confirm_held, self._session, held_id, click=click
                )
            finally:
                self._planning = False
            execution, session = settled.execution, settled.session
            if settled.refused is not None:
                self._settle(session)
                return {"ok": False, "error": settled.refused.value}
            self._will_decide(settled.ruled)
            if isinstance(execution, Ruled):
                # Before the next call is asked: a UI closes its held card on this event.
                self._rule(execution.approving.call, allowed=True)
                body = outcome(execution)
                self._publish({"event": event_name(execution), **body, **self._pet(execution)})
                self._settle(session, toast=execution.next_toast, toasted=True)
                return {"ok": True, **body, **_unrecorded(settled)}
            self._settle(session)
            _ = self._switched(execution)
        if execution is None:
            return {"ok": False, "error": "nothing to confirm"}
        body = outcome(execution) | _unrecorded(settled)
        shown = ui_fields(execution, session) | self._pet(execution)
        self._publish({"event": event_name(execution, confirmed=True), **body, **shown})
        if isinstance(execution, Acted) and execution.say:
            self._say(execution.say, Language(execution.match.language))
        return {"ok": True, **body}

    async def _cancel(self) -> dict[str, Json]:
        stopped = self._stop_plan()
        async with self._lock:
            await self._expire_locked()
            ruled, session = await asyncio.to_thread(
                self._executor.withdraw_approval, self._session
            )
            if ruled is not None:
                self._will_decide(
                    (HeldCall(ruled.approving).id, Ruling(Decision.DENIED, DecidedVia.REQUEST))
                )
                body = outcome(ruled)
                self._publish({"event": "denied", **body, **self._pet(ruled)})
                self._settle(session, toast=ruled.next_toast, toasted=True)
                return {"ok": True, **body}
            dropped, session = await asyncio.to_thread(self._executor.cancel, self._session)
            if dropped is not None:
                denied = Ruling(Decision.DENIED, DecidedVia.REQUEST)
                self._will_decide((HeldQuestion(dropped.pending).id, denied))
            self._settle(session)
        if dropped is None:
            if stopped:
                return {"ok": True, "outcome": "cancelled", "intent": "act"}
            return {"ok": False, "error": "nothing to cancel"}
        body = _dropped(dropped, "cancelled")
        self._publish({"event": "cancelled", **body})
        await self._plan_dropped(dropped.pending, None)
        return {"ok": True, **body}

    # --- the desktop app's requests (D-212) ----------------------------------------

    async def _cancel_held(self, held_id: str, *, click: bool = False) -> dict[str, Json]:
        """Cancel only the item `held_id` names: Orfeo's question dropped, or a voice
        session's tool call denied, asked or queued. A plan under way goes on."""
        async with self._lock:
            await self._expire_locked()
            settled = await asyncio.to_thread(
                self._executor.cancel_held, self._session, held_id, click=click
            )
            if settled.refused is not None:
                return {"ok": False, "error": settled.refused.value}
            self._will_decide(settled.ruled)
            if isinstance(ruled := settled.execution, Ruled):
                self._rule(ruled.approving.call, allowed=False)
                body = outcome(ruled)
                self._publish({"event": "denied", **body, **self._pet(ruled)})
                self._settle(settled.session, toast=ruled.next_toast, toasted=True)
                return {"ok": True, **body}
            self._settle(settled.session)
        dropped = settled.dropped
        if dropped is None:
            return {"ok": False, "error": Unanswered.GONE.value}
        body = _dropped(dropped, "cancelled")
        self._publish({"event": "cancelled", **body})
        await self._plan_dropped(dropped.pending, None)
        return {"ok": True, **body}

    async def _answer_option(self, held_id: str, option: int) -> dict[str, Json]:
        """A click on an option of a choice or of the agent's question asked (D-216):
        heard as its number said is, refused as a confirm's click is, and when refused
        nothing is heard, published or recorded."""
        executor = self._executor

        def refuse(session: Session) -> Unanswered | Unpicked | None:
            return executor.option_refused(session, held_id, option)

        def hear(session: Session) -> Report:
            answered = executor.answer_held(session, held_id, option)
            # `refuse` ran under the same lock, on the same session: it cannot differ.
            if isinstance(answered, Unanswered | Unpicked):
                return Report(None, session=session)
            return answered

        return await self._hear(str(option), hear, {"click": True}, refuse=refuse)

    async def _match(self, text: str, language: Language | None) -> dict[str, Json]:
        """A dry run of the templates alone, as a UI types (D-212): no model is asked,
        nothing runs, nothing is recorded or published, and the session is not read."""
        executor = self._executor
        templates = executor.templates or executor.matcher
        found = await asyncio.to_thread(preview, text, templates)
        if found is None:
            return {"ok": True, "outcome": "no_match"}
        return {"ok": True, **_previewed(found.match, found.argv, language)}

    async def _inbox(self) -> dict[str, Json]:
        """Everything held for the user, each by the id `confirm` and `cancel` name."""
        async with self._lock:
            await self._expire_locked()
            return {"ok": True, "items": self._inbox_items(), "decided": self._decided_today()}

    def _inbox_items(self) -> list[Json]:
        session, now = self._session, self._executor.clock.now()
        signed_out = () if self._mcp is None else self._mcp.signed_out()
        return [self._held_item(item, now) for item in held(session, signed_out, now)]

    def _show_inbox(self) -> None:
        """Publish what is held, to the UIs, when it changed since last shown: the time
        left alone changes nothing."""
        items = self._inbox_items()
        seen = [
            {k: v for k, v in item.items() if k != "seconds_left"}
            for item in items
            if isinstance(item, dict)
        ]
        self._keep_decided(items)
        if seen != self._inbox_shown:
            self._inbox_shown = list[Json](seen)
            # To every subscriber (D-216): the app's bandeja keeps `ui:false` (D-213).
            event: dict[str, Json] = {
                "event": "inbox",
                "items": items,
                "decided": self._decided_today(),
            }
            self._events.publish(event)

    # --- what was decided today (D-216) ----------------------------------------------

    def _will_decide(self, ruled: tuple[str, Ruling] | None) -> None:
        """Note what is being done to a held item, for when it is gone from the inbox."""
        if ruled is not None:
            held_id, ruling = ruled
            self._inbox_ruled[held_id] = ruling

    def _keep_decided(self, items: list[Json]) -> None:
        """Each item shown before and held no more, decided: as the request or utterance
        just settled ruled it, else run out of time or dropped. A sign-in done is no
        decision, and is not kept."""
        now = self._executor.clock.now().astimezone()
        cards: dict[str, tuple[dict[str, Json], datetime | None]] = {}
        for item in items:
            if isinstance(item, dict) and isinstance(held_id := item.get("id"), str):
                left = item.get("seconds_left")
                expires = now + timedelta(seconds=left) if isinstance(left, int | float) else None
                cards[held_id] = (item, expires)
        gone = [
            _decided(body, self._inbox_ruled.get(held_id) or unruled(expires, now), now)
            for held_id, (body, expires) in self._inbox_cards.items()
            if held_id not in cards
        ]
        kept = [one for one in gone if one is not None]
        if kept:
            self._decided = self._decided.kept(kept)
        self._inbox_cards = cards
        self._inbox_ruled.clear()

    def _decided_today(self) -> list[Json]:
        now = self._executor.clock.now().astimezone()
        return [_decided_body(one) for one in self._decided.today(now)]

    def _held_item(self, item: Held, now: datetime) -> dict[str, Json]:
        body: dict[str, Json] = {"id": item.id, "source": source(item).value}
        match item:
            case HeldQuestion(question=question):
                if isinstance(question, Pending):
                    body.update(_held_match(question, now))
                else:
                    body.update(_held_choice(question, now))
            case HeldCall(approving=approving):
                body.update(self._held_call(approving, now))
            case SignIn(plugin=plugin):
                body.update(
                    {
                        "kind": "sign_in",
                        "plugin": plugin,
                        "label": f"{plugin} needs you to sign in",
                        "detail": SignInNeeded(plugin).command,
                        "risk": None,
                        "lang": None,
                    }
                )
        return body

    def _held_call(self, approving: Approving, now: datetime) -> dict[str, Json]:
        """A voice session's tool call held for «confirmo», as its `approving` card
        shows it (D-172): asked now, or queued behind the one asked."""
        session = self._session
        conversation = approving.conversation
        running = session.of(conversation.id)
        language = Language.ES if running is None else running.language
        background = session.focus != conversation.id
        request, asking = approving.request, approving.asking
        asks = _ASKS_FROM if background else _ASKS
        body: dict[str, Json] = {
            "kind": "tool" if asking is None else "question",
            "tool": request.tool,
            "ask": asks[language].format(tool=request.tool, name=conversation.name)
            if asking is None
            else asking.text,
            "detail": request.detail if asking is None else question_shown(asking),
            "risk": Risk.RED.value,
            "lang": language.value,
            "session": conversation.title,
            "pet": self._executor.pet(conversation),
            "background": background,
            "asked": approving is session.approving,
        }
        if asking is not None:
            body["options"] = list[Json](asking.options)
        if approving.deadline is not None:
            body["seconds_left"] = round(approving.left(now).total_seconds(), 1)
        return body

    # --- voice sessions with the coding agent (D-137) --------------------------------

    async def _tool(self, request: ToolRequest) -> dict[str, Json]:
        """The agent's hook asks whether a tool call may run: at once when it only reads,
        else once the user has said "confirmo" (or not), or picked an option of each of
        its questions (D-168). The hook waits; the lock does not. A hook that hangs up
        cancels this, and its call is dropped."""
        try:
            questions = tuple(AgentQuestion(q.text, tuple(q.options)) for q in request.questions)
        except ConversationError as error:
            return _gate(allowed=False, reason=f"Orfeo cannot ask this question: {error}")
        call = ToolCall(request.tool, request.detail, questions)
        try:
            # Shielded: a hang-up mid-way must not leave the session half adopted.
            held = await asyncio.shield(self._hold(call, request))
            if not isinstance(held, asyncio.Future):
                return held
            allowed, reason, answers = await held
        except asyncio.CancelledError:
            self._spawn(self._abandon(request.call))
            raise
        return _gate(allowed=allowed, reason=reason, answers=answers)

    async def _hold(
        self, call: ToolCall, request: ToolRequest
    ) -> dict[str, Json] | asyncio.Future[_Ruling]:
        """The gate's answer when it is given at once, else the future its ruling sets."""
        async with self._lock:
            await self._expire_locked()
            gate, session = await asyncio.to_thread(
                self._executor.tool, self._session, call, request.call, request.session
            )
            if gate.allowed is not None:
                return _gate(allowed=gate.allowed, reason=gate.reason)
            future: asyncio.Future[_Ruling] = asyncio.get_running_loop().create_future()
            self._rulings[request.call] = future
            asked = session.approving
            toasted = asked is not None and asked.call == request.call
            self._settle(session, toast=gate.toast_failure, toasted=toasted)
        return future

    async def _abandon(self, call: str) -> None:
        """The hook waiting on `call` hung up: Claude Code has denied the call already,
        so it is dropped, and the next asked if it was the one asked."""
        async with self._lock:
            ruled, session = await asyncio.to_thread(
                self._executor.abandon_approval, self._session, call
            )
            if ruled is None:
                self._settle(session)
                return
            self._publish({"event": "denied", **outcome(ruled), **self._pet(ruled)})
            self._settle(session, toast=ruled.next_toast, toasted=True)

    def _announce(self, approving: Approving, toast_failure: Failure | None = None) -> None:
        """Show the held call, or its question with numbered options, and say it, in the
        language of the session that asks: a background one by its name (D-169)."""
        session = self._session
        conversation = approving.conversation
        running = session.of(conversation.id)
        language = Language.ES if running is None else running.language
        background = session.focus != conversation.id
        now = self._executor.clock.now()
        asking = approving.asking
        request = approving.request
        self._publish(
            {
                "event": "approving",
                "tool": request.tool,
                "detail": request.detail if asking is None else question_shown(asking),
                "session": conversation.title,
                "pet": self._executor.pet(conversation),
                "background": background,
                "seconds_left": round(approving.left(now).total_seconds(), 1),
                "lang": language.value,
                **({} if asking is None else {"options": list[Json](asking.options)}),
                **({} if toast_failure is None else {"toast": str(toast_failure)}),
            }
        )
        if asking is None:
            asks = _ASKS_FROM if background else _ASKS
            self._say(asks[language].format(tool=request.tool, name=conversation.name), language)
        else:
            self._say(question_aloud(asking, language), language)
        if background and self._listener is not None:
            # The one way the wake word reaches a session (D-171): its answer.
            self._listener.invite(voiced=self._saying > 0)

    async def _turn_answered(self, conversation_id: str, answer: str) -> dict[str, Json]:
        """The agent's turn ended (its Stop hook): show the answer whole, say it short; a
        background session's is kept unheard and toasted instead (D-169)."""
        executor = self._executor
        async with self._lock:
            self._session = self._session.working(conversation_id, busy=False)
            self._show_sessions()
            session = self._session
        summary = await asyncio.to_thread(executor.turn_summary, session, conversation_id, answer)
        async with self._lock:
            # As the session stands now: its focus may have moved, or a turn gone to it.
            turned = await asyncio.to_thread(
                executor.turn_delivered, self._session, conversation_id, answer, summary
            )
            now = executor.clock.now()
            conversation = turned.conversation
            if turned.background and conversation is not None:
                unheard = Unheard(turned.answer, turned.said, now)
                self._session = self._session.unheard(conversation.id, unheard)
            else:
                shown = Shown(turned.answer, turned.language, now, long=True)
                self._session = self._session.showed(shown)
            self._show_sessions()
        if turned.summary_failure is not None:
            _log.warning("session answer not summarized: %s", turned.summary_failure)
        self._publish(
            {
                "event": "answered",
                "intent": "session_open",
                "question": "",
                "answer": turned.answer,
                "long": True,
                "trust": Trust.CLOUD.value,
                "lang": turned.language.value,
                "session": None if conversation is None else conversation.title,
                **({} if conversation is None else {"pet": self._executor.pet(conversation)}),
                "current": turned.current,
                "background": turned.background,
                **({} if turned.toast_failure is None else {"toast": str(turned.toast_failure)}),
            }
        )
        if turned.current:
            self._say(turned.said, turned.language)
        return {"ok": True, "said": turned.said if turned.current else ""}

    async def _clicked(self, conversation_id: str, *, close: bool) -> dict[str, Json]:
        """A UI's click on a running session (D-171): focus it, saying what it left
        unheard, or close it. No open question is answered by it."""
        async with self._lock:
            await self._expire_locked()
            executor = self._executor
            act = executor.close_session if close else executor.focus_session
            execution, session = await asyncio.to_thread(act, self._session, conversation_id)
            if execution is None:
                return {"ok": False, "error": "no such session runs"}
            self._settle(session)
        body = outcome(execution)
        self._publish({"event": event_name(execution), **body, **ui_fields(execution, session)})
        if isinstance(execution, Handled) and execution.said:
            self._say(execution.said, execution.language or Language(execution.match.language))
        return {"ok": True, **body}

    # --- the agent's plans (D-116) --------------------------------------------------

    def _stop_plan(self) -> bool:
        """Stop the plan under way, if one is; return whether one was."""
        if not self._planning:
            return False
        self._halt.set()
        return True

    async def _plan_dropped(self, held: Question | None, execution: Execution | None) -> None:
        """A plan whose step waited for a confirmation, or whose question waited for an
        answer (D-249), that did not come ends there: say so, and keep it (D-230), unless
        the plan went on (a confirmation) or said it already."""
        if isinstance(held, Choosing | None) or held.plan is None:
            return
        if isinstance(execution, Acted) or self._session.question is held:
            return
        course = held.plan
        self._publish(
            {
                "event": "plan_done",
                "reason": PlanEnd.DENIED.value,
                "intent": course.act.intent.id,
                "steps": course.actions,
                "lang": course.act.language,
            }
        )
        unkept = await asyncio.to_thread(self._executor.plan_dropped, held)
        if unkept is not None:
            _log.warning("%s", unkept)

    async def _status(self) -> dict[str, Json]:
        await self._keep_microphone()
        executor, session = self._executor, self._session
        now = executor.clock.now()
        question = session.question
        waiting: dict[str, Json] | None = None
        if question is not None and not question.expired(now):
            waiting = {
                "intent": question_text(question),
                "action": _question_action(question),
                "lang": question_matches(question)[0].language,
                **_plan_of(question),
                "seconds_left": round(question.left(now).total_seconds(), 1),
                **_choice_kind(question),
            }
        undoable = session.undoable
        return {
            "ok": True,
            "state": "idle" if waiting is None else "pending",
            "pending": waiting,
            "undo": None if undoable is None else undoable.intent.id,
            "catalog": len(executor.catalog),
            "uptime": round(time.monotonic() - self._started, 1),
            "audio": Audio.LISTENING if self._listening else self._audio,
            "mode": LATCHED if self._latched is not None else self._pressed,
            **({} if self._audio_error is None else {"audio_error": self._audio_error}),
            "wake_word": self._wake_status(),
            **({} if self._wake_error is None else {"wake_error": self._wake_error}),
            **({"wake_paused_by": list[Json](self._paused_by)} if self._paused_by else {}),
            "profile": self._applied.profile,
            "profile_auto": self._applied.auto,
            "layers": _layers(self._applied),
            "timers": 0 if self._timers is None else len(self._timers.pending()),
            "todos": await self._pending_todos(),
            "sessions": self._sessions(),
            **({} if self._mcp is None else _mcp_status(self._mcp)),
            "speaking": self._voice is not None and self._voice.speaking,
            **self._toggles(),
        }

    def _toggles(self) -> dict[str, Json]:
        """What the popout's tiles and toggles show (D-142): the microphone's source,
        the voice and the earcons in force, and the scenes, each with the first way it
        is said: what a button puts in `scene_set`'s slot."""
        body: dict[str, Json] = {}
        if self._microphone is not None:
            body["source"] = self._microphone
        if self._own_source is not None:
            body["source_in_use"] = self._own_source
        body["voice"] = self._voice_on(self._applied)
        if self._voice_error is not None and self._applied.settings.tts.enabled:
            body["voice_error"] = self._voice_error
        body["sounds"] = self._sounds_on(self._applied)
        body["sounds_forced"] = self._forced
        scenes = self._applied.scenes
        body["scenes"] = list[Json](sorted(scenes))
        body["scene_phrases"] = {name: scenes[name].said[0] for name in sorted(scenes)}
        scene = self._scene
        if scene is not None and scene[0] in scenes and scene[1] == self._applied.profile:
            body["scene"] = scene[0]
        return body

    async def _history(self, limit: int) -> dict[str, Json]:
        try:
            entries = await asyncio.to_thread(self._executor.history.recent, limit)
        except OSError as error:
            return {"ok": False, "error": f"cannot read history: {error.strerror or error}"}
        catalog = self._executor.catalog
        return {"ok": True, "entries": [_entry(e, catalog) for e in entries]}

    async def _help(self, language: Language) -> dict[str, Json]:
        catalog = self._executor.catalog
        intents: list[Json] = [
            {
                "id": entry.intent_id,
                "risk": catalog.get(entry.intent_id).risk.value,
                "phrases": list(entry.phrases),
            }
            for entry in cheat_sheet(catalog, language)
        ]
        return {"ok": True, "lang": language.value, "intents": intents}

    async def _reload(self, via: str) -> dict[str, Json]:
        """config.toml and state.toml first, since the catalog's profile names come from
        them; then manifests and apps. A bad config changes nothing at all. Executors and
        models are swapped, never changed: an utterance holds the lock, so it finishes on
        the executor it began with, and an LLM call already made finishes on its chain."""
        restart: list[str] = []
        async with self._lock:
            if self._settings is not None:
                problems = await asyncio.to_thread(self._settings.reload)
                if problems is not None:
                    return self._not_reloaded(
                        "config.toml has problems; keeping the settings in force",
                        [str(p) for p in problems],
                        via,
                    )
                restart = self._adopt("reload")
            try:
                executor = await asyncio.to_thread(self._build)
            except CatalogLoadError as error:
                return self._not_reloaded(
                    "the catalog has problems; keeping the one already loaded",
                    [str(p) for p in error.problems],
                    via,
                )
            self._executor = executor
        self._spawn(self._reprime(via))
        if self._mcp is not None:
            # A plugin enabled or edited has a server to check now.
            self._spawn(self._probe_mcp("reload"))
        size = len(executor.catalog)
        profile = self._applied.profile
        self._publish({"event": "reloaded", "catalog": size, "profile": profile, "via": via})
        body: dict[str, Json] = {"ok": True, "catalog": size, "profile": profile}
        if self._applied.problems:
            body["warnings"] = list[Json](self._applied.problems)
        if restart:
            body["restart"] = list[Json](restart)
        return body

    def _not_reloaded(self, error: str, problems: list[str], via: str) -> dict[str, Json]:
        """Every problem goes to the log and in a `reload_failed` event; an edit noticed
        by the watch has no one asking, so it also gets a toast (only without a UI)."""
        _log.warning("not reloaded (%s): %s", via, error)
        for problem in problems:
            _log.warning("%s", problem)
        listed = list[Json](problems)
        self._publish({"event": "reload_failed", "error": error, "problems": listed, "via": via})
        if via == "watch":
            self._spawn(self._reload_toast(error, problems))
        return {"ok": False, "error": error, "problems": listed}

    async def _reload_toast(self, error: str, problems: list[str]) -> None:
        body = "\n".join([error, *problems])
        failure = await asyncio.to_thread(self._executor.notifier.notify, "Orfeo", body)
        if failure is not None:
            _log.warning("reload toast not shown: %s", failure)

    async def _watch_config(self, watch: EditWatch, files: ConfigFiles) -> None:
        """Reload once an edit of the config files has settled (D-113)."""
        while True:
            await asyncio.sleep(self._watch_every)
            stamp = await asyncio.to_thread(files.stamp)
            if watch.seen(stamp, time.monotonic()):
                _log.info("config edited; reloading")
                try:
                    _ = await self._reload("watch")
                except Exception:  # noqa: BLE001 - the watch must outlive one bad reload
                    _log.exception("reload after an edit failed")

    # --- MCP servers (D-181) ---------------------------------------------------------

    async def _probe_mcp(self, via: str, *, idle_only: bool = False) -> None:
        """Check the MCP servers, each with an idle intent or all, in a thread: each is a
        connection bounded by its timeout. A change is heard through `_mcp_heard`."""
        servers = self._mcp
        if servers is None:
            return
        try:
            _ = await asyncio.to_thread(servers.probe, idle_only=idle_only)
        except Exception:  # noqa: BLE001 - a probe that broke must not take the daemon down
            _log.exception("MCP servers not checked (%s)", via)

    async def _watch_mcp(self, servers: McpServers) -> None:
        """Check again, every `mcp_every` seconds, a server with an intent idle."""
        while True:
            await asyncio.sleep(self._mcp_every)
            if servers.waiting():
                await self._probe_mcp("timer", idle_only=True)

    def _mcp_heard(self, change: McpChange) -> None:
        """From the thread that probed or called: the loop takes it."""
        loop = self._loop
        if loop is not None and not loop.is_closed():
            _ = loop.call_soon_threadsafe(self._mcp_changed, change)

    def _mcp_changed(self, change: McpChange) -> None:
        for name in change.signed_out:
            needed = SignInNeeded(name)
            reason = needed.reason
            _log.warning("mcp %s: %s", name, reason)
            event = {"event": "sign_in_needed", "plugin": name, "detail": reason}
            self._publish({**event, "command": needed.command})
            self._spawn(self._mcp_toast(f"{name}: {reason}"))
        if not self._mcp_rebuilding:
            self._mcp_rebuilding = True
            self._spawn(self._mcp_rebuild())
        self._show_inbox()

    async def _mcp_toast(self, text: str) -> None:
        failure = await asyncio.to_thread(self._executor.notifier.notify, "Orfeo", text)
        if failure is not None:
            _log.warning("MCP toast not shown: %s", failure)

    async def _mcp_rebuild(self) -> None:
        """Which MCP intents are idle changed: the executor is built anew, as a reload
        builds it, so no model is offered one that cannot call its tool, and the cheat
        sheet follows (D-151). An utterance under way finishes on the one it began with."""
        async with self._lock:
            self._mcp_rebuilding = False
            try:
                executor = await asyncio.to_thread(self._build)
            except CatalogLoadError as error:
                _log.warning("catalog not rebuilt for the MCP servers: %s", error)
                return
            self._executor = executor
        self._spawn(self._reprime("mcp"))
        size, profile = len(executor.catalog), self._applied.profile
        self._publish({"event": "reloaded", "catalog": size, "profile": profile, "via": "mcp"})

    # --- settings and profiles (D-057, D-061) -------------------------------------

    async def _profile(self, name: str | None) -> dict[str, Json]:
        settings = self._settings
        if settings is None:
            return {"ok": False, "error": "this daemon runs without config.toml settings"}
        restart: list[str] = []
        if name is not None:
            async with self._lock:
                failure = await asyncio.to_thread(settings.set_profile, name)
                if failure is not None:
                    return {"ok": False, "error": str(failure)}
                restart = self._adopt("profile")
        body: dict[str, Json] = {
            "ok": True,
            "profile": self._applied.profile,
            "auto": self._applied.auto,
            "profiles": list[Json](settings.names),
        }
        if restart:
            body["restart"] = list[Json](restart)
        return body

    def _switched(self, execution: Execution | None) -> list[str]:
        """Adopt what a profile, scene or wake-word meta intent just changed. A scene
        whose step failed has switched its profile all the same (D-112)."""
        if not isinstance(execution, Handled | Failed):
            return []
        kind = _kind(execution.match)
        via = None if kind is None else _SWITCHES.get(kind)
        if via is None or (isinstance(execution, Failed) and kind is not MetaKind.SCENE_SET):
            return []
        restart = self._adopt(via)
        if kind is MetaKind.SCENE_SET:
            name = execution.match.slots.get(SCENE_SLOT)
            done = isinstance(execution, Handled) and isinstance(name, str)
            self._scene = (str(name), self._applied.profile) if done else None
        return restart

    def _adopt(self, via: str) -> list[str]:
        """Put the settings now in force to work, at once; return the keys whose change
        waits for a restart."""
        if self._settings is None:
            return []
        before, after = self._applied, self._settings.effective
        self._applied = after
        for problem in after.problems:
            _log.warning("%s", problem)
        if after.profile != before.profile or after.auto != before.auto:
            if via == "auto":
                _log.info("profile %s (auto rule)", after.profile)
            self._publish({"event": "profile", "name": after.profile, "auto": after.auto})
        if _models(after) != _models(before):
            self._warm(via)
        if after.settings.tts != before.settings.tts:
            if not speaks(after.settings.tts, watched=self.presence.watched):
                _ = self._hush(via)
            self._check_voice(via)
        if (voice := self._voice_on(after)) != self._voice_on(before):
            self._publish({"event": "voice", "enabled": voice, "via": via})
        if (sounds := self._sounds_on(after)) != self._sounds_on(before):
            self._publish(
                {"event": "sounds", "enabled": sounds, "via": via, "forced": self._forced}
            )
        if self._scene is not None and self._scene[1] != after.profile:
            self._scene = None
        self._apply_wake(via)
        restart = self._restart_needed()
        if restart:
            _log.warning("%s change at the next restart", ", ".join(restart))
        self._arm_rule()
        return restart

    # --- the profile auto-rule (D-117) --------------------------------------------

    async def _watch_focus(self, watch: FocusWatch) -> None:
        loop = asyncio.get_running_loop()

        def sink(focus: Focus | None) -> None:
            _ = loop.call_soon_threadsafe(self._on_focus, focus)

        failure = await asyncio.to_thread(watch.start, sink)
        if failure is not None:
            _log.warning(
                "the profile auto-rule and the OSD's target will not follow the focus: %s", failure
            )

    def _on_focus(self, focus: Focus | None) -> None:
        self._focused = focus if focus is not None and focus.window_class else None
        if self._settings is None:
            return
        self._settings.focused(focus)
        self._follow_rule()

    def _on_rule_due(self) -> None:
        self._rule_timer = None
        if self._settings is None:
            return
        self._settings.rule_due()
        self._follow_rule()

    def _follow_rule(self) -> None:
        """Adopt the profile the rule put in force or let go, if it did."""
        if self._settings is not None and self._settings.effective != self._applied:
            _ = self._adopt("auto")
        else:
            self._arm_rule()

    def _arm_rule(self) -> None:
        """Look again when the rule's grace ends; a newer look replaces the timer."""
        if self._rule_timer is not None:
            self._rule_timer.cancel()
            self._rule_timer = None
        settings, loop = self._settings, self._loop
        wait = None if settings is None else settings.rule_wait
        if wait is None or loop is None:
            return
        self._rule_timer = loop.call_later(wait, self._on_rule_due)

    def _restart_needed(self) -> list[str]:
        """Speech is built once (models on a device, a typer): what it was built with
        changes only when the daemon restarts."""
        if self._speech_factory is None:
            return []
        loaded, now = self._speech_settings, self._applied.settings
        keys: list[str] = []
        if self._overrides.device is None and loaded.stt.device != now.stt.device:
            keys.append("stt.device")
        if loaded.dictation.paste_classes != now.dictation.paste_classes:
            keys.append("dictation.paste_classes")
        if loaded.dictation.chat_classes != now.dictation.chat_classes:
            keys.append("dictation.chat.classes")
        if self._settings is not None and self._settings.config.microphone != self._microphone:
            keys.append("audio.source")
        return keys

    def _earcons(self) -> bool:
        forced = self._overrides.earcons
        return self._applied.settings.earcons if forced is None else forced

    @property
    def _forced(self) -> bool:
        """Whether the command line pinned the earcons, over config and state."""
        return self._overrides.earcons is not None

    def _voice_on(self, effective: Effective) -> bool:
        """Whether answers are said in `effective`: tts on, and a voice to say them."""
        return self._voice is not None and effective.settings.tts.enabled

    def _sounds_on(self, effective: Effective) -> bool:
        """Whether earcons play in `effective`: the command line's word over the
        settings', and the sounds written."""
        forced = self._overrides.earcons
        wanted = effective.settings.earcons if forced is None else forced
        return self._sounds is not None and wanted

    # --- the wake word (D-058, D-059, D-061) --------------------------------------

    def _wake_status(self) -> str:
        listener = self._listener
        if self._wake is not Wakeness.READY or listener is None:
            return self._wake.value
        match listener.phase:
            case phases.Listening():
                return "listening"
            case phases.Hearing() | phases.Voicing():
                return "hearing"
            case phases.Following():
                return "following"
            case phases.Asleep() | phases.Pressed():
                return "asleep"

    def _set_wake(
        self,
        state: Wakeness,
        via: str,
        error: str | None = None,
        paused_by: tuple[str, ...] = (),
    ) -> None:
        if (state, error, paused_by) == (self._wake, self._wake_error, self._paused_by):
            return
        self._wake, self._wake_error, self._paused_by = state, error, paused_by
        event: dict[str, Json] = {
            "event": "wake_word",
            "state": self._wake_status(),
            "enabled": self._applied.settings.wake_word.enabled,
            "via": via,
        }
        if error is not None:
            event["detail"] = error
        if paused_by:
            event["paused_by"] = list[Json](paused_by)
        self._publish(event)

    def _apply_wake(self, via: str, *, retry: bool = True) -> None:
        """Make the wake word match the settings: off, loading its detector, listening
        with the settings' threshold and follow-up, or failed and why."""
        wanted = self._applied.settings.wake_word
        if not wanted.enabled:
            if self._listener is not None:
                self._listener.disable()
            self._set_wake(Wakeness.OFF, via)
            return
        speech = self._speech
        if self._audio is Audio.OFF or self._audio is Audio.FAILED:
            reason = "audio is off" if self._audio is Audio.OFF else "audio failed"
            self._set_wake(Wakeness.FAILED, via, reason)
            return
        if speech is None:
            self._set_wake(Wakeness.LOADING, via)
            return
        if self._detector is None or self._detector[0] != wanted.model:
            self._load_detector(wanted.model, via, retry=retry)
            return
        wake = phases.Wake(threshold=wanted.threshold, follow_up=wanted.follow_up_seconds)
        listener = self._listener
        if listener is None or self._listener_wake != wake:
            self._listener_token = token = object()
            self._listener_wake = wake
            detector = self._detector[1]
            sink = self._wake_sink(token)
            listener = self._listener = WakeListener(detector, speech.detector, sink, wake=wake)
        paused_by = self._mic_holders()
        if paused_by:
            listener.disable()
            self._set_wake(Wakeness.PAUSED, via, paused_by=paused_by)
            return
        # Only when off: turning on a listener already on would drop what it records.
        if not listener.enabled:
            listener.enable()
        self._set_wake(Wakeness.READY, via)

    def _mic_holders(self) -> tuple[str, ...]:
        """The apps whose recording pauses the wake word now (D-109)."""
        wanted = self._applied.settings.wake_word
        if not wanted.pause_for_apps:
            return ()
        return holders(self._captures, wanted.ignore_apps)

    def _users_sink(self) -> Callable[[tuple[Capture, ...]], None]:
        """Called on the watcher's thread: hand the list to the loop."""
        loop = self._loop
        assert loop is not None  # noqa: S101 - set in `start`, before audio loads

        def sink(captures: tuple[Capture, ...]) -> None:
            _ = loop.call_soon_threadsafe(self._on_captures, captures)

        return sink

    def _on_captures(self, captures: tuple[Capture, ...]) -> None:
        """Pause or resume the wake word as apps take and leave a microphone. Only a
        listening or paused one: an off, loading or failed one has nothing to pause."""
        self._captures = captures
        self._check_source(captures)
        if self._wake in {Wakeness.READY, Wakeness.PAUSED} and (
            self._mic_holders() != self._paused_by
        ):
            self._apply_wake("microphone")

    def _check_source(self, captures: tuple[Capture, ...]) -> None:
        """Say once when the microphone records from another source than `[audio]
        source`: PipeWire falls back to the default source when that one is missing,
        and then nothing cancels the echo."""
        found = own_source(captures)
        if found is None or found == self._own_source:
            return
        self._own_source = found
        wanted = self._microphone
        if wanted is not None and found != wanted:
            _log.warning(
                "the microphone records from %s, not %s ([audio] source): is that source loaded?",
                found,
                wanted,
            )
        else:
            _log.info("the microphone records from %s", found)

    def _load_detector(self, model: str, via: str, *, retry: bool) -> None:
        failed = self._wake_load_error
        if not retry and failed is not None and failed[0] == model:
            self._set_wake(Wakeness.FAILED, via, failed[1])
            return
        if self._wakeword is None:
            self._set_wake(Wakeness.FAILED, via, "no wake word detector")
            return
        if self._wake_loading != model:
            self._wake_loading, self._wake_load_error = model, None
            self._spawn(self._load_wake(self._wakeword, model, via))
        self._set_wake(Wakeness.LOADING, via)

    async def _load_wake(self, factory: WakeWordFactory, model: str, via: str) -> None:
        try:
            detector = await asyncio.to_thread(factory, model)
        except Exception as error:  # noqa: BLE001 - a bad wake model leaves push-to-talk working
            _log.exception("the wake word model %s did not load", model)
            if self._wake_loading == model:
                self._wake_loading = None
                self._wake_load_error = (model, f"{type(error).__name__}: {error}")
                self._apply_wake(via, retry=False)
            return
        if self._wake_loading != model:
            return
        self._wake_loading = None
        self._detector = (model, detector)
        self._listener = None
        _log.info("wake word %s loaded", model)
        self._apply_wake(via)

    def _wake_sink(self, token: object) -> Callable[[WakeEvent], None]:
        """The listener calls this with its lock held, from the microphone's thread or
        ours: hand the event to the loop and return at once."""
        loop = self._loop
        assert loop is not None  # noqa: S101 - set in `start`, before any listener

        def sink(event: WakeEvent) -> None:
            _ = loop.call_soon_threadsafe(self._on_wake, token, event)

        return sink

    def _on_wake(self, token: object, event: WakeEvent) -> None:
        listener = self._listener
        if token is not self._listener_token or listener is None:
            return
        match event:
            case Woke():
                self._woke_on = self._window()
                self._publish({"event": "wake", **self._target()})
            case Utterance(pcm=pcm, needs_wake_phrase=needs):
                # A follow-up has no wake to mark its start: the focus as it ends stands in.
                window = self._woke_on if needs else self._window()
                self._woke_on = None
                clip = _Clip(Mode.COMMAND, pcm, woken=_Woken(listener, needs), window=window)
                self._clips.append(clip)
                self._spawn(self._process(clip))
                seconds = round(duration(pcm), 2)
                self._publish({"event": "transcribing", "mode": clip.label, "seconds": seconds})
            case GaveUp():
                self._publish({"event": "gave_up"})
            case FollowUp(seconds=seconds):
                self._publish({"event": "follow_up", "open": True, "seconds": seconds})
            case FollowUpEnded():
                self._publish({"event": "follow_up", "open": False})

    def _feed(self, chunk: bytes) -> None:
        """The microphone's sink, on its thread: every chunk to the push-to-talk buffer,
        latched dictation and the wake word. A wake word that breaks must not stop the
        microphone."""
        self._recorder.feed(chunk)
        self._feed_latch(chunk)
        listener = self._listener
        self._meter(chunk, listener)
        if listener is None:
            return
        if self._voice is not None and self._voice.hushed():
            listener.skip()
            return
        try:
            listener.feed(chunk)
        except Exception as error:  # noqa: BLE001 - push-to-talk keeps the microphone
            _log.exception("the wake word stopped")
            if self._listener is listener:
                self._listener = None
            if self._loop is not None:
                reason = f"{type(error).__name__}: {error}"
                _ = self._loop.call_soon_threadsafe(self._wake_broke, reason)

    def _meter(self, chunk: bytes, listener: WakeListener | None) -> None:
        """The microphone's level, on its thread, to the feedback UIs only and at most
        every `LEVEL_INTERVAL` (D-139): while a press is held, or the wake word records
        the order it woke for. Nothing is measured while no UI watches."""
        loop = self._loop
        if loop is None or not self.presence.watched:
            return
        woken = listener is not None and isinstance(listener.phase, phases.Listening)
        if self._pressed is None and not woken:
            return
        now = time.monotonic()
        if now - self._metered < LEVEL_INTERVAL:
            return
        self._metered = now
        event: dict[str, Json] = {"event": "level", "levels": list[Json](levels(chunk))}
        _ = loop.call_soon_threadsafe(self._show_level, event)

    def _show_level(self, event: dict[str, Json]) -> None:
        self._events.publish(event, ui_only=True)

    def _wake_broke(self, reason: str) -> None:
        self._detector = None
        self._set_wake(Wakeness.FAILED, "audio", reason)

    def _wake_phrases(self) -> tuple[str, ...]:
        phrases = self._applied.settings.wake_word.phrases
        return tuple(dict.fromkeys(p for language in Language for p in phrases.get(language, ())))

    # --- push-to-talk (D-051) -----------------------------------------------------

    async def _load(self, factory: SpeechFactory) -> None:
        try:
            speech = await asyncio.to_thread(factory)
            await asyncio.to_thread(warm_up, speech)
        except Exception as error:  # noqa: BLE001 - without models audio is off; the daemon stays up
            _log.exception("speech did not load")
            self._audio_failed(f"{type(error).__name__}: {error}")
            return
        failure = await asyncio.to_thread(speech.source.start, self._feed)
        if failure is not None:
            self._audio_failed(f"microphone: {failure}")
            return
        self._speech = speech
        executor = self._executor
        text = None
        if self._rewriter is not None:
            text = TextTools(
                self._rewriter,
                speech.windows,
                self._tidy_classes,
                speech.selection,
                speech.primary,
                speech.store,
                self._progress,
            )
        self._dictator = Dictator(
            speech.typer,
            speech.clipboard,
            executor.notifier,
            executor.clock,
            text=text,
        )
        self._latch = LatchedDictation(speech.detector, self._latch_sink())
        self._audio = Audio.READY
        _log.info("audio ready")
        self._publish({"event": "audio", "state": Audio.READY})
        if self._users is not None:
            failure = await asyncio.to_thread(self._users.start, self._users_sink())
            if failure is not None:
                _log.warning("the wake word will not pause for other apps: %s", failure)
        self._apply_wake("start")

    def _tidy_classes(self) -> frozenset[str]:
        """Read from the dictation's worker thread: a profile switch applies at once."""
        return self._applied.settings.clean_classes

    async def _keep_microphone(self) -> None:
        """pw-record stops when PipeWire restarts or the device goes away (D-051). When
        that is noticed, start it again once; if it will not start, or stops at once,
        audio has failed until a later check finds the microphone back (D-258)."""
        speech = self._speech
        if speech is None or speech.source.running:
            return
        async with self._microphone_check:
            lost = self._microphone_lost
            if speech.source.running or (self._audio is not Audio.READY and not lost):
                return
            if not lost:
                _log.warning("the microphone stopped; starting it again")
            await asyncio.to_thread(speech.source.stop)
            failure = await asyncio.to_thread(speech.source.start, self._feed)
            if failure is None and not await self._microphone_settles(speech):
                failure = Failure("nothing to record from (see `wpctl status`)")
            self._microphone_lost = failure is not None
            if failure is not None and not lost:
                self._audio_failed(f"microphone stopped: {failure}")
            elif failure is None and lost:
                _log.info("the microphone is back")
                self._audio, self._audio_error = Audio.READY, None
                self._publish({"event": "audio", "state": Audio.READY})
                self._apply_wake("audio")

    async def _microphone_settles(self, speech: Speech) -> bool:
        heard, deadline = self._recorder.seconds, time.monotonic() + MICROPHONE_SETTLE_SECONDS
        while speech.source.running:
            if self._recorder.seconds > heard or time.monotonic() >= deadline:
                return True
            await asyncio.sleep(0.02)
        return False

    def _audio_failed(self, reason: str) -> None:
        self._audio, self._audio_error = Audio.FAILED, reason
        if self._latched is not None:
            self._end_latch(Reason.ERROR)
        self._publish({"event": "audio", "state": Audio.FAILED, "detail": reason})
        self._apply_wake("audio")

    def _unready(self) -> dict[str, Json] | None:
        match self._audio:
            case Audio.READY | Audio.LISTENING:
                return None
            case Audio.OFF:
                error = "audio is off"
            case Audio.LOADING:
                error = "audio is still loading"
            case Audio.FAILED:
                error = f"audio failed: {self._audio_error}"
        return {"ok": False, "error": error}

    async def _ptt_down(self, mode: Mode) -> dict[str, Json]:
        self._hush("press")
        await self._keep_microphone()
        if (refusal := self._unready()) is not None:
            return refusal
        if self._pressed is not None:
            return {"ok": False, "error": f"already listening ({self._pressed})"}
        self._swallow_up = False
        now = self._recorder.seconds
        tapped, self._tapped = self._tapped, None
        if self._latched is not None:
            self._end_latch(Reason.TAP if mode is Mode.DICTATION else Reason.COMMAND)
            if mode is Mode.DICTATION:
                self._swallow_up = True
                return {"ok": True, "latched": False}
        elif mode is Mode.DICTATION and is_double_tap(tapped, now):
            self._swallow_up = True
            return self._start_latch()
        self._recorder.press()
        if self._listener is not None:
            self._listener.press()
        self._pressed, self._pressed_at, self._pressed_on = mode, now, self._window()
        loop = asyncio.get_running_loop()
        self._press_timer = loop.call_later(self._max_press, self._on_press_limit)
        self._publish({"event": "listening", "mode": mode, **self._target()})
        return {"ok": True, "audio": Audio.LISTENING, "mode": mode}

    async def _ptt_up(self) -> dict[str, Json]:
        if (refusal := self._unready()) is not None:
            return refusal
        if self._swallow_up:
            self._swallow_up = False
            return {"ok": True, "latched": self._latched is not None}
        if self._pressed is None:
            return {"ok": False, "error": "not listening"}
        if self._pressed is Mode.DICTATION and is_tap(self._pressed_at, self._recorder.seconds):
            return {"ok": True, **self._tap()}
        return {"ok": True, **self._release(limit=False)}

    async def _ptt_cancel(self) -> dict[str, Json]:
        silenced = self._hush("cancel") | self._stop_plan()
        if (mode := self._pressed) is not None:
            self._end_press()
            _ = self._recorder.release()
            self._publish({"event": "discarded", "mode": mode})
            return {"ok": True, "discarded": 1}
        latched = self._latched is not None
        if latched:
            self._end_latch(Reason.CANCEL)
        waiting = [clip for clip in self._clips if not (clip.dropped or clip.acting)]
        if not waiting and not latched:
            if silenced:
                return {"ok": True, "discarded": 0, "silenced": True}
            return {"ok": False, "error": "nothing to cancel"}
        for clip in waiting:
            clip.dropped = True
            self._publish({"event": "discarded", "mode": clip.label})
        return {"ok": True, "discarded": len(waiting)}

    def _on_press_limit(self) -> None:
        self._press_timer = None
        if self._pressed is not None:
            _ = self._release(limit=True)

    def _end_press(self) -> None:
        self._pressed = None
        if self._listener is not None:
            self._listener.release()
        if self._press_timer is not None:
            self._press_timer.cancel()
            self._press_timer = None

    def _release(self, *, limit: bool) -> dict[str, Json]:
        """End the press and queue its clip. What comes of it arrives as events: the
        key-up bind does not wait for an answer."""
        mode = self._pressed
        assert mode is not None  # noqa: S101 - every caller checked
        self._end_press()
        clip = _Clip(mode, self._recorder.release(), window=self._pressed_on)
        self._clips.append(clip)
        self._spawn(self._process(clip))
        body: dict[str, Json] = {"mode": mode, "seconds": round(duration(clip.pcm), 2)}
        if limit:
            body["limit"] = True
        self._publish({"event": "transcribing", **body})
        return body

    def _tap(self) -> dict[str, Json]:
        """A dictation press too short to hold speech: never heard, so noise in it is
        never typed; it may be the first half of a double-tap."""
        self._end_press()
        _ = self._recorder.release()
        self._tapped = self._recorder.seconds
        self._publish({"event": "tapped", "mode": Mode.DICTATION})
        return {"mode": Mode.DICTATION, "tap": True}

    # --- latched dictation (D-064) ------------------------------------------------

    @property
    def _listening(self) -> bool:
        return self._pressed is not None or self._latched is not None

    async def _latch_request(self) -> dict[str, Json]:
        await self._keep_microphone()
        if (refusal := self._unready()) is not None:
            return refusal
        if self._pressed is not None:
            return {"ok": False, "error": f"already listening ({self._pressed})"}
        if self._latched is not None:
            self._end_latch(Reason.TAP)
            return {"ok": True, "latched": False}
        return self._start_latch()

    def _latch_from_thread(self) -> Failure | None:
        """`dictate_start` (D-104), from the executor's worker thread: latch on the loop,
        as a double-tap would, and wait for it."""
        loop = self._loop
        if loop is None:
            return Failure("the daemon is not serving yet")
        return asyncio.run_coroutine_threadsafe(self._latch_by_voice(), loop).result()

    async def _latch_by_voice(self) -> Failure | None:
        await self._keep_microphone()
        if (refusal := self._unready()) is not None:
            return Failure(str(refusal["error"]))
        if self._pressed is not None:
            return Failure(f"already listening ({self._pressed})")
        if self._latched is None:
            _ = self._start_latch()
        return None

    def _start_latch(self) -> dict[str, Json]:
        _ = self._hush("latch")
        latch = self._latch
        assert latch is not None  # noqa: S101 - set with the speech
        idle = self._applied.settings.dictation.latch_idle_seconds
        session = latch.start(idle=idle)
        assert session is not None  # noqa: S101 - unlatched here whenever it is there
        self._latched = self._latch_open = session
        if self._listener is not None:
            self._listener.press()
        body: dict[str, Json] = {"mode": Mode.DICTATION, "idle_seconds": idle}
        self._publish({"event": "latched", **body})
        return {"ok": True, "latched": True, **body}

    def _end_latch(self, reason: Reason) -> None:
        """End the latch in force. Speech said before a tap or a command press is still
        typed; after a cancel or an end phrase, no segment of it is."""
        latch, session = self._latch, self._latched
        assert latch is not None  # noqa: S101 - only latched with the speech
        assert session is not None  # noqa: S101 - every caller checked
        self._latched = None
        stopped = latch.stop(reason)
        if not reason.keeps_speech:
            self._latch_open = None
        self._unlatched(reason)
        if stopped is not None and stopped.rest is not None and session == self._latch_open:
            self._segment(session, stopped.rest)

    def _unlatched(self, reason: Reason) -> None:
        if self._listener is not None:
            self._listener.release()
        self._publish({"event": "unlatched", "reason": reason})

    def _segment(self, session: int, pcm: bytes) -> None:
        clip = _Clip(Mode.DICTATION, pcm, latch=session)
        self._clips.append(clip)
        self._spawn(self._process(clip))
        seconds = round(duration(pcm), 2)
        self._publish({"event": "transcribing", "mode": LATCHED, "seconds": seconds})

    def _latch_sink(self) -> Callable[[LatchEvent], None]:
        """Called with the latch's lock held, on the microphone's thread: hand the event
        to the loop and return at once."""
        loop = self._loop
        assert loop is not None  # noqa: S101 - set in `start`, before speech loads

        def sink(event: LatchEvent) -> None:
            _ = loop.call_soon_threadsafe(self._on_latch, event)

        return sink

    def _on_latch(self, event: LatchEvent) -> None:
        match event:
            case Unlatched(session=session, reason=reason) if session == self._latched:
                self._latched = None
                self._unlatched(reason)
            case Segment(session=session, pcm=pcm) if session == self._latch_open:
                self._segment(session, pcm)
            case _:
                pass

    def _feed_latch(self, chunk: bytes) -> None:
        latch = self._latch
        if latch is None:
            return
        try:
            latch.feed(chunk)
        except Exception as error:  # noqa: BLE001 - push-to-talk keeps the microphone
            _log.exception("latched dictation stopped")
            if self._loop is not None:
                reason = f"{type(error).__name__}: {error}"
                _ = self._loop.call_soon_threadsafe(self._latch_broke, reason)

    def _latch_broke(self, reason: str) -> None:
        if self._latched is None:
            return
        self._end_latch(Reason.ERROR)
        self._publish({"event": "error", "mode": LATCHED, "detail": reason})

    async def _act_latched(self, clip: _Clip, hearing: Hearing) -> None:
        """A segment is only ever typed, unless it is an end phrase: dictation never
        runs commands."""
        match hearing:
            case Heard(text=text) if ends_latch(text):
                self._end_phrase(clip)
            case Heard(text=text):
                await self._dictate(text, LATCHED)
            case _:
                await self._act(Mode.DICTATION, hearing, LATCHED)

    def _end_phrase(self, clip: _Clip) -> None:
        """ "Fin del dictado": the latch ends, and nothing said after it is typed."""
        session = clip.latch
        if session == self._latched:
            self._end_latch(Reason.PHRASE)
        else:
            if session == self._latch_open:
                self._latch_open = None
            self._publish({"event": "discarded", "mode": LATCHED})
        for later in self._clips:
            if later.latch == session and not (later is clip or later.dropped or later.acting):
                later.dropped = True
                self._publish({"event": "discarded", "mode": LATCHED})

    async def _process(self, clip: _Clip) -> None:
        try:
            async with self._pipeline:
                speech = self._speech
                if clip.dropped or speech is None:
                    return
                hearing = await asyncio.to_thread(
                    hear, clip.pcm, speech.detector, speech.transcriber
                )
                if clip.dropped:
                    return
                clip.acting = True
                if clip.latch is not None:
                    await self._act_latched(clip, hearing)
                elif clip.woken is None:
                    await self._act(clip.mode, hearing, window=clip.window)
                else:
                    clip.addressed = await self._act_woken(clip.woken, hearing, clip.window)
        except Exception as error:  # noqa: BLE001 - one bad clip must not stop the daemon
            _log.exception("a %s utterance failed", clip.label)
            detail = f"internal error: {type(error).__name__}"
            self._publish({"event": "error", "mode": clip.label, "detail": detail})
        finally:
            self._clips.remove(clip)
            if clip.woken is not None:
                clip.woken.listener.heard(addressed=clip.addressed, voiced=self._saying > 0)

    async def _act(
        self,
        mode: Mode,
        hearing: Hearing,
        label: str | None = None,
        *,
        window: Window | None = None,
    ) -> None:
        notify = self._executor.notifier.notify
        match hearing:
            case Silence():
                self._publish({"event": "silence", "mode": label or mode})
            case Failure() as failure:
                toast = await asyncio.to_thread(notify, "No se pudo transcribir", str(failure))
                body: dict[str, Json] = {"mode": label or mode, "detail": str(failure)}
                self._publish({"event": "unheard", **_toast(body, toast)})
            case Heard(text=text) if mode is Mode.COMMAND:
                await self._press_command(text, window)
            case Heard(text=text):
                await self._dictate(text)

    async def _press_command(self, text: str, window: Window | None) -> None:
        """A command press that starts with a dictation prefix is typed, as a hands-free
        one is (D-104); a prefix alone has nothing to type."""
        match press_route(text):
            case Spoken(text=command):
                await self._command(command, window=window)
            case Dictate(text=dictated):
                await self._dictate(dictated)
            case Addressed():
                self._publish({"event": "typed", "outcome": "nothing_to_type"})

    async def _act_woken(self, woken: _Woken, hearing: Hearing, window: Window | None) -> bool:
        """Carry out a hands-free utterance; return whether it was meant for Orfeo. One
        that was not (no wake phrase, nothing heard) is dropped without a toast, and its
        words are never published: they were not said to Orfeo."""
        match hearing:
            case Heard(text=text):
                route = wake_route(
                    text,
                    needs_wake_phrase=woken.needs_wake_phrase,
                    wake_phrases=self._wake_phrases(),
                )
            case Silence():
                self._publish({"event": "unaddressed", "reason": "silence"})
                return False
            case Failure() as failure:
                body: dict[str, Json] = {"reason": "unheard", "detail": str(failure)}
                self._publish({"event": "unaddressed", **body})
                return False
        match route:
            case Spoken(text=command):
                await self._command(command, hands_free=True, window=window)
            case Dictate(text=dictated):
                await self._dictate(dictated)
            case Addressed():
                self._publish({"event": "addressed"})
            case Unaddressed():
                if (near := near_wake(text, self._wake_phrases())) is not None:
                    _log.info(
                        "no wake phrase: it began %r, close to one; if that was you, add it"
                        + " to wake_word.phrases",
                        near,
                    )
                self._publish({"event": "unaddressed", "reason": "no wake phrase"})
                return False
        return True

    async def _command(
        self, text: str, *, hands_free: bool = False, window: Window | None = None
    ) -> None:
        answer = await self._transcript(text, hands_free=hands_free, window=window)
        if answer.get("outcome") == "no_match":
            notify = self._executor.notifier.notify
            toast = await asyncio.to_thread(notify, *not_understood(text))
            if toast is not None:
                _log.warning("toast not shown: %s", toast)

    async def _dictate(self, text: str, mode: str | None = None) -> None:
        assert self._dictator is not None  # noqa: S101 - set with the speech
        dictated = await asyncio.to_thread(self._dictator.dictate, text)
        if isinstance(dictated, Wrote) and dictated.untidied is not None:
            _log.warning("dictation typed as said, not tidied: %s", dictated.untidied)
        latched: dict[str, Json] = {} if mode is None else {"mode": mode}
        self._publish({"event": "typed", **typed(dictated), **latched})

    def _spawn(self, work: Coroutine[None, None, None]) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _settle(
        self, session: Session, *, toast: Failure | None = None, toasted: bool = False
    ) -> None:
        """Adopt `session`, and arm the timer that expires its open question, if any: a
        held match, a choice or the agent's tool call. A tool call it no longer holds is
        denied, however it went: expired, cancelled, its session closed (D-137). A tool
        call asked now that was not before is announced (D-169): `toasted` when the
        executor already toasted it, with `toast` its failure; else it is toasted here.
        The running sessions are shown again if they changed (D-171)."""
        before = self._session.approving
        self._session = session
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        held = {approving.call for approving in session.approvals}
        for call in list(self._rulings):
            if call not in held:
                self._rule(call, allowed=False, reason="not confirmed")
        open_ = session.question or session.approving
        if open_ is not None:
            delay = open_.left(self._executor.clock.now()).total_seconds()
            self._timer = asyncio.get_running_loop().call_later(delay, self._on_deadline)
        asked = session.approving
        if asked is not None and (before is None or before.call != asked.call):
            if not toasted:
                self._spawn(self._toast_asked(session))
            self._announce(asked, toast)
        self._show_sessions()
        self._show_inbox()

    async def _toast_asked(self, session: Session) -> None:
        if (failure := await asyncio.to_thread(self._executor.asking, session)) is not None:
            _log.warning("toast not shown: %s", failure)

    def _show_sessions(self) -> None:
        """Publish the running voice sessions if they changed since last shown (D-171)."""
        shown = self._sessions()
        if shown != self._sessions_shown:
            self._sessions_shown = shown
            self._publish({"event": "sessions", "sessions": shown})

    def _pet(self, execution: Execution | None) -> dict[str, Json]:
        """The pet of the session a turn went to or a tool call was ruled for, which a
        UI's card shows by it (D-172)."""
        match execution:
            case Turned(conversation=conversation):
                return {"pet": self._executor.pet(conversation)}
            case Ruled(approving=approving):
                return {"pet": self._executor.pet(approving.conversation)}
            case _:
                return {}

    def _sessions(self) -> list[Json]:
        """Each running voice session as a UI shows it (D-171): its id, its spoken
        name, its pet, whether it runs in auto mode (D-172), what it is doing, and
        whether it is the focused one."""
        session, executor = self._session, self._executor
        return [
            {
                "id": one.conversation.id,
                "name": one.conversation.name,
                "pet": executor.pet(one.conversation),
                "auto": one.conversation.auto,
                "state": (session.state(one.conversation.id) or RunState.IDLE).value,
                "focused": session.focus == one.conversation.id,
            }
            for one in session.running
        ]

    def _rule(
        self,
        call: str,
        *,
        allowed: bool,
        reason: str | None = None,
        answers: Mapping[str, str] | None = None,
    ) -> None:
        """Give the hook waiting on `call` its answer, and the options picked for its
        questions (D-168); one already answered keeps it."""
        future = self._rulings.pop(call, None)
        if future is not None and not future.done():
            why = None if allowed else reason or "denied by the user"
            future.set_result((allowed, why, dict(answers or {})))

    def _on_deadline(self) -> None:
        self._timer = None
        self._spawn(self._expire())

    async def _expire(self) -> None:
        async with self._lock:
            await self._expire_locked()

    async def _expire_locked(self) -> None:
        ruled, session = await asyncio.to_thread(self._executor.expire_approval, self._session)
        if ruled is not None:
            self._will_decide((HeldCall(ruled.approving).id, Ruling(Decision.EXPIRED)))
            self._publish({"event": "denied", **outcome(ruled), **self._pet(ruled)})
            self._settle(session, toast=ruled.next_toast, toasted=True)
        if self._session.question is None:
            return
        dropped, session = await asyncio.to_thread(self._executor.expire, self._session)
        if dropped is not None:
            self._will_decide((HeldQuestion(dropped.pending).id, Ruling(Decision.EXPIRED)))
        # Not expired yet (the timer ran early): `_settle` re-arms it for the rest.
        self._settle(session)
        if dropped is not None:
            self._publish({"event": "expired", **_dropped(dropped, "expired")})
            await self._plan_dropped(dropped.pending, None)


def _models(effective: Effective) -> tuple[object, ...]:
    """What the warmed models depend on: a change warms them again."""
    return (tuple(effective.settings.model_layers.items()), effective.providers)


def _log_swap(swap: Swap, via: str) -> None:
    if swap.unloaded:
        _log.info("models unloaded (%s): %s", via, ", ".join(swap.unloaded))
    if swap.loaded:
        _log.info("models loaded (%s): %s", via, ", ".join(swap.loaded))
    if swap.stopped:
        _log.info("model servers stopped (%s): %s", via, ", ".join(swap.stopped))
    if swap.started:
        _log.info("model servers started (%s): %s", via, ", ".join(swap.started))
    for problem in swap.problems:
        _log.warning("model supervisor (%s): %s", via, problem)


def _mcp_status(servers: McpServers) -> dict[str, Json]:
    """What `status` says of the MCP servers (D-181, D-204): each idle intent with why,
    and each plugin that needs a sign-in with the command that signs in."""
    return {
        "mcp_idle": dict[str, Json](servers.idle()),
        "mcp_sign_in": {name: SignInNeeded(name).command for name in servers.signed_out()},
    }


def _layers(effective: Effective) -> dict[str, Json]:
    """Each model layer in force, with its model and its provider's trust: a UI marks
    what a non-local provider resolved or answered (D-072). A layer that is off is
    absent. A chain's fallbacks follow in order, each with its trust (D-095); which one
    answered is on each event, as `trust`."""
    layers: dict[str, Json] = {}
    for name, layer in _model_layers(effective.settings):
        provider = effective.providers.get(layer.provider or "")
        if layer.active and provider is not None:
            body: dict[str, Json] = {"model": layer.model, "trust": provider.trust.value}
            fallback: list[Json] = [
                {"provider": entry.provider, "model": entry.model, "trust": known.trust.value}
                for entry in layer.fallback
                if (known := effective.providers.get(entry.provider)) is not None
            ]
            if fallback:
                body["fallback"] = fallback
            layers[name] = body
    return layers


def _model_layers(settings: Settings) -> tuple[tuple[str, LayerSettings], ...]:
    return (
        ("slot", settings.slot),
        ("agent", settings.agent),
        ("text", settings.text),
        ("vision", settings.vision),
        ("reader", settings.reader),
    )


def outcome(execution: Execution | None) -> dict[str, Json]:
    """The response fields for what a transcript (or a `confirm`) came to."""
    if isinstance(execution, Offered):
        return _offered(execution)
    if isinstance(execution, Answered):
        return _answered(execution)
    if isinstance(execution, Acted):
        return _acted(execution)
    if isinstance(execution, Turned):
        return _turned(execution)
    if isinstance(execution, Ruled):
        return _ruled(execution)
    return _done(execution)


def ui_fields(execution: Execution | None, session: Session) -> dict[str, Json]:
    """What only a UI's card shows, so events carry it and responses do not (D-139):
    the action in words, whether «deshaz» would undo it now, the exact argv a red
    action held for «confirmo» will run, when one command says it (`detail_is_argv`
    when its detail says nothing more, D-209), and its question
    in words when its manifest has an `ask`, its item named, the web answer
    "muestra las fuentes" opens in the panel (D-147), the item an action was on
    (D-195), and a listing's items numbered, each with what may act on it, or the
    listing again in the panel (D-201); never its offers, which act through those."""
    held = execution.held if isinstance(execution, Acted) else execution
    body: dict[str, Json] = {}
    match held:
        case Ran(match=found) | Asked(match=found, look=None):
            if (label := said_as(found)) is not None:
                body["label"] = label
        case Handled(kept=kept, said=str() as said) if kept is not None:
            # A to-do or a note says what it did, the due time resolved (D-200).
            body["label"] = said
        case _:
            pass
    body.update(_told(execution))
    if isinstance(held, Ran | Handled) and session.undoable == held.match:
        body["undo"] = True
    if isinstance(held, Asked) and held.look is None:
        body.update(_held_card(held))
    if isinstance(held, Handled) and (panel := _opened(held, session)) is not None:
        body["panel"] = panel
    if isinstance(execution, Ran | Handled | Failed | Answered) and execution.on is not None:
        body["item"] = execution.on.label
    if isinstance(execution, Answered) and execution.listing is not None:
        # The session holds it numbered for the UI, as "la tres" will find it.
        listing = execution.listing
        held = session.listing
        if held is not None and replace(held, id=0) == listing:
            listing = held
        body["listing"] = listing_body(listing)
    return body


def _held_card(held: Asked) -> dict[str, Json]:
    """A red action's card: the argv it will run, when one command says it, and its
    question in words."""
    body: dict[str, Json] = {}
    argv = held.argv if held.argv is not None else _only(held.steps)
    if argv is not None:
        body["argv"] = list(argv)
        if _asked_detail(held) == describe(held.match, argv):
            # The card's argv box states it: a detail that only repeats it goes.
            body["detail_is_argv"] = True
    if held.ask is not None:
        body["ask"] = held.ask
    return body


def _told(execution: Execution | None) -> dict[str, Json]:
    """The language of what was said (a "sí"'s or an undo's, not the action's) and,
    for a failure or an undo, what a card says of it in that language (D-201)."""
    if not isinstance(execution, Ran | Handled | Failed):
        return {}
    body: dict[str, Json] = {"lang": (execution.via or execution.match).language}
    match execution:
        case Failed() as failed:
            body["say"] = failed.shown
        case Handled(told=str() as told):
            body["say"] = told
        case _:
            pass
    return body


def _opened(handled: Handled, session: Session) -> dict[str, Json] | None:
    """What a `handled` event opens in the panel: the last web answer (D-147), or the
    last listing, as kind `list` (D-201)."""
    match _kind(handled.match):
        case MetaKind.ANSWER_SOURCES if (web := session.panel) is not None:
            return _panel(web)
        case MetaKind.LIST_PANEL if (listing := session.listing) is not None:
            return {"kind": "list", "listing": listing_body(listing)}
        case _:
            return None


def pointed_body(shown: Pointed) -> dict[str, Json]:
    """The `pointed` event's fields (D-220): the label, each box numbered from 1 as
    `[x, y, width, height]` in layout pixels, and how long to draw them."""
    boxes: list[Json] = [
        {"n": n, "box": [box.x, box.y, box.width, box.height]}
        for n, box in enumerate(shown.boxes, 1)
    ]
    return {"label": shown.label, "boxes": boxes, "seconds": POINTED_SECONDS}


def focused_on(
    execution: Execution | None, session: Session, now: datetime
) -> dict[str, Json] | None:
    """The `focused` event's fields (D-201): the open listing and the number of the item
    an execution picked or acted on, when that listing numbers it."""
    if not isinstance(execution, Ran | Handled | Answered) or execution.on is None:
        return None
    listing = session.open_listing(now)
    n = None if listing is None else listing.number_of(execution.on)
    if listing is None or n is None:
        return None
    return {"listing": listing.id, "n": n}


def _timer_body(timer: Timer, now: datetime) -> dict[str, Json]:
    """A pending timer as the app lists it (D-214): a reminder's words are the user's,
    shown on their own machine as `timer_fired` shows them."""
    return {
        "id": timer.id,
        "kind": "reminder" if timer.reminder else "timer",
        "note": timer.note,
        "due": timer.due.isoformat(),
        "seconds_left": max(0, round((timer.due - now).total_seconds())),
        "seconds": round(timer.length.total_seconds()),
        "lang": timer.language.value,
    }


def listing_body(listing: Listing) -> dict[str, Json]:
    """A listing as a UI shows it (D-201), in the reply's language: its sections in
    order, and its items numbered, each with its actions and the phrases a press
    sends: an action's, the item's pick and the listing's `panel`. A mail's glance is
    for the card alone: never logged."""
    language = listing.language
    return {
        "id": listing.id,
        "intent": listing.listing,
        "lang": language.value,
        "count": listing.count,
        "seconds": round(LISTING_WINDOW.total_seconds()),
        "panel": listing.panel,
        "sections": [
            {"key": section.value, "label": section_label(section, language)}
            for section in listing.sections
        ],
        "items": [_listed(listed, listing) for listed in listing.items],
    }


def _listed(listed: Listed, listing: Listing) -> dict[str, Json]:
    item = listed.item
    due = item.due_at
    return {
        "n": listed.n,
        "label": item.label,
        "kind": item.kind,
        "section": listed.section.value,
        "need": None if item.need is None else item.need.value,
        "important": item.important,
        "due": None if due is None else due_short(due, listing.made, listing.language),
        "from": None,
        "origin": item.origin or None,
        "repeat": None
        if item.repeat is None
        else repeat_text(item.repeat, listing.language, hour=False),
        "glance": item.glance or None,
        "acted": None if listed.acted is None else listed.acted.value,
        "pick": listed.pick,
        "actions": [
            {
                "role": action.role.value,
                "label": action.label,
                "say": action.say,
                "take": action.take,
                "risk": action.risk.value,
                "suggested": action.suggested,
            }
            for action in listed.actions
        ],
    }


def _panel(web: Shown) -> dict[str, Json]:
    """A web answer for the panel (D-147), as its `answered` event carried it (D-127,
    D-144): its question, its short answer, its sources and how far it went."""
    body: dict[str, Json] = {
        "intent": web.intent or MetaKind.ASK_WEB.value,
        "question": web.question,
        "answer": web.text,
        "lang": web.language.value,
        "sources": [{"url": s.url, "title": s.title} for s in web.sources],
    }
    if web.trust is not None:
        body["trust"] = web.trust.value
    return body


def _only(steps: tuple[tuple[str, ...], ...]) -> tuple[str, ...] | None:
    return steps[0] if len(steps) == 1 else None


def _turned(turned: Turned) -> dict[str, Json]:
    """An utterance sent to the voice session (D-137); its answer is an event of its own."""
    body: dict[str, Json] = {"outcome": "turned", "session": turned.conversation.title}
    if turned.failure is not None:
        body["outcome"], body["detail"] = "failed", str(turned.failure)
    return body


def _ruled(ruled: Ruled) -> dict[str, Json]:
    """The user's word on the session's held tool call (D-137)."""
    body: dict[str, Json] = {
        "outcome": "allowed" if ruled.allowed else "denied",
        "tool": ruled.approving.request.tool,
        "session": ruled.approving.conversation.title,
    }
    return _toast(body, ruled.toast_failure)


def _acted(acted: Acted) -> dict[str, Json]:
    """An `act` utterance, or a confirmation that let its plan go on (D-116): how it
    ended, or the step it now waits on, asked as any red action is."""
    if (held := acted.held) is not None:
        body = _done(held)
        if held.plan is not None:
            body["plan"] = held.plan
        body["steps"] = len(acted.steps)
        if held.pressing is not None and acted.course is not None and acted.course.ending:
            # It sends, deletes or pays: a UI shows it as a red action's (D-249).
            body["risk"] = Risk.RED.value
        return body
    if (selecting := acted.selecting) is not None:
        body = _selecting(selecting)
        body["outcome"] = "choice"
        body["steps"] = len(acted.steps)
        if acted.via is not None:
            body["via"] = acted.via.intent.id
        body.update(_resolved(acted.match, acted.trust))
        return _toast(body, acted.toast_failure)
    body: dict[str, Json] = {
        "outcome": "plan_done",
        "reason": (acted.end or PlanEnd.DONE).value,
        "intent": acted.match.intent.id,
        "steps": len(acted.steps),
        "lang": acted.match.language,
    }
    if acted.say:
        body["say"] = acted.say
    if acted.failure is not None:
        body["detail"] = str(acted.failure)
    if acted.via is not None:
        body["via"] = acted.via.intent.id
    body.update(_resolved(acted.match, acted.trust))
    return _toast(body, acted.toast_failure)


def _done(
    execution: Ran | Handled | Refused | Failed | Asked | Cancelled | None,
) -> dict[str, Json]:
    argv: tuple[str, ...] | None = None
    detail: str | None = None
    toast: Failure | None = None
    via: Match | None = None
    lang: str | None = None
    match execution:
        case None:
            return {"outcome": "no_match"}
        case Ran(match=found, argv=argv, toast_failure=toast, via=via):
            name, intent = "ran", found.intent.id
        case Handled(match=found, detail=detail, toast_failure=toast, via=via):
            name, intent = "handled", found.intent.id
            # The help toast's cheat sheet was in the language it was asked in.
            lang = found.language if _kind(found) is MetaKind.HELP else None
        case Refused(match=found, reason=reason, via=via):
            name, intent, detail = "refused", found.intent.id, reason.value
        case Failed(match=found, via=via) as failed:
            name, intent, detail = "failed", found.intent.id, failed.told
        case Asked(match=found, toast_failure=toast) as asked:
            name, intent, lang = "pending", found.intent.id, found.language
            detail = _asked_detail(asked)
        case Cancelled(pending=pending, toast_failure=toast):
            name, intent = "cancelled", pending.match.intent.id
            detail = f"cancelled {intent}"
    body: dict[str, Json] = {"outcome": name, "intent": intent}
    if isinstance(execution, Asked):
        body.update(_looking(execution))
    body.update(_resolved(_heard(execution)))
    if argv is not None:
        body["argv"] = list(argv)
    if detail is not None:
        body["detail"] = detail
    if via is not None:
        body["via"] = via.intent.id
    if lang is not None:
        body["lang"] = lang
    body.update(_noted(execution))
    return _toast(body, toast)


def _noted(execution: Execution | None) -> dict[str, Json]:
    """What a handler did that was not asked as such: the site a search found (D-233)."""
    if isinstance(execution, Ran) and execution.note is not None:
        return {"note": execution.note}
    return {}


def _asked_detail(asked: Asked) -> str:
    """What a held match does, or, for a held look, what it asks (D-123)."""
    if asked.look is not None:
        return look_question(asked.look, Language(asked.match.language))
    return describe(asked.match, asked.argv, asked.summary, asked.looked, asked.picked)


def _looking(asked: Asked) -> dict[str, Json]:
    """`looked` on a step whose values a look read, `look` on a held look (D-123),
    `picked` on a step that picked items of a result (D-178)."""
    if asked.look is not None:
        return {"look": asked.look.shown}
    said_back: dict[str, Json] = {}
    if asked.looked is not None:
        said_back["looked"] = True
    if asked.picked is not None:
        said_back["picked"] = True
    return said_back


def _answered(answered: Answered) -> dict[str, Json]:
    """The answer travels in the event: a UI shows it, and toasts stay quiet (D-055).
    A long one (D-094) is all there, in Markdown, marked `long` for the panel."""
    found = answered.match
    body: dict[str, Json] = {
        "outcome": "answered",
        "intent": found.intent.id,
        "question": answered.question,
        "answer": answered.answer,
        "lang": found.language,
    }
    if answered.long:
        body["long"] = True
    if answered.sources:
        # What a web answer came from (D-127, D-144): the panel lists them, the OSD not.
        # A title is a stranger's text, always sent, "" when the result had none.
        body["sources"] = [{"url": s.url, "title": s.title} for s in answered.sources]
    body.update(_resolved(found, answered.trust))
    return _toast(body, answered.toast_failure)


def _resolved(heard: Match | None, answered: Trust | None = None) -> dict[str, Json]:
    """Which layer resolved it, when not the templates, and the trust of the farthest
    provider that resolved or answered it (D-072, D-095): what a UI's badge shows."""
    body: dict[str, Json] = {}
    if heard is not None and heard.layer is not Layer.TEMPLATE:
        body["layer"] = heard.layer.value
    if (trust := farthest(None if heard is None else heard.trust, answered)) is not None:
        body["trust"] = trust.value
    return body


def _offered(offered: Offered) -> dict[str, Json]:
    first = offered.choice.options[0]
    body: dict[str, Json] = {
        "outcome": "choice",
        "intent": first.intent.id,
        "detail": _choice_action(offered.choice),
        "options": [option_text(option) for option in offered.choice.options],
    }
    body.update(_resolved(first))
    body["lang"] = first.language
    return _toast(body, offered.toast_failure)


def event_name(execution: Execution | None, *, confirmed: bool = False) -> str:  # noqa: PLR0911 - one return per event
    """The event a subscriber sees for an execution: what a UI would show."""
    match execution:
        case None:
            return "no_match"
        case Ran(via=via) | Handled(via=via) if confirmed or _kind(via) is MetaKind.CONFIRM:
            return "confirmed"
        case Ran(via=via) if _kind(via) is MetaKind.UNDO:
            return "undone"
        case Handled(match=found) if _kind(found) is MetaKind.CANCEL:
            return "cancelled"
        case Handled(match=found) if _kind(found) is MetaKind.UNDO:
            return "undone"
        case Acted(selecting=Selecting()):
            return "choice"
        case Acted(held=None):
            return "plan_done"
        case Acted():
            return "pending"
        case _:
            return str(outcome(execution)["outcome"])


def typed(dictated: Dictated) -> dict[str, Json]:
    """The `typed` event's fields for what a dictation came to."""
    match dictated:
        case Wrote() as wrote:
            return _wrote(wrote)
        case Copied(text=text, failure=failure, toast_failure=toast):
            return _toast({"outcome": "copied", "text": text, "detail": str(failure)}, toast)
        case Lost(failure=failure, toast_failure=toast):
            return _toast({"outcome": "failed", "detail": str(failure)}, toast)
        case Unerased(toast_failure=toast):
            return _toast({"outcome": "nothing_to_erase"}, toast)


def _wrote(wrote: Wrote) -> dict[str, Json]:
    """A typed dictation: its text, said whether the text model tidied it (D-090)."""
    match wrote.keystrokes:
        case PressKey(key=key, times=times, exact=exact):
            sent: dict[str, Json] = {"send": True} if exact else {}
            return {"outcome": "typed", "key": key, "times": times, **sent}
        case TypeText(text=text):
            body: dict[str, Json] = {"outcome": "typed", "text": text}
    if wrote.tidied:
        body["tidy"] = "done"
    elif wrote.untidied is not None:
        body["tidy"], body["detail"] = "failed", str(wrote.untidied)
    return body


def _heard(execution: Execution) -> Match | None:
    """The match that resolved what was said, whose layer and trust an event carries; a
    "sí" or an undo is that utterance's."""
    match execution:
        case Cancelled(match=heard):
            return heard
        case Handled(match=heard) | Answered(match=heard):
            return heard
        case Offered(choice=choice):
            return choice.options[0]
        case Acted(match=heard) | Turned(match=heard) | Ruled(match=heard):
            return heard
        case _:
            return execution.via or execution.match


def _kind(match_: Match | None) -> MetaKind | None:
    action = None if match_ is None else match_.intent.action
    return action.kind if isinstance(action, Meta) else None


def _argv_of(held: Match) -> tuple[str, ...] | None:
    """What a held match will run, as its confirmation question showed it."""
    planned = plan(held, can_ask=True)
    return planned.argv if isinstance(planned, Ask) else None


async def _refuse(error: str) -> dict[str, Json]:
    return {"ok": False, "error": error}


def _toast(body: dict[str, Json], failure: Failure | None) -> dict[str, Json]:
    if failure is not None:
        body["warning"] = f"toast not shown: {failure}"
    return body


def _dropped(dropped: Dropped, verb: str) -> dict[str, Json]:
    question = dropped.pending
    body: dict[str, Json] = {
        "outcome": verb,
        "intent": question_text(question),
        **_choice_kind(question),
    }
    return _toast(body, dropped.toast_failure)


def _choice_kind(question: Question) -> dict[str, Json]:
    """`kind: "choice"` for an open choice; a red confirmation, the older question,
    goes without."""
    return {} if isinstance(question, Pending) else {"kind": "choice"}


def _goes_on(question: Question | None) -> bool:
    """Whether an answer to `question` lets a plan go on, which Esc must then stop."""
    return isinstance(question, Pending | Selecting) and question.plan is not None


def _plan_of(question: Question) -> dict[str, Json]:
    """The plan a held step belongs to, in words (D-116)."""
    if isinstance(question, Choosing) or question.plan is None:
        return {}
    return {"plan": plan_context(question.plan)}


def _question_action(question: Question) -> str:
    """What answering the question does, as the UI shows it."""
    if isinstance(question, Pending):
        if question.plan is not None and question.plan.waiting is not None:
            return look_question(question.plan.waiting.target, question.plan.language)
        shown = question.steps[0] if len(question.steps) == 1 else _argv_of(question.match)
        return describe(question.match, shown, question.summary, question.looked, question.picked)
    if isinstance(question, Selecting):
        return _numbered([name_shown(name) for name in question.names])
    return _choice_action(question.choice)


def _choice_action(choice: Choice) -> str:
    return _numbered([option_text(option) for option in choice.options])


def _numbered(options: Sequence[str]) -> str:
    return "   ".join(f"{n} · {option}" for n, option in enumerate(options, 1))


def _unrecorded(settled: Settled) -> dict[str, Json]:
    """Why a click's entry could not be written, as a response's `warning`."""
    return {} if settled.unrecorded is None else {"warning": str(settled.unrecorded)}


def _previewed(
    found: Match, argv: tuple[str, ...] | None, language: Language | None
) -> dict[str, Json]:
    """A `match` request's answer (D-212): the intent, its slots, its risk and, in the
    UI's language where the intent has one, its label; the argv a command renders."""
    shown = found
    if language is not None and language in found.intent.templates:
        shown = replace(found, language=language.value)
    body: dict[str, Json] = {
        "outcome": "match",
        "intent": found.intent.id,
        "slots": {
            name: list(value) if isinstance(value, tuple) else value
            for name, value in found.slots.items()
        },
        "risk": found.intent.risk.value,
        "lang": found.language,
    }
    if (label := said_as(shown)) is not None:
        body["label"] = label
    if argv is not None:
        body["argv"] = list(argv)
    return body


def _held_match(pending: Pending, now: datetime) -> dict[str, Json]:
    """A red match or a plan's step held for «confirmo», as its `pending` card says it:
    the action in words, its question, the exact argv and what it does; a plan's look
    held asks only its question."""
    found = pending.match
    looking = pending.plan is not None and pending.plan.waiting is not None
    # A press the domain held is red, whatever its manifest says (D-223); a plan's, only
    # one that ends it (D-249).
    red = pending.pressing is not None and (pending.plan is None or pending.plan.ending)
    body: dict[str, Json] = {
        "kind": "look" if looking else "confirm",
        "intent": found.intent.id,
        "detail": _question_action(pending),
        "risk": (Risk.RED if red else found.intent.risk).value,
        "lang": found.language,
        "seconds_left": round(pending.left(now).total_seconds(), 1),
        **_plan_of(pending),
    }
    if looking:
        return body
    if (label := said_as(found)) is not None:
        body["label"] = label
    language = Language(found.language)
    ask = (
        ask_text(found.intent, language, found.slots)
        if pending.pressing is None
        else press_question(pending.pressing, language)
    )
    if ask is not None:
        body["ask"] = ask
    argv = pending.steps[0] if len(pending.steps) == 1 else _argv_of(found)
    if argv is not None:
        body["argv"] = list(argv)
    return body


_RISKS = (Risk.GREEN, Risk.YELLOW, Risk.RED)


def _selecting(selecting: Selecting) -> dict[str, Json]:
    """A plan's question of which control (D-249): the controls' names, as a choice's
    options, and the question that says them."""
    language = Language(selecting.match.language)
    names = [name_shown(name) for name in selecting.names]
    return {
        "intent": selecting.match.intent.id,
        "ask": which_question(language, selecting.names),
        "options": list[Json](names),
        "detail": _numbered(names),
        "lang": language.value,
        "plan": plan_context(selecting.plan),
    }


def _held_choice(choosing: Choosing | Selecting, now: datetime) -> dict[str, Json]:
    """Two readings held for «uno» or «dos» (D-069): each in words, and the risk of the
    riskier, which a red one still asks once picked. Or a plan's question of which
    control, which the rule may hold once picked."""
    if isinstance(choosing, Selecting):
        return {
            "kind": "choice",
            **_selecting(choosing),
            "risk": choosing.match.intent.risk.value,
            "seconds_left": round(choosing.left(now).total_seconds(), 1),
        }
    options = choosing.choice.options
    return {
        "kind": "choice",
        "intent": question_text(choosing),
        "options": [option_text(option) for option in options],
        "detail": _choice_action(choosing.choice),
        "risk": max((o.intent.risk for o in options), key=_RISKS.index).value,
        "lang": options[0].language,
        "seconds_left": round(choosing.left(now).total_seconds(), 1),
    }


def _decided(body: dict[str, Json], ruling: Ruling, now: datetime) -> Decided | None:
    """A held item as its card showed it, decided now (D-216); None for a sign-in."""
    try:
        shown_source = Source(str(body.get("source")))
    except ValueError:
        return None
    if shown_source is Source.MCP:
        return None
    title = next(
        (v for k in ("label", "ask", "intent", "tool") if isinstance(v := body.get(k), str)),
        "",
    )
    options = body.get("options")
    answer = None
    if ruling.option is not None and isinstance(options, list) and ruling.option <= len(options):
        picked = options[ruling.option - 1]
        answer = picked if isinstance(picked, str) else None
    session = body.get("session")
    detail = body.get("detail")
    return Decided(
        id=str(body.get("id")),
        source=shown_source,
        kind=str(body.get("kind")),
        title=title,
        detail=detail if isinstance(detail, str) else "",
        ruling=ruling,
        at=now,
        session=session if isinstance(session, str) else None,
        answer=answer,
    )


def _decided_body(decided: Decided) -> dict[str, Json]:
    ruling = decided.ruling
    return {
        "id": decided.id,
        "source": decided.source.value,
        "kind": decided.kind,
        "title": decided.title,
        "detail": decided.detail,
        "decision": ruling.decision.value,
        "via": None if ruling.via is None else ruling.via.value,
        "answer": decided.answer,
        "session": decided.session,
        "at": decided.at.isoformat(),
    }


def _entry(entry: HistoryEntry, catalog: Catalog) -> dict[str, Json]:
    return {
        **_entry_label(entry, catalog),
        "at": entry.at.isoformat(),
        "text": entry.text,
        "outcome": entry.outcome.value,
        "intent": entry.intent_id,
        "argv": None if entry.argv is None else list(entry.argv),
        "detail": entry.detail,
        "meta": None if entry.meta is None else entry.meta.value,
        "layer": entry.layer.value,
        "repeatable": repeatable(entry),
        **({} if entry.via is None else {"via": entry.via.value}),
    }


def _entry_label(entry: HistoryEntry, catalog: Catalog) -> dict[str, Json]:
    """The entry's action in words (D-140), as an event's `label` says it (D-139): none
    for an intent the catalog no longer has, since its templates are gone with it."""
    if entry.intent_id is None or entry.language is None or entry.intent_id not in catalog:
        return {}
    found = Match(catalog.get(entry.intent_id), entry.slots, entry.language.value)
    label = said_as(found)
    return {} if label is None else {"label": label}


async def serve(
    daemon: Daemon, path: Path, events: Events, stop: asyncio.Event, ready: asyncio.Event | None
) -> None:
    """Listen on `path` until `stop` is set; then close every connection and remove it."""
    sock = bind_socket(path)
    server = SocketServer(sock, daemon.handle, events, daemon.presence)
    try:
        await server.start()
        _log.info("listening on %s", path)
        daemon.start()
        if ready is not None:
            ready.set()
        await stop.wait()
    finally:
        await server.close()
        await daemon.close()
        sock.close()
        _log.info("stopped")


async def run_daemon(  # noqa: PLR0913 - the daemon's pieces, each optional
    factory: ExecutorFactory,
    path: Path,
    speech: SpeechFactory | None = None,
    sounds: EarconPlayer | None = None,
    *,
    settings: LiveSettings | None = None,
    wakeword: WakeWordFactory | None = None,
    overrides: Overrides = NO_OVERRIDES,
    warm_up: WarmUp | None = None,
    supervise: Supervise | None = None,
    scheduler: SchedulerFactory | None = None,
    rewriter: Rewriter | None = None,
    voice: Narrator | None = None,
    timer_store: TimerStore | None = None,
    todo_store: ToDoStore | None = None,
    microphone_users: MicrophoneUsers | None = None,
    config_files: ConfigFiles | None = None,
    focus_watch: FocusWatch | None = None,
    mcp: McpServers | None = None,
    app: SettingsPorts | None = None,
) -> None:
    """The `orfeo daemon` process: serve until SIGTERM or SIGINT, then exit cleanly.

    `speech` None is `--no-audio`: only transcripts sent to the socket are heard.
    `sounds` None is `--no-sounds`."""
    events = Events()
    loop = asyncio.get_running_loop()
    daemon = Daemon(
        factory,
        events,
        speech,
        sounds=sounds,
        settings=settings,
        wakeword=wakeword,
        overrides=overrides,
        warm_up=warm_up,
        supervise=supervise,
        scheduler=None if scheduler is None else scheduler(loop),
        rewriter=rewriter,
        voice=voice,
        timer_store=timer_store,
        todo_store=todo_store,
        microphone_users=microphone_users,
        config_files=config_files,
        focus_watch=focus_watch,
        mcp=mcp,
        app=app,
    )
    stop = asyncio.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    await serve(daemon, path, events, stop, None)


_ASKS = {
    Language.ES: "Claude pide permiso para usar {tool}. ¿Confirmas?",
    Language.EN: "Claude asks to use {tool}. Confirm?",
}
_ASKS_FROM = {
    Language.ES: "{name} pide permiso para usar {tool}. ¿Confirmas?",
    Language.EN: "{name} asks to use {tool}. Confirm?",
}


type _Ruling = tuple[bool, str | None, dict[str, str]]
"""A held tool call's answer: allowed, why not, and the label picked per question."""


def _gate(
    *, allowed: bool, reason: str | None, answers: Mapping[str, str] | None = None
) -> dict[str, Json]:
    body: dict[str, Json] = {"ok": True, "allowed": allowed}
    if reason is not None:
        body["reason"] = reason
    if answers:
        body["answers"] = dict[str, Json](answers)
    return body
