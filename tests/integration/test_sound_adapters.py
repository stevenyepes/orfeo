"""Earcon files and pw-play (D-055). No test plays a real sound: pw-play is a fake."""

import os
import time
import wave
from pathlib import Path

import pytest

from orfeo.adapters.sound.earcons import sounds_dir, wav_bytes, write_earcons
from orfeo.adapters.sound.pw_play import PwPlay, PwPlayVoice
from orfeo.application.ports import Failure
from orfeo.domain.feedback import EARCON_RATE, TONES, Earcon, seconds
from orfeo.domain.voice import Sound
from orfeo.entrypoints import bootstrap


def test_every_earcon_is_a_mono_16_bit_wav_short_but_the_alarm(tmp_path: Path) -> None:
    files = write_earcons(tmp_path / "sounds")
    assert set(files) == set(Earcon)
    for earcon, path in files.items():
        assert path == tmp_path / "sounds" / f"{earcon}.wav"
        with wave.open(str(path), "rb") as wav:
            assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (
                1,
                2,
                EARCON_RATE,
            )
            length = wav.getnframes() / EARCON_RATE
        assert length == pytest.approx(seconds(TONES[earcon]), abs=1e-3)
        # A timer going off rings longer, for someone across the room (D-085).
        assert 0.06 <= length <= (1.2 if earcon is Earcon.ALARM else 0.2)
    assert sorted(p.name for p in (tmp_path / "sounds").iterdir()) == sorted(
        f"{e}.wav" for e in Earcon
    )


def test_a_missing_or_stale_file_is_rewritten_and_a_current_one_left_alone(
    tmp_path: Path,
) -> None:
    files = write_earcons(tmp_path)
    files[Earcon.SUCCESS].unlink()
    _ = files[Earcon.TROUBLE].write_bytes(b"an older tone")
    kept = files[Earcon.LISTEN]
    stamp = kept.stat().st_mtime_ns - 10**9
    os.utime(kept, ns=(stamp, stamp))
    again = write_earcons(tmp_path)
    assert again == files
    assert again[Earcon.SUCCESS].read_bytes() == wav_bytes(Earcon.SUCCESS)
    assert again[Earcon.TROUBLE].read_bytes() == wav_bytes(Earcon.TROUBLE)
    assert kept.stat().st_mtime_ns == stamp


def test_an_unwritable_cache_raises_os_error(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    _ = blocker.write_text("not a directory", encoding="utf-8")
    with pytest.raises(OSError, match=r"Not a directory|File exists"):
        _ = write_earcons(blocker / "sounds")


def test_the_cache_is_xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert sounds_dir({"XDG_CACHE_HOME": "/c"}) == Path("/c/orfeo/sounds")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert sounds_dir({"XDG_CACHE_HOME": "relative"}) == tmp_path / ".cache/orfeo/sounds"
    assert sounds_dir({}) == tmp_path / ".cache/orfeo/sounds"


def test_bootstrap_writes_the_earcons_into_the_cache(private_cache: Path) -> None:
    assert isinstance(bootstrap.build_earcons(), PwPlay)
    assert (private_cache / "orfeo" / "sounds" / "success.wav").is_file()


# --- pw-play ------------------------------------------------------------------------------


def fake_program(tmp_path: Path, body: str) -> Path:
    program = tmp_path / "pw-play"
    _ = program.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    program.chmod(0o755)
    return program


def lines_when(path: Path, count: int) -> list[str]:
    for _ in range(500):
        if path.exists() and len(lines := path.read_text(encoding="utf-8").splitlines()) >= count:
            return lines
        time.sleep(0.01)
    pytest.fail(f"{path} never had {count} lines")


def test_play_runs_pw_play_on_the_file_without_waiting(tmp_path: Path) -> None:
    log = tmp_path / "argv.log"
    program = fake_program(tmp_path, f'sleep 1\necho "$0 $*" >> "{log}"')
    files = write_earcons(tmp_path / "sounds")
    player = PwPlay(files, program=str(program))
    started = time.monotonic()
    player.play(Earcon.SUCCESS)
    player.play(Earcon.DROP)
    assert time.monotonic() - started < 0.5
    assert sorted(lines_when(log, 2)) == sorted(
        f"{program} {files[e]}" for e in (Earcon.SUCCESS, Earcon.DROP)
    )


def test_a_player_without_the_file_plays_nothing(tmp_path: Path) -> None:
    log = tmp_path / "argv.log"
    program = fake_program(tmp_path, f'echo "$*" >> "{log}"')
    PwPlay({}, program=str(program)).play(Earcon.SUCCESS)
    time.sleep(0.2)
    assert not log.exists()


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (None, "orfeo-no-such-pw-play: program not found"),
        ("exit 3", "exit status 3"),
        ("sleep 5", "timed out after 0.2s"),
    ],
)
def test_a_failing_pw_play_is_logged_once_and_never_raises(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, body: str | None, message: str
) -> None:
    program = "orfeo-no-such-pw-play" if body is None else str(fake_program(tmp_path, body))
    player = PwPlay(write_earcons(tmp_path / "sounds"), program=program, timeout=0.2)
    player.play(Earcon.SUCCESS)
    player.play(Earcon.TROUBLE)
    for _ in range(300):
        if caplog.records:
            break
        time.sleep(0.01)
    time.sleep(0.5)  # long enough for the second one to fail too
    warnings = [r.getMessage() for r in caplog.records]
    assert len(warnings) == 1
    assert message in warnings[0]


# --- the voice (D-096) --------------------------------------------------------------------

VOICE = Sound(bytes(range(256)) * 400, 24_000)


def test_a_voice_goes_to_pw_play_raw_on_stdin_never_in_argv(tmp_path: Path) -> None:
    log, heard = tmp_path / "argv.log", tmp_path / "stdin.raw"
    program = fake_program(tmp_path, f'echo "$*" > "{log}"\ncat > "{heard}"')
    playback = PwPlayVoice(str(program)).start(VOICE)
    assert not isinstance(playback, Failure)
    assert playback.wait() is None
    assert log.read_text(encoding="utf-8").split() == [
        "--raw",
        "--rate",
        "24000",
        "--channels",
        "1",
        "--format",
        "s16",
        "-",
    ]
    assert heard.read_bytes() == VOICE.pcm


def test_stop_cuts_a_voice_off_and_is_no_failure(tmp_path: Path) -> None:
    program = fake_program(tmp_path, "sleep 10")
    playback = PwPlayVoice(str(program)).start(VOICE)
    assert not isinstance(playback, Failure)
    started = time.monotonic()
    playback.stop()
    assert playback.wait() is None
    assert time.monotonic() - started < 2


def test_a_missing_or_failing_pw_play_is_a_failure(tmp_path: Path) -> None:
    missing = PwPlayVoice("orfeo-no-such-pw-play").start(VOICE)
    assert missing == Failure("orfeo-no-such-pw-play: program not found")
    program = fake_program(tmp_path, "cat > /dev/null\nexit 3")
    playback = PwPlayVoice(str(program)).start(VOICE)
    assert not isinstance(playback, Failure)
    assert playback.wait() == Failure(f"{program}: exit status 3")


def test_a_pw_play_that_stops_reading_is_a_failure_not_a_hang(tmp_path: Path) -> None:
    program = fake_program(tmp_path, "exit 4")
    playback = PwPlayVoice(str(program)).start(Sound(bytes(2_000_000), 24_000))
    assert not isinstance(playback, Failure)
    assert playback.wait() == Failure(f"{program}: exit status 4")
