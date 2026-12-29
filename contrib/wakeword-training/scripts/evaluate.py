"""Measure false accepts per hour and false rejects of a trained wake word model.

Runs in the *train* venv, from the work directory. Scores the classifier exactly as an
openWakeWord-style runtime does: 16 consecutive embedding frames (80 ms each) in, one
score out, every 80 ms.

    python evaluate.py output/orfeo.onnx \
        --negative general=data/validation_set_features.npy \
        --negative spanish=data/mls_es_test_features.npy \
        --positive synthetic=output/orfeo/positive_test \
        --positive real=real/eval

A negative set is a continuous (frames, 96) feature array (prepare.py writes them); a
false accept is a score crossing the threshold, after which detections are ignored for
--refractory seconds (one utterance fires once). A positive set is a directory of WAV
clips, one utterance each; a clip is a hit if any window reaches the threshold.
"""

import argparse
import logging
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
import soundfile
import soxr
from openwakeword.utils import AudioFeatures

FRAME_S = 0.08
RATE = 16000
PAD_BEFORE_S = 1.0
PAD_AFTER_S = 0.5

log = logging.getLogger("evaluate")


class Scorer:
    def __init__(self, model: Path) -> None:
        self.session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
        self.input = self.session.get_inputs()[0]
        self.window = int(self.input.shape[1])

    def scores(self, frames: np.ndarray) -> np.ndarray:
        """One score per window position over a continuous (frames, 96) array."""
        n = len(frames) - self.window + 1
        out = np.zeros(max(n, 0), dtype=np.float32)
        frames = frames.astype(np.float32)
        # The exported graph has a fixed batch of 1.
        for i in range(n):
            x = frames[None, i : i + self.window]
            out[i] = self.session.run(None, {self.input.name: x})[0].ravel()[0]
        return out


def count_activations(scores: np.ndarray, threshold: float, refractory: int) -> int:
    count = 0
    ready_at = 0
    for i in np.flatnonzero(scores >= threshold):
        if i >= ready_at:
            count += 1
            ready_at = i + refractory
    return count


def clip_max_scores(scorer: Scorer, features: AudioFeatures, clip_dir: Path) -> np.ndarray:
    paths = sorted(clip_dir.rglob("*.wav"))
    if not paths:
        msg = f"no .wav clips under {clip_dir}"
        raise FileNotFoundError(msg)
    maxima = []
    for path in paths:
        audio, rate = soundfile.read(path, dtype="float32")
        if audio.ndim == 2:
            audio = audio.mean(axis=1)
        if rate != RATE:
            audio = soxr.resample(audio, rate, RATE)
        padded = np.concatenate(
            [np.zeros(int(PAD_BEFORE_S * RATE)), audio, np.zeros(int(PAD_AFTER_S * RATE))]
        )
        pcm = (np.clip(padded, -1, 1) * 32767).astype(np.int16)
        emb = features._get_embeddings(pcm)  # openWakeWord's own (private) helper
        maxima.append(float(scorer.scores(np.atleast_2d(emb)).max(initial=0.0)))
    return np.array(maxima)


def parse_named(values: list[str]) -> dict[str, Path]:
    named = {}
    for value in values:
        name, sep, path = value.partition("=")
        if not sep:
            msg = f"expected NAME=PATH, got {value!r}"
            raise SystemExit(msg)
        named[name] = Path(path)
    return named


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model", type=Path)
    parser.add_argument("--negative", action="append", default=[], metavar="NAME=FEATURES.npy")
    parser.add_argument("--positive", action="append", default=[], metavar="NAME=CLIP_DIR")
    parser.add_argument(
        "--thresholds", type=float, nargs="+", default=[0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
    )
    parser.add_argument("--refractory", type=float, default=2.0, help="seconds")
    parser.add_argument(
        "--max-fa-per-hour", type=float, default=0.5, help="budget for the suggestion"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")

    scorer = Scorer(args.model)
    refractory = round(args.refractory / FRAME_S)
    negatives = parse_named(args.negative)
    positives = parse_named(args.positive)

    fa: dict[str, list[float]] = {}
    for name, path in negatives.items():
        frames = np.load(path, mmap_mode="r")
        if frames.ndim != 2:
            msg = f"{path}: expected continuous (frames, 96) features, got {frames.shape}"
            raise SystemExit(msg)
        hours = len(frames) * FRAME_S / 3600
        log.info("scoring %s (%.1f h)", name, hours)
        scores = scorer.scores(np.asarray(frames))
        fa[name] = [count_activations(scores, t, refractory) / hours for t in args.thresholds]

    fr: dict[str, list[float]] = {}
    if positives:
        features = AudioFeatures(device="cpu", ncpu=4)
        for name, path in positives.items():
            log.info("scoring %s", name)
            maxima = clip_max_scores(scorer, features, path)
            fr[name] = [float(np.mean(maxima < t)) for t in args.thresholds]

    header = ["threshold"] + [f"FA/h {n}" for n in fa] + [f"FRR {n}" for n in fr]
    lines = ["  ".join(f"{h:>14}" for h in header)]
    for i, t in enumerate(args.thresholds):
        row = [f"{t:.2f}"] + [f"{v[i]:.2f}" for v in fa.values()]
        row += [f"{v[i]:.1%}" for v in fr.values()]
        lines.append("  ".join(f"{c:>14}" for c in row))
    sys.stdout.write("\n".join(lines) + "\n")

    within = [
        i
        for i in range(len(args.thresholds))
        if all(v[i] <= args.max_fa_per_hour for v in fa.values())
    ]
    if fa and within:
        # Fewest misses first; on a tie, the stricter threshold.
        best = min(within, key=lambda i: (max((v[i] for v in fr.values()), default=0.0), -i))
        sys.stdout.write(
            f"\nlowest-FRR threshold within {args.max_fa_per_hour} FA/h on every negative set: "
            f"{args.thresholds[best]:.2f}\n"
        )
    elif fa:
        sys.stdout.write(
            f"\nno threshold keeps every negative set under {args.max_fa_per_hour} FA/h\n"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
