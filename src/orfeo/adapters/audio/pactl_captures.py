"""Who records from a microphone, from PipeWire's PulseAudio server through `pactl` (D-109).

`pactl subscribe` says when a source or a recording stream changes; each burst of
changes is answered by one listing of both, as JSON.
"""

import logging
import subprocess
import threading
from collections.abc import Callable
from typing import IO, ClassVar

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from orfeo.adapters.execution.subprocess_runner import run_captured
from orfeo.application.ports import Failure
from orfeo.domain.capture import Capture

_log = logging.getLogger(__name__)

RETRY_SECONDS = 2.0
"""How long to wait before following the sound server again after `pactl subscribe` ends
(PipeWire restarted)."""


class _Shape(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", frozen=True)


class _SourceDoc(_Shape):
    index: int
    name: str
    monitor_source: str = ""
    """pactl's JSON names here the output a monitor source records; empty otherwise."""
    properties: dict[str, str] = {}


class _StreamDoc(_Shape):
    source: int
    corked: bool = False
    properties: dict[str, str] = {}


_STREAMS = TypeAdapter(list[_StreamDoc])
_SOURCES = TypeAdapter(list[_SourceDoc])


class PactlCaptures:
    """A `MicrophoneUsers`. If `pactl subscribe` ends on its own, it is started again
    after `retry` seconds, and the list is sent again then."""

    def __init__(
        self, program: str = "pactl", timeout: float = 2.0, retry: float = RETRY_SECONDS
    ) -> None:
        self._program: str = program
        self._timeout: float = timeout
        self._retry: float = retry
        self._stopping: threading.Event = threading.Event()
        self._changed: threading.Event = threading.Event()
        self._lock: threading.Lock = threading.Lock()
        self._process: subprocess.Popen[str] | None = None
        self._threads: list[threading.Thread] = []

    def start(self, sink: Callable[[tuple[Capture, ...]], None]) -> Failure | None:
        if self._threads:
            return Failure("already watching the microphone's users")
        process = self._subscribe()
        if isinstance(process, Failure):
            return process
        self._stopping.clear()
        self._changed.set()
        self._process = process
        self._threads = [
            threading.Thread(target=self._follow, name="pactl-subscribe", daemon=True),
            threading.Thread(target=self._list, args=(sink,), name="pactl-list", daemon=True),
        ]
        for thread in self._threads:
            thread.start()
        return None

    def stop(self) -> None:
        self._stopping.set()
        self._changed.set()
        with self._lock:
            process = self._process
        if process is not None and process.poll() is None:
            process.terminate()
        for thread in self._threads:
            thread.join()
        self._threads, self._process = [], None

    def _subscribe(self) -> subprocess.Popen[str] | Failure:
        try:
            # A fixed program and fixed arguments; never a shell (AGENTS.md §2).
            return subprocess.Popen(  # noqa: S603
                [self._program, "subscribe"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                text=True,
                start_new_session=True,
            )
        except FileNotFoundError:
            return Failure(f"{self._program}: program not found")
        except OSError as error:
            return Failure(f"{self._program}: {error.strerror or error}")

    def _follow(self) -> None:
        """Mark a change on every event about a source or a recording stream ("Event
        'new' on source-output #161"); start `pactl subscribe` again if it ends."""
        warned = False
        while not self._stopping.is_set():
            with self._lock:
                process = self._process
            if process is not None and process.stdout is not None:
                self._read(process.stdout)
                _ = process.wait()
            if self._stopping.wait(self._retry):
                return
            restarted = self._subscribe()
            if isinstance(restarted, Failure):
                if not warned:
                    _log.warning("not following the microphone's users: %s", restarted)
                    warned = True
                with self._lock:
                    self._process = None
                continue
            if self._stopping.is_set():
                restarted.terminate()
                _ = restarted.wait()
                return
            if not warned:
                _log.warning("%s subscribe ended; following again", self._program)
            warned = False
            with self._lock:
                self._process = restarted
            self._changed.set()

    def _read(self, stdout: IO[str]) -> None:
        with stdout:
            for line in stdout:
                if " on source" in line:
                    self._changed.set()

    def _list(self, sink: Callable[[tuple[Capture, ...]], None]) -> None:
        while True:
            _ = self._changed.wait()
            if self._stopping.is_set():
                return
            self._changed.clear()
            captures = self.captures()
            if isinstance(captures, Failure):
                _log.warning("cannot list the microphone's users: %s", captures)
                continue
            try:
                sink(captures)
            except Exception:  # noqa: BLE001 - a broken sink must not end the watch
                _log.exception("the microphone users' sink failed")

    def captures(self) -> tuple[Capture, ...] | Failure:
        """Every stream recording from a source, listed now."""
        streams = run_captured(
            (self._program, "-f", "json", "list", "source-outputs"), self._timeout
        )
        if isinstance(streams, Failure):
            return streams
        sources = run_captured((self._program, "-f", "json", "list", "sources"), self._timeout)
        if isinstance(sources, Failure):
            return sources
        return parse_captures(streams, sources)


def parse_captures(streams: str, sources: str) -> tuple[Capture, ...] | Failure:
    """`pactl -f json list source-outputs` and `… list sources` as captures."""
    try:
        stream_docs = _STREAMS.validate_json(streams)
        source_docs = _SOURCES.validate_json(sources)
    except ValidationError as error:
        return Failure(f"pactl listed something unexpected: {error}")
    by_index = {source.index: source for source in source_docs}
    return tuple(_capture(stream, by_index.get(stream.source)) for stream in stream_docs)


def _capture(stream: _StreamDoc, source: _SourceDoc | None) -> Capture:
    props = stream.properties
    node = props.get("node.name", "")
    monitor = source is not None and (
        bool(source.monitor_source) or source.properties.get("device.class") == "monitor"
    )
    return Capture(
        app=props.get("application.name") or node or "?",
        node=node,
        source="" if source is None else source.name,
        binary=props.get("application.process.binary", ""),
        virtual=props.get("node.virtual") == "true",
        monitor=monitor,
        corked=stream.corked,
    )
