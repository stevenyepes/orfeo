"""The microphone as `pw-record` writing raw PCM to a pipe (D-052)."""

import logging
import os
import subprocess
import threading
from collections.abc import Callable
from typing import IO

from orfeo.application.ports import Failure
from orfeo.domain.audio import BYTES_PER_SECOND, SAMPLE_RATE, SAMPLE_WIDTH
from orfeo.domain.capture import MICROPHONE_NODE

_log = logging.getLogger(__name__)

CHUNK_BYTES = BYTES_PER_SECOND // 10
STOP_TIMEOUT = 2.0


def pw_record_argv(program: str, target: str | None = None) -> list[str]:
    """Named `MICROPHONE_NODE`, so Orfeo can tell its own stream from another app's
    (D-109). A `target` PipeWire does not have falls back to the default source."""
    return [
        program,
        "--properties",
        f"{{ node.name = {MICROPHONE_NODE} application.name = Orfeo }}",
        *(() if target is None else ("--target", target)),
        "--raw",
        "--rate",
        str(SAMPLE_RATE),
        "--channels",
        "1",
        "--format",
        "s16",
        "-",
    ]


class PwRecord:
    """An `AudioSource`. `running` turns false when pw-record dies on its own."""

    def __init__(
        self, program: str = "pw-record", chunk_bytes: int = CHUNK_BYTES, target: str | None = None
    ) -> None:
        if chunk_bytes <= 0 or chunk_bytes % SAMPLE_WIDTH:
            msg = f"chunk_bytes must be a positive multiple of {SAMPLE_WIDTH}, got {chunk_bytes}"
            raise ValueError(msg)
        self._program: str = program
        self._target: str | None = target
        self._chunk_bytes: int = chunk_bytes
        self._process: subprocess.Popen[bytes] | None = None
        self._reader: threading.Thread | None = None
        self._stopping: threading.Event = threading.Event()

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def start(self, sink: Callable[[bytes], None]) -> Failure | None:
        if self._process is not None:
            return Failure("the microphone is already started")
        try:
            # A fixed program and fixed flags; never a shell (AGENTS.md §2). stderr is
            # inherited, so pw-record's complaints reach the daemon's journal.
            process = subprocess.Popen(  # noqa: S603
                pw_record_argv(self._program, self._target),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                start_new_session=True,
            )
        except FileNotFoundError:
            return Failure(f"{self._program}: program not found")
        except OSError as error:
            return Failure(f"{self._program}: {error.strerror or error}")
        stdout = process.stdout
        if stdout is None:  # pragma: no cover — stdout=PIPE always gives one
            process.kill()
            return Failure(f"{self._program}: no output pipe")
        self._stopping.clear()
        self._process = process
        self._reader = threading.Thread(
            target=self._read, args=(process, stdout, sink), name="pw-record", daemon=True
        )
        self._reader.start()
        return None

    def stop(self) -> None:
        process, reader = self._process, self._reader
        if process is None:
            return
        self._stopping.set()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=STOP_TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        if reader is not None:
            reader.join()
        self._process = self._reader = None

    def _read(
        self, process: subprocess.Popen[bytes], stdout: IO[bytes], sink: Callable[[bytes], None]
    ) -> None:
        with stdout:
            # `os.read` hands over whatever has arrived, so the end of an utterance is not
            # held back waiting for a full chunk. A pipe can split a sample in two: the
            # odd byte waits for its other half, and is dropped if that never comes.
            pending = b""
            while data := os.read(stdout.fileno(), self._chunk_bytes):
                data = pending + data
                whole = len(data) - len(data) % SAMPLE_WIDTH
                pending = data[whole:]
                if not whole:
                    continue
                try:
                    sink(data[:whole])
                # Whatever the sink raises, a reader that died quietly would leave
                # pw-record blocked on a full pipe while `running` still said yes.
                except Exception:  # noqa: BLE001
                    _log.exception("the audio sink failed; stopping the microphone")
                    process.terminate()
                    break
        status = process.wait()
        if not self._stopping.is_set():
            _log.warning("%s exited with status %s: audio is off", self._program, status)
