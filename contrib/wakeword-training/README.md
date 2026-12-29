# Wake word training: "Orfeo"

A recipe you run yourself, once, on a machine with an NVIDIA GPU. It produces
`orfeo.onnx`, an [openWakeWord](https://github.com/dscripka/openWakeWord) classifier for
the word "Orfeo" said by Spanish and English speakers: Spanish "or-FE-o" first, then
anglophone "or-FAY-oh" and Spanish-with-an-English-accent variants.

Orfeo's runtime feeds it the stock openWakeWord features (`melspectrogram.onnx` →
`embedding_model.onnx`) and reads one score per 80 ms. Nothing here is imported by Orfeo,
and nothing here touches Orfeo's venv, `pyproject.toml` or `uv.lock`: the recipe builds its
own Python 3.11 environments under a work directory.

## What it does

1. **Synthesize positives** (`scripts/generate.py`), 50,000 for training and 5,000 for
   validation, from three sources:
   * all 8 Spanish [Piper](https://huggingface.co/rhasspy/piper-voices) voices (9 speakers;
     es_ES, es_MX, es_AR) reading "Orfeo" with different punctuation (40 %);
   * piper-sample-generator's multi-speaker model (904 LibriTTS-R English speakers, blended
     by SLERP) fed the *Spanish* phonemes `oɾfˈeo`: anglophone voices saying it the
     Spanish way (30 %);
   * the same model fed hand-written English phonemes, `ɔːɹfˈeɪoʊ` and variants (30 %).
     The English espeak voice reads the text "Orfeo" as `ˈɔːɹfiː` and drops the final
     vowel, so the text cannot be used directly.
2. **Synthesize adversarial negatives** the same way: Spanish near-misses ("Morfeo",
   "orfeón", "trofeo", "sorteo", "correo", "horario", "Romeo", "qué feo"…), English ones
   ("Orpheus", "Oreo", "rodeo", "or fail"…), about 600 CMUdict words that share most
   phonemes with or-FAY-oh / OR-fee-oh (`scripts/adversarial.py`), and things you say to
   Orfeo *after* the wake word ("abre Firefox", "otra vez", "confirmo"). All lists are in
   `orfeo.yml`.
3. **Augment** every clip with room impulse responses (MIT), background noise (AudioSet,
   plus your own recordings) and openWakeWord's EQ, distortion, pitch and gain, then compute
   features (`train.py --augment_clips`, upstream code).
4. **Train** the small DNN classifier against those clips plus ~2,000 h of general negative
   features (ACAV100M, upstream's set) and ~90 h of Spanish read speech (Multilingual
   LibriSpeech, computed by `scripts/prepare.py`), then export ONNX (`train.py
   --train_model`, upstream code).
5. **Evaluate** (`scripts/evaluate.py`): false accepts per hour on general audio and on
   held-out Spanish speech, false-reject rate on held-out synthetic clips and on your own
   recordings, at several thresholds.

### Why it differs from upstream's notebook

The upstream path (`notebooks/automatic_model_training.ipynb` → `train.py
--generate_clips`) is English-only and no longer runs as written:

* Its generator is one English model and its adversarial words come from CMUdict, so it
  cannot produce Spanish speakers or Spanish near-misses.
* `train.py` imports `generate_samples` from a flat module that piper-sample-generator
  dropped in 3.2.0 (now a package). This recipe generates clips itself and points
  `train.py` at a stub (`shim/`) so the import still succeeds.
* The piper-sample-generator 3.2.0 *wheel* omits the `piper_train` package that the
  generator checkpoint needs, so the recipe uses a checkout of the `v3.2.0` tag on
  `PYTHONPATH`.
* 3.x writes 22.05 kHz audio without silence trimming; openWakeWord's augmentation rejects
  anything that is not 16 kHz. `generate.py` resamples and trims.
* The notebook's AudioSet `.tar` URL is gone (the dataset is parquet now), and its
  `pip install` lines pin `tensorflow-cpu==2.8.1`, which has no wheel for Python ≥ 3.11.
  TFLite export is not needed here (Orfeo runs ONNX), so TensorFlow is left out.

Everything else (augmentation, feature extraction, the model, the auto-training schedule,
checkpoint averaging, ONNX export) is upstream `train.py` at a pinned commit.

## What you need

| | |
|---|---|
| GPU | NVIDIA with ≥ 8 GB VRAM; CUDA 12.8 wheels (torch 2.8), so Blackwell (RTX 50xx) works. A CPU-only run is possible but takes days. |
| RAM | 32 GB is comfortable; the large feature file is memory-mapped, not loaded. |
| Disk | **~60 GB free on an SSD** (NVMe preferred: training streams a 17 GB file). Roughly: venvs 14 GB, ACAV100M features 17.3 GB, corpora 5 GB, decoded background 3 GB, clips 4 GB, feature arrays 5 GB. |
| Network | ~25 GB of downloads (resumable). |
| Time | **Roughly 4–8 hours** end to end on an RTX 5070 Ti-class GPU, of which the download is whatever your line gives. Estimate, not measured: generation ~1 h, Spanish features ~1 h, augmentation and features ~1–2 h, training (50,000 steps + two shorter cycles) ~1–3 h. |
| Tools | `uv`, `git`, `curl`, a C compiler (one dependency builds from source), `pw-record` or `arecord` for recording. |

The work directory defaults to `${XDG_DATA_HOME:-~/.local/share}/orfeo/wakeword-training`.
Put it on a big, fast disk with `export ORFEO_WW_WORK=/path/to/dir` before every command.

## Step by step

```sh
cd contrib/wakeword-training

./run.sh doctor setup      # tools, GPU, disk; then the venvs and checkouts (~14 GB)
./run.sh fetch             # ~25 GB: voices, generator, RIRs, AudioSet, MLS, ACAV100M
./run.sh adversarial       # English near-miss words (seconds)
./run.sh preview           # 12 clips per source into $ORFEO_WW_WORK/preview/
```

**Listen to the preview before going on.** Every folder in `preview/` should sound right:
`positive-*` should be "Orfeo" (Spanish "or-FE-o", or an English "or-FAY-oh"),
`negative-*` should *not*. If a source mispronounces it, edit its `texts` or `phonemes` in
`$ORFEO_WW_WORK/orfeo.yml` (the copy setup made; the recipe never overwrites it), delete
that `preview/` folder and run `preview` again. An STT model is not a good judge here: in
testing, Parakeet transcribed correct Piper clips as "Oseo" because it does not know the
word.

Then record yourselves. Real voices are the only honest test of the false-reject rate,
and a few of them in training help a lot when only nine Spanish TTS speakers exist:

```sh
./record.sh ana 30         # 30 clips into real/eval/ana/; one per Enter
./record.sh juan 30
```

Move about a third of each person's clips from `real/eval/<name>/` to
`real/train/<name>/`. `generate` copies every `real/train` clip into the positive set 20
times (`ORFEO_WW_REAL_COPIES`); augmentation then makes each copy different. Keep the
rest in `real/eval` so evaluation uses recordings the model never saw.

Optionally add audio from where Orfeo will listen (16 kHz or any rate; WAV, FLAC, OGG or
MP3):

* `data/own_background/`: room tone, TV, music, games. Mixed under clips as noise.
* `data/own_negative_audio/`: a few hours of normal household audio with nobody saying
  "Orfeo" (Spanish TV, podcasts, a dinner). Used only for evaluation, as its own FA/h
  column. This is the number that predicts how often it will wake by itself at home.

Then the long part:

```sh
systemctl --user stop orfeod     # frees the ~4.5 GB Parakeet holds; start it again after
./run.sh generate features augment train evaluate
```

Every stage resumes: rerun it after an interruption and finished work is skipped.
`generate` tops up each source to its share; `augment` is skipped once
`output/orfeo/positive_features_train.npy` exists, so after changing clips delete
`output/orfeo/*_features_*.npy` to redo it. `./run.sh all` runs every stage except
`preview` in one go.

If a stage runs out of GPU memory, lower `batch_size` under the generator in
`$ORFEO_WW_WORK/orfeo.yml` and rerun the same command; it picks up where it stopped.

The model lands in `$ORFEO_WW_WORK/output/orfeo.onnx`.

## Evaluating

`run.sh evaluate` prints a table like this (numbers illustrative):

```
     threshold    FA/h general    FA/h spanish   FRR synthetic        FRR real
          0.30            1.24            2.10            1.8%            9.4%
          0.50            0.35            0.62            3.1%           12.5%
          0.70            0.09            0.18            5.9%           18.8%
          ...
lowest-FRR threshold within 0.5 FA/h on every negative set: 0.70
```

* **False accepts per hour (FA/h)**: the classifier is run over a continuous negative
  recording exactly as at runtime (16 embedding frames in, one score per 80 ms). Every
  time the score reaches the threshold counts as one false wake; after a wake, 2 s are
  ignored (`--refractory`) so one utterance counts once. The count is divided by the
  hours of audio. `general` is upstream's ~11.3 h validation set (speech, noise, music);
  `spanish` is ~10 h of MLS Spanish test speech, never used in training; `own` is your
  `data/own_negative_audio`.
* **False-reject rate (FRR)**: each clip is one utterance of "Orfeo", padded with 1 s of
  silence before and 0.5 s after. It is a miss if no window reaches the threshold.
  `synthetic` is the generated validation set (same TTS voices as training, so it is
  optimistic); `real` is your `real/eval` recordings and is the one to believe.

Run it by hand for other sets or thresholds (from the work directory):

```sh
cd "$ORFEO_WW_WORK"
venv-train/bin/python <recipe>/scripts/evaluate.py output/orfeo.onnx \
    --negative general=data/validation_set_features.npy \
    --positive real=real/eval --thresholds 0.4 0.5 0.6 0.7 0.8 --max-fa-per-hour 0.3
```

`scripts/prepare.py dir-features OUT.npy DIR` turns any directory of audio into a
negative set for `--negative`.

### Picking a threshold

The trade-off is between waking by itself and ignoring you. With Orfeo's other defenses
(the transcript must start with the wake word, echo cancellation, auto-off while gaming),
a raw rate of a few false wakes per day is tolerable; missing one in five real attempts is
not. A reasonable rule:

1. Discard thresholds where any negative set, *especially `own`*, exceeds your budget.
   0.5 FA/h is ~12 a day before the transcript check; 0.1 FA/h is ~2 a day.
2. Among the rest, take the lowest real FRR. Aim for ≤ 10 % on `real`.
3. Prefer a round number in the flat part of the curve over a sharp optimum: the table is
   measured on a few hours and a few dozen clips, so neighbouring thresholds are within
   noise of each other.

If no threshold meets both, the fix is data, not the threshold: more real `train` clips,
more `own_background`, or the confusable word from `own` added to the adversarial
`texts`, then `generate` (delete `output/orfeo/negative_*` first) `augment train` again.

## Using it in Orfeo

1. Copy `output/orfeo.onnx` somewhere stable, e.g. next to Orfeo's other models in
   `~/.local/share/orfeo/models/`.
2. Point the model path setting for the wake word at it, and set the wake word threshold
   to the value chosen above. (Configuration for the wake word is being built alongside
   this recipe; use whatever setting names it ends up with.)
3. Try it live for a day before trusting it: count false wakes, and how often it misses.

The file's contract: input `float32 [1, 16, 96]` (16 consecutive embedding frames from
openWakeWord's `embedding_model.onnx`; the batch dimension is fixed at 1), output
`float32 [1, 1]`, a sigmoid score in 0–1. Input and output names are generated by the
exporter (e.g. `onnx::Flatten_0`), so read them from the session instead of hard-coding
them.

## Files

| File | Runs in | Does |
|---|---|---|
| `run.sh` | shell | the stages above; all pins (commits, tags, URLs) are at its top |
| `orfeo.yml` | — | `train.py` config plus the `orfeo:` block (voices, texts, phonemes, shares, corpora) |
| `requirements-{gen,train}.in` | — | direct dependencies, with the reason for each pin |
| `requirements-{gen,train}.txt` | — | hashed lock files: `uv pip compile requirements-X.in --no-config --python-version 3.11 --python-platform x86_64-manylinux_2_28 --torch-backend cu128 --generate-hashes -o requirements-X.txt` |
| `scripts/generate.py` | gen venv | positive and adversarial clips, resampled and trimmed |
| `scripts/adversarial.py` | train venv | English near-miss words from CMUdict |
| `scripts/prepare.py` | train venv | AudioSet → WAV, MLS/any audio → feature arrays |
| `scripts/evaluate.py` | train venv | FA/h and FRR per threshold |
| `shim/generate_samples.py` | train venv | stub for `train.py`'s start-up import |
| `record.sh` | shell | record real clips |

Two venvs, because piper-sample-generator 3.2.0 needs NumPy 2 and openWakeWord's training
stack (speechbrain 0.5, acoustics, pyarrow < 20) stays on NumPy 1.

## What was verified, and what was not

Checked while writing this (2026-11, RTX 5070 Ti, driver 620):

* Both lock files install on Python 3.11 with `uv`; torch 2.8.0+cu128 sees the GPU
  (compute capability 12.0) and onnxruntime-gpu 1.26 runs openWakeWord's feature models on
  `CUDAExecutionProvider`.
* `train.py` and every openWakeWord training import load. Smoke runs on a few dozen clips:
  `generate.py --preview` for every source (16 kHz mono PCM, 0.3–2 s, trimmed),
  `train.py --augment_clips` (RIRs, background, features), the same `torch.onnx.export`
  call as `train.py` on a dummy model, `prepare.py dir-features`, `evaluate.py`,
  `adversarial.py` (626 words).
* Problems those runs found and the recipe works around: the missing `onnx` package
  (export would have failed at the very end of training), `pkg_resources` gone from
  current setuptools (pronouncing), pyarrow ≥ 20 needing NumPy 2, Spanish `¡` `¿` leaving
  piper-tts's espeak-ng returning empty phonemes for later texts in the same process, and
  `augmentation_rounds > 1` being silently truncated by `train.py`.

**Not verified:**

* A full run: `fetch` of the large files, `features` on MLS, and `train.py
  --train_model` were never executed. The time and disk figures are estimates.
* The parquet audio encodings of AudioSet and MLS on Hugging Face (decoded with
  libsndfile; `prepare.py` stops if more than half the rows fail).
* That the model reaches a usable FA/h and FRR. Upstream's own guidance is that its
  defaults (FA/h ≤ 0.2 target, recall ≥ 0.5) "seem to produce models with reasonable
  performance" for English phrases. A three-syllable single word is harder than "hey
  jarvis", and only 9 Spanish TTS speakers exist; real recordings in training are the main
  hedge.
* How each generated pronunciation sounds to a human. Listen to `preview/`.
* The batch-size and per-class mix (`batch_n_per_class`, including our `mls_es: 512`) are
  upstream defaults plus a guess, not tuned.
* `record.sh` was not run (it uses the microphone).

Licenses are the datasets' and voices' own (MLS and LibriTTS-R CC BY 4.0, AudioSet clips
from YouTube, each Piper voice has a `MODEL_CARD`). Treat the resulting model as for
personal use unless you have checked them.
