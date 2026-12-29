"""Synthesize positive and adversarial clips for the Orfeo wake word.

Runs in the *gen* venv (piper-tts + piper-sample-generator 3.2.0 checkout on PYTHONPATH),
from the work directory. Writes 16 kHz mono 16-bit WAVs, silence-trimmed, into the
directories train.py expects (output/<model>/{positive,negative}_{train,test}), named
`<source>-<uuid>.wav` so a rerun tops up each source instead of starting over.

    python generate.py orfeo.yml            # every split
    python generate.py orfeo.yml --preview  # a few clips per source into preview/
    python generate.py orfeo.yml --real-dir real/train  # also your recordings, x20
"""

import argparse
import logging
import shutil
import sys
import unicodedata
import uuid
import wave
from pathlib import Path

import numpy as np
import soxr
import yaml
from piper.phonemize_espeak import EspeakPhonemizer
from piper_sample_generator.__main__ import generate_samples, generate_samples_onnx

TARGET_RATE = 16000
# Trim to 40 dB below the clip's peak, keeping a short margin on each side: train.py
# places each clip at the end of its window, so trailing silence would teach the model to
# fire late.
TRIM_DB = 40.0
TRIM_MARGIN_S = 0.05

log = logging.getLogger("generate")


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wav:
        rate = wav.getframerate()
        frames = wav.readframes(wav.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0, rate


def write_wav(path: Path, audio: np.ndarray) -> None:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(TARGET_RATE)
        wav.writeframes(pcm.tobytes())


def trim(audio: np.ndarray) -> np.ndarray:
    frame = TARGET_RATE // 100
    n = len(audio) // frame
    if n == 0:
        return audio
    rms = np.sqrt(np.mean(audio[: n * frame].reshape(n, frame) ** 2, axis=1) + 1e-12)
    loud = np.flatnonzero(rms > rms.max() * 10 ** (-TRIM_DB / 20))
    margin = int(TRIM_MARGIN_S * TARGET_RATE)
    start = max(0, loud[0] * frame - margin)
    end = min(len(audio), (loud[-1] + 1) * frame + margin)
    return audio[start:end]


def finish(raw_dir: Path, out_dir: Path, source: str) -> int:
    """Resample, trim and rename every raw clip into out_dir; return how many were kept."""
    raws = sorted(raw_dir.glob("*.wav"))
    kept = 0
    for raw in raws:
        audio, rate = read_wav(raw)
        if rate != TARGET_RATE:
            audio = soxr.resample(audio, rate, TARGET_RATE)
        audio = trim(audio)
        if len(audio) < TARGET_RATE // 10:
            continue
        write_wav(out_dir / f"{source}-{uuid.uuid4().hex}.wav", audio)
        kept += 1
    if kept < len(raws):
        log.warning(
            "%s: dropped %d of %d clips as near-silent", source, len(raws) - kept, len(raws)
        )
    return kept


def phonemize(texts: list[str], espeak_voice: str) -> list[str]:
    phonemizer = EspeakPhonemizer()
    result = []
    for text in texts:
        sentences = phonemizer.phonemize(espeak_voice, text)
        phonemes = " ".join("".join(sentence) for sentence in sentences)
        if not phonemes.strip(" .,!?"):
            msg = f"espeak-ng ({espeak_voice}) returned no phonemes for {text!r}"
            raise RuntimeError(msg)
        result.append(phonemes)
    return result


def source_texts(source: dict, data_dir: Path) -> tuple[list[str], bool]:
    """The source's inputs, and whether they are phonemes rather than text."""
    if "phonemes" in source:
        return [unicodedata.normalize("NFC", p) for p in source["phonemes"]], True
    texts = list(source["texts"])
    include = source.get("include_file")
    if include:
        path = data_dir.parent / include
        if path.is_file():
            texts += [line.strip() for line in path.read_text().splitlines() if line.strip()]
        else:
            log.warning("%s: %s not found, skipping it (run.sh adversarial)", source["name"], path)
    if source["engine"] == "generator":
        return phonemize(texts, source["espeak_voice"]), True
    return texts, False


def synthesize(
    source: dict, inputs: tuple[list[str], bool], cfg: dict, raw_dir: Path, count: int
) -> None:
    texts, as_phonemes = inputs
    data_dir = Path("data")
    gen = cfg["generator"]
    common = {
        "output_dir": str(raw_dir),
        "max_samples": count,
        "length_scales": tuple(cfg["length_scales"]),
        "noise_scales": tuple(cfg["noise_scales"]),
        "noise_scale_ws": tuple(cfg["noise_scale_ws"]),
        "phoneme_input": as_phonemes,
    }
    if source["engine"] == "piper":
        voices = [str(data_dir / "voices" / f"{v}.onnx") for v in source["voices"]]
        generate_samples_onnx(text=texts, model=voices, **common)
    elif source["engine"] == "generator":
        generate_samples(
            text=texts,
            model=str(data_dir / "generator" / gen["file"]),
            batch_size=gen["batch_size"],
            slerp_weights=tuple(gen["slerp_weights"]),
            max_speakers=gen["max_speakers"],
            **common,
        )
    else:
        msg = f"{source['name']}: unknown engine {source['engine']!r}"
        raise ValueError(msg)


def fill(
    source: dict, inputs: tuple[list[str], bool], cfg: dict, out_dir: Path, target: int
) -> None:
    name = source["name"]
    out_dir.mkdir(parents=True, exist_ok=True)
    have = len(list(out_dir.glob(f"{name}-*.wav")))
    attempts = 0
    while have < target:
        attempts += 1
        if attempts > 3:
            msg = f"{name}: stuck at {have}/{target} clips in {out_dir}"
            raise RuntimeError(msg)
        raw_dir = out_dir.parent / ".raw" / out_dir.name / name
        shutil.rmtree(raw_dir, ignore_errors=True)
        raw_dir.mkdir(parents=True)
        log.info("%s -> %s: generating %d (have %d)", name, out_dir.name, target - have, have)
        synthesize(source, inputs, cfg, raw_dir, target - have)
        have += finish(raw_dir, out_dir, name)
        shutil.rmtree(raw_dir, ignore_errors=True)
    log.info("%s -> %s: %d clips", name, out_dir.name, have)


def add_real(real_dir: Path, out_dir: Path, copies: int) -> None:
    """Copy each real recording (real_dir/<speaker>/*.wav) `copies` times, trimmed like the
    synthetic clips; augmentation then makes every copy different."""
    clips = sorted(real_dir.glob("*/*.wav"))
    for clip in clips:
        audio, rate = read_wav(clip)
        if rate != TARGET_RATE:
            audio = soxr.resample(audio, rate, TARGET_RATE)
        audio = trim(audio)
        for copy in range(copies):
            target = out_dir / f"real-{clip.parent.name}-{clip.stem}-{copy}.wav"
            if not target.exists():
                write_wav(target, audio)
    log.info("%d real clips x%d -> %s", len(clips), copies, out_dir)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("config", type=Path)
    parser.add_argument("--preview", action="store_true", help="a few clips per source")
    parser.add_argument("--preview-count", type=int, default=12)
    parser.add_argument("--real-dir", type=Path, help="your recordings, <dir>/<speaker>/*.wav")
    parser.add_argument("--real-copies", type=int, default=20)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger().setLevel(logging.INFO)
    config = yaml.safe_load(args.config.read_text())
    cfg = config["orfeo"]
    # All phonemization happens up front: piper-tts drives the same global espeak-ng
    # instance during synthesis, so asking it afterwards is not reliable.
    inputs = {
        (kind, source["name"]): source_texts(source, Path("data"))
        for kind in ("positive", "negative")
        for source in cfg[kind]
    }

    if args.preview:
        for kind in ("positive", "negative"):
            for source in cfg[kind]:
                out = Path("preview") / f"{kind}-{source['name']}"
                fill(source, inputs[kind, source["name"]], cfg, out, args.preview_count)
        return 0

    model_dir = Path(config["output_dir"]) / config["model_name"]
    splits = {
        "positive_train": ("positive", config["n_samples"]),
        "positive_test": ("positive", config["n_samples_val"]),
        "negative_train": ("negative", config["n_samples"]),
        "negative_test": ("negative", config["n_samples_val"]),
    }
    for split, (kind, total) in splits.items():
        for source in cfg[kind]:
            target = round(total * source["share"])
            fill(source, inputs[kind, source["name"]], cfg, model_dir / split, target)
    if args.real_dir is not None:
        add_real(args.real_dir, model_dir / "positive_train", args.real_copies)
    return 0


if __name__ == "__main__":
    sys.exit(main())
