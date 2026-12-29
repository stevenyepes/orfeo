"""The settings file Orfeo passes to its Claude Code session (`--settings`, D-137): the
two hooks and the allow rules for system reads Claude Code does not know. What Claude
Code would still ask about, the PermissionRequest hook asks the daemon."""

import json
import os
import sys
import tempfile
from pathlib import Path

from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure

SETTINGS_NAME = "claude-session.json"

PERMISSION_TIMEOUT = 120
"""Seconds Claude Code gives the hook: comfortably past its own wait for the daemon."""

STOP_TIMEOUT = 10

_SYSTEMCTL_READS = (
    "status",
    "list-units",
    "list-unit-files",
    "list-timers",
    "show",
    "cat",
    "is-active",
    "is-enabled",
    "is-failed",
)

ALLOW_RULES: tuple[str, ...] = (
    # Every option that writes needs root, and sudo is never allowed: journalctl's
    # --vacuum-*, --rotate, --flush; date -s; dmesg -C, -c, -n; sensors -s.
    "Bash(journalctl *)",
    "Bash(date *)",
    "Bash(dmesg *)",
    "Bash(sensors *)",
    # No option that writes at all.
    "Bash(lsblk *)",
    "Bash(findmnt *)",
    "Bash(hostnamectl status *)",
    "Bash(timedatectl status *)",
    # The verb first: what follows is its argument, so no later word is a verb.
    # `systemctl --failed *` would admit `systemctl --failed restart x`.
    *(f"Bash(systemctl {verb} *)" for verb in _SYSTEMCTL_READS),
    *(f"Bash(systemctl --user {verb} *)" for verb in _SYSTEMCTL_READS),
    "Bash(coredumpctl list *)",
    "Bash(coredumpctl info *)",
)
"""System reads Claude Code's own check does not know, allowed in a voice session (D-137).
Prefix rules only, each a form no word after it can turn into a write: Claude Code
splits chains and pipes itself and holds a redirection for asking."""


def hook_program(executable: str = sys.executable) -> Path | Failure:
    """The `orfeo` console script beside the running interpreter: an absolute path, so the
    hook runs from Claude Code's shell whatever its PATH. Not resolved through symlinks,
    which would leave the virtualenv."""
    script = Path(executable).parent / "orfeo"
    if not script.is_absolute():
        return Failure(f"the interpreter's path is not absolute: {executable}")
    if not script.is_file() or not os.access(script, os.X_OK):
        return Failure(f"no orfeo program beside {executable}")
    return script


def session_settings(program: Path) -> dict[str, Json]:
    """Claude Code's settings for a voice session. Exec form (`command` and `args`): the
    hook is spawned as argv, with no shell to read the path."""
    return {
        "permissions": {"allow": list(ALLOW_RULES)},
        "hooks": {
            # No onFailure: Claude Code ignores it here. A hook that crashes or times out
            # leaves the dialog, which nothing answers, so the call waits until "para".
            "PermissionRequest": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": str(program),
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
                            "command": str(program),
                            "args": ["hook", "stop"],
                            "timeout": STOP_TIMEOUT,
                        }
                    ]
                }
            ],
        },
    }


def write_settings(directory: Path, program: Path) -> Path | Failure:
    """Write the session's settings into `directory`, replacing them whole: 0600, and
    never half written, since a session may be starting from the old file."""
    path = directory / SETTINGS_NAME
    text = json.dumps(session_settings(program), indent=2) + "\n"
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        # mkstemp creates the file 0600.
        fd, temp = tempfile.mkstemp(dir=directory, prefix=".claude-session-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                _ = file.write(text)
                file.flush()
                os.fsync(file.fileno())
            _ = Path(temp).replace(path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise
    except OSError as error:
        return Failure(f"cannot write {path}: {error.strerror or error}")
    return path
