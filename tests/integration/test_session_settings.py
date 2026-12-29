"""The settings file Orfeo passes to its Claude Code session: the two hooks, nothing else,
written whole and private (D-137)."""

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from orfeo.adapters.agents.hooks import TOOL_WAIT
from orfeo.adapters.agents.settings import (
    ALLOW_RULES,
    PERMISSION_TIMEOUT,
    SETTINGS_NAME,
    STOP_TIMEOUT,
    hook_program,
    write_settings,
)
from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure

PROGRAM = Path("/home/user/orfeo/.venv/bin/orfeo")


def read(path: Path) -> dict[str, Json]:
    return json.loads(path.read_text(encoding="utf-8"))  # pyright: ignore[reportAny]


def test_the_settings_hold_the_two_hooks_and_the_system_reads(tmp_path: Path) -> None:
    written = write_settings(tmp_path, PROGRAM)
    assert written == tmp_path / SETTINGS_NAME
    assert read(tmp_path / SETTINGS_NAME) == {
        "permissions": {"allow": list(ALLOW_RULES)},
        "hooks": {
            "PermissionRequest": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": str(PROGRAM),
                            "args": ["hook", "permission-request"],
                            "timeout": PERMISSION_TIMEOUT,
                        }
                    ],
                }
            ],
            "Stop": [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": str(PROGRAM),
                            "args": ["hook", "stop"],
                            "timeout": STOP_TIMEOUT,
                        }
                    ]
                }
            ],
        },
    }


def test_each_allow_rule_is_a_read_no_later_word_can_turn_into_a_write() -> None:
    assert "Bash(journalctl *)" in ALLOW_RULES
    assert "Bash(systemctl list-units *)" in ALLOW_RULES
    assert "Bash(systemctl --user status *)" in ALLOW_RULES
    reads = ("status", "list-", "show", "cat", "is-")
    for rule in ALLOW_RULES:
        assert rule.startswith("Bash("), rule
        assert rule.endswith(" *)"), rule
        words = rule.removeprefix("Bash(").removesuffix(" *)").split()
        match words:
            case ["journalctl" | "date" | "dmesg" | "sensors" | "lsblk" | "findmnt"]:
                pass
            case ["hostnamectl" | "timedatectl", "status"]:
                pass
            case ["systemctl", verb] | ["systemctl", "--user", verb]:
                assert verb.startswith(reads), rule
            case ["coredumpctl", "list" | "info"]:
                pass
            case _:
                pytest.fail(f"not a known read: {rule}")


def test_the_hook_outlasts_the_daemons_wait() -> None:
    assert PERMISSION_TIMEOUT >= TOOL_WAIT + 15


def test_the_file_is_private_and_its_directory_made(tmp_path: Path) -> None:
    directory = tmp_path / "state" / "orfeo"
    written = write_settings(directory, PROGRAM)
    assert isinstance(written, Path)
    assert stat.S_IMODE(written.stat().st_mode) == 0o600
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700


def test_an_old_file_is_replaced_whole(tmp_path: Path) -> None:
    old = tmp_path / SETTINGS_NAME
    _ = old.write_text('{"permissions": {"allow": ["Bash"]}}', encoding="utf-8")
    old.chmod(0o644)
    before = old.stat().st_ino
    written = write_settings(tmp_path, PROGRAM)
    assert isinstance(written, Path)
    assert written.stat().st_ino != before
    assert read(written)["permissions"] == {"allow": list(ALLOW_RULES)}
    assert stat.S_IMODE(written.stat().st_mode) == 0o600
    assert sorted(p.name for p in tmp_path.iterdir()) == [SETTINGS_NAME]


def test_a_failed_write_leaves_the_old_file_and_no_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = tmp_path / SETTINGS_NAME
    _ = old.write_text("{}", encoding="utf-8")

    def full(_fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full)
    failure = write_settings(tmp_path, PROGRAM)
    assert failure == Failure(f"cannot write {old}: No space left on device")
    assert old.read_text(encoding="utf-8") == "{}"
    assert sorted(p.name for p in tmp_path.iterdir()) == [SETTINGS_NAME]


def test_an_unwritable_directory_is_a_failure(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    _ = blocker.write_text("", encoding="utf-8")
    failure = write_settings(blocker / "orfeo", PROGRAM)
    assert isinstance(failure, Failure)
    assert str(failure).startswith(f"cannot write {blocker / 'orfeo' / SETTINGS_NAME}: ")


def test_the_program_is_the_orfeo_script_beside_the_interpreter(tmp_path: Path) -> None:
    script = tmp_path / "orfeo"
    _ = script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o755)
    assert hook_program(str(tmp_path / "python")) == script


def test_the_running_interpreters_program_is_absolute_and_runs() -> None:
    program = hook_program()
    assert isinstance(program, Path)
    assert program.is_absolute()
    assert program.parent == Path(sys.executable).parent
    assert os.access(program, os.X_OK)


@pytest.mark.parametrize("mode", [None, 0o644])
def test_no_runnable_script_is_a_failure(tmp_path: Path, mode: int | None) -> None:
    if mode is not None:
        script = tmp_path / "orfeo"
        _ = script.write_text("", encoding="utf-8")
        script.chmod(mode)
    assert hook_program(str(tmp_path / "python")) == Failure(
        f"no orfeo program beside {tmp_path / 'python'}"
    )


def test_a_relative_interpreter_is_a_failure() -> None:
    assert hook_program("bin/python") == Failure(
        "the interpreter's path is not absolute: bin/python"
    )
