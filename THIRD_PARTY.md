# Third-party software, models and data

Orfeo's own code is under the [MIT licence](LICENSE). The repository contains no model
weights and no third-party libraries: `uv sync` and `orfeo models pull` download them, each
under its own licence. This is a summary, not legal advice; the upstream terms prevail.

## Libraries

Most dependencies are under MIT, BSD, Apache-2.0, MPL-2.0 or PSF terms; `uv.lock` lists them
all. These need attention:

| Package | Licence | Installed by |
|---|---|---|
| `phonemizer` | GPL-3.0-or-later | the `kokoro` extra |
| `espeakng-loader` (contains espeak-ng) | MIT loader, GPL-3.0-or-later library | the `kokoro` extra |
| `nvidia-*` (CUDA, cuDNN) | NVIDIA proprietary | the `cuda` extra |
| PyGObject, pycairo | LGPL-2.1-or-later; LGPL-2.1 or MPL-1.1 | the `app` and `gui` extras |

The `kokoro` extra loads GPL code into Orfeo's process. If you distribute Orfeo bundled with
it, the bundle as a whole must follow the GPL-3.0. Check NVIDIA's terms before
redistributing its libraries, above all together with GPL code.

## Models

Downloaded by a plain `orfeo models pull`:

| Model | Licence | Source |
|---|---|---|
| Parakeet TDT 0.6B v3, by NVIDIA | CC BY 4.0 | [nvidia/parakeet-tdt-0.6b-v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3), as converted to ONNX in [istupakov/parakeet-tdt-0.6b-v3-onnx](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx) |
| Silero VAD | MIT | [istupakov/silero-vad-onnx](https://huggingface.co/istupakov/silero-vad-onnx) |
| Kokoro-82M, with its voices | Apache-2.0 | [onnx-community/Kokoro-82M-v1.0-ONNX](https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX) |

Downloaded only when you name them:

| Model | Licence | Source |
|---|---|---|
| Phonon 40M, Spanish | **CC BY-NC 4.0**, gated | [gradium/phonon-40m-es](https://huggingface.co/gradium/phonon-40m-es) |
| Phonon voices | Apache-2.0 | [gradium/phonon-voices](https://huggingface.co/gradium/phonon-voices) |
| "hey jarvis" wake word | **CC BY-NC-SA 4.0** | [openWakeWord](https://github.com/dscripka/openWakeWord) |
| openWakeWord feature models | Upstream says both Apache-2.0 (the embedding model) and CC BY-NC-SA 4.0 (all included models) | [openWakeWord](https://github.com/dscripka/openWakeWord) |

A wake word trained with `contrib/wakeword-training` uses openWakeWord's precomputed
features, published under CC BY-NC-SA 4.0, among other data sets. Check their terms before
you share the model or use it commercially.

The language models are your choice, and so are their licences.

## Data services

The plugins in `contrib/plugins` are off until you enable them. Answers name their source.

| Service | Terms | Plugin |
|---|---|---|
| [Open-Meteo](https://open-meteo.com/) | CC BY 4.0 data; the free API is for non-commercial use | weather |
| [Nominatim](https://nominatim.openstreetmap.org/), © OpenStreetMap contributors | ODbL data, and its usage policy | weather |
| [wttr.in](https://wttr.in/) | its own | weather |
| TRM, Superintendencia Financiera de Colombia (datos.gov.co) | CC BY-SA 4.0 | currency |
| [Frankfurter](https://frankfurter.dev/) (ECB rates), currency-api | their own | currency |
| [Twelve Data](https://twelvedata.com/) | its own, under your key | stocks |
