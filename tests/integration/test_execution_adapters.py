import os
import signal
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from orfeo.adapters.execution.notify_send import NotifySend
from orfeo.adapters.execution.subprocess_runner import SubprocessRunner, run_captured
from orfeo.application.ports import Failure

RUNNER = SubprocessRunner(timeout=2)


def test_success_is_none() -> None:
    assert RUNNER.run(("true",)) is None


def test_nonzero_exit_reports_status_and_stderr() -> None:
    failure = RUNNER.run(("ls", "/nonexistent-orfeo-path"))
    assert failure is not None
    assert failure.message.startswith("ls: exit status 2: ")
    assert "nonexistent-orfeo-path" in failure.message


def test_nonzero_exit_without_stderr() -> None:
    assert RUNNER.run(("false",)) == Failure("false: exit status 1")


def test_missing_program_is_a_failure_not_a_crash() -> None:
    assert RUNNER.run(("orfeo-no-such-program",)) == Failure(
        "orfeo-no-such-program: program not found"
    )


def test_argv_is_not_interpreted_by_a_shell() -> None:
    assert RUNNER.run(("test", "$(false)", "=", "$(false)")) is None
    assert RUNNER.run(("test", "a;b", "=", "a")) == Failure("test: exit status 1")


def test_a_hung_child_times_out() -> None:
    assert SubprocessRunner(timeout=0.1).run(("sleep", "5")) == Failure(
        "sleep: timed out after 0.1s"
    )


def test_a_launched_app_holding_the_output_does_not_block(tmp_path: Path) -> None:
    pid_file = tmp_path / "app.pid"
    launcher = tmp_path / "launcher"
    launcher.write_text(
        f"#!/bin/sh\nsleep 30 &\necho $! > '{pid_file}'\necho launched\nexit 0\n",
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    started = time.monotonic()
    try:
        assert run_captured((str(launcher),), timeout=3) == "launched\n"
        assert time.monotonic() - started < 1
    finally:
        os.kill(int(pid_file.read_text(encoding="utf-8")), signal.SIGTERM)


def test_a_child_leads_its_own_session() -> None:
    probe = "import os; print(os.getsid(0) == os.getpid())"
    assert run_captured((sys.executable, "-c", probe), timeout=5) == "True\n"


def test_unrunnable_program_is_a_failure() -> None:
    assert RUNNER.run(("/",)) == Failure("/: Permission denied")


class RecordingRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def run(self, argv: Sequence[str]) -> Failure | None:
        self.calls.append(tuple(argv))
        return None


def test_notify_send_ends_options_before_the_text() -> None:
    runner = RecordingRunner()
    assert NotifySend(runner).notify("Orfeo", "-Ran x") is None
    assert runner.calls == [("notify-send", "--app-name=Orfeo", "--", "Orfeo", "-Ran x")]


def test_notify_send_failure_is_returned() -> None:
    notifier = NotifySend(RUNNER, program="orfeo-no-such-notifier")
    assert notifier.notify("Orfeo", "Ran x") == Failure("orfeo-no-such-notifier: program not found")
