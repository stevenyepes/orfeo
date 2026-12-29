"""Turn downloaded corpora into what training and evaluation read.

Runs in the *train* venv, from the work directory.

    python prepare.py audioset-wav  OUT_DIR  SHARD.parquet...
        AudioSet clips -> 16 kHz mono WAVs (background noise for augmentation)
    python prepare.py mls-features  OUT.npy  SHARD.parquet... --windows --stride 8
        Spanish speech -> (n, 16, 96) float16 windows, the layout of upstream's ACAV100M file
    python prepare.py mls-features  OUT.npy  SHARD.parquet...
        Spanish speech -> continuous (frames, 96) float32, for evaluate.py
    python prepare.py dir-features  OUT.npy  AUDIO_DIR
        any WAV/FLAC/OGG/MP3 under a directory -> continuous (frames, 96) float32
"""

import argparse
import io
import logging
import re
import sys
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import soundfile
import soxr
from openwakeword.utils import AudioFeatures

RATE = 16000
WINDOW = 16  # embedding frames per classifier input (16 x 80 ms = 1.28 s)
CHUNK_S = 60  # long files are embedded a minute at a time
AUDIO_SUFFIXES = {".wav", ".flac", ".ogg", ".opus", ".mp3"}

log = logging.getLogger("prepare")


def to_16k_mono(audio: np.ndarray, rate: int) -> np.ndarray:
    if audio.ndim == 2:
        audio = audio.mean(axis=1)
    if rate != RATE:
        audio = soxr.resample(audio, rate, RATE)
    return audio.astype(np.float32)


def to_pcm16(audio: np.ndarray) -> np.ndarray:
    return (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)


def parquet_rows(
    paths: list[Path], exclude: re.Pattern[str] | None
) -> Iterator[tuple[str, np.ndarray]]:
    """(name, 16 kHz float audio) for every decodable row of the given parquet shards."""
    failed = total = skipped = 0
    for path in paths:
        table = pq.ParquetFile(path)
        for batch in table.iter_batches(batch_size=64):
            for row in batch.to_pylist():
                total += 1
                text = row.get("transcript") or ""
                if exclude is not None and exclude.search(text):
                    skipped += 1
                    continue
                audio_field = row["audio"]
                name = Path(audio_field.get("path") or f"{path.stem}-{total}").stem
                try:
                    audio, rate = soundfile.read(io.BytesIO(audio_field["bytes"]), dtype="float32")
                except (soundfile.LibsndfileError, RuntimeError, TypeError) as error:
                    failed += 1
                    log.debug("%s: %s", name, error)
                    continue
                yield name, to_16k_mono(audio, rate)
    log.info("rows: %d, excluded by transcript: %d, undecodable: %d", total, skipped, failed)
    if total and failed > total // 2:
        msg = f"could not decode {failed}/{total} rows; check the parquet audio format"
        raise RuntimeError(msg)


def embed(features: AudioFeatures, audio: np.ndarray) -> np.ndarray:
    pcm = to_pcm16(audio)
    parts = []
    step = CHUNK_S * RATE
    for start in range(0, len(pcm), step):
        piece = pcm[start : start + step]
        if len(piece) < RATE:  # under ~1 s yields no full embedding window
            continue
        emb = features._get_embeddings(piece)  # openWakeWord's own (private) helper
        parts.append(np.atleast_2d(emb))
    return np.concatenate(parts) if parts else np.empty((0, 96), np.float32)


def audioset_wav(out_dir: Path, shards: list[Path]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    count = 0
    for name, audio in parquet_rows(shards, exclude=None):
        soundfile.write(out_dir / f"{name}.wav", to_pcm16(audio), RATE, subtype="PCM_16")
        count += 1
    log.info("wrote %d clips to %s", count, out_dir)


def save_features(out: Path, chunks: list[np.ndarray], *, windows: bool, stride: int) -> None:
    frames = np.concatenate(chunks)
    hours = len(frames) * 0.08 / 3600
    if windows:
        starts = range(0, len(frames) - WINDOW + 1, stride)
        data = np.stack([frames[s : s + WINDOW] for s in starts]).astype(np.float16)
    else:
        data = frames.astype(np.float32)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.save(out, data)
    log.info("%s: %.1f h of audio -> array %s", out, hours, data.shape)


def collect(rows: Iterator[tuple[str, np.ndarray]], features: AudioFeatures) -> list[np.ndarray]:
    chunks = []
    for i, (_, audio) in enumerate(rows, start=1):
        emb = embed(features, audio)
        if len(emb):
            chunks.append(emb)
        if i % 1000 == 0:
            log.info("%d files embedded", i)
    if not chunks:
        msg = "no audio could be embedded"
        raise RuntimeError(msg)
    return chunks


def audio_files(root: Path) -> Iterator[tuple[str, np.ndarray]]:
    for path in sorted(p for p in root.rglob("*") if p.suffix.lower() in AUDIO_SUFFIXES):
        audio, rate = soundfile.read(path, dtype="float32")
        yield path.stem, to_16k_mono(audio, rate)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_bg = sub.add_parser("audioset-wav")
    p_bg.add_argument("out", type=Path)
    p_bg.add_argument("shards", type=Path, nargs="+")
    p_mls = sub.add_parser("mls-features")
    p_mls.add_argument("out", type=Path)
    p_mls.add_argument("shards", type=Path, nargs="+")
    p_mls.add_argument("--windows", action="store_true")
    p_mls.add_argument("--stride", type=int, default=8)
    p_mls.add_argument("--exclude", default="orfe")
    p_dir = sub.add_parser("dir-features")
    p_dir.add_argument("out", type=Path)
    p_dir.add_argument("root", type=Path)
    for p in (p_mls, p_dir):
        p.add_argument("--device", choices=["cpu", "gpu"], default="cpu")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    if args.command == "audioset-wav":
        audioset_wav(args.out, args.shards)
        return 0
    features = AudioFeatures(device=args.device, ncpu=4)
    if args.command == "mls-features":
        exclude = re.compile(args.exclude, re.IGNORECASE) if args.exclude else None
        chunks = collect(parquet_rows(args.shards, exclude), features)
        save_features(args.out, chunks, windows=args.windows, stride=args.stride)
    else:
        chunks = collect(audio_files(args.root), features)
        save_features(args.out, chunks, windows=False, stride=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
