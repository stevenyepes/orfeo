"""`orfeo models` and `orfeo transcribe` without the models: the store is a temp dir
(conftest), so nothing here downloads or loads a model."""

import importlib.util
import os
import wave
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.adapters.speech.models import (
    DEFAULT_WAKE_WORD,
    HEY_JARVIS,
    KOKORO,
    MODELS,
    PARAKEET,
    PHONON_ES,
    SILERO,
    WAKE_WORDS,
    ModelSpec,
    ModelStore,
)
from orfeo.domain.config import Settings
from orfeo.entrypoints import bootstrap, cli
from orfeo.entrypoints.bootstrap import build_model_store


@pytest.fixture
def store() -> Path:
    return Path(os.environ["XDG_DATA_HOME"]) / "orfeo" / "models"


def fill(store: Path) -> None:
    for spec in MODELS:
        (store / spec.name).mkdir(parents=True)
        for name in spec.files:
            (store / spec.name / name).parent.mkdir(parents=True, exist_ok=True)
            (store / spec.name / name).write_bytes(b"x")


def test_status_lists_what_is_missing(store: Path) -> None:
    result = CliRunner().invoke(cli.app, ["models", "status"])
    assert result.exit_code == 1
    assert f"missing  {SILERO.name}  config.json, silero_vad.onnx" in result.stdout
    assert "orfeo models pull" in result.stderr
    assert not store.exists()


def test_status_shows_where_present_models_are(store: Path) -> None:
    fill(store)
    result = CliRunner().invoke(cli.app, ["models", "status"])
    assert result.exit_code == 0
    assert result.stdout.splitlines() == [
        f"present  {spec.name}  {store / spec.name}" for spec in MODELS
    ]


def test_pull_downloads_nothing_when_every_model_is_present(store: Path) -> None:
    fill(store)
    names = [spec.name for spec in MODELS]
    result = CliRunner().invoke(cli.app, ["models", "pull", *names])
    assert result.exit_code == 0
    assert result.stdout.splitlines() == [f"present  {name}" for name in names]


class PullRecorder:
    """Stands in for the download: writes each file and keeps which models were asked for."""

    def __init__(self) -> None:
        self.pulled: list[str] = []

    def __call__(self, spec: ModelSpec, directory: Path) -> None:
        self.pulled.append(spec.name)
        for name in spec.files:
            (directory / name).parent.mkdir(parents=True, exist_ok=True)
            _ = (directory / name).write_bytes(b"x")


@pytest.fixture
def pulls(store: Path, monkeypatch: pytest.MonkeyPatch) -> PullRecorder:
    recorder = PullRecorder()
    monkeypatch.setattr(cli, "build_model_store", lambda: ModelStore(store, recorder))
    return recorder


def test_a_plain_pull_leaves_out_models_under_other_terms(pulls: PullRecorder) -> None:
    assert CliRunner().invoke(cli.app, ["models", "pull"]).exit_code == 0
    assert pulls.pulled == [PARAKEET.name, SILERO.name, KOKORO.name]
    status = CliRunner().invoke(cli.app, ["models", "status"])
    assert status.exit_code == 0
    assert f"optional {PHONON_ES.name}  CC BY-NC 4.0" in status.stdout


def test_an_optional_model_is_pulled_by_name_and_says_its_terms(pulls: PullRecorder) -> None:
    result = CliRunner().invoke(cli.app, ["models", "pull", HEY_JARVIS.name])
    assert result.exit_code == 0
    assert pulls.pulled == [HEY_JARVIS.name]
    assert f"licence  {HEY_JARVIS.name}: CC BY-NC-SA 4.0" in result.stdout


def test_a_name_no_model_has_pulls_nothing(pulls: PullRecorder) -> None:
    result = CliRunner().invoke(cli.app, ["models", "pull", KOKORO.name, "whisper"])
    assert result.exit_code == 1
    assert "no model whisper (models: " in result.stderr
    assert pulls.pulled == []


@pytest.mark.parametrize("command", ["transcribe", "wakeword score"])
def test_speech_without_its_extra_names_the_two(
    command: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def absent(_name: str) -> None:
        return None

    monkeypatch.setattr(importlib.util, "find_spec", absent)
    clip = write_clip(tmp_path / "c.wav")
    result = CliRunner().invoke(cli.app, [*command.split(), str(clip)])
    assert result.exit_code == 1
    assert "`--extra cuda` (NVIDIA) or `--extra cpu`" in result.stderr


def test_the_store_follows_xdg_data_home(store: Path) -> None:
    assert build_model_store().directory(PARAKEET) == store / PARAKEET.name


def test_transcribe_without_models_names_the_pull_command(tmp_path: Path) -> None:
    clip = tmp_path / "clip.wav"
    with wave.open(str(clip), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(bytes(3200))
    result = CliRunner().invoke(cli.app, ["transcribe", str(clip)])
    assert result.exit_code == 1
    assert "run `orfeo models pull`" in result.stderr


def test_transcribe_refuses_a_file_it_cannot_use(tmp_path: Path) -> None:
    clip = tmp_path / "clip.wav"
    clip.write_text("not audio", encoding="utf-8")
    result = CliRunner().invoke(cli.app, ["transcribe", str(clip)])
    assert result.exit_code == 1
    assert "not a PCM WAV file" in result.stderr


def write_clip(path: Path, frames: int = 3200) -> Path:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16_000)
        wav.writeframes(bytes(frames))
    return path


def test_wakeword_score_without_models_names_the_pull_command(tmp_path: Path) -> None:
    result = CliRunner().invoke(cli.app, ["wakeword", "score", str(write_clip(tmp_path / "c.wav"))])
    assert result.exit_code == 1
    assert f"run `orfeo models pull {HEY_JARVIS.name}`" in result.stderr


def test_wakeword_score_names_the_stock_wake_words(tmp_path: Path) -> None:
    clip = write_clip(tmp_path / "c.wav")
    result = CliRunner().invoke(cli.app, ["wakeword", "score", str(clip), "--model", "alexa"])
    assert result.exit_code == 1
    assert "no stock wake word 'alexa' (stock: hey_jarvis)" in result.stderr


def test_wakeword_score_refuses_a_file_it_cannot_use(tmp_path: Path) -> None:
    clip = tmp_path / "clip.wav"
    clip.write_text("not audio", encoding="utf-8")
    result = CliRunner().invoke(cli.app, ["wakeword", "score", str(clip)])
    assert result.exit_code == 1
    assert "not a PCM WAV file" in result.stderr


@pytest.mark.parametrize(
    ("text", "model"),
    [
        ("hey_jarvis", "hey_jarvis"),
        ("orfeo.onnx", Path("orfeo.onnx")),
        ("models/orfeo", Path("models/orfeo")),
    ],
)
def test_a_wake_model_is_a_stock_name_or_a_path(text: str, model: str | Path) -> None:
    assert bootstrap.wake_model(text) == model


def test_the_default_wake_word_is_the_stock_one() -> None:
    assert Settings().wake_word.model == DEFAULT_WAKE_WORD
    assert DEFAULT_WAKE_WORD in WAKE_WORDS
