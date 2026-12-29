# Contributing

Bug reports, phrases Orfeo should understand, and pull requests are welcome.

## Set up

Follow steps 1 and 2 of [Getting started](docs/getting-started.md), but install everything
with the contributor task. It compiles PyGObject, so it needs the packages listed under
[Desktop app](docs/getting-started.md#desktop-app) too.

```bash
mise run setup                      # NVIDIA GPU
ORFEO_SPEECH=cpu mise run setup     # no NVIDIA GPU
mise run check                      # the full gate
```

The gate's QML tests need Qt 6's `qmltestrunner` (Arch: `qt6-declarative`). Tests that read
a window need `Xvfb` (`xorg-server-xvfb`), `at-spi2-core` and a browser, and are skipped
without them. No test uses your microphone, your desktop session or a real model.

## Before you open a pull request

- `mise run check` passes.
- New behaviour has a test, and you have seen that test fail without your change.
- Commits follow [Conventional Commits](https://www.conventionalcommits.org/).
- An intent with phrases has them in Spanish and English. Try them with `orfeo match`.
- A decision worth explaining gets an entry at the end of
  [docs/decisions.md](docs/decisions.md), in the same commit.

[AGENTS.md](AGENTS.md) has the rules that no change may break and the ones to ask about
first, such as new dependencies, `red` intents and anything that sends data off the
machine. They apply to people and coding agents alike.
[docs/architecture.md](docs/architecture.md) says where new code goes.

## Keep private data out

Issues, tests and evals are public. `orfeo history` holds what you said: check it before you
paste it, and never include API keys, mail, or other people's names and addresses. Use
invented names and `example.com`.

By contributing, you agree that your work is under the project's [MIT licence](LICENSE).
