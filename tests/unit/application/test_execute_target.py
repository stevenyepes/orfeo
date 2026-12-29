"""A window intent acts on the window focused as the utterance began (D-166)."""

from collections.abc import Sequence

from orfeo.application.execute import Executor, Failed, Ran
from orfeo.application.ports import Failure, FocusedWindow, WindowLister
from orfeo.domain.apps import Window, window_focus_argv
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import Command, Intent, Risk
from orfeo.domain.language import Language
from tests.factories import make_intent
from tests.fakes import (
    FixedFocus,
    FixedWindows,
    MemoryHistory,
    NoFocus,
    NoMisroutes,
    NoPicks,
    NoWindows,
    ScriptedNotifier,
    ScriptedRunner,
    SteppingClock,
    TableMatcher,
    open_windows,
)

CLOSE_ARGV = ("hyprctl", "dispatch", "hl.dsp.window.close()")
CLOSE = Intent(
    id="window_close",
    risk=Risk.YELLOW,
    action=Command(CLOSE_ARGV),
    templates={Language.ES: ("cierra esta ventana",), Language.EN: ("close this window",)},
    this_window=True,
)
MOVE = make_intent()
KITTY, ZEN = open_windows("kitty", "zen")


def executor(
    intent: Intent,
    *,
    runner: ScriptedRunner,
    target: Window | None,
    focus: FocusedWindow,
    windows: WindowLister,
    notifier: ScriptedNotifier | None = None,
    history: MemoryHistory | None = None,
) -> Executor:
    slots = {"ws": 2} if intent is MOVE else {}
    return Executor(
        catalog=Catalog([intent]),
        matcher=TableMatcher({"x": Match(intent, slots, "es")}),
        runner=runner,
        notifier=notifier or ScriptedNotifier(None),
        history=history or MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=SteppingClock(),
        focus=focus,
        windows=windows,
        target=target,
    )


def ran(runner: ScriptedRunner, *, focus: FocusedWindow, windows: WindowLister) -> Ran:
    done = executor(CLOSE, runner=runner, target=KITTY, focus=focus, windows=windows).run("x")
    assert isinstance(done.execution, Ran)
    return done.execution


def test_the_focus_unchanged_runs_the_argv_as_before() -> None:
    runner = ScriptedRunner(None)
    done = ran(runner, focus=FixedFocus(KITTY), windows=NoWindows())
    assert runner.calls == [CLOSE_ARGV]
    assert (done.argv, done.before) == (CLOSE_ARGV, ())


def test_a_moved_focus_goes_back_to_the_window_first_then_runs() -> None:
    runner, history = ScriptedRunner(None, None), MemoryHistory()
    done = executor(
        CLOSE,
        runner=runner,
        target=KITTY,
        focus=FixedFocus(ZEN),
        windows=FixedWindows([ZEN, KITTY]),
        history=history,
    ).run("x")
    assert runner.calls == [window_focus_argv(KITTY), CLOSE_ARGV]
    assert isinstance(done.execution, Ran)
    assert done.execution.before == (window_focus_argv(KITTY),)
    (entry,) = history.entries
    assert entry.argv == CLOSE_ARGV


def test_a_focus_on_no_window_goes_back_to_the_window_too() -> None:
    runner = ScriptedRunner(None, None)
    _ = ran(runner, focus=FixedFocus(None), windows=FixedWindows([KITTY]))
    assert runner.calls == [window_focus_argv(KITTY), CLOSE_ARGV]


def test_a_failed_refocus_runs_nothing_more() -> None:
    runner = ScriptedRunner(Failure("hyprctl: no such window"))
    done = executor(
        CLOSE,
        runner=runner,
        target=KITTY,
        focus=FixedFocus(ZEN),
        windows=FixedWindows([KITTY]),
        notifier=ScriptedNotifier(),
    ).run("x")
    assert runner.calls == [window_focus_argv(KITTY)]
    assert isinstance(done.execution, Failed)


def test_a_closed_window_fails_and_runs_nothing() -> None:
    runner = ScriptedRunner()
    done = executor(
        CLOSE,
        runner=runner,
        target=KITTY,
        focus=FixedFocus(ZEN),
        windows=FixedWindows([ZEN]),
        notifier=ScriptedNotifier(),
    ).run("x")
    assert isinstance(done.execution, Failed)
    assert str(done.execution.failure) == "the window you spoke over is closed"
    assert runner.calls == []


def test_windows_that_cannot_be_listed_fail_and_run_nothing() -> None:
    runner = ScriptedRunner()
    done = executor(
        CLOSE,
        runner=runner,
        target=KITTY,
        focus=FixedFocus(ZEN),
        windows=FixedWindows(Failure("hyprctl: timed out")),
        notifier=ScriptedNotifier(),
    ).run("x")
    assert isinstance(done.execution, Failed)
    assert "hyprctl: timed out" in str(done.execution.failure)
    assert runner.calls == []


def test_a_focus_that_cannot_be_read_runs_as_before() -> None:
    runner = ScriptedRunner(None)
    _ = ran(runner, focus=FixedFocus(Failure("hyprctl: timed out")), windows=NoWindows())
    assert runner.calls == [CLOSE_ARGV]


def test_no_target_runs_as_before_without_a_look() -> None:
    runner = ScriptedRunner(None)
    done = executor(CLOSE, runner=runner, target=None, focus=NoFocus(), windows=NoWindows()).run(
        "x"
    )
    assert isinstance(done.execution, Ran)
    assert runner.calls == [CLOSE_ARGV]


def test_an_intent_not_on_this_window_never_looks() -> None:
    runner = ScriptedRunner(None)
    done = executor(MOVE, runner=runner, target=KITTY, focus=NoFocus(), windows=NoWindows()).run(
        "x"
    )
    assert isinstance(done.execution, Ran)
    expected: Sequence[tuple[str, ...]] = [("hyprctl", "dispatch", "movetoworkspace", "2")]
    assert runner.calls == expected
