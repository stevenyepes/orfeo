# Orfeo — Agent Constitution

> Local-first voice control for Linux (Hyprland / Wayland), in Python.
> This file holds only what reading the code won't tell you: invariants, conventions a
> single file doesn't show, the approval policy, and the verification gate. Layout and
> layering are in [docs/architecture.md](docs/architecture.md); §8 maps the rest.

Tasks are in `mise.toml`; run `mise tasks` to list them.

---

## 1. Project Identity

Orfeo turns Spanish and English speech, including mixed sentences, into desktop actions,
dictation, or answers. Every model runs locally by default.
What is built, and what is not, is in [docs/status.md](docs/status.md): keep it current.

Use these exact names in code and comments:

- **Intent**: one thing Orfeo can do, defined by exactly one **Manifest** (YAML).
- **Slot**: a typed parameter of an Intent (`int` range, `choice`, `dynamic`, `text`,
  `date`, or `bool` / `number` / `ref`, which only a model fills).
- **Template**: a Hassil sentence pattern in one **Language** (`es`, `en`).
- **Catalog**: every Intent from every source, with unique ids; at most 255.
- **Match**: a transcript resolved to an Intent with typed slot values.
- **Risk**: `green` runs · `yellow` runs with a toast, undo only if declared · `red`
  needs voice confirmation first.
- **Provider**: a model endpoint, defined by protocol, with **Trust** `local | lan | cloud`.
- **Profile**: which models are loaded where (default, gaming, heavy, offline).

---

## 2. Architectural Invariants

**No workaround exists for these.** If a task seems to require breaking one, stop and
say so. Don't ask to proceed, and don't route around it. That is what separates them
from the gate items in §6.

- **Commands are argv, never a shell.** No `shell=True`, `sh -c`, or `os.system`. Slot
  values reach argv only through `Command.render`, which substitutes by regex. Never use
  `str.format` or f-strings for this: format fields allow attribute access
  (`{ws.__class__}`), and manifests come from third-party plugins.
- **Dependencies point inward:** `entrypoints → adapters → application → domain`. The
  domain does no I/O and no async, and imports no third-party library. import-linter
  enforces this; never weaken a contract to make an import pass.
- **Risk comes from the manifest, enforced by the daemon.** Handler code cannot lower it.
  A wake-word utterance reaches a `red` intent only through confirmation.
- **Privacy fails closed.** A provider whose trust exceeds the policy's `max_trust` for a
  data kind is rejected at config load. Never fall back to it silently. Wake word and VAD
  are always local.
- Manifests are data: load them with `yaml.safe_load` only, never import or evaluate them.
- Never rewrite the user's hand-written `config.toml`; runtime state goes in `state.toml`.
- Secrets resolve from libsecret (`secret:`) or `env:` into memory only. Never log them,
  write them to disk, or put them in an error message.

---

## 3. Code Conventions

Match the surrounding code for anything not listed here. These are the conventions a
single file won't show you:

- Python 3.14 idioms: `type` aliases, PEP 695 generics, `match`. No
  `from __future__ import annotations`, because annotations are already lazy (PEP 649).
- Ports are `typing.Protocol`s in `application/ports.py`. Adapters satisfy them
  structurally and never subclass them. Only `entrypoints/bootstrap.py` constructs an
  adapter.
- Domain types are frozen `@dataclass(slots=True)`. Pydantic belongs only in adapters,
  for the *shape* of external input. Invariants live in the domain's `__post_init__`.
- Validation reports **every** problem, not the first (see `ManifestError.problems`).
- No `Any`. A `# pyright: ignore[<rule>]` is allowed only where a third-party API returns
  `Any`, and must name the rule.
- One manifest per intent: `src/orfeo/manifests/<area>/<intent_id>.yaml`, with the file
  stem equal to the id. Any intent with templates has them in **both** `es` and `en`.
- **Default to no comment.** Write one only for a *why* that the code cannot carry: a
  constraint, a rejected alternative, a library quirk (e.g. Hassil returns `3.0` for
  digits). Don't narrate changes, and don't leave `TODO`s as instructions.

---

## 4. Tooling

- `mise` pins the runtimes (Python, uv, prek) and defines the tasks. `uv` owns
  dependencies and the venv.
- `cuda` and `cpu` are conflicting extras. `uv sync` removes every extra it is not told
  about, so name them all; `mise run setup` does. A copyleft or non-commercial package
  is only ever an optional extra (D-255).
- Add dependencies with `uv add` / `uv add --dev`. Never `pip install`, and never edit
  `uv.lock` by hand.
- Run Python tools through `uv run` or a `mise run` task, never from a global install.

| Task | Command |
|---|---|
| First setup (deps + git hooks) | `mise run setup` |
| Format + autofix | `mise run fmt` |
| Full gate | `mise run check` |
| One test | `uv run pytest tests/unit/domain/test_intent.py -k render` |
| Try a phrase | `uv run orfeo match "mueve esto al workspace 3"` |
| Run the daemon | `uv run orfeo daemon --plugin contrib/demo-plugin` |
| Install service (by hand) | `mise run service-install` |
| Install the llama-server unit template | `mise run llm-unit-install` |
| Install SearXNG for web lookups (by hand; starts at next login) | `mise run searxng-install` |
| Install the herdr server unit for voice sessions (enable by hand) | `mise run herdr-unit-install` |
| What can I say? | `uv run orfeo help --lang en` |
| Run a phrase | `uv run orfeo run "mueve esto al workspace 3"` |
| Daemon without the microphone | `uv run orfeo daemon --no-audio` |
| The desktop app (needs the `app` extra beside your others; GTK 4 and libadwaita from the system) | `uv run orfeo app` (or `mise run app`) |
| Open the quick bar (the running app's at once) | `uv run orfeo app --bar` (or `gapplication action dev.orfeo.App bar`) |
| Latch dictation on or off | `uv run orfeo latch` (or double-tap the dictation key) |
| Push-to-talk binds (by hand) | source `contrib/hyprland/orfeo.conf`, or `require` `orfeo.lua` (Lua config) |
| Settings in force, or every config problem | `uv run orfeo config check [--profile NAME]` |
| Show / switch the daemon's profile | `uv run orfeo profile [NAME]` |
| Peak wake word score in a recording | `uv run orfeo wakeword score clip.wav [--model PATH.onnx]` |
| Labelled examples for the decision model | `uv run orfeo dataset export dataset.jsonl` |
| Router agreement with the labels | `uv run orfeo dataset eval [--llm]` |
| The agent's planner against cases, nothing run | `uv run orfeo plan eval evals/plans/smoke.yaml [--repeat N] [--distractors N] [--json PATH]` |
| An MCP plugin's live tools, and whether each is pinned | `uv run orfeo mcp tools mailspring` |
| Check an MCP plugin's manifests against its server, then pin its tools | `uv run orfeo mcp pin mailspring` |
| Sign in to an OAuth MCP server (opens the browser) | `uv run orfeo mcp login demeteo` |
| Claude Code's hooks in a voice session (JSON on stdin) | `uv run orfeo hook permission-request` / `uv run orfeo hook stop` |

---

## 5. Commit Convention

[Conventional Commits](https://www.conventionalcommits.org/), enforced by the
`commit-msg` hook (prek).

```
<type>(<optional scope>): <subject>     # ≤72 chars, imperative, no trailing period
```

Types: `feat fix perf revert refactor docs style test build ci chore`.
Every decision recorded in `docs/decisions.md` goes in the same commit as the change
it explains.

---

## 6. Gate Policy (Human Approval)

These are permitted, but not yours to decide alone. **Ask before:**

- Adding a dependency, runtime or dev, or bumping a pinned tool in `mise.toml`.
- Changing an import-linter contract, or loosening ruff or basedpyright settings.
- Adding a `red` intent, or any intent or executor that runs a program not already in
  the catalog.
- Changing trust or privacy semantics, or anything that sends audio, screenshots or
  clipboard data off the machine.
- Pushing, tagging, or anything else outward-facing.

---

## 7. Verification

**Done means `mise run check` exits 0.** It runs `uv lock --check`, ruff (lint and
format), basedpyright, the import-linter contracts, and pytest with coverage. Fix any
failure before handing back. A subset passing is not done.

- **A new test does not count until you have watched it fail.** Break the code it
  covers, confirm the test goes red, then revert.
- Prefer a fake that errors on calls it wasn't set up for over one that answers
  everything successfully.
- A gate that could not run has failed. It never counts as green.
- When a change touches a manifest, also run `uv run orfeo catalog check` and try the
  phrase with `orfeo match`.

---

## 8. Documentation Index

Read the relevant doc before modifying that area.

| Area | Document |
|---|---|
| What is built, and what is not | [docs/status.md](docs/status.md) |
| Install and first use | [docs/getting-started.md](docs/getting-started.md) |
| Licences of libraries, models and data | [THIRD_PARTY.md](THIRD_PARTY.md) |
| Layers, ports, where new code goes, test layout | [docs/architecture.md](docs/architecture.md) |
| Pipeline, router, models, providers, UX, command catalog | [docs/design.md](docs/design.md) |
| Why things are the way they are (append-only) | [docs/decisions.md](docs/decisions.md) |
