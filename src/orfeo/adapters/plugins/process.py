import json
import logging
import os
import signal
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import IO

from pydantic import ValidationError

from orfeo.adapters.plugins.schema import AnswerDoc
from orfeo.application.plugins import request
from orfeo.application.ports import Failure, Reply, Steps
from orfeo.domain.catalog import Match
from orfeo.domain.plugins import Plugin, Setting
from orfeo.domain.trouble import PluginFault, PluginTrouble

_log = logging.getLogger(__name__)

STDOUT_LIMIT = 64 * 1024
STDERR_LOGGED = 2000
"""How much of a handler's stderr reaches the daemon log: its end, where a traceback
says what went wrong."""

_ORFEO_PYTHON = ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")
"""Orfeo's own Python setup, which would make the plugin's interpreter load Orfeo's
packages instead of its own."""


class PluginProcess:
    """A plugin's handler, run as a process of its own for each match (D-119): the
    plugin's `command` (argv, never a shell) in its directory, the match as JSON on
    stdin with the plugin's own settings (D-153), one JSON answer on stdout. Whatever
    goes wrong is a short `Failure`; the detail, and anything on stderr, goes to the log
    only.

    The values under the keys the plugin declares secret (D-161) are the plugin's alone:
    blanked from its stderr before it is logged, and an answer that holds one is no
    answer, so a handler's mistake cannot put one in a toast, the history or an event."""

    def __init__(
        self,
        plugin: Plugin,
        target: str,
        settings: Mapping[str, Setting] | None = None,
        environ: Mapping[str, str] = os.environ,
    ) -> None:
        self._plugin: Plugin = plugin
        self._target: str = target
        self._settings: Mapping[str, Setting] = {} if settings is None else settings
        self._environ: Mapping[str, str] = environ
        held = (self._settings.get(key) for key in plugin.secrets)
        self._secrets: tuple[str, ...] = tuple(
            sorted({value for value in held if isinstance(value, str) and value}, key=len)[::-1]
        )

    def resolve(self, match: Match) -> tuple[str, ...] | Steps | Reply | Failure:
        output = self._call(request(match, self._target, self._settings))
        if isinstance(output, Failure):
            return output
        return self._answer(output)

    def _call(self, data: bytes) -> bytes | Failure:
        name = self._plugin.name
        root = Path(self._plugin.root)
        program = self._plugin.command[0]
        timeout = self._plugin.timeout_seconds
        # Files, not pipes, as `run_captured` does (D-044): a handler may leave a child.
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            try:
                # The plugin's own command from its plugin.toml, as argv (AGENTS.md §2).
                # A relative program (`.venv/bin/python`) is looked up from `cwd`.
                child = subprocess.Popen(  # noqa: S603
                    self._plugin.command,
                    stdin=subprocess.PIPE,
                    stdout=stdout,
                    stderr=stderr,
                    cwd=root,
                    env=self._env(),
                    start_new_session=True,
                )
            except OSError as error:
                _log.warning("plugin %s: cannot start %s: %s", name, program, error)
                return Failure(
                    f"plugin {name}: its handler cannot start",
                    told=PluginTrouble(name, PluginFault.UNAVAILABLE),
                )
            try:
                _ = child.communicate(data, timeout=timeout)
            except subprocess.TimeoutExpired:
                # Its own session, so the group holds whatever the handler started too.
                os.killpg(child.pid, signal.SIGKILL)
                _ = child.wait()
                self._log_stderr(stderr)
                return Failure(
                    f"plugin {name}: its handler took over {timeout:g} s",
                    told=PluginTrouble(name, PluginFault.NOT_RESPONDING),
                )
            self._log_stderr(stderr)
            if child.returncode != 0:
                return Failure(
                    f"plugin {name}: its handler failed (exit {child.returncode})",
                    told=PluginTrouble(name, PluginFault.FAILED),
                )
            _ = stdout.seek(0)
            output = stdout.read(STDOUT_LIMIT + 1)
        if len(output) > STDOUT_LIMIT:
            _log.warning("plugin %s: %s answered over %d bytes", name, self._target, STDOUT_LIMIT)
            return self._bad()
        if self._holds_secret(output):
            _log.warning("plugin %s: %s answered with one of its secrets", name, self._target)
            return self._bad()
        return output

    def _holds_secret(self, output: bytes) -> bool:
        text = output.decode(errors="replace")
        try:
            # The answer is JSON: a secret may be in it escaped as well as plainly.
            decoded = json.dumps(json.loads(text), ensure_ascii=False)
        except ValueError:
            decoded = text
        return any(secret in text or secret in decoded for secret in self._secrets)

    def _answer(self, output: bytes) -> tuple[str, ...] | Steps | Reply | Failure:
        try:
            doc = AnswerDoc.model_validate_json(output)
        except ValidationError as error:
            name, target = self._plugin.name, self._target
            for e in error.errors():
                where = ".".join(map(str, e["loc"])) or "<answer>"
                _log.warning("plugin %s: %s: %s: %s", name, target, where, e["msg"])
            return self._bad()
        return doc.to_answer(self._plugin.name)

    def _bad(self) -> Failure:
        name = self._plugin.name
        return Failure(
            f"plugin {name}: its handler gave no valid answer",
            told=PluginTrouble(name, PluginFault.FAILED),
        )

    def _env(self) -> dict[str, str]:
        env = {k: v for k, v in self._environ.items() if k not in _ORFEO_PYTHON}
        if (venv := self._environ.get("VIRTUAL_ENV")) and "PATH" in env:
            bin_dir = str(Path(venv) / "bin")
            env["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep) if p != bin_dir)
        return env

    def _log_stderr(self, stderr: IO[bytes]) -> None:
        size = stderr.seek(0, os.SEEK_END)
        # Read past the end logged by the longest secret, so one cut at the window's
        # start is blanked whole before the cut, never logged in part.
        margin = max((len(secret.encode()) for secret in self._secrets), default=0)
        start = max(0, size - STDERR_LOGGED - margin)
        _ = stderr.seek(start)
        text = stderr.read().decode(errors="replace")
        for secret in self._secrets:
            text = text.replace(secret, "[secret]")
        if start > 0:
            text = text[margin:]
        text = text.strip()
        if text:
            _log.warning("plugin %s: %s stderr: %s", self._plugin.name, self._target, text)
