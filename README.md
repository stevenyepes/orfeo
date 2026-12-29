# Orfeo

Voice control for Linux that runs on your own machine. Hold a key and speak, in Spanish,
English or both at once, to control windows, apps, music and the system, dictate into any
app, or ask a question.

> Orfeo is Spanish for Orpheus, whose voice moved beasts, trees and stones.

| Say | Or | And Orfeo |
|---|---|---|
| "abre firefox" | "open firefox" | opens it, or goes to its window |
| "mueve esto al workspace 3" | "move this to workspace 3" | moves the focused window |
| "recuérdame llamar a Ana mañana a las 9" | "remind me to call Ana tomorrow at 9" | keeps a to-do that rings |
| "¿qué puedo decir?" | "what can I say?" | shows examples |

- **Local by default.** Speech recognition, voices and language models run on your
  hardware. Nothing goes to a cloud model until you allow it, for each kind of data.
- **Works without a language model.** Fixed phrases cover the everyday commands. Add a
  local model for your own wording, questions, rewriting and requests of several steps.
- **Careful with what it runs.** Every action declares its risk, and the ones that cannot
  be undone wait for you to say "confirm".
- **Extensible.** Intents are YAML files. Plugins add weather, currency, stocks, mail and
  any MCP server you review.

## Requirements

- **Hyprland 0.57 or newer** with a Lua config. Other compositors are not supported.
- PipeWire, and about 6 GB of disk for an NVIDIA install (less on the CPU).
- An NVIDIA GPU with a CUDA 13 driver, or just the CPU.

Orfeo is young and developed on one kind of machine: Arch-based, with an NVIDIA GPU. Reports
from other setups help.

## Install

**[Getting started](docs/getting-started.md)** goes from nothing to your first voice command,
and covers the optional parts, privacy and troubleshooting. In short:

```bash
git clone https://github.com/stevenyepes/orfeo && cd orfeo
mise trust && mise install
mise exec -- uv sync --no-dev --extra cuda     # or --extra cpu
.venv/bin/orfeo match "open firefox"           # shows what it would do; runs nothing
```

## Documentation

- [Getting started](docs/getting-started.md): install, configure, first commands.
- [Status](docs/status.md): what is built, and what is not.
- [Design](docs/design.md): the pipeline, every setting, the socket protocol.
- [Architecture](docs/architecture.md): code layers, and where new code goes.
- [Decisions](docs/decisions.md): why things are the way they are.
- [Contributing](CONTRIBUTING.md) and [security](SECURITY.md).

## Licence

[MIT](LICENSE), © 2026 Steven Yepes and STV Cloud. Some optional parts have other terms: the
`kokoro` extra brings GPL-3.0 libraries, and some models are for non-commercial use only. See
[THIRD_PARTY.md](THIRD_PARTY.md).
