"""`pw-play`: earcons (D-055), started and forgotten, never waited on; and the voice that
says answers (D-096), raw samples on its stdin, stopped at will."""

import contextlib
import logging
import subprocess
import threading
from collections.abc import Mapping
from pathlib import Path

from orfeo.application.ports import Failure
from orfeo.domain.feedback import Earcon
from orfeo.domain.voice import Sound

_log = logging.getLogger(__name__)

PLAY_TIMEOUT = 5.0


class PwPlay:
    """An `EarconPlayer`. Each sound gets a thread that starts pw-play and reaps it, so
    the caller (the daemon's event loop) never waits and no child is left a zombie; a
    pw-play that hangs ties up only its own thread, and is killed after `timeout`.
    The first failure is logged; the rest are not, since every event would repeat it.
    """

    def __init__(
        self,
        files: Mapping[Earcon, Path],
        program: str = "pw-play",
        timeout: float = PLAY_TIMEOUT,
    ) -> None:
        self._files: Mapping[Earcon, Path] = files
        self._program: str = program
        self._timeout: float = timeout
        self._failed: bool = False

    def play(self, earcon: Earcon) -> None:
        path = self._files.get(earcon)
        if path is None:
            return
        thread = threading.Thread(target=self._play, args=(path,), name="pw-play", daemon=True)
        try:
            thread.start()
        except RuntimeError as error:
            self._fail(f"cannot start a thread: {error}")

    def _play(self, path: Path) -> None:
        try:
            # A fixed program and a file Orfeo wrote; never a shell (AGENTS.md §2).
            child = subprocess.Popen(  # noqa: S603
                (self._program, str(path)),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except FileNotFoundError:
            self._fail(f"{self._program}: program not found")
            return
        except OSError as error:
            self._fail(f"{self._program}: {error.strerror or error}")
            return
        try:
            code = child.wait(timeout=self._timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            _ = child.wait()
            self._fail(f"{self._program}: timed out after {self._timeout:g}s")
            return
        if code != 0:
            self._fail(f"{self._program}: exit status {code}")

    def _fail(self, reason: str) -> None:
        if not self._failed:
            self._failed = True
            _log.warning("earcon not played: %s (further failures are not logged)", reason)


VOICE_GRACE = 5.0
"""Seconds a voice may take beyond its own length before pw-play counts as hung."""
_WRITE_CHUNK = 4096


class PwPlayback:
    """One voice being played: raw samples written to pw-play's stdin, never to argv or
    a file (D-096). `wait` writes and reaps; `stop` kills it from any thread."""

    def __init__(self, child: subprocess.Popen[bytes], sound: Sound, program: str) -> None:
        self._child: subprocess.Popen[bytes] = child
        self._sound: Sound = sound
        self._program: str = program
        self._stopped: threading.Event = threading.Event()

    def wait(self) -> Failure | None:
        stdin = self._child.stdin
        assert stdin is not None  # noqa: S101 - started with a pipe
        pcm = memoryview(self._sound.pcm)
        try:
            with stdin:
                for start in range(0, len(pcm), _WRITE_CHUNK):
                    if self._stopped.is_set():
                        break
                    _ = stdin.write(pcm[start : start + _WRITE_CHUNK])
        except BrokenPipeError, ValueError:
            pass
        try:
            code = self._child.wait(timeout=self._sound.seconds + VOICE_GRACE)
        except subprocess.TimeoutExpired:
            self._child.kill()
            _ = self._child.wait()
            return Failure(f"{self._program}: timed out")
        if self._stopped.is_set() or code == 0:
            return None
        return Failure(f"{self._program}: exit status {code}")

    def stop(self) -> None:
        self._stopped.set()
        with contextlib.suppress(ProcessLookupError):
            self._child.kill()


class PwPlayVoice:
    """A `SoundOutput` (D-096): pw-play in raw mode, mono s16 at the sound's rate."""

    def __init__(self, program: str = "pw-play") -> None:
        self._program: str = program

    def start(self, sound: Sound) -> PwPlayback | Failure:
        argv = (
            self._program,
            "--raw",
            "--rate",
            str(sound.rate),
            "--channels",
            "1",
            "--format",
            "s16",
            "-",
        )
        try:
            # A fixed program and numbers; the samples go on stdin (AGENTS.md §2).
            child = subprocess.Popen(  # noqa: S603
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except FileNotFoundError:
            return Failure(f"{self._program}: program not found")
        except OSError as error:
            return Failure(f"{self._program}: {error.strerror or error}")
        return PwPlayback(child, sound, self._program)
