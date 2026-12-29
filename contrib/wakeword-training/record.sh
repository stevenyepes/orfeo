#!/usr/bin/env bash
# Record real "Orfeo" clips from the default microphone, one utterance per clip.
#
#   ./record.sh SPEAKER [COUNT] [SECONDS]
#
# Clips land in $WORK/real/eval/SPEAKER/ as 16 kHz mono 16-bit WAV (what openWakeWord
# reads). Move some to $WORK/real/train/SPEAKER/ if you want them mixed into training;
# keep the rest in eval so the false-reject rate is measured on voices the model never
# heard. Vary it: distance, volume, speed, Spanish and English stress, tired and awake.
set -euo pipefail

speaker="${1:?usage: record.sh SPEAKER [COUNT] [SECONDS]}"
count="${2:-20}"
seconds="${3:-2}"
work="${ORFEO_WW_WORK:-${XDG_DATA_HOME:-$HOME/.local/share}/orfeo/wakeword-training}"
out="$work/real/eval/$speaker"
mkdir -p "$out"

record() {
  if command -v pw-record >/dev/null; then
    timeout --signal=INT "$seconds" pw-record --rate 16000 --channels 1 --format s16 "$1" || true
  elif command -v arecord >/dev/null; then
    arecord -q -f S16_LE -r 16000 -c 1 -d "$seconds" "$1"
  else
    echo "need pw-record (PipeWire) or arecord (alsa-utils)" >&2
    exit 1
  fi
}

echo "Recording $count clips of ${seconds}s into $out"
for i in $(seq 1 "$count"); do
  file="$out/$(date +%Y%m%d-%H%M%S)-$i.wav"
  read -r -p "[$i/$count] Enter, then say \"Orfeo\" once... "
  record "$file"
  echo "  saved $(basename "$file")"
done
echo "Listen back before using them: for f in \"$out\"/*.wav; do pw-play \"\$f\"; done"
