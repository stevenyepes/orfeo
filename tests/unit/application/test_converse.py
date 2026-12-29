from dataclasses import dataclass, field, replace
from datetime import timedelta

import pytest

from orfeo.application.converse import Conversations, Joined
from orfeo.application.ports import Failure
from orfeo.domain.conversation import Conversation, Kept
from orfeo.domain.language import Language
from orfeo.domain.providers import DataKind, Privacy, Trust
from tests.fakes import START, ManualClock

CLOUD = Privacy({DataKind.SESSION: Trust.CLOUD})
HOME = "/home/u"
LOGS = Conversation("old-logs", "los logs", HOME)
BUILD = Conversation("old-build", "the build", HOME)
KEPT_LOGS = Kept(LOGS, START - timedelta(days=2), START - timedelta(days=1))
KEPT_BUILD = Kept(BUILD, START - timedelta(days=3), START - timedelta(hours=1))


@dataclass
class ScriptedHost:
    """Answers only what a test set up; any other call fails the test."""

    alive: dict[str, bool] = field(default_factory=dict[str, bool])
    start_gives: Failure | str | None = "unexpected"
    prompt_gives: Failure | str | None = "unexpected"
    interrupt_gives: Failure | str | None = "unexpected"
    restart_gives: Failure | str | None = "unexpected"
    stop_gives: Failure | str | None = "unexpected"
    calls: list[tuple[str, ...]] = field(default_factory=list[tuple[str, ...]])

    def start(self, conversation: Conversation, *, resume: bool) -> Failure | None:
        self.calls.append(("start", conversation.id, "resume" if resume else "new"))
        return _given(self.start_gives, "start")

    def prompt(self, conversation: Conversation, text: str) -> Failure | None:
        self.calls.append(("prompt", conversation.id, text))
        return _given(self.prompt_gives, "prompt")

    def interrupt(self, conversation: Conversation) -> Failure | None:
        self.calls.append(("interrupt", conversation.id))
        return _given(self.interrupt_gives, "interrupt")

    def restart(self, conversation: Conversation, *, resume: bool) -> Failure | None:
        mode = "auto" if conversation.auto else "default"
        self.calls.append(("restart", conversation.id, mode, "resume" if resume else "new"))
        return _given(self.restart_gives, "restart")

    def stop(self, conversation: Conversation) -> Failure | None:
        self.calls.append(("stop", conversation.id))
        return _given(self.stop_gives, "stop")

    def running(self, conversation: Conversation) -> bool:
        if conversation.id not in self.alive:
            pytest.fail(f"unexpected running({conversation.id})")
        self.calls.append(("running", conversation.id))
        return self.alive[conversation.id]


@dataclass
class ScriptedIndex:
    listed: list[Kept] | Failure | None = None
    keep_gives: Failure | str | None = "unexpected"
    saved: list[Kept] = field(default_factory=list[Kept])

    def kept(self) -> list[Kept] | Failure:
        if self.listed is None:
            pytest.fail("unexpected kept()")
        return self.listed

    def keep(self, kept: Kept) -> Failure | None:
        given = _given(self.keep_gives, "keep")
        if given is None:
            self.saved.append(kept)
        return given


@dataclass
class ScriptedWindow:
    """Answers only what a test set up; any other call fails the test."""

    show_gives: Failure | str | None = "unexpected"
    hide_gives: Failure | str | None = "unexpected"
    reopen_gives: Failure | str | None = "unexpected"
    follow_gives: Failure | str | None = "unexpected"
    calls: list[tuple[str, ...]] = field(default_factory=list[tuple[str, ...]])

    def show(self, conversation: Conversation) -> Failure | None:
        self.calls.append(("show", conversation.id))
        return _given(self.show_gives, "show")

    def hide(self) -> Failure | None:
        self.calls.append(("hide",))
        return _given(self.hide_gives, "hide")

    def reopen(self, conversation: Conversation) -> Failure | None:
        self.calls.append(("reopen", conversation.id))
        return _given(self.reopen_gives, "reopen")

    def follow(self, conversation: Conversation) -> Failure | None:
        self.calls.append(("follow", conversation.id))
        return _given(self.follow_gives, "follow")


def _given(answer: Failure | str | None, call: str) -> Failure | None:
    if isinstance(answer, str):
        pytest.fail(f"unexpected {call}()")
    return answer


def conversations(
    host: ScriptedHost,
    index: ScriptedIndex,
    privacy: Privacy = CLOUD,
    window: ScriptedWindow | None = None,
    *,
    show_window: bool = False,
) -> Conversations:
    return Conversations(
        host=host,
        index=index,
        clock=ManualClock(),
        directory=HOME,
        privacy=privacy,
        projects={"demeteo": "/home/u/Projects/demeteo"},
        new_id=lambda: "new-id",
        window=window,
        show_window=show_window,
    )


@pytest.mark.parametrize("cap", [Trust.LOCAL, Trust.LAN])
def test_no_session_runs_until_the_policy_allows_the_cloud(cap: Trust) -> None:
    host, index = ScriptedHost(), ScriptedIndex()
    refused = conversations(host, index, Privacy({DataKind.SESSION: cap}))
    expected = Failure(
        f"a session sends what you say to the cloud, but privacy.max_trust.session is {cap}"
    )
    assert refused.refusal() == expected
    assert refused.open("logs", Language.ES) == expected
    assert refused.resume("logs") == expected
    assert refused.turn(LOGS, "hola") == expected
    assert host.calls == []
    assert index.saved == []


def test_the_default_policy_refuses_sessions() -> None:
    assert conversations(ScriptedHost(), ScriptedIndex(), Privacy()).refusal() is not None


def test_a_session_is_opened_under_its_spoken_title_and_kept() -> None:
    host = ScriptedHost(start_gives=None)
    index = ScriptedIndex(listed=[], keep_gives=None)
    joined = conversations(host, index).open("  los logs ", Language.ES)
    opened = Conversation("new-id", "los logs", HOME)
    assert joined == Joined(opened)
    assert host.calls == [("start", "new-id", "new")]
    assert index.saved == [Kept(opened, START, START)]


@pytest.mark.parametrize(
    ("language", "title"), [(Language.ES, "sesión 3"), (Language.EN, "session 3")]
)
@pytest.mark.parametrize("said", [None, "", "   "])
def test_an_untitled_session_is_numbered_after_those_kept(
    language: Language, title: str, said: str | None
) -> None:
    host = ScriptedHost(start_gives=None)
    index = ScriptedIndex(listed=[KEPT_LOGS, KEPT_BUILD], keep_gives=None)
    joined = conversations(host, index).open(said, language)
    assert isinstance(joined, Joined)
    assert joined.conversation.title == title


def test_a_session_opened_in_a_project_runs_in_its_directory() -> None:
    host = ScriptedHost(start_gives=None)
    index = ScriptedIndex(listed=[], keep_gives=None)
    joined = conversations(host, index).open("los tests", Language.ES, "demeteo")
    opened = Conversation("new-id", "los tests", "/home/u/Projects/demeteo", project="demeteo")
    assert joined == Joined(opened)
    assert index.saved == [Kept(opened, START, START)]


def test_a_project_not_configured_opens_nothing() -> None:
    host, index = ScriptedHost(), ScriptedIndex()
    joined = conversations(host, index).open(None, Language.ES, "zeus")
    assert joined == Failure("no project 'zeus' in [session.projects]")
    assert host.calls == []


def test_a_session_the_agent_could_not_start_is_not_kept() -> None:
    failure = Failure("herdr: server not running")
    host, index = ScriptedHost(start_gives=failure), ScriptedIndex(listed=[])
    assert conversations(host, index).open("logs", Language.ES) == failure
    assert index.saved == []


def test_a_session_the_index_could_not_keep_still_runs() -> None:
    host = ScriptedHost(start_gives=None)
    index = ScriptedIndex(listed=[], keep_gives=Failure("disk full"))
    joined = conversations(host, index).open("logs", Language.ES)
    assert joined == Joined(
        Conversation("new-id", "logs", HOME), Failure("session not kept: disk full")
    )


def test_an_unreadable_index_opens_nothing() -> None:
    host, index = ScriptedHost(), ScriptedIndex(listed=Failure("cannot read"))
    assert conversations(host, index).open("logs", Language.ES) == Failure("cannot read")
    assert conversations(host, index).resume("logs") == Failure("cannot read")
    assert host.calls == []


def test_a_running_session_is_resumed_by_title_without_starting_it() -> None:
    host = ScriptedHost(alive={LOGS.id: True})
    index = ScriptedIndex(listed=[KEPT_BUILD, KEPT_LOGS], keep_gives=None)
    assert conversations(host, index).resume("los logs") == Joined(LOGS)
    assert host.calls == [("running", LOGS.id)]
    assert index.saved == [Kept(LOGS, KEPT_LOGS.created, START)]


def test_a_session_that_has_gone_is_started_again_from_its_transcript() -> None:
    host = ScriptedHost(alive={LOGS.id: False}, start_gives=None)
    index = ScriptedIndex(listed=[KEPT_BUILD, KEPT_LOGS], keep_gives=None)
    assert conversations(host, index).resume("los logs") == Joined(LOGS)
    assert host.calls == [("running", LOGS.id), ("start", LOGS.id, "resume")]


def test_a_session_that_will_not_start_again_is_not_resumed() -> None:
    failure = Failure("herdr: no pane")
    host = ScriptedHost(alive={LOGS.id: False}, start_gives=failure)
    index = ScriptedIndex(listed=[KEPT_LOGS])
    assert conversations(host, index).resume("logs") == failure
    assert index.saved == []


@pytest.mark.parametrize("said", [None, ""])
def test_without_a_title_the_most_recent_session_is_resumed(said: str | None) -> None:
    host = ScriptedHost(alive={BUILD.id: True})
    index = ScriptedIndex(listed=[KEPT_BUILD, KEPT_LOGS], keep_gives=None)
    assert conversations(host, index).resume(said) == Joined(BUILD)


@pytest.mark.parametrize(
    ("said", "listed", "told"),
    [
        ("la de ayer", [KEPT_LOGS], "no session by that name"),
        (None, [], "no session to resume"),
    ],
)
def test_nothing_to_resume_is_said(said: str | None, listed: list[Kept], told: str) -> None:
    host, index = ScriptedHost(), ScriptedIndex(listed=listed)
    assert conversations(host, index).resume(said) == Failure(told)
    assert host.calls == []


def test_a_turn_is_sent_to_a_running_agent() -> None:
    host = ScriptedHost(alive={LOGS.id: True}, prompt_gives=None)
    assert conversations(host, ScriptedIndex()).turn(LOGS, "revisa los logs") is None
    assert host.calls == [("running", LOGS.id), ("prompt", LOGS.id, "revisa los logs")]


def test_a_turn_starts_a_gone_agent_again_first() -> None:
    host = ScriptedHost(alive={LOGS.id: False}, start_gives=None, prompt_gives=None)
    assert conversations(host, ScriptedIndex()).turn(LOGS, "arréglalo") is None
    assert host.calls == [
        ("running", LOGS.id),
        ("start", LOGS.id, "resume"),
        ("prompt", LOGS.id, "arréglalo"),
    ]


def test_a_turn_is_not_sent_when_the_agent_will_not_start() -> None:
    failure = Failure("herdr: server not running")
    host = ScriptedHost(alive={LOGS.id: False}, start_gives=failure)
    assert conversations(host, ScriptedIndex()).turn(LOGS, "hola") == failure
    assert ("prompt", LOGS.id, "hola") not in host.calls


def test_a_prompt_that_fails_is_told() -> None:
    failure = Failure("herdr: agent not ready")
    host = ScriptedHost(alive={LOGS.id: True}, prompt_gives=failure)
    assert conversations(host, ScriptedIndex()).turn(LOGS, "hola") == failure


@pytest.mark.parametrize("given", [None, Failure("herdr: no agent")])
def test_an_interrupt_goes_to_the_agent(given: Failure | None) -> None:
    host = ScriptedHost(interrupt_gives=given)
    assert conversations(host, ScriptedIndex()).interrupt(LOGS) == given
    assert host.calls == [("interrupt", LOGS.id)]


def test_opening_a_session_closes_a_window_left_open_unless_it_shows_the_new_one() -> None:
    window = ScriptedWindow(hide_gives=None)
    host = ScriptedHost(start_gives=None)
    index = ScriptedIndex(listed=[], keep_gives=None)
    assert conversations(host, index, window=window).open("logs", Language.ES) == Joined(
        Conversation("new-id", "logs", HOME)
    )
    assert window.calls == [("hide",)]


def test_with_show_window_a_session_opened_or_resumed_is_shown() -> None:
    window = ScriptedWindow(reopen_gives=None)
    host = ScriptedHost(alive={LOGS.id: True}, start_gives=None)
    index = ScriptedIndex(listed=[KEPT_LOGS], keep_gives=None)
    shown = conversations(host, index, window=window, show_window=True)
    assert isinstance(shown.open("logs", Language.ES), Joined)
    assert shown.resume("los logs") == Joined(LOGS)
    assert window.calls == [("reopen", "new-id"), ("reopen", LOGS.id)]


def test_a_window_that_fails_still_joins_the_session_and_says_why() -> None:
    failure = Failure("kitty: program not found")
    window = ScriptedWindow(reopen_gives=failure)
    host = ScriptedHost(start_gives=None)
    index = ScriptedIndex(listed=[], keep_gives=None)
    joined = conversations(host, index, window=window, show_window=True).open(None, Language.EN)
    assert joined == Joined(Conversation("new-id", "session 1", HOME), unshown=failure)


def test_a_session_that_does_not_start_touches_no_window() -> None:
    window = ScriptedWindow()
    host, index = ScriptedHost(start_gives=Failure("herdr: down")), ScriptedIndex(listed=[])
    _ = conversations(host, index, window=window, show_window=True).open("x", Language.ES)
    assert window.calls == []


@pytest.mark.parametrize("given", [None, Failure("hyprctl: exit status 1")])
def test_show_and_hide_go_to_the_window(given: Failure | None) -> None:
    window = ScriptedWindow(show_gives=given, hide_gives=given)
    talk = conversations(ScriptedHost(), ScriptedIndex(), window=window)
    assert talk.show(LOGS) == given
    assert talk.hide() == given
    assert window.calls == [("show", LOGS.id), ("hide",)]


def test_without_a_window_nothing_is_shown_and_hiding_is_harmless() -> None:
    talk = conversations(ScriptedHost(), ScriptedIndex())
    assert talk.show(LOGS) == Failure("no window can show a session here")
    assert talk.hide() is None


# --- auto mode (D-167) -----------------------------------------------------------------

ANSWERED = replace(KEPT_LOGS, summary="Los logs no muestran errores.")


def test_auto_mode_restarts_an_answered_agent_by_resuming_it_and_is_kept() -> None:
    host = ScriptedHost(alive={LOGS.id: True}, restart_gives=None)
    index = ScriptedIndex(listed=[ANSWERED], keep_gives=None)
    switched = conversations(host, index).switch(LOGS, auto=True)
    assert switched == Joined(replace(LOGS, auto=True))
    assert host.calls == [("running", LOGS.id), ("restart", LOGS.id, "auto", "resume")]
    assert index.saved == [replace(ANSWERED, conversation=replace(LOGS, auto=True))]


def test_an_agent_that_has_not_answered_yet_starts_anew_under_its_id() -> None:
    host = ScriptedHost(alive={LOGS.id: True}, restart_gives=None)
    index = ScriptedIndex(listed=[KEPT_LOGS], keep_gives=None)
    assert not isinstance(conversations(host, index).switch(LOGS, auto=True), Failure)
    assert host.calls[-1] == ("restart", LOGS.id, "auto", "new")


def test_an_agent_that_has_gone_is_not_restarted_but_its_mode_is_kept() -> None:
    host = ScriptedHost(alive={LOGS.id: False})
    index = ScriptedIndex(listed=[ANSWERED], keep_gives=None)
    switched = conversations(host, index).switch(LOGS, auto=True)
    assert switched == Joined(replace(LOGS, auto=True))
    assert host.calls == [("running", LOGS.id)]
    assert index.saved[0].conversation.auto


def test_a_restart_that_fails_keeps_nothing() -> None:
    failure = Failure("Claude is working: switch modes once it has answered")
    host = ScriptedHost(alive={LOGS.id: True}, restart_gives=failure)
    index = ScriptedIndex(listed=[ANSWERED])
    assert conversations(host, index).switch(LOGS, auto=True) == failure
    assert index.saved == []


def test_the_mode_in_force_touches_neither_the_agent_nor_the_index() -> None:
    host, index = ScriptedHost(), ScriptedIndex()
    assert conversations(host, index).switch(LOGS, auto=False) == Joined(LOGS)
    assert host.calls == []


def test_no_mode_is_switched_while_the_policy_refuses_sessions() -> None:
    host, index = ScriptedHost(), ScriptedIndex()
    switched = conversations(host, index, Privacy()).switch(LOGS, auto=True)
    assert isinstance(switched, Failure)
    assert host.calls == []


def test_with_show_window_the_restarted_agent_is_shown_again() -> None:
    host = ScriptedHost(alive={LOGS.id: True}, restart_gives=None)
    index = ScriptedIndex(listed=[ANSWERED], keep_gives=None)
    window = ScriptedWindow(reopen_gives=None)
    talks = conversations(host, index, window=window, show_window=True)
    assert not isinstance(talks.switch(LOGS, auto=True), Failure)
    assert window.calls == [("reopen", LOGS.id)]


def test_a_resumed_session_starts_in_the_mode_it_was_kept_in() -> None:
    auto = replace(LOGS, auto=True)
    host = ScriptedHost(alive={LOGS.id: False}, start_gives=None)
    index = ScriptedIndex(listed=[replace(ANSWERED, conversation=auto)], keep_gives=None)
    joined = conversations(host, index).resume("logs")
    assert isinstance(joined, Joined)
    assert joined.conversation.auto


# --- several sessions at once (D-169) ---------------------------------------------------

TESTS = Conversation("old-tests", "demeteo", "/home/u/Projects/demeteo", project="demeteo")
KEPT_TESTS = Kept(TESTS, START - timedelta(days=1), START - timedelta(minutes=5))


def test_an_untitled_session_in_a_project_is_titled_by_it() -> None:
    host = ScriptedHost(start_gives=None)
    joined = conversations(host, ScriptedIndex(listed=[], keep_gives=None)).open(
        None, Language.ES, "demeteo"
    )
    assert isinstance(joined, Joined)
    assert (joined.conversation.title, joined.conversation.name) == ("demeteo", "demeteo")


def test_a_project_already_running_a_session_has_it_focused_not_another_opened() -> None:
    host = ScriptedHost(alive={TESTS.id: True})
    joined = conversations(host, ScriptedIndex()).open("otra", Language.ES, "demeteo", [TESTS])
    assert joined == Joined(TESTS, focused=True)
    assert host.calls == [("running", TESTS.id)]


def test_a_projects_session_whose_agent_has_gone_is_started_again_and_focused() -> None:
    host = ScriptedHost(alive={TESTS.id: False}, start_gives=None)
    joined = conversations(host, ScriptedIndex()).open(None, Language.ES, "demeteo", [TESTS])
    assert joined == Joined(TESTS, focused=True)
    assert host.calls == [("running", TESTS.id), ("start", TESTS.id, "resume")]


FOUR = (LOGS, BUILD, TESTS, Conversation("old-docs", "the docs", HOME))


def test_a_fifth_session_is_refused_naming_the_one_idle_longest() -> None:
    index = ScriptedIndex(listed=[KEPT_LOGS, KEPT_BUILD, KEPT_TESTS])
    talks = conversations(ScriptedHost(), index)
    told = Failure("4 sessions already run: close the docs, idle longest, first")
    assert talks.open(None, Language.ES, running=FOUR) == told
    kept_docs = Kept(FOUR[3], START, START)
    index.listed = [KEPT_LOGS, KEPT_BUILD, KEPT_TESTS, kept_docs]
    assert talks.open(None, Language.ES, running=FOUR) == Failure(
        "4 sessions already run: close los logs, idle longest, first"
    )


def test_resuming_one_of_those_running_counts_no_fifth() -> None:
    host = ScriptedHost(alive={LOGS.id: True})
    index = ScriptedIndex(listed=[KEPT_LOGS], keep_gives=None)
    joined = conversations(host, index).resume("los logs", FOUR)
    assert isinstance(joined, Joined)
    assert joined.conversation == LOGS


def test_resuming_a_fifth_is_refused() -> None:
    other = Conversation("old-other", "otra cosa", HOME)
    index = ScriptedIndex(listed=[Kept(other, START, START), KEPT_LOGS, KEPT_BUILD, KEPT_TESTS])
    told = conversations(ScriptedHost(), index).resume("otra cosa", FOUR)
    assert told == Failure("4 sessions already run: close the docs, idle longest, first")


def test_resuming_a_session_of_a_project_running_another_is_refused() -> None:
    older = replace(TESTS, id="older-tests", title="los tests viejos")
    index = ScriptedIndex(listed=[Kept(older, START, START)])
    told = conversations(ScriptedHost(), index).resume("los tests viejos", [TESTS])
    assert told == Failure("project demeteo already runs session 'demeteo'")


@pytest.mark.parametrize("given", [None, Failure("herdr: no such agent")])
def test_closing_a_session_stops_its_agent(given: Failure | None) -> None:
    host = ScriptedHost(alive={LOGS.id: True}, stop_gives=given)
    assert conversations(host, ScriptedIndex()).close(LOGS) == given
    assert host.calls == [("running", LOGS.id), ("stop", LOGS.id)]


def test_closing_a_session_whose_agent_has_gone_stops_nothing() -> None:
    host = ScriptedHost(alive={LOGS.id: False})
    assert conversations(host, ScriptedIndex()).close(LOGS) is None
    assert host.calls == [("running", LOGS.id)]


def test_a_session_is_shown_with_its_projects_icon_else_a_pet_by_its_name() -> None:
    talks = replace(conversations(ScriptedHost(), ScriptedIndex()), icons={"demeteo": "🦉"})
    assert talks.pet(TESTS) == "🦉"
    assert talks.pet(LOGS) == "🐌"
    assert talks.pet(replace(TESTS, project="orfeo")) == "🐙"


def test_the_sessions_still_running_are_found_newest_first_one_per_project() -> None:
    """A daemon started again (D-174): the agents outlived it in herdr."""
    gone = Conversation("old-gone", "gone", HOME)
    rival = replace(TESTS, id="old-rival", title="otra")
    index = ScriptedIndex(
        listed=[
            KEPT_LOGS,
            Kept(gone, START, START),
            KEPT_TESTS,
            Kept(rival, START - timedelta(days=4), START - timedelta(days=4)),
            KEPT_BUILD,
        ]
    )
    host = ScriptedHost(alive={LOGS.id: True, gone.id: False, TESTS.id: True, BUILD.id: True})
    assert conversations(host, index).still_running() == (TESTS, BUILD, LOGS)
    assert ("running", rival.id) not in host.calls


def test_no_more_than_the_limit_are_found_running() -> None:
    index = ScriptedIndex(listed=[KEPT_LOGS, KEPT_BUILD, KEPT_TESTS])
    host = ScriptedHost(alive={TESTS.id: True, BUILD.id: True})
    talks = replace(conversations(host, index), limit=2)
    assert talks.still_running() == (TESTS, BUILD)
    assert host.calls == [("running", TESTS.id), ("running", BUILD.id)]


def test_none_is_found_running_while_the_policy_refuses_sessions() -> None:
    assert conversations(ScriptedHost(), ScriptedIndex(), Privacy()).still_running() == ()


def test_an_unreadable_index_finds_nothing_running_and_says_why() -> None:
    index = ScriptedIndex(listed=Failure("index locked"))
    assert conversations(ScriptedHost(), index).still_running() == Failure("index locked")
