"""Voice sessions with the coding agent through the executor (D-137): every utterance a
turn, the session's own phrases heard by Orfeo, a tool call held for "confirmo"."""

from collections.abc import Mapping
from dataclasses import replace

import pytest

from orfeo.application.converse import Conversations
from orfeo.application.execute import (
    Answered,
    Asked,
    Executor,
    Failed,
    Gate,
    Handled,
    Ran,
    Ruled,
    Turned,
)
from orfeo.application.ports import Failure
from orfeo.domain.catalog import Catalog, Choice, Layer, Match
from orfeo.domain.conversation import (
    APPROVE_WINDOW,
    AgentQuestion,
    Conversation,
    Kept,
    ToolRequest,
)
from orfeo.domain.history import Outcome
from orfeo.domain.intent import (
    PROJECT_SLOT,
    PROJECT_SOURCE,
    TITLE_SLOT,
    Command,
    Intent,
    Meta,
    MetaKind,
    Risk,
)
from orfeo.domain.language import Language
from orfeo.domain.providers import DataKind, Privacy, Trust
from orfeo.domain.session import Running, RunState, Session, Unheard
from orfeo.domain.slots import DynamicSlot, TextSlot
from orfeo.domain.transcript import command_text
from tests.factories import FOCUS_READ, make_intent
from tests.fakes import (
    START,
    ManualClock,
    MemoryHistory,
    ScriptedAnswers,
    ScriptedNotifier,
    ScriptedRunner,
    TableMatcher,
)
from tests.unit.application.test_converse import ScriptedWindow
from tests.unit.application.test_execute import ARGV, executor, heard, meta

ID = "0b6f1c9e-0000-4000-8000-000000000001"
HOME = "/home/user"
TALK = Conversation(ID, "los logs", HOME)
CLOUD = Privacy({**Privacy().max_trust, DataKind.SESSION: Trust.CLOUD})
MOVE = make_intent()
CANCEL, CONFIRM = meta(MetaKind.CANCEL), meta(MetaKind.CONFIRM)
END = meta(MetaKind.SESSION_END)
SHOW, HIDE = meta(MetaKind.SESSION_SHOW), meta(MetaKind.SESSION_HIDE)
AUTO_ON = meta(MetaKind.SESSION_AUTO_ON, Risk.RED)
AUTO_OFF = meta(MetaKind.SESSION_AUTO_OFF)


def titled(kind: MetaKind) -> Intent:
    slots: dict[str, TextSlot | DynamicSlot] = {TITLE_SLOT: TextSlot(name=TITLE_SLOT)}
    if kind is MetaKind.SESSION_OPEN:
        slots[PROJECT_SLOT] = DynamicSlot(name=PROJECT_SLOT, source=PROJECT_SOURCE)
    return make_intent(
        kind.value,
        action=Meta(kind),
        slots=slots,
        templates={Language.ES: (f"meta {kind} es",), Language.EN: (f"meta {kind} en",)},
    )


OPEN, RESUME = titled(MetaKind.SESSION_OPEN), titled(MetaKind.SESSION_RESUME)


def naming(kind: MetaKind) -> Intent:
    return make_intent(
        kind.value,
        action=Meta(kind),
        slots={
            PROJECT_SLOT: DynamicSlot(name=PROJECT_SLOT, source=PROJECT_SOURCE),
            TITLE_SLOT: TextSlot(name=TITLE_SLOT),
        },
        templates={Language.ES: (f"meta {kind} es",), Language.EN: (f"meta {kind} en",)},
    )


SWITCH, CLOSE = naming(MetaKind.SESSION_SWITCH), naming(MetaKind.SESSION_CLOSE)
SHOW_NAMED = naming(MetaKind.SESSION_SHOW)
SAID, LIST = naming(MetaKind.SESSION_SAID), meta(MetaKind.SESSION_LIST)
PHRASES = {"demeteo": "demeteo", "dimitrio": "demeteo", "orfeo": "orfeo"}


class ScriptedHost:
    """Answers only the calls it was given results for; any other call fails the test."""

    def __init__(self, *results: Failure | None, running: bool = True) -> None:
        self._results: list[Failure | None] = list(results)
        self.is_running: bool = running
        self.calls: list[tuple[str, ...]] = []

    def _next(self, *call: str) -> Failure | None:
        if not self._results:
            pytest.fail(f"unexpected host call {call}")
        self.calls.append(call)
        return self._results.pop(0)

    def start(self, conversation: Conversation, *, resume: bool) -> Failure | None:
        return self._next("start", conversation.id, "resume" if resume else "new")

    def prompt(self, conversation: Conversation, text: str) -> Failure | None:
        return self._next("prompt", conversation.id, text)

    def interrupt(self, conversation: Conversation) -> Failure | None:
        return self._next("interrupt", conversation.id)

    def stop(self, conversation: Conversation) -> Failure | None:
        return self._next("stop", conversation.id)

    def restart(self, conversation: Conversation, *, resume: bool) -> Failure | None:
        mode = "auto" if conversation.auto else "default"
        return self._next("restart", conversation.id, mode, "resume" if resume else "new")

    def running(self, conversation: Conversation) -> bool:
        return self.is_running and conversation.id == ID


class MemoryIndex:
    def __init__(self, *kept: Kept) -> None:
        self.records: list[Kept] = list(kept)

    def kept(self) -> list[Kept] | Failure:
        return sorted(self.records, key=lambda one: one.used, reverse=True)

    def keep(self, kept: Kept) -> Failure | None:
        self.records = [one for one in self.records if one.conversation.id != kept.conversation.id]
        self.records.append(kept)
        return None


def conversing(
    table: Mapping[str, Match | Choice],
    host: ScriptedHost,
    *,
    templates: Mapping[str, Match | Choice] | None = None,
    privacy: Privacy = CLOUD,
    notifier: ScriptedNotifier | None = None,
    history: MemoryHistory | None = None,
    runner: ScriptedRunner | None = None,
    clock: ManualClock | None = None,
    window: ScriptedWindow | None = None,
    show_window: bool = False,
) -> Executor:
    clock = clock or ManualClock()
    talks = Conversations(
        host=host,
        index=MemoryIndex(),
        clock=clock,
        directory=HOME,
        privacy=privacy,
        new_id=lambda: ID,
        projects={"demeteo": "/home/user/Projects/demeteo"},
        phrases=PHRASES,
        window=window,
        show_window=show_window,
    )
    built = executor(
        table, notifier=notifier, history=history, runner=runner, catalog=(MOVE, SWITCH)
    )
    return replace(
        built,
        conversations=talks,
        templates=TableMatcher(table if templates is None else templates),
        clock=clock,
    )


IN_TALK = Session().converse(TALK, Language.ES)


# --- opening, leaving, resuming ---------------------------------------------------


def test_opening_a_session_starts_the_agent_and_converses_from_then_on() -> None:
    host, notifier, history = ScriptedHost(None), ScriptedNotifier(None), MemoryHistory()
    found = heard(OPEN, title="los logs")
    report = conversing({"abre": found}, host, notifier=notifier, history=history).run("abre")
    assert isinstance(report.execution, Handled)
    assert report.execution.joined == TALK
    assert report.session.conversing == TALK
    assert report.session.conversing_language is Language.ES
    assert host.calls == [("start", ID, "new")]
    assert notifier.calls == [("Orfeo", "Sesión con Claude: los logs")]
    assert history.entries[0].detail == f"opened session {ID}"


class StartedIn(ScriptedHost):
    def __init__(self) -> None:
        super().__init__(None)
        self.directories: list[str] = []

    def start(self, conversation: Conversation, *, resume: bool) -> Failure | None:
        self.directories.append(conversation.directory)
        return super().start(conversation, resume=resume)


def test_a_session_named_in_a_project_starts_in_its_directory() -> None:
    host = StartedIn()
    found = heard(OPEN, project="demeteo", title="los hooks")
    report = conversing({"abre": found}, host, notifier=ScriptedNotifier(None)).run("abre")
    assert isinstance(report.execution, Handled)
    assert host.directories == ["/home/user/Projects/demeteo"]
    assert report.session.conversing is not None
    assert report.session.conversing.title == "los hooks"


def test_a_session_is_refused_until_the_policy_allows_the_cloud() -> None:
    report = conversing({"abre": heard(OPEN)}, ScriptedHost(), privacy=Privacy()).run("abre")
    assert isinstance(report.execution, Failed)
    assert "privacy.max_trust.session is local" in str(report.execution.failure)
    assert report.session.conversing is None


def test_a_session_needs_the_daemon() -> None:
    report = executor({"abre": heard(OPEN)}).run("abre")
    assert isinstance(report.execution, Failed)
    assert "needs the daemon" in str(report.execution.failure)


def test_ending_the_session_leaves_it_and_utterances_are_heard_as_before() -> None:
    notifier, runner = ScriptedNotifier(None), ScriptedRunner(None)
    talk = conversing(
        {"fin": heard(END), "x": heard(MOVE, ws=2)},
        ScriptedHost(),
        notifier=notifier,
        runner=runner,
    )
    left = talk.run("fin", IN_TALK)
    assert isinstance(left.execution, Handled)
    assert left.session.conversing is None
    assert left.session.conversing_language is None
    assert notifier.calls == [("Orfeo", "Fuera de la sesión: los logs")]
    assert isinstance(talk.run("x", left.session).execution, Ran)


def test_ending_the_session_closes_its_window() -> None:
    window = ScriptedWindow(hide_gives=None)
    talk = conversing(
        {"fin": heard(END)}, ScriptedHost(), notifier=ScriptedNotifier(None), window=window
    )
    left = talk.run("fin", IN_TALK)
    assert isinstance(left.execution, Handled)
    assert left.execution.detail == f"left session {ID}"
    assert window.calls == [("hide",)]


def test_a_window_that_will_not_close_still_leaves_the_session() -> None:
    window = ScriptedWindow(hide_gives=Failure("hyprctl: exit status 1"))
    talk = conversing(
        {"fin": heard(END)}, ScriptedHost(), notifier=ScriptedNotifier(None), window=window
    )
    left = talk.run("fin", IN_TALK)
    assert isinstance(left.execution, Handled)
    assert left.execution.detail == f"left session {ID}; hyprctl: exit status 1"
    assert left.session.conversing is None


def test_a_session_opened_with_show_window_says_why_its_window_did_not_open() -> None:
    window = ScriptedWindow(reopen_gives=Failure("kitty: program not found"))
    history = MemoryHistory()
    talk = conversing(
        {"abre": heard(OPEN, title="los logs")},
        ScriptedHost(None),
        notifier=ScriptedNotifier(None),
        history=history,
        window=window,
        show_window=True,
    )
    report = talk.run("abre")
    assert isinstance(report.execution, Handled)
    assert report.session.conversing == TALK
    assert history.entries[0].detail == f"opened session {ID}; kitty: program not found"
    assert window.calls == [("reopen", ID)]


def test_showing_the_session_in_it_is_heard_by_orfeo_not_sent_as_a_turn() -> None:
    window = ScriptedWindow(show_gives=None)
    talk = conversing({"muestra": heard(SHOW)}, ScriptedHost(), window=window)
    report = talk.run("muestra", IN_TALK)
    assert isinstance(report.execution, Handled)
    assert report.execution.detail == f"showed session {ID}"
    assert report.session.conversing == TALK
    assert window.calls == [("show", ID)]


def test_hiding_the_session_closes_the_window_and_the_session_goes_on() -> None:
    window = ScriptedWindow(hide_gives=None)
    talk = conversing({"oculta": heard(HIDE)}, ScriptedHost(), window=window)
    report = talk.run("oculta", IN_TALK)
    assert isinstance(report.execution, Handled)
    assert report.session.conversing == TALK
    assert window.calls == [("hide",)]


def test_hiding_needs_no_session_open() -> None:
    window = ScriptedWindow(hide_gives=None)
    report = conversing({"oculta": heard(HIDE)}, ScriptedHost(), window=window).run("oculta")
    assert isinstance(report.execution, Handled)
    assert window.calls == [("hide",)]


def test_showing_with_no_session_open_fails_and_opens_nothing() -> None:
    window = ScriptedWindow()
    report = conversing({"muestra": heard(SHOW)}, ScriptedHost(), window=window).run("muestra")
    assert isinstance(report.execution, Failed)
    assert str(report.execution.failure) == "no session is open"


@pytest.mark.parametrize("intent", [SHOW, HIDE])
def test_a_window_that_fails_is_told(intent: Intent) -> None:
    failure = Failure("hyprctl: program not found")
    window = ScriptedWindow(show_gives=failure, hide_gives=failure)
    report = conversing({"x": heard(intent)}, ScriptedHost(), window=window).run("x", IN_TALK)
    assert report.execution == Failed(heard(intent), None, failure)


@pytest.mark.parametrize("intent", [SHOW, HIDE])
def test_the_window_needs_the_daemon(intent: Intent) -> None:
    report = executor({"x": heard(intent)}).run("x")
    assert isinstance(report.execution, Failed)
    assert "needs the daemon" in str(report.execution.failure)


# --- auto mode (D-167) -------------------------------------------------------------


def test_auto_mode_waits_for_confirmo_then_restarts_the_agent_in_it() -> None:
    host, notifier = ScriptedHost(None), ScriptedNotifier(None, None, None)
    talk = replace(
        conversing({"auto": heard(AUTO_ON), "confirmo": heard(CONFIRM)}, host, notifier=notifier),
        confirms=True,
    )
    asked = talk.run("auto", IN_TALK)
    assert isinstance(asked.execution, Asked)
    assert host.calls == []
    report = talk.run("confirmo", asked.session)
    assert isinstance(report.execution, Handled)
    assert report.execution.detail == f"session {ID} in auto mode"
    assert report.session.conversing == replace(TALK, auto=True)
    assert host.calls == [("restart", ID, "auto", "new")]
    assert ("Orfeo", "Claude en modo auto: los logs") in notifier.calls


def test_auto_mode_is_not_sent_as_a_turn_while_held() -> None:
    talk = conversing({"auto": heard(AUTO_ON)}, ScriptedHost(), notifier=ScriptedNotifier(None))
    talk = replace(talk, confirms=True)
    report = talk.run("auto", IN_TALK)
    assert isinstance(report.execution, Asked)
    assert report.session.conversing == TALK


def test_leaving_auto_mode_restarts_the_agent_in_the_default_one_unasked() -> None:
    host = ScriptedHost(None)
    in_auto = Session().converse(replace(TALK, auto=True), Language.EN)
    talk = conversing({"off": heard(AUTO_OFF)}, host, notifier=ScriptedNotifier(None))
    report = talk.run("off", in_auto)
    assert isinstance(report.execution, Handled)
    assert report.session.conversing == TALK
    assert report.session.conversing_language is Language.EN
    assert host.calls == [("restart", ID, "default", "new")]


def test_a_mode_already_in_force_restarts_nothing() -> None:
    host = ScriptedHost()
    talk = conversing({"off": heard(AUTO_OFF)}, host, notifier=ScriptedNotifier(None))
    report = talk.run("off", IN_TALK)
    assert isinstance(report.execution, Handled)
    assert report.execution.detail == f"session {ID} in default mode already"
    assert host.calls == []


def test_a_restart_that_fails_keeps_the_mode_it_had() -> None:
    failure = Failure("Claude is working: switch modes once it has answered")
    talk = conversing({"off": heard(AUTO_OFF)}, ScriptedHost(failure))
    in_auto = Session().converse(replace(TALK, auto=True), Language.ES)
    report = talk.run("off", in_auto)
    assert report.execution == Failed(heard(AUTO_OFF), None, failure)
    assert report.session.conversing == replace(TALK, auto=True)


def test_a_mode_needs_a_session_open() -> None:
    report = conversing({"off": heard(AUTO_OFF)}, ScriptedHost()).run("off")
    assert isinstance(report.execution, Failed)
    assert str(report.execution.failure) == "no session is open"


def test_ending_no_session_fails() -> None:
    report = conversing({"fin": heard(END)}, ScriptedHost()).run("fin")
    assert isinstance(report.execution, Failed)
    assert str(report.execution.failure) == "no session is open"


def test_resuming_by_title_starts_the_agent_again_when_it_has_gone() -> None:
    host = ScriptedHost(None, running=False)
    talk = conversing(
        {"retoma": heard(RESUME, title="logs")}, host, notifier=ScriptedNotifier(None)
    )
    assert talk.conversations is not None
    old = ManualClock().now()
    talk.conversations.index.keep(Kept(TALK, old, old))
    report = talk.run("retoma")
    assert isinstance(report.execution, Handled)
    assert report.session.conversing == TALK
    assert host.calls == [("start", ID, "resume")]


def test_a_session_the_slot_llm_opened_speaks_the_language_of_its_words() -> None:
    notifier = ScriptedNotifier(None)
    found = replace(heard(OPEN, "en"), layer=Layer.LLM)
    text = "Inicia sesión en Cloud Code."
    report = conversing({text: found}, ScriptedHost(None), notifier=notifier).run(text)
    assert report.session.conversing_language is Language.ES
    assert notifier.calls == [("Orfeo", "Sesión con Claude: sesión 1")]


def test_a_session_a_template_opened_speaks_the_template_language() -> None:
    notifier = ScriptedNotifier(None)
    text = "abre una sesión de Claude"
    talk = conversing({text: heard(OPEN, "en")}, ScriptedHost(None), notifier=notifier)
    assert talk.run(text).session.conversing_language is Language.EN


# --- turns ----------------------------------------------------------------------


def test_an_utterance_in_a_session_is_its_next_turn() -> None:
    host, history = ScriptedHost(None), MemoryHistory()
    report = conversing({}, host, history=history).run("revisa los logs del sistema", IN_TALK)
    assert report.execution == Turned(TALK, "revisa los logs del sistema")
    assert host.calls == [("prompt", ID, "revisa los logs del sistema")]
    assert report.session.conversing == TALK
    assert report.session.state(ID) is RunState.WORKING
    assert history.entries == []


def test_a_turn_is_answered_in_its_own_language() -> None:
    answers = ScriptedAnswers("El servicio falló al arrancar.")
    talk = replace(conversing({}, ScriptedHost(None)), answers=answers)
    in_english = Session().converse(TALK, Language.EN)
    turned = talk.run("revisa los logs del system", in_english).session
    assert turned.conversing_language is Language.ES
    answered = talk.turn_answered(turned, ID, "The service failed to start.")
    [(prompt, language)] = answers.calls
    assert prompt.startswith("Resume en una o dos frases")
    assert prompt.endswith("The service failed to start.")
    assert language is Language.ES
    assert (answered.said, answered.language) == ("El servicio falló al arrancar.", Language.ES)


def test_a_turn_whose_words_decide_nothing_keeps_the_language() -> None:
    in_english = Session().converse(TALK, Language.EN)
    report = conversing({}, ScriptedHost(None)).run("journalctl", in_english)
    assert report.session.conversing_language is Language.EN


def test_a_template_heard_in_a_session_runs_on_the_desktop_not_as_a_turn() -> None:
    runner, history = ScriptedRunner(None), MemoryHistory()
    found = heard(MOVE, ws=2)
    report = conversing({"x": found}, ScriptedHost(), runner=runner, history=history).run(
        "x", IN_TALK
    )
    assert isinstance(report.execution, Ran)
    assert runner.calls == [ARGV]
    assert [entry.intent_id for entry in history.entries] == [MOVE.id]
    assert report.session.conversing == TALK


RED_MOVE = make_intent("red_move", risk=Risk.RED)
SEARCH = make_intent(
    "web_search_test",
    action=Meta(MetaKind.ASK_WEB),
    slots={"query": TextSlot(name="query")},
    templates={Language.ES: ("busca {query}",), Language.EN: ("search {query}",)},
)
MORE = meta(MetaKind.ASK_MORE)
PLAY = make_intent("play", action=Command(("playerctl", "play")), slots={}, templates={})


@pytest.mark.parametrize(
    "found",
    [
        replace(heard(MOVE, ws=2), layer=Layer.LLM),
        heard(RED_MOVE, ws=2),
        heard(SEARCH, query="el fallo en los tests"),
        heard(CONFIRM),
        heard(MORE),
        heard(meta(MetaKind.REPEAT)),
        heard(meta(MetaKind.MISROUTE)),
        heard(meta(MetaKind.UNDO)),
    ],
    ids=["slot-llm", "red", "free-text", "confirm", "ask-more", "repeat", "misroute", "undo"],
)
def test_a_match_that_is_not_strict_in_a_session_is_its_turn(found: Match) -> None:
    host, history = ScriptedHost(None), MemoryHistory()
    report = conversing({"x": found}, host, history=history).run("x", IN_TALK)
    assert report.execution == Turned(TALK, "x", match=found)
    assert host.calls == [("prompt", ID, "x")]
    assert history.entries == []


@pytest.mark.parametrize("said", ["Continúa.", "reanuda", "Resume"])
def test_a_bare_go_on_in_a_session_is_its_turn_not_the_music(said: str) -> None:
    host, runner = ScriptedHost(None), ScriptedRunner()
    found = heard(PLAY)
    talk = conversing({command_text(said): found}, host, runner=runner)
    report = talk.run(said, IN_TALK)
    assert report.execution == Turned(TALK, said, match=found)
    assert runner.calls == []


def test_the_music_named_in_a_session_still_plays() -> None:
    runner = ScriptedRunner(None)
    talk = conversing({"reanuda la música": heard(PLAY)}, ScriptedHost(), runner=runner)
    assert isinstance(talk.run("reanuda la música", IN_TALK).execution, Ran)
    assert runner.calls == [("playerctl", "play")]


def test_a_question_pointing_at_no_focus_item_in_a_session_is_its_turn() -> None:
    host = ScriptedHost(None)
    found = heard(FOCUS_READ)
    report = conversing({"y qué dice ese": found}, host).run("y qué dice ese", IN_TALK)
    assert report.execution == Turned(TALK, "y qué dice ese")
    assert host.calls == [("prompt", ID, "y qué dice ese")]


def test_a_session_hears_only_the_templates() -> None:
    host = ScriptedHost(None)
    talk = conversing({"x": heard(END)}, host, templates={})
    report = talk.run("x", IN_TALK)
    assert isinstance(report.execution, Turned)
    assert report.session.conversing == TALK


@pytest.mark.parametrize("button", [False, True])
def test_a_buttons_phrase_runs_as_the_same_words_spoken_do(button: bool) -> None:
    runner, history = ScriptedRunner(None), MemoryHistory()
    found = heard(MOVE, ws=2)
    talk = conversing({"x": found}, ScriptedHost(), runner=runner, history=history)
    report = replace(talk, button=button).run("x", IN_TALK)
    assert isinstance(report.execution, Ran)
    assert runner.calls == [ARGV]
    assert [entry.intent_id for entry in history.entries] == [MOVE.id]
    assert report.session.conversing == TALK


def test_a_buttons_free_text_phrase_runs_where_the_same_words_spoken_are_a_turn() -> None:
    found = replace(heard(MOVE, ws=2), layer=Layer.LLM)
    runner = ScriptedRunner(None)
    talk = conversing({"x": found}, ScriptedHost(), runner=runner)
    report = replace(talk, button=True).run("x", IN_TALK)
    assert isinstance(report.execution, Ran)


def test_a_buttons_phrase_in_a_session_is_heard_past_the_templates() -> None:
    runner = ScriptedRunner(None)
    talk = conversing({"x": heard(MOVE, ws=2)}, ScriptedHost(), runner=runner, templates={})
    report = replace(talk, button=True).run("x", IN_TALK)
    assert isinstance(report.execution, Ran)
    assert runner.calls == [ARGV]


def test_a_turn_that_cannot_be_sent_fails() -> None:
    history = MemoryHistory()
    report = conversing({}, ScriptedHost(Failure("herdr: down")), history=history).run(
        "hola", IN_TALK
    )
    assert report.execution == Turned(TALK, "hola", Failure("herdr: down"))
    assert history.entries == []


def test_cancel_in_a_session_interrupts_the_turn() -> None:
    host = ScriptedHost(None)
    working = IN_TALK.working(ID)
    report = conversing({"cancela": heard(CANCEL)}, host).run("cancela", working)
    assert isinstance(report.execution, Handled)
    assert host.calls == [("interrupt", ID)]
    assert report.session.conversing == TALK
    assert report.session.state(ID) is RunState.IDLE


# --- tool calls -----------------------------------------------------------------

RM = ToolRequest("Bash", "rm -rf build")


def test_a_read_is_held_too_since_claude_code_asked_about_it() -> None:
    # Which calls ask is Claude Code's check; Orfeo never second-guesses it.
    read = ToolRequest("Bash", "journalctl -b | tail")
    gate, session = conversing({}, ScriptedHost(), notifier=ScriptedNotifier(None)).tool(
        IN_TALK, read, "call-1", ID
    )
    assert gate == Gate(allowed=None)
    assert session.approving is not None
    assert session.approving.request == read


def test_a_tool_call_from_another_session_is_denied() -> None:
    gate, session = conversing({}, ScriptedHost()).tool(IN_TALK, RM, "call-1", "other")
    assert gate == Gate(allowed=False, reason="not a session Orfeo runs")
    assert session.approving is None


def test_a_tool_call_is_denied_once_the_policy_no_longer_allows_sessions() -> None:
    gate, _ = conversing({}, ScriptedHost(), privacy=Privacy()).tool(IN_TALK, RM, "call-1", ID)
    assert gate.allowed is False
    assert "privacy.max_trust.session" in (gate.reason or "")


def test_a_tool_call_that_changes_something_is_held_and_shown() -> None:
    notifier = ScriptedNotifier(None)
    gate, session = conversing({}, ScriptedHost(), notifier=notifier).tool(
        IN_TALK, RM, "call-1", ID
    )
    assert gate == Gate(allowed=None)
    assert session.approving is not None
    assert (session.approving.request, session.approving.call) == (RM, "call-1")
    assert notifier.calls == [("Orfeo", "Claude quiere usar Bash: rm -rf build")]


def test_a_second_tool_call_while_one_is_held_waits_unasked_behind_it() -> None:
    talk = conversing({}, ScriptedHost(), notifier=ScriptedNotifier(None))
    _, held = talk.tool(IN_TALK, RM, "call-1", ID)
    write = ToolRequest("Write", "/home/user/notes.md")
    gate, session = talk.tool(held, write, "call-2", ID)
    assert gate == Gate(allowed=None)
    assert session.approving == held.approving
    assert [(c.call, c.deadline) for c in session.approvals[1:]] == [("call-2", None)]


def test_confirmo_allows_the_held_tool_call() -> None:
    notifier, history = ScriptedNotifier(None, None), MemoryHistory()
    talk = conversing(
        {"confirmo": heard(CONFIRM)}, ScriptedHost(), notifier=notifier, history=history
    )
    _, held = talk.tool(IN_TALK, RM, "call-1", ID)
    report = talk.run("confirmo", held)
    assert isinstance(report.execution, Ruled)
    assert report.execution.allowed
    assert report.execution.approving == held.approving
    assert report.session == IN_TALK
    assert notifier.calls[-1] == ("Orfeo", "Permitido: Bash: rm -rf build")
    (entry,) = history.entries
    assert (entry.outcome, entry.intent_id) == (Outcome.RAN, "confirm")
    assert entry.detail == f"allowed Bash of session {ID}"
    assert "rm" not in (entry.detail or "")


def test_anything_else_denies_the_held_tool_call_and_is_not_a_turn() -> None:
    notifier, history = ScriptedNotifier(None, None), MemoryHistory()
    talk = conversing({}, ScriptedHost(), notifier=notifier, history=history)
    _, held = talk.tool(IN_TALK, RM, "call-1", ID)
    report = talk.run("mejor no hagas eso", held)
    assert isinstance(report.execution, Ruled)
    assert not report.execution.allowed
    assert report.session.approving is None
    assert notifier.calls[-1] == ("Orfeo", "Denegado: Bash: rm -rf build")
    (entry,) = history.entries
    assert (entry.outcome, entry.intent_id) == (Outcome.NO_MATCH, None)
    assert entry.detail == f"denied Bash of session {ID}"


def test_no_denies_the_held_tool_call_as_a_refusal() -> None:
    history = MemoryHistory()
    talk = conversing(
        {"no": heard(CANCEL)},
        ScriptedHost(),
        notifier=ScriptedNotifier(None, None),
        history=history,
    )
    _, held = talk.tool(IN_TALK, RM, "call-1", ID)
    report = talk.run("no", held)
    assert isinstance(report.execution, Ruled)
    assert not report.execution.allowed
    (entry,) = history.entries
    assert (entry.outcome, entry.intent_id) == (Outcome.REFUSED, "cancel")


def test_a_held_tool_call_is_denied_when_its_time_runs_out() -> None:
    clock, notifier = ManualClock(), ScriptedNotifier(None, None)
    talk = conversing({}, ScriptedHost(), notifier=notifier, clock=clock)
    _, held = talk.tool(IN_TALK, RM, "call-1", ID)
    early, still = talk.expire_approval(held)
    assert early is None
    assert still == held
    clock.advance(APPROVE_WINDOW.total_seconds())
    ruled, session = talk.expire_approval(held)
    assert isinstance(ruled, Ruled)
    assert not ruled.allowed
    assert session == IN_TALK
    assert notifier.calls[-1] == ("Orfeo", "Sin confirmar, denegado: Bash: rm -rf build")


def test_an_answer_makes_its_session_the_most_recent_with_a_summary() -> None:
    clock = ManualClock()
    talk = conversing({}, ScriptedHost(), clock=clock)
    assert talk.conversations is not None
    other = Conversation("other", "the build", HOME)
    talk.conversations.index.keep(Kept(TALK, clock.now(), clock.now()))
    clock.advance(60)
    talk.conversations.index.keep(Kept(other, clock.now(), clock.now()))
    clock.advance(60)
    answered = talk.turn_answered(IN_TALK, ID, "Encontré tres errores.\n\nEl primero…")
    assert answered.said == "Encontré tres errores."
    assert answered.summary_failure is None
    kept = talk.conversations.index.kept()
    assert not isinstance(kept, Failure)
    assert [one.conversation.id for one in kept] == [ID, "other"]
    assert kept[0].summary == "Encontré tres errores."
    assert kept[0].used == clock.now()


def test_an_answer_from_a_session_left_is_not_noted() -> None:
    talk = conversing({}, ScriptedHost())
    assert talk.conversations is not None
    answered = talk.turn_answered(Session(), ID, "Hecho.")
    assert (answered.current, answered.conversation) == (False, None)
    assert talk.conversations.index.kept() == []


# --- the agent's questions (D-168) -----------------------------------------------------

HOW = AgentQuestion("¿Cómo lo cambio?", ("Reiniciar", "Teclas", "Nada"))
RISK = AgentQuestion("¿Pide confirmación?", ("Sí", "No"))
ASK = ToolRequest("AskUserQuestion", "¿Cómo lo cambio?", (HOW,))
ASK_TWO = ToolRequest("AskUserQuestion", "…", (HOW, RISK))
CHOOSE = meta(MetaKind.CHOOSE_OPTION)


def test_a_question_is_held_and_shown_with_its_numbered_options() -> None:
    notifier = ScriptedNotifier(None)
    talk = conversing({}, ScriptedHost(), notifier=notifier)
    gate, session = talk.tool(IN_TALK, ASK, "call-1", ID)
    assert gate == Gate(allowed=None)
    assert session.approving is not None
    assert session.approving.asking == HOW
    assert notifier.calls == [
        ("Orfeo", "Claude pregunta: ¿Cómo lo cambio?\n1. Reiniciar\n2. Teclas\n3. Nada")
    ]


def test_an_option_named_by_its_number_answers_the_question() -> None:
    history = MemoryHistory()
    talk = conversing(
        {"tres": heard(CHOOSE, option="3")},
        ScriptedHost(),
        notifier=ScriptedNotifier(None, None),
        history=history,
    )
    _, held = talk.tool(IN_TALK, ASK, "call-1", ID)
    report = talk.run("tres", held)
    assert isinstance(report.execution, Ruled)
    assert report.execution.allowed
    assert report.execution.answers == {"¿Cómo lo cambio?": "Nada"}
    assert report.session.approving is None
    (entry,) = history.entries
    assert entry.outcome is Outcome.RAN


def test_each_question_is_asked_in_turn_and_all_are_answered_together() -> None:
    clock = ManualClock()
    talk = conversing(
        {"uno": heard(CHOOSE, option="1"), "dos": heard(CHOOSE, option="2")},
        ScriptedHost(),
        notifier=ScriptedNotifier(None, None),
        clock=clock,
    )
    _, held = talk.tool(IN_TALK, ASK_TWO, "call-1", ID)
    clock.advance(15)
    first = talk.run("uno", held)
    assert isinstance(first.execution, Ruled)
    assert first.execution.further is not None
    further = first.execution.further
    assert first.session.approving == further
    assert further.asking == RISK
    assert further.deadline == clock.now() + APPROVE_WINDOW
    second = talk.run("dos", first.session)
    assert isinstance(second.execution, Ruled)
    assert second.execution.allowed
    assert second.execution.answers == {
        "¿Cómo lo cambio?": "Reiniciar",
        "¿Pide confirmación?": "No",
    }
    assert second.session.approving is None


def test_a_number_past_the_options_picks_none() -> None:
    talk = conversing(
        {"cuatro": heard(CHOOSE, option="4")}, ScriptedHost(), notifier=ScriptedNotifier(None, None)
    )
    _, held = talk.tool(IN_TALK, ASK, "call-1", ID)
    report = talk.run("cuatro", held)
    assert isinstance(report.execution, Ruled)
    assert not report.execution.allowed
    assert (
        report.execution.reason == 'The user picked no option by voice. They said instead: "cuatro"'
    )


@pytest.mark.parametrize("said", ["confirmo", "mejor usa las teclas"])
def test_words_that_name_no_option_are_passed_to_the_agent(said: str) -> None:
    talk = conversing(
        {"confirmo": heard(CONFIRM)}, ScriptedHost(), notifier=ScriptedNotifier(None, None)
    )
    _, held = talk.tool(IN_TALK, ASK, "call-1", ID)
    report = talk.run(said, held)
    assert isinstance(report.execution, Ruled)
    assert not report.execution.allowed
    assert (
        report.execution.reason
        == f'The user picked no option by voice. They said instead: "{said}"'
    )
    assert report.session.approving is None


def test_an_option_picked_for_a_plain_tool_call_does_not_allow_it() -> None:
    talk = conversing(
        {"uno": heard(CHOOSE, option="1")}, ScriptedHost(), notifier=ScriptedNotifier(None, None)
    )
    _, held = talk.tool(IN_TALK, RM, "call-1", ID)
    report = talk.run("uno", held)
    assert isinstance(report.execution, Ruled)
    assert not report.execution.allowed
    assert report.execution.reason is None


# --- several sessions at once (D-169) ---------------------------------------------------

DEMETEO = Conversation("d3m3", "demeteo", "/home/user/Projects/demeteo", project="demeteo")
BOTH = IN_TALK.converse(DEMETEO, Language.EN).converse(TALK, Language.ES)


def test_a_background_sessions_tool_call_is_held_and_toasted_by_its_pet_and_name() -> None:
    notifier = ScriptedNotifier(None)
    talk = conversing({}, ScriptedHost(), notifier=notifier)
    gate, session = talk.tool(BOTH, RM, "call-1", DEMETEO.id)
    assert gate == Gate(allowed=None)
    assert session.approving is not None
    assert session.approving.conversation == DEMETEO
    assert session.conversing == TALK
    assert notifier.calls == [("Orfeo", "🐢 demeteo asks to use Bash: rm -rf build")]


def test_the_call_queued_next_is_asked_and_toasted_once_the_first_is_ruled() -> None:
    notifier = ScriptedNotifier(None, None, None)
    talk = conversing({"confirmo": heard(CONFIRM)}, ScriptedHost(), notifier=notifier)
    _, held = talk.tool(BOTH, RM, "call-1", ID)
    _, queued = talk.tool(held, ToolRequest("Bash", "make"), "call-2", DEMETEO.id)
    report = talk.run("confirmo", queued)
    assert isinstance(report.execution, Ruled)
    assert (report.execution.approving.call, report.execution.allowed) == ("call-1", True)
    asked = report.session.approving
    assert asked is not None
    assert (asked.call, asked.deadline) == ("call-2", talk.clock.now() + APPROVE_WINDOW)
    assert notifier.calls[-1] == ("Orfeo", "🐢 demeteo asks to use Bash: make")


def test_a_call_denied_by_cancel_or_its_deadline_has_the_next_asked() -> None:
    clock = ManualClock()
    notifier = ScriptedNotifier(None, None, None, None, None)
    talk = conversing({}, ScriptedHost(), notifier=notifier, clock=clock)
    _, held = talk.tool(BOTH, RM, "call-1", ID)
    _, queued = talk.tool(held, ToolRequest("Bash", "make"), "call-2", DEMETEO.id)
    ruled, withdrawn = talk.withdraw_approval(queued)
    assert ruled is not None
    assert withdrawn.approving is not None
    assert withdrawn.approving.call == "call-2"
    clock.advance(APPROVE_WINDOW.total_seconds())
    expired, after = talk.expire_approval(withdrawn)
    assert expired is not None
    assert after.approvals == ()


def test_a_background_answer_is_toasted_by_its_pet_and_not_said() -> None:
    notifier = ScriptedNotifier(None)
    answers = ScriptedAnswers("The tests pass.")
    talk = replace(conversing({}, ScriptedHost(), notifier=notifier), answers=answers)
    answered = talk.turn_answered(BOTH, DEMETEO.id, "All 42 tests pass.\n\nDetails…")
    assert (answered.current, answered.background) == (False, True)
    assert (answered.conversation, answered.said) == (DEMETEO, "The tests pass.")
    assert answered.language is Language.EN
    assert notifier.calls == [("Orfeo", "🐢 demeteo finished: The tests pass.")]


def test_the_focused_answer_is_not_toasted() -> None:
    notifier = ScriptedNotifier()
    answered = conversing({}, ScriptedHost(), notifier=notifier).turn_answered(BOTH, ID, "Hecho.")
    assert (answered.current, answered.background) == (True, False)
    assert notifier.calls == []


def test_opening_in_a_project_already_running_focuses_its_session() -> None:
    host = ScriptedHost(None)
    found = heard(OPEN, project="demeteo")
    talk = conversing({"abre": found}, host, notifier=ScriptedNotifier(None))
    report = talk.run("abre", BOTH.left())
    assert isinstance(report.execution, Handled)
    assert report.execution.detail == f"focused session {DEMETEO.id}"
    assert host.calls == [("start", DEMETEO.id, "resume")]
    assert report.session.conversing == DEMETEO
    assert len(report.session.running) == len(BOTH.running)


# --- several sessions by name (D-170) -----------------------------------------------


def test_a_turn_that_starts_with_a_running_sessions_name_goes_there_alone() -> None:
    host = ScriptedHost(None, None)
    report = conversing({}, host).run("Dimitrio, corre los tests.", BOTH)
    assert report.execution == Turned(DEMETEO, "corre los tests")
    assert host.calls[-1] == ("prompt", DEMETEO.id, "corre los tests")
    assert report.session.conversing == TALK
    assert report.session.state(DEMETEO.id) is RunState.WORKING
    assert report.session.state(ID) is RunState.IDLE
    assert report.session.of(DEMETEO.id) == Running(DEMETEO, Language.ES, busy=True)


def test_a_name_reaches_its_session_outside_session_mode_too() -> None:
    host = ScriptedHost(None, None)
    report = conversing({}, host).run("demeteo, corre los tests", BOTH.left())
    assert report.execution == Turned(DEMETEO, "corre los tests")
    assert report.session.conversing is None


def test_the_name_alone_moves_the_focus_and_says_what_it_left_unheard() -> None:
    notifier, history = ScriptedNotifier(None), MemoryHistory()
    unheard = Unheard("All 42 tests pass.", "The tests pass.", START)
    session = BOTH.unheard(DEMETEO.id, unheard)
    report = conversing({}, ScriptedHost(), notifier=notifier, history=history).run(
        "Demeteo.", session
    )
    assert isinstance(report.execution, Handled)
    assert report.execution.said == "The tests pass."
    assert report.execution.language is Language.EN
    assert report.session.conversing == DEMETEO
    assert report.session.state(DEMETEO.id) is RunState.IDLE
    assert notifier.calls == [("Orfeo", "Now in the session: 🐢 demeteo")]
    assert [entry.intent_id for entry in history.entries] == [SWITCH.id]


def test_a_bare_orfeo_never_names_a_session() -> None:
    orfeo = Conversation("o1", "orfeo", "/home/user/Projects/orfeo", project="orfeo")
    host = ScriptedHost(None)
    session = BOTH.converse(orfeo, Language.ES).converse(TALK, Language.ES)
    report = conversing({}, host).run("orfeo revisa el daemon", session)
    assert report.execution == Turned(TALK, "orfeo revisa el daemon")


def test_a_name_whose_session_does_not_run_is_part_of_the_turn() -> None:
    host = ScriptedHost(None)
    report = conversing({}, host).run("demeteo corre los tests", IN_TALK)
    assert report.execution == Turned(TALK, "demeteo corre los tests")


def test_switching_by_name_or_title_moves_the_focus() -> None:
    talk = conversing(
        {"a": heard(SWITCH, project="demeteo"), "b": heard(SWITCH, "en", title="los logs")},
        ScriptedHost(),
        notifier=ScriptedNotifier(None, None),
    )
    to_demeteo = talk.run("a", BOTH)
    assert isinstance(to_demeteo.execution, Handled)
    assert to_demeteo.execution.said is None
    assert to_demeteo.session.conversing == DEMETEO
    back = talk.run("b", to_demeteo.session)
    assert back.session.conversing == TALK
    assert len(back.session.running) == len(BOTH.running)


def test_switching_moves_the_session_window_to_the_session_focused() -> None:
    """D-175: "muestra la sesión de demeteo" with the window showing another session."""
    window = ScriptedWindow(follow_gives=None)
    talk = conversing(
        {"muestra": heard(SWITCH, project="demeteo")},
        ScriptedHost(),
        notifier=ScriptedNotifier(None),
        window=window,
    )
    report = talk.run("muestra", BOTH)
    assert report.session.conversing == DEMETEO
    assert window.calls == [("follow", DEMETEO.id)]


def test_switching_to_the_session_focused_leaves_its_window_alone() -> None:
    window = ScriptedWindow()
    talk = conversing(
        {"muestra": heard(SWITCH, title="los logs")},
        ScriptedHost(),
        notifier=ScriptedNotifier(None),
        window=window,
    )
    report = talk.run("muestra", BOTH)
    assert isinstance(report.execution, Handled)
    assert window.calls == []


def test_a_window_that_cannot_follow_still_moves_the_focus() -> None:
    window = ScriptedWindow(follow_gives=Failure("hyprctl: exit status 1"))
    talk = conversing({}, ScriptedHost(), notifier=ScriptedNotifier(None), window=window)
    execution, session = talk.focus_session(BOTH, DEMETEO.id)
    assert isinstance(execution, Handled)
    assert execution.detail == f"focused session {DEMETEO.id}; hyprctl: exit status 1"
    assert session.conversing == DEMETEO


def test_showing_a_session_by_name_focuses_it_and_opens_its_window() -> None:
    """D-176: "muestra la sesión de demeteo" after the window closed with another session."""
    window = ScriptedWindow(reopen_gives=None)
    talk = conversing(
        {"muestra": heard(SHOW_NAMED, project="demeteo")},
        ScriptedHost(),
        notifier=ScriptedNotifier(None),
        window=window,
    )
    report = talk.run("muestra", BOTH)
    assert isinstance(report.execution, Handled)
    assert report.session.conversing == DEMETEO
    assert window.calls == [("reopen", DEMETEO.id)]


def test_showing_the_session_focused_by_name_brings_its_window_up() -> None:
    window = ScriptedWindow(show_gives=None)
    talk = conversing(
        {"muestra": heard(SHOW_NAMED, project="demeteo")},
        ScriptedHost(),
        notifier=ScriptedNotifier(None),
        window=window,
    )
    report = talk.run("muestra", BOTH.converse(DEMETEO, Language.EN))
    assert report.session.conversing == DEMETEO
    assert window.calls == [("show", DEMETEO.id)]


def test_showing_a_session_that_does_not_run_opens_nothing() -> None:
    window = ScriptedWindow()
    talk = conversing(
        {"muestra": heard(SHOW_NAMED, project="orfeo")}, ScriptedHost(), window=window
    )
    report = talk.run("muestra", BOTH)
    assert isinstance(report.execution, Failed)
    assert report.session.conversing == TALK
    assert window.calls == []


def test_switching_to_a_session_that_does_not_run_fails() -> None:
    talk = conversing({"a": heard(SWITCH, title="las facturas")}, ScriptedHost())
    report = talk.run("a", BOTH)
    assert isinstance(report.execution, Failed)
    assert str(report.execution.failure) == "no running session is called 'las facturas'"
    assert report.session.conversing == TALK


def test_closing_a_session_stops_its_agent_and_drops_its_calls() -> None:
    host, window = ScriptedHost(None), ScriptedWindow(hide_gives=None)
    notifier, clock = ScriptedNotifier(None, None), ManualClock()
    talk = conversing(
        {"cierra": heard(CLOSE, title="los logs")},
        host,
        notifier=notifier,
        window=window,
        clock=clock,
    )
    _, held = talk.tool(BOTH, RM, "call-1", ID)
    _, queued = talk.tool(held, ToolRequest("Bash", "make"), "call-2", ID)
    clock.advance(APPROVE_WINDOW.total_seconds())
    report = talk.run("cierra", queued)
    assert isinstance(report.execution, Handled)
    assert report.execution.detail == f"closed session {ID}"
    assert host.calls == [("stop", ID)]
    assert window.calls == [("hide",)]
    assert [one.conversation for one in report.session.running] == [DEMETEO]
    assert report.session.conversing is None
    assert report.session.approvals == ()
    assert notifier.calls[-1] == ("Orfeo", "Sesión cerrada: 🐌 los logs")


def test_closing_this_session_unnamed_closes_the_focused_one() -> None:
    host, window = ScriptedHost(None), ScriptedWindow(hide_gives=None)
    talk = conversing(
        {"cierra esta": heard(CLOSE)},
        host,
        notifier=ScriptedNotifier(None),
        window=window,
    )
    report = talk.run("cierra esta", BOTH)
    assert isinstance(report.execution, Handled)
    assert host.calls == [("stop", ID)]
    assert [one.conversation for one in report.session.running] == [DEMETEO]
    assert report.session.conversing is None


def test_closing_this_session_with_none_focused_fails() -> None:
    talk = conversing({"cierra esta": heard(CLOSE)}, ScriptedHost())
    report = talk.run("cierra esta", BOTH.left())
    assert isinstance(report.execution, Failed)
    assert report.execution.failure == Failure("no session was named")


def test_closing_a_background_session_keeps_the_focus() -> None:
    talk = conversing(
        {"cierra": heard(CLOSE, project="demeteo")},
        ScriptedHost(),
        notifier=ScriptedNotifier(None),
    )
    report = talk.run("cierra", BOTH)
    assert isinstance(report.execution, Handled)
    assert report.session.conversing == TALK
    assert [one.conversation for one in report.session.running] == [TALK]


def test_a_session_that_will_not_stop_stays_running() -> None:
    failure = Failure("herdr: down")
    talk = conversing({"cierra": heard(CLOSE, title="los logs")}, ScriptedHost(failure))
    report = talk.run("cierra", BOTH)
    assert report.execution == Failed(heard(CLOSE, title="los logs"), None, failure)
    assert len(report.session.running) == len(BOTH.running)


def test_ending_the_session_leaves_every_agent_running() -> None:
    talk = conversing({"fin": heard(END)}, ScriptedHost(), notifier=ScriptedNotifier(None))
    report = talk.run("fin", BOTH)
    assert report.session.conversing is None
    assert report.session.running == BOTH.running


def test_the_sessions_are_listed_with_their_pets_shown_and_their_states_said() -> None:
    talk = conversing({"x": heard(LIST, "en")}, ScriptedHost())
    listed = talk.run("x", BOTH.working(ID))
    assert isinstance(listed.execution, Answered)
    assert listed.execution.answer == (
        "Sessions: 🐌 los logs, working (current); 🐢 demeteo, idle."
    )
    assert listed.execution.spoken == "Sessions: los logs, working (current); demeteo, idle."
    unread = BOTH.left().unheard(DEMETEO.id, Unheard("Hecho.", "Hecho.", START))
    later = talk.run("x", replace(unread, running=unread.running[1:]))
    assert unread.running[0].conversation == TALK
    assert isinstance(later.execution, Answered)
    assert later.execution.spoken == "Sessions: demeteo, with an unheard answer."


def test_no_sessions_running_is_said_so() -> None:
    report = conversing({"x": heard(LIST)}, ScriptedHost()).run("x")
    assert isinstance(report.execution, Answered)
    assert report.execution.answer == "No hay sesiones abiertas."


def test_what_a_background_session_said_is_said_once_asked_and_marked_heard() -> None:
    unheard = Unheard("All 42 tests pass.", "The tests pass.", START)
    session = BOTH.unheard(DEMETEO.id, unheard)
    talk = conversing({"x": heard(SAID, project="demeteo")}, ScriptedHost())
    report = talk.run("x", session)
    assert isinstance(report.execution, Answered)
    assert report.execution.answer == "The tests pass."
    assert report.execution.trust is Trust.CLOUD
    assert report.session.state(DEMETEO.id) is RunState.IDLE
    again = talk.run("x", report.session)
    assert isinstance(again.execution, Failed)
    assert str(again.execution.failure) == "demeteo has no answer left unheard"


def test_a_strict_template_wins_over_a_sessions_name() -> None:
    runner = ScriptedRunner(None)
    talk = conversing({"demeteo corre": heard(MOVE, ws=2)}, ScriptedHost(), runner=runner)
    report = talk.run("demeteo corre", BOTH)
    assert isinstance(report.execution, Ran)
    assert runner.calls == [ARGV]


def test_outside_session_mode_a_name_of_no_running_session_goes_to_the_router() -> None:
    runner = ScriptedRunner(None)
    found = replace(heard(MOVE, ws=2), layer=Layer.LLM)
    talk = conversing({"demeteo, corre": found}, ScriptedHost(), runner=runner, templates={})
    report = talk.run("demeteo, corre", IN_TALK.left())
    assert isinstance(report.execution, Ran)
    assert runner.calls == [ARGV]


# --- the wake word, and a UI's clicks (D-171) ---------------------------------------


def test_the_wake_words_utterance_is_never_a_turn() -> None:
    hands_free = replace(conversing({}, ScriptedHost()), hands_free=True)
    report = hands_free.run("revisa los logs", BOTH)
    assert report.execution is None
    named = hands_free.run("Dimitrio, corre los tests.", BOTH)
    assert named.execution is None
    assert named.session.state(DEMETEO.id) is RunState.IDLE


def test_the_wake_words_utterance_is_routed_as_with_no_session_open() -> None:
    runner = ScriptedRunner(None)
    found = replace(heard(MOVE, ws=2), layer=Layer.LLM)
    talk = conversing({"sube": found}, ScriptedHost(), runner=runner, templates={})
    report = replace(talk, hands_free=True).run("sube", BOTH)
    assert isinstance(report.execution, Ran)
    assert runner.calls == [ARGV]
    assert report.session.conversing == TALK


def test_the_wake_word_answers_a_held_tool_call() -> None:
    notifier = ScriptedNotifier(None, None)
    talk = conversing({"confirmo": heard(CONFIRM)}, ScriptedHost(), notifier=notifier)
    _, held = talk.tool(BOTH.left(), RM, "call-1", DEMETEO.id)
    report = replace(talk, hands_free=True).run("confirmo", held)
    assert isinstance(report.execution, Ruled)
    assert report.execution.allowed is True
    assert report.session.approvals == ()


def test_opening_in_a_project_already_running_says_what_it_left_unheard() -> None:
    unheard = Unheard("All 42 tests pass.", "The tests pass.", START)
    session = BOTH.left().unheard(DEMETEO.id, unheard)
    talk = conversing(
        {"abre": heard(OPEN, project="demeteo")},
        ScriptedHost(None),
        notifier=ScriptedNotifier(None),
    )
    report = talk.run("abre", session)
    assert isinstance(report.execution, Handled)
    assert report.execution.said == "The tests pass."
    assert report.session.state(DEMETEO.id) is RunState.IDLE


def test_a_click_focuses_a_session_by_its_id_unrecorded() -> None:
    notifier, history = ScriptedNotifier(None), MemoryHistory()
    talk = conversing({}, ScriptedHost(), notifier=notifier, history=history)
    unheard = Unheard("All 42 tests pass.", "The tests pass.", START)
    execution, session = talk.focus_session(BOTH.unheard(DEMETEO.id, unheard), DEMETEO.id)
    assert isinstance(execution, Handled)
    assert (execution.match.intent, execution.said) == (SWITCH, "The tests pass.")
    assert execution.language is Language.EN
    assert session.conversing == DEMETEO
    assert session.state(DEMETEO.id) is RunState.IDLE
    assert history.entries == []
    assert talk.focus_session(BOTH, "gone") == (None, BOTH)


def test_a_click_closes_a_session_by_its_id() -> None:
    host = ScriptedHost(None)
    talk = replace(
        conversing({}, host, notifier=ScriptedNotifier(None)), catalog=Catalog((MOVE, CLOSE))
    )
    execution, session = talk.close_session(BOTH.left(), ID)
    assert isinstance(execution, Handled)
    assert execution.closed == TALK
    assert host.calls == [("stop", ID)]
    assert [one.conversation for one in session.running] == [DEMETEO]
    assert talk.close_session(session, ID) == (None, session)
