"""The model store against a fake download: nothing here touches the network."""

import hashlib
import io
from pathlib import Path

import pytest

from orfeo.adapters.speech.models import (
    DEFAULT_WAKE_WORD,
    MODELS,
    PARAKEET,
    SILERO,
    WAKE_WORDS,
    ChecksumMismatchError,
    HuggingFace,
    ModelMissingError,
    ModelSpec,
    ModelStore,
    PinnedFile,
    PinnedUrls,
    https_fetch,
    models_dir,
    pinned_download,
    size_text,
)

TINY = ModelSpec(
    name="tiny", source=HuggingFace("example/tiny", "0" * 40), files=("a", "b"), size=2
)


class FakeDownload:
    """Writes the files it is told to; records every call."""

    def __init__(self, *writes: str) -> None:
        self._writes: tuple[str, ...] = writes
        self.calls: list[tuple[ModelSpec, Path]] = []

    def __call__(self, spec: ModelSpec, directory: Path) -> None:
        self.calls.append((spec, directory))
        for name in self._writes:
            (directory / name).write_bytes(b"x")


def test_models_live_in_xdg_data_home() -> None:
    assert models_dir({"XDG_DATA_HOME": "/data"}) == Path("/data/orfeo/models")


@pytest.mark.parametrize("environ", [{}, {"XDG_DATA_HOME": ""}, {"XDG_DATA_HOME": "rel"}])
def test_models_fall_back_to_local_share(environ: dict[str, str]) -> None:
    assert models_dir(environ) == Path.home() / ".local" / "share" / "orfeo" / "models"


def test_each_model_has_its_own_directory(tmp_path: Path) -> None:
    store = ModelStore(tmp_path)
    assert store.directory(PARAKEET) == tmp_path / "parakeet-tdt-0.6b-v3"
    assert store.directory(SILERO) == tmp_path / "silero-vad"


def test_status_lists_every_missing_file(tmp_path: Path) -> None:
    store = ModelStore(tmp_path, download=FakeDownload())
    (tmp_path / "tiny").mkdir()
    (tmp_path / "tiny" / "b").write_bytes(b"x")
    status = store.status(TINY)
    assert status.missing == ("a",)
    assert not status.present


def test_a_directory_in_place_of_a_file_is_missing(tmp_path: Path) -> None:
    (tmp_path / "tiny" / "a").mkdir(parents=True)
    (tmp_path / "tiny" / "b").write_bytes(b"x")
    assert ModelStore(tmp_path).status(TINY).missing == ("a",)


def test_require_names_the_pull_command(tmp_path: Path) -> None:
    with pytest.raises(ModelMissingError, match=r"tiny is missing a, b .*orfeo models pull"):
        ModelStore(tmp_path).require(TINY)


def test_require_returns_the_directory_once_complete(tmp_path: Path) -> None:
    store = ModelStore(tmp_path, download=FakeDownload("a", "b"))
    store.pull(TINY)
    assert store.require(TINY) == tmp_path / "tiny"


def test_pull_downloads_into_the_model_directory(tmp_path: Path) -> None:
    download = FakeDownload("a", "b")
    status = ModelStore(tmp_path / "models", download=download).pull(TINY)
    assert status.present
    assert download.calls == [(TINY, tmp_path / "models" / "tiny")]


def test_pull_skips_a_model_already_present(tmp_path: Path) -> None:
    download = FakeDownload("a", "b")
    store = ModelStore(tmp_path, download=download)
    store.pull(TINY)
    store.pull(TINY)
    assert len(download.calls) == 1


def test_pull_reports_what_the_download_left_out(tmp_path: Path) -> None:
    status = ModelStore(tmp_path, download=FakeDownload("a")).pull(TINY)
    assert status.missing == ("b",)


def test_parakeet_is_fp32_only_and_brings_its_config() -> None:
    assert "config.json" in PARAKEET.files
    assert "encoder-model.onnx.data" in PARAKEET.files
    assert not any("int8" in name for name in PARAKEET.files)


def test_models_pin_a_revision_or_a_hash() -> None:
    for spec in MODELS:
        match spec.source:
            case HuggingFace(revision=revision):
                assert len(revision) == 40, spec.name
            case PinnedUrls(files=files):
                assert {file.name for file in files} == set(spec.files), spec.name
                for file in files:
                    assert file.url.startswith("https://"), file.url
                    assert len(file.sha256) == 64, file.name


def test_a_model_needs_files() -> None:
    with pytest.raises(ValueError, match="names no files"):
        ModelSpec(name="x", source=HuggingFace("x/x", "0"), files=(), size=0)


def test_a_model_from_urls_pins_every_file() -> None:
    source = PinnedUrls("example", (PinnedFile("a", "https://example.org/a", "0" * 64),))
    with pytest.raises(ValueError, match="no URL and sha256 for b"):
        ModelSpec(name="x", source=source, files=("a", "b"), size=2)


def test_every_stock_wake_word_is_one_classifier_file() -> None:
    assert DEFAULT_WAKE_WORD in WAKE_WORDS
    for spec in WAKE_WORDS.values():
        assert len(spec.files) == 1
        assert spec.files[0].endswith(".onnx")
        assert spec in MODELS


# --- downloads pinned by hash ----------------------------------------------------------

CONTENT = b"model bytes"
URL = "https://example.org/a.onnx"
PINNED = PinnedUrls("example", (PinnedFile("a.onnx", URL, hashlib.sha256(CONTENT).hexdigest()),))


class FakeFetch:
    """Serves fixed bodies by URL; any other URL fails the test."""

    def __init__(self, bodies: dict[str, bytes]) -> None:
        self._bodies: dict[str, bytes] = bodies

    def __call__(self, url: str) -> io.BytesIO:
        if url not in self._bodies:
            pytest.fail(f"unexpected fetch of {url}")
        return io.BytesIO(self._bodies[url])


def test_a_pinned_file_is_kept_when_its_hash_matches(tmp_path: Path) -> None:
    pinned_download(PINNED, ["a.onnx"], tmp_path, fetch=FakeFetch({URL: CONTENT}))
    assert (tmp_path / "a.onnx").read_bytes() == CONTENT
    assert sorted(path.name for path in tmp_path.iterdir()) == ["a.onnx"]


def test_a_pinned_file_with_another_hash_leaves_nothing(tmp_path: Path) -> None:
    with pytest.raises(ChecksumMismatchError, match="expected"):
        pinned_download(PINNED, ["a.onnx"], tmp_path, fetch=FakeFetch({URL: b"tampered"}))
    assert list(tmp_path.iterdir()) == []


def test_a_mismatch_is_an_os_error_so_pull_reports_it() -> None:
    assert issubclass(ChecksumMismatchError, OSError)


def test_a_file_the_source_does_not_pin_is_not_fetched(tmp_path: Path) -> None:
    with pytest.raises(OSError, match=r"pins no b\.onnx"):
        pinned_download(PINNED, ["b.onnx"], tmp_path, fetch=FakeFetch({}))


def test_only_https_is_fetched() -> None:
    with pytest.raises(OSError, match="only https"):
        https_fetch("http://example.org/a.onnx")


@pytest.mark.parametrize(
    ("size", "text"),
    [(2_549_805_955, "2.55 GB"), (2_327_554, "2.3 MB"), (999_999_999, "1000.0 MB")],
)
def test_size_text(size: int, text: str) -> None:
    assert size_text(size) == text
