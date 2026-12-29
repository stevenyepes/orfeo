"""`PwRecord` against a fake pw-record: never the real microphone."""

import logging
import sys
import textwrap
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from orfeo.adapters.audio.pw_record import PwRecord
from orfeo.application.ports import Failure

# Odd in total, so the last half sample must be dropped; written in pieces that split
# samples, so the reader must carry an odd byte over to the next read.
EMITTED = bytes(i % 251 for i in range(3200 * 2 + 3))
PIECES = (3, 3204, 3205)
NAMED = ["--properties", "{ node.name = orfeo application.name = Orfeo }"]
"""Orfeo's own stream, told apart from another app's by its node name (D-109)."""
RAW_16K_MONO = ["--raw", "--rate", "16000", "--channels", "1", "--format", "s16", "-"]


def fake_pw_record(tmp_path: Path, *, sleep: float, status: int = 0) -> Path:
    """A program that records its argv, writes `EMITTED`, sleeps, then exits with `status`."""
    data = tmp_path / "emitted.raw"
    data.write_bytes(EMITTED)
    script = tmp_path / "pw-record"
    pieces = (0, *PIECES), (*PIECES, len(EMITTED))
    script.write_text(
        textwrap.dedent(f"""\
            #!{sys.executable} -I
            import pathlib, sys, time
            pathlib.Path({str(tmp_path / "argv")!r}).write_text(repr(sys.argv[1:]))
            data = pathlib.Path({str(data)!r}).read_bytes()
            for start, end in zip(*{pieces!r}):
                sys.stdout.buffer.write(data[start:end])
                sys.stdout.buffer.flush()
                time.sleep(0.02)
            time.sleep({sleep})
            sys.exit({status})
        """),
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            pytest.fail("timed out waiting for the fake pw-record")
        time.sleep(0.01)


class Chunks:
    def __init__(self) -> None:
        self.chunks: list[bytes] = []

    def __call__(self, chunk: bytes) -> None:
        self.chunks.append(chunk)

    def total(self) -> int:
        return sum(len(chunk) for chunk in self.chunks)


@pytest.fixture
def chunks() -> Chunks:
    return Chunks()


@pytest.fixture
def mic(tmp_path: Path) -> Iterator[PwRecord]:
    """Stopped after the test, whatever the test left running."""
    recorder = PwRecord(str(fake_pw_record(tmp_path, sleep=30)))
    yield recorder
    recorder.stop()


def test_asks_pw_record_for_16_khz_mono_s16_on_stdout(
    mic: PwRecord, tmp_path: Path, chunks: Chunks
) -> None:
    assert mic.start(chunks) is None
    wait_for((tmp_path / "argv").exists)
    wait_for(lambda: (tmp_path / "argv").read_text() != "")
    assert (tmp_path / "argv").read_text() == repr([*NAMED, *RAW_16K_MONO])


def test_records_from_the_source_it_is_given(tmp_path: Path, chunks: Chunks) -> None:
    mic = PwRecord(str(fake_pw_record(tmp_path, sleep=30)), target="orfeo.echo-cancel")
    try:
        assert mic.start(chunks) is None
        wait_for(lambda: (tmp_path / "argv").exists() and (tmp_path / "argv").read_text() != "")
    finally:
        mic.stop()
    argv = (tmp_path / "argv").read_text()
    assert argv == repr([*NAMED, "--target", "orfeo.echo-cancel", *RAW_16K_MONO])


def test_hands_over_whole_samples_in_order_and_drops_a_trailing_half_sample(
    tmp_path: Path, chunks: Chunks
) -> None:
    mic = PwRecord(str(fake_pw_record(tmp_path, sleep=0)))
    assert mic.start(chunks) is None
    wait_for(lambda: not mic.running)
    mic.stop()
    assert all(len(chunk) % 2 == 0 for chunk in chunks.chunks)
    assert max(len(chunk) for chunk in chunks.chunks) <= 3200
    assert b"".join(chunks.chunks) == EMITTED[:-1]


def test_stop_ends_the_process_quietly(
    mic: PwRecord, chunks: Chunks, caplog: pytest.LogCaptureFixture
) -> None:
    assert mic.start(chunks) is None
    wait_for(lambda: chunks.total() == len(EMITTED) - 1)
    assert mic.running
    mic.stop()
    assert not mic.running
    assert "audio is off" not in caplog.text


def test_a_process_that_dies_is_reported_and_no_longer_running(
    tmp_path: Path, chunks: Chunks, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    mic = PwRecord(str(fake_pw_record(tmp_path, sleep=0, status=3)))
    assert mic.start(chunks) is None
    wait_for(lambda: "audio is off" in caplog.text)
    assert not mic.running
    assert "exited with status 3" in caplog.text
    mic.stop()


def test_a_failing_sink_stops_the_microphone(
    mic: PwRecord, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(chunk: bytes) -> None:
        raise RuntimeError(len(chunk))

    assert mic.start(broken) is None
    wait_for(lambda: not mic.running)
    assert "the audio sink failed" in caplog.text


def test_can_start_again_after_stop(mic: PwRecord, chunks: Chunks) -> None:
    assert mic.start(chunks) is None
    mic.stop()
    assert mic.start(chunks) is None
    assert mic.running


def test_starting_twice_is_a_failure(mic: PwRecord, chunks: Chunks) -> None:
    assert mic.start(chunks) is None
    assert mic.start(chunks) == Failure("the microphone is already started")


def test_missing_program_is_a_failure_not_a_crash(chunks: Chunks) -> None:
    mic = PwRecord("orfeo-no-such-pw-record")
    assert mic.start(chunks) == Failure("orfeo-no-such-pw-record: program not found")
    assert not mic.running
    mic.stop()


def test_stop_before_start_does_nothing() -> None:
    PwRecord("orfeo-no-such-pw-record").stop()


@pytest.mark.parametrize("size", [0, 3201])
def test_chunks_must_hold_whole_samples(size: int) -> None:
    with pytest.raises(ValueError, match="multiple of 2"):
        PwRecord(chunk_bytes=size)
