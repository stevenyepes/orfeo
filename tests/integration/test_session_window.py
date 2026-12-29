"""`TerminalWindow` (D-138): a stand-in terminal that writes down its argv, and the
Hyprland dispatches handed to a runner that answers only what it was set up for."""

import json
import sys
import time
from pathlib import Path
from typing import cast

from orfeo.adapters.agents.window import TerminalWindow
from orfeo.application.ports import Failure, SessionWindow
from orfeo.domain.apps import Window, window_close_argv, window_focus_argv
from orfeo.domain.conversation import Conversation
from tests.fakes import FixedWindows, NoWindows, ScriptedRunner

TALK = Conversation("0b6f1c9e-0000-4000-8000-000000000001", "los logs", "/home/user")
CLASS = "orfeo-session"
SHOWN = Window(window_class=CLASS, address="0xa1")
OTHER = Window(window_class="kitty", address="0xb2")
_TERMINAL = """\
import json, sys
with open(sys.argv[1], "w") as out:
    json.dump(sys.argv[2:], out)
"""


def attach(conversation: Conversation) -> tuple[str, ...]:
    return ("herdr", "agent", "attach", f"orfeo-{conversation.id[:8]}")


def window(
    tmp_path: Path, windows: FixedWindows | NoWindows, runner: ScriptedRunner
) -> tuple[TerminalWindow, Path]:
    script, log = tmp_path / "terminal.py", tmp_path / "argv.json"
    _ = script.write_text(_TERMINAL, encoding="utf-8")
    shown = TerminalWindow(
        terminal=(sys.executable, str(script), str(log), "--class", CLASS, "-e"),
        window_class=CLASS,
        attach=attach,
        windows=windows,
        runner=runner,
    )
    return shown, log


def launched(log: Path) -> list[str]:
    deadline = time.monotonic() + 5
    while not log.exists() or not log.read_text(encoding="utf-8"):
        assert time.monotonic() < deadline, "the terminal never started"
        time.sleep(0.02)
    return cast("list[str]", json.loads(log.read_text(encoding="utf-8")))


def test_it_is_a_session_window(tmp_path: Path) -> None:
    shown: SessionWindow = window(tmp_path, NoWindows(), ScriptedRunner())[0]
    assert shown is not None


def test_without_a_window_one_opens_attached_to_the_session(tmp_path: Path) -> None:
    runner = ScriptedRunner()
    shown, log = window(tmp_path, FixedWindows([OTHER]), runner)
    assert shown.show(TALK) is None
    assert launched(log) == ["--class", CLASS, "-e", "herdr", "agent", "attach", "orfeo-0b6f1c9e"]
    assert runner.calls == []


def test_a_window_open_is_focused_instead(tmp_path: Path) -> None:
    runner = ScriptedRunner(None)
    shown, log = window(tmp_path, FixedWindows([OTHER, SHOWN]), runner)
    assert shown.show(TALK) is None
    assert runner.calls == [window_focus_argv(SHOWN)]
    assert not log.exists()


def test_hiding_closes_every_window_of_the_class_and_only_those(tmp_path: Path) -> None:
    second = Window(window_class=CLASS, address="0xc3")
    runner = ScriptedRunner(None, None)
    shown, _ = window(tmp_path, FixedWindows([SHOWN, OTHER, second]), runner)
    assert shown.hide() is None
    assert runner.calls == [window_close_argv(SHOWN), window_close_argv(second)]


def test_hiding_with_no_window_open_does_nothing(tmp_path: Path) -> None:
    shown, _ = window(tmp_path, FixedWindows([OTHER]), ScriptedRunner())
    assert shown.hide() is None


def test_reopening_closes_the_old_window_and_opens_without_looking_again(
    tmp_path: Path,
) -> None:
    windows = FixedWindows([SHOWN])
    runner = ScriptedRunner(None)
    shown, log = window(tmp_path, windows, runner)
    assert shown.reopen(TALK) is None
    assert runner.calls == [window_close_argv(SHOWN)]
    assert launched(log)[-1] == "orfeo-0b6f1c9e"
    assert windows.calls == 1


def test_following_reattaches_a_window_open_to_the_session(tmp_path: Path) -> None:
    runner = ScriptedRunner(None)
    shown, log = window(tmp_path, FixedWindows([OTHER, SHOWN]), runner)
    assert shown.follow(TALK) is None
    assert runner.calls == [window_close_argv(SHOWN)]
    assert launched(log)[-1] == "orfeo-0b6f1c9e"


def test_following_with_no_window_open_opens_none(tmp_path: Path) -> None:
    """A terminal that is not installed: had it tried to open one, it would say so."""
    shown = TerminalWindow(
        terminal=(str(tmp_path / "no-such-terminal"), "-e"),
        window_class=CLASS,
        attach=attach,
        windows=FixedWindows([OTHER]),
        runner=ScriptedRunner(),
    )
    assert shown.follow(TALK) is None


def test_a_window_that_will_not_close_opens_no_other(tmp_path: Path) -> None:
    failure = Failure("hyprctl: exit status 1")
    shown, log = window(tmp_path, FixedWindows([SHOWN]), ScriptedRunner(failure))
    assert shown.reopen(TALK) == failure
    assert not log.exists()


def test_windows_that_cannot_be_listed_are_neither_shown_nor_hidden(tmp_path: Path) -> None:
    failure = Failure("hyprctl: program not found")
    shown, log = window(tmp_path, FixedWindows(failure), ScriptedRunner())
    assert shown.show(TALK) == failure
    assert shown.hide() == failure
    assert not log.exists()


def test_a_terminal_not_installed_says_so(tmp_path: Path) -> None:
    shown = TerminalWindow(
        terminal=(str(tmp_path / "no-such-terminal"), "-e"),
        window_class=CLASS,
        attach=attach,
        windows=FixedWindows([]),
        runner=ScriptedRunner(),
    )
    assert shown.show(TALK) == Failure(f"{tmp_path / 'no-such-terminal'}: program not found")
