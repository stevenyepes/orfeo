import wave
from pathlib import Path

from orfeo.adapters.audio.wav import read_wav
from orfeo.application.ports import Failure

PCM = bytes(range(200))


def write_wav(path: Path, *, rate: int = 16_000, channels: int = 1, width: int = 2) -> Path:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(width)
        wav.setframerate(rate)
        wav.writeframes(PCM)
    return path


def test_reads_the_pcm_of_a_16_khz_mono_16_bit_file(tmp_path: Path) -> None:
    assert read_wav(write_wav(tmp_path / "ok.wav")) == PCM


def test_refuses_another_rate(tmp_path: Path) -> None:
    path = write_wav(tmp_path / "48k.wav", rate=48_000)
    assert read_wav(path) == Failure(
        f"{path}: need 16 kHz mono 16-bit PCM, got 48000 Hz, 1 channel(s), 16-bit"
    )


def test_refuses_stereo(tmp_path: Path) -> None:
    result = read_wav(write_wav(tmp_path / "stereo.wav", channels=2))
    assert isinstance(result, Failure)
    assert "2 channel(s)" in result.message


def test_refuses_8_bit(tmp_path: Path) -> None:
    result = read_wav(write_wav(tmp_path / "8bit.wav", width=1))
    assert isinstance(result, Failure)
    assert "8-bit" in result.message


def test_refuses_what_is_not_a_wav_file(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("hola, esto no es audio", encoding="utf-8")
    result = read_wav(path)
    assert isinstance(result, Failure)
    assert result.message.startswith(f"{path}: not a PCM WAV file")


def test_refuses_a_file_too_short_for_a_header(tmp_path: Path) -> None:
    path = tmp_path / "short.wav"
    path.write_bytes(b"RIFF")
    result = read_wav(path)
    assert isinstance(result, Failure)
    assert result.message.startswith(f"{path}: not a PCM WAV file")


def test_a_missing_file_is_a_failure(tmp_path: Path) -> None:
    path = tmp_path / "nope.wav"
    assert read_wav(path) == Failure(f"{path}: No such file or directory")
