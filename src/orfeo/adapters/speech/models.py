"""The local model store (D-052): `$XDG_DATA_HOME/orfeo/models/<name>/`, plain files.

Only `orfeo models pull` downloads. Everything else reads the store and, when a model
is missing, says so instead of fetching it.
"""

import hashlib
import importlib.util
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from orfeo.domain.errors import OrfeoError


@dataclass(frozen=True, slots=True)
class HuggingFace:
    """Files from one pinned revision of a Hugging Face repository."""

    repo_id: str
    revision: str

    def __str__(self) -> str:
        return self.repo_id


@dataclass(frozen=True, slots=True)
class PinnedFile:
    name: str
    url: str
    sha256: str


@dataclass(frozen=True, slots=True)
class PinnedUrls:
    """Files at fixed URLs (e.g. a GitHub release), each checked against its sha256."""

    label: str
    files: tuple[PinnedFile, ...]

    def __str__(self) -> str:
        return self.label

    def pinned(self, name: str) -> PinnedFile | None:
        return next((file for file in self.files if file.name == name), None)


type Source = HuggingFace | PinnedUrls


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """A model as a fixed set of files from one pinned source."""

    name: str
    source: Source
    files: tuple[str, ...]
    size: int
    terms: str | None = None
    """Licence terms that make it opt-in: `orfeo models pull` skips it unless named."""

    def __post_init__(self) -> None:
        if not self.files:
            msg = f"model {self.name} names no files"
            raise ValueError(msg)
        if isinstance(self.source, PinnedUrls):
            unpinned = [name for name in self.files if self.source.pinned(name) is None]
            if unpinned:
                msg = f"model {self.name} has no URL and sha256 for {', '.join(unpinned)}"
                raise ValueError(msg)


# fp32 only: the int8 encoder (+670 MB) would only serve a CPU fallback (D-052).
# config.json is not optional: without it onnx-asr assumes 80 mel bins, Parakeet v3 has 128.
PARAKEET = ModelSpec(
    name="parakeet-tdt-0.6b-v3",
    source=HuggingFace(
        repo_id="istupakov/parakeet-tdt-0.6b-v3-onnx",
        revision="96a516af41686ac16739edcdf3f3292d8cab5789",
    ),
    files=(
        "config.json",
        "vocab.txt",
        "encoder-model.onnx",
        "encoder-model.onnx.data",
        "decoder_joint-model.onnx",
    ),
    size=2_549_805_955,
)

SILERO = ModelSpec(
    name="silero-vad",
    source=HuggingFace(
        repo_id="istupakov/silero-vad-onnx",
        revision="b3e3ee3cce4c11ceb63b1a0b229d916069c1ddf6",
    ),
    files=("config.json", "silero_vad.onnx"),
    size=2_327_554,
)

# Kokoro-82M (D-097), Apache-2.0, weights and voices: fp32, what runs on the GPU (int8 is
# slower there, and on the CPU too). The voices Orfeo defaults to and their alternatives.
KOKORO_VOICES = ("af_heart", "ef_dora", "em_alex", "em_santa")
KOKORO = ModelSpec(
    name="kokoro-82m-v1.0",
    source=HuggingFace(
        repo_id="onnx-community/Kokoro-82M-v1.0-ONNX",
        revision="1939ad2a8e416c0acfeecc08a694d14ef25f2231",
    ),
    files=(
        "tokenizer.json",
        "onnx/model.onnx",
        *(f"voices/{voice}.bin" for voice in KOKORO_VOICES),
    ),
    size=3_497 + 325_532_232 + 4 * 522_240,
)

# Phonon (D-099), Gradium's: the Spanish 40M checkpoint, gated on Hugging Face (accept its
# terms, then `hf auth login`) and CC BY-NC 4.0, as q8 (what runs on the CPU, ~75 MB).
# Every file Phonon reads from a local checkpoint; default-voice is what the warm-up says.
PHONON_ES = ModelSpec(
    name="phonon-40m-es",
    source=HuggingFace(
        repo_id="gradium/phonon-40m-es",
        revision="e5e052b26e31abd5918ade71d3135e69d51a66f8",
    ),
    files=("config.json", "tokenizer.json", "model.q8.gguf", "default-voice.safetensors"),
    size=4_634 + 278_837 + 74_553_568 + 256_136,
    terms="CC BY-NC 4.0, non-commercial; accept its terms on Hugging Face first",
)

# The voice catalog's Spanish voices (Apache-2.0), at the revision ptts 0.7.1 names as its
# DEFAULT_VOICE_CATALOG: name → catalog voice id, each a 256 KB embedding. The checkpoint
# has none of its own but `default`; the runtime reads these from `voices.jsonl`.
PHONON_ES_VOICES: Mapping[str, str] = {
    "Nico": "PwgPEaweQILZdGc4",  # es-mx, male: the user's choice
    "Lalo": "F05gqkzX7WhKVpSL",  # es-mx, male
    "Aldo": "ax7dW1XB0eiMfHgO",  # es-mx, male
    "Yael": "ALczEazoF4n6PmGl",  # es-mx, male
    "Ulises": "G5HLUsQd659UtRe7",  # es-mx, male
    "Leonel": "BkuASiOJRrJEB5qA",  # es-mx, male
    "Rebeca": "Sx8m6WdXBG06zwZT",  # es-mx, female
    "Regina": "s58clrg2fe0MO7Y-",  # es-mx, female
    "Danae": "evfxKSxpDIhmsNoq",  # es-mx, female
    "Azucena": "KJpIQlbYrZPA4aLq",  # es-mx, female
    "Jimena": "qG5BXOJYrKEnXLIX",  # es-mx, female
    "Ximena": "VDwnGxAo68C8U8vC",  # es-mx, female
    "Marcos": "jvPx8j8zLGQ3utZz",  # es-es, male
    "Borja": "tIjCgP8v3RY8UpgM",  # es-es, male
    "Iker": "t-_TS1e-0GzDAX02",  # es-es, male
    "Nuno": "fghJGlv90qu8OJ36",  # es-es, male
    "Izan": "Ejb29qHnSOK0cIHY",  # es-es, male
    "Guillermo": "FaLVVqpFQcDOtq45",  # es-es, male
    "Noa": "b6FvJAiokjdqIti4",  # es-es, female
    "Lucía-Sol": "3p0eIGbkmny71GlA",  # es-es, female
    "Candela": "c9wqBDmQiBie5q6Y",  # es-es, female
    "Celia": "rmLBOdHrfkFym9MM",  # es-es, female
    "Alba": "u2UscyAnHilpiwmf",  # es-es, female
    "Alicia": "4701YgRXjkBcg6sL",  # es-es, female
    "Nerea": "EQcQFGkYfMn5YJgx",  # es-es, female
}
PHONON_VOICES = ModelSpec(
    name="phonon-voices",
    source=HuggingFace(
        repo_id="gradium/phonon-voices",
        revision="da6c9ec0d47be8df5c87c730a3aa97187f3229c3",
    ),
    files=(
        "voices.jsonl",
        *(f"voices/{voice_id}.safetensors" for voice_id in PHONON_ES_VOICES.values()),
    ),
    size=33_407 + len(PHONON_ES_VOICES) * 256_136,
    terms="Apache-2.0, of use only with phonon-40m-es, which is non-commercial",
)

_OPENWAKEWORD = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/"


def _openwakeword(name: str, sha256: str) -> PinnedFile:
    return PinnedFile(name, _OPENWAKEWORD + name, sha256)


# openWakeWord publishes its models only as GitHub release assets, so they are pinned by
# hash. The stock wake words are CC BY-NC-SA 4.0. The feature models are derived from an
# Apache-2.0 one of Google's, but the README's licence section covers every included model
# with CC BY-NC-SA, so they are opt-in too (D-255).
OPENWAKEWORD_FEATURES = ModelSpec(
    name="openwakeword-features",
    source=PinnedUrls(
        label="openWakeWord v0.5.1 (GitHub release)",
        files=(
            _openwakeword(
                "melspectrogram.onnx",
                "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f",
            ),
            _openwakeword(
                "embedding_model.onnx",
                "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f",
            ),
        ),
    ),
    files=("melspectrogram.onnx", "embedding_model.onnx"),
    size=2_414_536,
    terms="Apache-2.0 or CC BY-NC-SA 4.0: openWakeWord's README says both",
)

HEY_JARVIS = ModelSpec(
    name="wakeword-hey-jarvis",
    source=PinnedUrls(
        label="openWakeWord v0.5.1 (GitHub release)",
        files=(
            _openwakeword(
                "hey_jarvis_v0.1.onnx",
                "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb",
            ),
        ),
    ),
    files=("hey_jarvis_v0.1.onnx",),
    size=1_271_370,
    terms="CC BY-NC-SA 4.0, non-commercial",
)

# A stock wake word is a model whose single file is the classifier.
WAKE_WORDS: Mapping[str, ModelSpec] = {"hey_jarvis": HEY_JARVIS}
DEFAULT_WAKE_WORD = "hey_jarvis"

MODELS = (PARAKEET, SILERO, OPENWAKEWORD_FEATURES, HEY_JARVIS, KOKORO, PHONON_ES, PHONON_VOICES)

type Download = Callable[[ModelSpec, Path], None]
type Fetch = Callable[[str], BinaryIO]


def pull_command(*specs: ModelSpec) -> str:
    """What to run for `specs`: an opt-in model is pulled only by its name."""
    if all(spec.terms is None for spec in specs):
        return "orfeo models pull"
    return f"orfeo models pull {' '.join(spec.name for spec in specs)}"


class SpeechRuntimeMissingError(OrfeoError):
    """Neither speech extra is installed, so there is no onnxruntime."""

    def __init__(self) -> None:
        super().__init__(
            "speech needs onnxruntime: add `--extra cuda` (NVIDIA) or `--extra cpu` to your"
            + " `uv sync` (docs/getting-started.md)"
        )


def require_runtime() -> None:
    if importlib.util.find_spec("onnxruntime") is None:
        raise SpeechRuntimeMissingError


class ModelMissingError(OrfeoError):
    """A model's files are not in the store. Never fixed by downloading on the spot."""

    def __init__(self, spec: ModelSpec, directory: Path, missing: Sequence[str]) -> None:
        files = ", ".join(missing)
        super().__init__(
            f"speech model {spec.name} is missing {files} in {directory}:"
            + f" run `{pull_command(spec)}`"
        )
        self.missing: tuple[str, ...] = tuple(missing)


class WakeModelError(OrfeoError):
    """A wake word model that is unknown, absent, or not an openWakeWord classifier."""


@dataclass(frozen=True, slots=True)
class ModelStatus:
    spec: ModelSpec
    directory: Path
    missing: tuple[str, ...]

    @property
    def present(self) -> bool:
        return not self.missing


def missing_files(spec: ModelSpec, directory: Path) -> tuple[str, ...]:
    return tuple(name for name in spec.files if not (directory / name).is_file())


def require(spec: ModelSpec, directory: Path) -> Path:
    """`directory`; raises `ModelMissingError` unless every file of the model is in it."""
    missing = missing_files(spec, directory)
    if missing:
        raise ModelMissingError(spec, directory, missing)
    return directory


def models_dir(environ: Mapping[str, str] = os.environ) -> Path:
    """`$XDG_DATA_HOME/orfeo/models`, falling back to `~/.local/share`."""
    # The XDG spec says a relative value is invalid and must be ignored.
    data = Path(environ.get("XDG_DATA_HOME", ""))
    if not data.is_absolute():
        data = Path.home() / ".local" / "share"
    return data / "orfeo" / "models"


class ChecksumMismatchError(OSError):
    """A downloaded file is not the one pinned. It is deleted, never kept."""


def download(spec: ModelSpec, directory: Path) -> None:
    match spec.source:
        case HuggingFace():
            hugging_face_download(spec.source, spec.files, directory)
        case PinnedUrls():
            pinned_download(spec.source, missing_files(spec, directory), directory)


def hugging_face_download(source: HuggingFace, files: Sequence[str], directory: Path) -> None:
    # Imported here: it costs ~0.1 s, and only `orfeo models pull` downloads.
    from huggingface_hub import (  # noqa: PLC0415
        snapshot_download,  # pyright: ignore[reportUnknownVariableType]
    )

    # `local_dir` makes real files. Never the HF cache: its weights are symlinks, and
    # onnxruntime refuses external data whose path leaves the model's directory.
    snapshot_download(
        source.repo_id,
        revision=source.revision,
        local_dir=directory,
        allow_patterns=list(files),
    )


def https_fetch(url: str) -> BinaryIO:
    if not url.startswith("https://"):
        msg = f"refusing to download {url}: only https is allowed"
        raise OSError(msg)
    # Imported here: it costs ~20 ms, and only `orfeo models pull` downloads.
    import urllib.request  # noqa: PLC0415

    # The scheme is checked above; typeshed types the response as Any.
    return urllib.request.urlopen(url, timeout=60)  # noqa: S310  # pyright: ignore[reportAny]


def pinned_download(
    source: PinnedUrls, files: Sequence[str], directory: Path, fetch: Fetch = https_fetch
) -> None:
    """Each file into `directory` only once its sha256 matches; a partial or wrong
    download leaves nothing behind under the file's name."""
    for name in files:
        pinned = source.pinned(name)
        if pinned is None:
            msg = f"{source} pins no {name}"
            raise OSError(msg)
        part = directory / f"{name}.part"
        digest = hashlib.sha256()
        try:
            with fetch(pinned.url) as response, part.open("wb") as out:
                while chunk := response.read(1 << 16):
                    digest.update(chunk)
                    out.write(chunk)
            if digest.hexdigest() != pinned.sha256:
                msg = f"{pinned.url}: sha256 {digest.hexdigest()}, expected {pinned.sha256}"
                raise ChecksumMismatchError(msg)
            part.replace(directory / name)
        finally:
            part.unlink(missing_ok=True)


def size_text(size: int) -> str:
    if size >= 1_000_000_000:
        return f"{size / 1e9:.2f} GB"
    return f"{size / 1e6:.1f} MB"


class ModelStore:
    def __init__(self, root: Path, download: Download = download) -> None:
        self._root: Path = root
        self._download: Download = download

    def directory(self, spec: ModelSpec) -> Path:
        return self._root / spec.name

    def status(self, spec: ModelSpec) -> ModelStatus:
        directory = self.directory(spec)
        return ModelStatus(spec, directory, missing_files(spec, directory))

    def require(self, spec: ModelSpec) -> Path:
        return require(spec, self.directory(spec))

    def pull(self, spec: ModelSpec) -> ModelStatus:
        """Download what is missing, then report what is still missing (normally nothing)."""
        if not self.status(spec).present:
            directory = self.directory(spec)
            directory.mkdir(parents=True, exist_ok=True)
            self._download(spec, directory)
        return self.status(spec)
