"""A button never answers a held question (D-149): it acts, and the question waits."""

from dataclasses import replace
from datetime import timedelta

from orfeo.application.execute import Asked, Ran, Ruled
from orfeo.domain.catalog import Choice, Match
from orfeo.domain.intent import MetaKind, Risk
from orfeo.domain.session import Session
from tests.factories import make_intent
from tests.fakes import MemoryHistory, ScriptedNotifier, ScriptedRunner
from tests.unit.application.test_execute import ARGV, MOVE, executor, heard, meta
from tests.unit.application.test_execute_conversation import (
    ID,
    IN_TALK,
    RM,
    TALK,
    ScriptedHost,
    conversing,
)

LONG = timedelta(minutes=5)
RED = make_intent("poweroff", risk=Risk.RED, action=None)
END = meta(MetaKind.SESSION_END)


def test_a_button_leaves_a_held_red_match_waiting() -> None:
    runner, history = ScriptedRunner(None), MemoryHistory()
    orfeo = replace(executor({"x": heard(MOVE, ws=2)}, runner=runner, history=history), button=True)
    held = Session().ask(heard(RED, ws=1), orfeo.clock.now(), LONG)
    report = orfeo.run("x", held)
    assert isinstance(report.execution, Ran)
    assert runner.calls == [ARGV]
    assert report.session.pending == held.pending


def test_spoken_words_still_cancel_a_held_red_match() -> None:
    runner = ScriptedRunner()
    orfeo = executor({"x": heard(MOVE, ws=2)}, runner=runner, notifier=ScriptedNotifier(None))
    held = Session().ask(heard(RED, ws=1), orfeo.clock.now(), LONG)
    report = orfeo.run("x", held)
    assert runner.calls == []
    assert report.session.pending is None


def test_a_button_leaves_a_choice_open() -> None:
    runner = ScriptedRunner(None)
    orfeo = replace(executor({"x": heard(MOVE, ws=2)}, runner=runner), button=True)
    choice = Choice((heard(MOVE, ws=3), heard(make_intent("window_close"))))
    held = Session().offer(choice, "cierra o mueve", orfeo.clock.now(), LONG)
    report = orfeo.run("x", held)
    assert isinstance(report.execution, Ran)
    assert report.session.choosing == held.choosing


def test_a_button_that_asks_its_own_question_replaces_the_held_one() -> None:
    orfeo = replace(executor({"x": heard(RED, ws=2)}, notifier=ScriptedNotifier(None)), button=True)
    orfeo = replace(orfeo, confirms=True)
    held = Session().ask(heard(RED, ws=1), orfeo.clock.now(), LONG)
    report = orfeo.run("x", held)
    assert isinstance(report.execution, Asked)
    assert report.session.pending is not None
    assert report.session.pending.match == Match(RED, {"ws": 2}, "es")


def test_a_button_leaves_the_agents_held_tool_call_waiting() -> None:
    runner = ScriptedRunner(None)
    notifier = ScriptedNotifier(None)
    talk = conversing({"x": heard(MOVE, ws=2)}, ScriptedHost(), runner=runner, notifier=notifier)
    _, held = talk.tool(IN_TALK, RM, "call-1", ID)
    report = replace(talk, button=True).run("x", held)
    assert isinstance(report.execution, Ran)
    assert runner.calls == [ARGV]
    assert report.session.approving == held.approving
    assert report.session.conversing == TALK


def test_spoken_words_still_deny_the_agents_held_tool_call() -> None:
    notifier = ScriptedNotifier(None, None)
    talk = conversing({"x": heard(MOVE, ws=2)}, ScriptedHost(), notifier=notifier)
    _, held = talk.tool(IN_TALK, RM, "call-1", ID)
    report = talk.run("x", held)
    assert isinstance(report.execution, Ruled)
    assert not report.execution.allowed
    assert report.session.approving is None


def test_a_button_that_ends_the_session_keeps_its_held_tool_call_asked() -> None:
    """D-169: leaving session mode leaves the agent running, and its call still asked."""
    host = ScriptedHost(None)
    talk = conversing({"x": heard(END)}, host, notifier=ScriptedNotifier(None, None))
    _, held = talk.tool(IN_TALK, RM, "call-1", ID)
    report = replace(talk, button=True).run("x", held)
    assert report.session.conversing is None
    assert report.session.approving == held.approving
