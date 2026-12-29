#!/usr/bin/env bash
# Train the "Orfeo" wake word: an openWakeWord classifier, exported as orfeo.onnx.
#
#   ./run.sh STAGE...      e.g.  ./run.sh doctor setup fetch preview
#                                ./run.sh all
#
# Stages, in order (each one is safe to rerun; finished work is skipped):
#   doctor       check tools, GPU and free disk
#   setup        two isolated venvs (Python 3.11, uv) + pinned upstream checkouts
#   fetch        voices, generator, feature models and corpora (~25 GB download)
#   adversarial  English near-miss words from CMUdict -> data/adversarial_en.txt
#   preview      a dozen clips per source into preview/: LISTEN before generating
#   generate     positive and adversarial clips (+ your real/train recordings)
#   features     Spanish speech features from MLS (train negatives + eval set)
#   augment      train.py --augment_clips: noise, reverb, EQ -> feature arrays
#   train        train.py --train_model -> output/orfeo.onnx
#   evaluate     false accepts per hour and false rejects per threshold
#   all          every stage above except preview
#
# Nothing here touches Orfeo's own venv or pyproject: everything lives under $WORK.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${ORFEO_WW_WORK:-${XDG_DATA_HOME:-$HOME/.local/share}/orfeo/wakeword-training}"
PYTHON_VERSION="3.11"
TORCH_BACKEND="${ORFEO_WW_TORCH_BACKEND:-cu128}"
REAL_COPIES="${ORFEO_WW_REAL_COPIES:-20}"

OWW_REPO="https://github.com/dscripka/openWakeWord"
OWW_REV="368c03716d1e92591906a84949bc477f3a834455" # main, 2025-12-30
OWW_MODELS="https://github.com/dscripka/openWakeWord/releases/download/v0.5.1"
PSG_REPO="https://github.com/rhasspy/piper-sample-generator"
PSG_REV="v3.2.0"
PSG_GENERATOR="https://github.com/rhasspy/piper-sample-generator/releases/download/v2.0.0/en_US-libritts_r-medium.pt"
HF="https://huggingface.co"
OWW_FEATURES="$HF/datasets/davidscripka/openwakeword_features/resolve/main"
MLS="$HF/datasets/facebook/multilingual_librispeech/resolve/main/spanish"
AUDIOSET="$HF/datasets/agkphysics/AudioSet/resolve/main/data/bal_train"
RIRS_API="$HF/api/datasets/davidscripka/MIT_environmental_impulse_responses/tree/main/16khz"
RIRS="$HF/datasets/davidscripka/MIT_environmental_impulse_responses/resolve/main"

GEN_PY="$WORK/venv-gen/bin/python"
TRAIN_PY="$WORK/venv-train/bin/python"

# Inside Orfeo's checkout mise activates Orfeo's venv and forbids uv from downloading
# interpreters; this recipe needs its own Python 3.11.
unset VIRTUAL_ENV
export UV_PYTHON_DOWNLOADS=automatic
# Fragmented reserved memory made the generator run out of VRAM on a 16 GB card.
export PYTORCH_CUDA_ALLOC_CONF="${PYTORCH_CUDA_ALLOC_CONF:-expandable_segments:True}"

log() { printf '\n== %s\n' "$*"; }
die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

# Download to a .part file with resume, then move into place; skip finished files.
dl() {
  local url="$1" dest="$2"
  [ -s "$dest" ] && return 0
  mkdir -p "$(dirname "$dest")"
  curl -fL --progress-bar --retry 5 --retry-delay 5 -C - -o "$dest.part" "$url"
  mv "$dest.part" "$dest"
}

# Print a value from orfeo.yml by key path; a list prints one item per line.
cfg() {
  "$TRAIN_PY" -c 'import sys, yaml
value = yaml.safe_load(open(sys.argv[1]))
for key in sys.argv[2:]:
    value = value[key]
print(*(value if isinstance(value, list) else [value]), sep="\n")' "$WORK/orfeo.yml" "$@"
}

stage_doctor() {
  log "doctor"
  local missing=0
  for tool in uv curl git; do
    command -v "$tool" >/dev/null || {
      echo "missing: $tool"
      missing=1
    }
  done
  [ "$missing" = 0 ] || die "install the missing tools first"
  if command -v nvidia-smi >/dev/null; then
    nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
  else
    echo "no nvidia-smi: training will fall back to the CPU (expect days, not hours)"
  fi
  mkdir -p "$WORK"
  echo "work directory: $WORK"
  df -h "$WORK" | tail -1
  local free_gb
  free_gb=$(df -BG --output=avail "$WORK" | tail -1 | tr -dc '0-9')
  [ "$free_gb" -ge 60 ] || echo "warning: ${free_gb} GB free; plan for ~60 GB"
  if [ -x "$TRAIN_PY" ]; then
    "$TRAIN_PY" -c 'import torch, onnxruntime as ort
print("torch", torch.__version__, "cuda:", torch.cuda.is_available(),
      torch.cuda.get_device_capability() if torch.cuda.is_available() else "")
print("onnxruntime providers:", ort.get_available_providers())'
  fi
}

stage_setup() {
  log "setup: venvs and pinned checkouts in $WORK"
  mkdir -p "$WORK/src"
  if [ ! -d "$WORK/src/openWakeWord/.git" ]; then
    git clone --filter=blob:none "$OWW_REPO" "$WORK/src/openWakeWord"
  fi
  git -C "$WORK/src/openWakeWord" checkout --quiet "$OWW_REV"
  if [ ! -d "$WORK/src/piper-sample-generator/.git" ]; then
    git clone --filter=blob:none "$PSG_REPO" "$WORK/src/piper-sample-generator"
  fi
  git -C "$WORK/src/piper-sample-generator" checkout --quiet "$PSG_REV"

  for env in gen train; do
    [ -x "$WORK/venv-$env/bin/python" ] ||
      uv venv --no-config --no-project --python "$PYTHON_VERSION" "$WORK/venv-$env"
    uv pip sync --no-config --python "$WORK/venv-$env/bin/python" \
      --torch-backend "$TORCH_BACKEND" "$here/requirements-$env.txt"
  done
  uv pip install --no-config --python "$TRAIN_PY" --no-deps -e "$WORK/src/openWakeWord"

  local models="$WORK/src/openWakeWord/openwakeword/resources/models"
  dl "$OWW_MODELS/melspectrogram.onnx" "$models/melspectrogram.onnx"
  dl "$OWW_MODELS/embedding_model.onnx" "$models/embedding_model.onnx"

  rm -rf "$WORK/shim" && cp -r "$here/shim" "$WORK/shim"
  if [ ! -f "$WORK/orfeo.yml" ]; then
    cp "$here/orfeo.yml" "$WORK/orfeo.yml"
  elif ! cmp -s "$here/orfeo.yml" "$WORK/orfeo.yml"; then
    echo "note: $WORK/orfeo.yml differs from the recipe's; keeping yours"
  fi
  mkdir -p "$WORK/data/own_background" "$WORK/data/own_negative_audio" "$WORK/real/train" \
    "$WORK/real/eval"
}

stage_fetch() {
  log "fetch: Piper voices"
  local rev voice lang region name quality
  rev=$(cfg orfeo piper_voices_revision)
  while read -r voice; do
    IFS=- read -r region name quality <<<"$voice"
    lang="${region%%_*}"
    for ext in onnx onnx.json; do
      dl "$HF/rhasspy/piper-voices/resolve/$rev/$lang/$region/$name/$quality/$voice.$ext" \
        "$WORK/data/voices/$voice.$ext"
    done
  done < <(cfg orfeo spanish_voices)

  log "fetch: multi-speaker generator"
  dl "$PSG_GENERATOR" "$WORK/data/generator/en_US-libritts_r-medium.pt"
  cp "$WORK/src/piper-sample-generator/models/en_US-libritts_r-medium.pt.json" \
    "$WORK/data/generator/en_US-libritts_r-medium.pt.json"

  log "fetch: MIT room impulse responses"
  while read -r path; do
    dl "$RIRS/$path" "$WORK/data/mit_rirs/$(basename "$path")"
  done < <(curl -fsSL "$RIRS_API" | "$TRAIN_PY" -c 'import json, sys
for f in json.load(sys.stdin):
    if f["path"].endswith(".wav"): print(f["path"])')

  log "fetch: AudioSet background"
  local shard shards=()
  while read -r shard; do
    shard=$(printf '%02d' "$shard")
    dl "$AUDIOSET/$shard.parquet" "$WORK/data/audioset/$shard.parquet"
    shards+=("$WORK/data/audioset/$shard.parquet")
  done < <(cfg orfeo audioset_shards)
  if [ ! -f "$WORK/data/audioset_16k/.done" ]; then
    "$TRAIN_PY" "$here/scripts/prepare.py" audioset-wav "$WORK/data/audioset_16k" "${shards[@]}"
    touch "$WORK/data/audioset_16k/.done"
  fi

  log "fetch: Multilingual LibriSpeech, Spanish"
  while read -r shard; do
    shard=$(printf '%05d' "$shard")
    dl "$MLS/train-$shard-of-00030.parquet" "$WORK/data/mls_es/train-$shard.parquet"
  done < <(cfg orfeo mls_spanish train_shards)
  dl "$MLS/test-00000-of-00001.parquet" "$WORK/data/mls_es/test.parquet"

  log "fetch: openWakeWord negative features (17 GB) and validation set"
  dl "$OWW_FEATURES/validation_set_features.npy" "$WORK/data/validation_set_features.npy"
  dl "$OWW_FEATURES/openwakeword_features_ACAV100M_2000_hrs_16bit.npy" \
    "$WORK/data/openwakeword_features_ACAV100M_2000_hrs_16bit.npy"
}

stage_adversarial() {
  log "adversarial: English near-miss words"
  (cd "$WORK" && "$TRAIN_PY" "$here/scripts/adversarial.py" data/adversarial_en.txt)
}

run_gen() {
  (cd "$WORK" && PYTHONPATH="$WORK/src/piper-sample-generator" \
    "$GEN_PY" "$here/scripts/generate.py" orfeo.yml "$@")
}

stage_preview() {
  log "preview: listen to $WORK/preview/* before 'generate'"
  run_gen --preview
}

stage_generate() {
  log "generate: synthetic clips, and real/train recordings x$REAL_COPIES"
  run_gen --real-dir real/train --real-copies "$REAL_COPIES"
}

stage_features() {
  log "features: Spanish speech"
  local stride exclude
  stride=$(cfg orfeo mls_spanish window_stride)
  exclude=$(cfg orfeo mls_spanish exclude_regex)
  [ -s "$WORK/data/mls_es_features.npy" ] ||
    "$TRAIN_PY" "$here/scripts/prepare.py" mls-features "$WORK/data/mls_es_features.npy" \
      "$WORK"/data/mls_es/train-*.parquet --windows --stride "$stride" --exclude "$exclude"
  [ -s "$WORK/data/mls_es_test_features.npy" ] ||
    "$TRAIN_PY" "$here/scripts/prepare.py" mls-features "$WORK/data/mls_es_test_features.npy" \
      "$WORK/data/mls_es/test.parquet" --exclude "$exclude"
}

train_py() {
  (cd "$WORK" && "$TRAIN_PY" "$WORK/src/openWakeWord/openwakeword/train.py" \
    --training_config orfeo.yml "$@")
}

stage_augment() {
  log "augment: noise, reverb and features for every clip"
  train_py --augment_clips
}

stage_train() {
  log "train"
  # Upstream declares --convert_to_tflite with default="False", a truthy string, so
  # train.py always converts to TFLite after writing the ONNX model, and fails without
  # onnx_tf/TensorFlow (left out: Orfeo runs ONNX). A fresh orfeo.onnx with only that
  # failure after it is a finished training run.
  local stamp="$WORK/output/.train-started" log_file="$WORK/output/train.log"
  mkdir -p "$WORK/output"
  touch "$stamp"
  local status=0
  train_py --train_model 2>&1 | tee "$log_file" || status=$?
  if [ "$status" -ne 0 ]; then
    if [ "$WORK/output/orfeo.onnx" -nt "$stamp" ] && grep -q "No module named 'onnx_tf'" "$log_file"; then
      log "train: orfeo.onnx written; skipped upstream's TFLite conversion (not needed)"
    else
      die "train failed; see $log_file"
    fi
  fi
  ls -l "$WORK/output/orfeo.onnx"
}

stage_evaluate() {
  log "evaluate"
  local args=(
    --negative "general=data/validation_set_features.npy"
    --negative "spanish=data/mls_es_test_features.npy"
    --positive "synthetic=output/orfeo/positive_test"
  )
  local own="$WORK/data/own_negative_audio"
  if [ -d "$own" ] && [ -n "$(ls -A "$own")" ]; then
    [ -s "$WORK/data/own_negative_features.npy" ] ||
      "$TRAIN_PY" "$here/scripts/prepare.py" dir-features \
        "$WORK/data/own_negative_features.npy" "$own"
    args+=(--negative "own=data/own_negative_features.npy")
  fi
  if compgen -G "$WORK/real/eval/*/*.wav" >/dev/null; then
    args+=(--positive "real=real/eval")
  fi
  (cd "$WORK" && "$TRAIN_PY" "$here/scripts/evaluate.py" output/orfeo.onnx "${args[@]}")
}

[ $# -gt 0 ] || {
  sed -n '2,21p' "$0"
  exit 1
}
[ "$*" = all ] && set -- doctor setup fetch adversarial generate features augment train evaluate
for stage in "$@"; do
  case "$stage" in
  doctor | setup | fetch | adversarial | preview | generate | features | augment | train | evaluate)
    "stage_$stage"
    ;;
  *) die "unknown stage: $stage (see the top of $0)" ;;
  esac
done
