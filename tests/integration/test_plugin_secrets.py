"""A plugin's secrets (D-161): declared in its `plugin.toml`, written in config.toml only
as a reference, resolved into memory for its own process, and never shown or logged."""

import json
import logging
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.adapters.plugins.process import STDERR_LOGGED, PluginProcess
from orfeo.application.ports import Failure, Reply
from orfeo.domain.catalog import Match
from orfeo.domain.plugins import Plugin
from orfeo.entrypoints import cli
from orfeo.entrypoints.bootstrap import build_assembly
from tests.integration.test_cli_run import BUILTINS
from tests.integration.test_plugin_settings import configure
from tests.integration.test_plugins import MATCH

SECRET = "tw-0123456789abcdefSECRET"  # noqa: S105 - a fake key, to look for
VARIABLE = "ORFEO_TEST_STOCKS_KEY"
MANIFEST = (
    "id: keyed_now\nrisk: green\ntemplates: {es: [cotiza], en: [quote]}\n" + "handler: keyed:now\n"
)


def keyed_plugin(root: Path, body: str = "") -> Path:
    """A plugin that declares `api_key` secret, writes the settings it was given to
    `given.json` beside it, runs `body`, and replies "ok"."""
    root.mkdir()
    _ = (root / "keyed_now.yaml").write_text(MANIFEST, encoding="utf-8")
    _ = (root / "h.py").write_text(
        "import json, sys\nsettings = json.load(sys.stdin)['settings']\n"
        + "open('given.json', 'w').write(json.dumps(settings))\n"
        + f"{body}\nprint(json.dumps({{'reply': 'ok'}}))\n",
        encoding="utf-8",
    )
    _ = (root / "plugin.toml").write_text(
        f'name = "keyed"\n[handler]\ncommand = ["{sys.executable}", "h.py"]\n'
        + '[network]\nreaches = "cloud"\n[settings]\nsecrets = ["api_key"]\n',
        encoding="utf-8",
    )
    return root


def enable(private_config: Path, root: Path, api_key: str) -> None:
    _ = configure(
        private_config / "orfeo",
        f'[plugins]\nenabled = ["{root}"]\n[privacy.max_trust]\nplugin = "cloud"\n'
        + f'[plugins.config.keyed]\napi_key = "{api_key}"\nsymbol = "AAPL"\n',
    )


def ask() -> object:
    assembly = build_assembly((), BUILTINS)
    return assembly.handlers["keyed:now"].resolve(
        Match(assembly.catalog.get("keyed_now"), {}, "es")
    )


def test_a_declared_secret_reaches_only_the_plugin_s_stdin(
    private_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = keyed_plugin(tmp_path / "keyed")
    enable(private_config, root, f"env:{VARIABLE}")
    monkeypatch.setenv(VARIABLE, SECRET)
    assert ask() == Reply("ok")
    given = (root / "given.json").read_text(encoding="utf-8")
    assert json.loads(given) == {"api_key": SECRET, "symbol": "AAPL"}


def test_an_unset_secret_fails_the_handler_without_running_it(
    private_config: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    root = keyed_plugin(tmp_path / "keyed")
    enable(private_config, root, f"env:{VARIABLE}")
    monkeypatch.delenv(VARIABLE, raising=False)
    assert ask() == Failure("plugin keyed: secret unavailable")
    assert not (root / "given.json").exists()
    assert f"plugins.config.keyed.api_key: environment variable {VARIABLE} is not set" in (
        caplog.text
    )


def test_a_literal_under_a_declared_key_refuses_the_plugin_unsaid(
    private_config: Path, tmp_path: Path
) -> None:
    root = keyed_plugin(tmp_path / "keyed")
    enable(private_config, root, SECRET)
    said = ask()
    assert isinstance(said, Failure)
    assert said.message.startswith("handler not allowed: plugins.config.keyed.api_key:")
    assert SECRET not in said.message
    assert not (root / "given.json").exists()


def test_config_check_shows_the_reference_and_never_a_secret(
    private_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = keyed_plugin(tmp_path / "keyed")
    enable(private_config, root, f"env:{VARIABLE}")
    monkeypatch.setenv(VARIABLE, SECRET)
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 0, result.output
    assert f'plugins.keyed.config.api_key  "env:{VARIABLE}" (secret)' in result.stdout
    assert 'plugins.keyed.config.symbol  "AAPL"' in result.stdout
    assert SECRET not in result.output

    enable(private_config, root, SECRET)
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    assert "plugins.keyed.config.api_key  (secret)" in result.stdout.splitlines()
    assert result.stderr.splitlines() == [
        "plugins.config.keyed.api_key: holds a secret, so must be a reference, 'env:VAR' or"
        + " 'secret:attribute=value', never the secret itself; its handlers will not run"
    ]
    assert SECRET not in result.output


def process(root: Path, body: str) -> PluginProcess:
    """`body` as a handler of a plugin given SECRET under its declared `api_key`."""
    root.mkdir()
    _ = (root / "h.py").write_text(f"import json, sys\n{body}\n", encoding="utf-8")
    plugin = Plugin(
        "keyed", str(root), (sys.executable, "h.py"), enabled=True, secrets=("api_key",)
    )
    return PluginProcess(plugin, "keyed:now", {"api_key": SECRET, "symbol": "AAPL"})


@pytest.mark.parametrize("cut", [5, 10, 24])
def test_a_secret_cut_by_the_logged_end_of_stderr_is_never_logged_in_part(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, cut: int
) -> None:
    """The last `cut` characters of the secret fall inside the logged end, either as
    read (5) or only once the window is widened for blanking (10, 24)."""
    caplog.set_level(logging.WARNING)
    tail = "y" * (STDERR_LOGGED - cut if cut == 5 else STDERR_LOGGED + len(SECRET) - cut)
    body = (
        f"sys.stderr.write('x' * 50 + {SECRET!r} + {tail!r})\n"
        + "print(json.dumps({'reply': 'ok'}))"
    )
    assert process(tmp_path / "keyed", body).resolve(MATCH) == Reply("ok")
    assert SECRET not in caplog.text
    assert SECRET[-cut:] not in caplog.text
    assert "yyyy" in caplog.text


def test_a_secret_on_stderr_is_blanked_in_full(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    body = f"sys.stderr.write('bad key ' + {SECRET!r})\nprint(json.dumps({{'reply': 'ok'}}))"
    assert process(tmp_path / "keyed", body).resolve(MATCH) == Reply("ok")
    assert "keyed:now stderr: bad key [secret]" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize(
    "answer",
    [
        {"reply": f"tu clave es {SECRET}"},
        {"error": SECRET},
        {"reply": "ok", "sources": [{"url": f"https://x.example/q?apikey={SECRET}"}]},
        {"argv": ["echo", SECRET]},
    ],
)
def test_an_answer_holding_a_secret_is_no_answer(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, answer: object
) -> None:
    body = f"print(json.dumps({answer!r}))"
    said = process(tmp_path / "keyed", body).resolve(MATCH)
    assert said == Failure("plugin keyed: its handler gave no valid answer")
    assert "keyed:now answered with one of its secrets" in caplog.text
    assert SECRET not in caplog.text


def test_an_answer_holding_a_secret_escaped_is_no_answer(tmp_path: Path) -> None:
    escaped = "".join(f"\\\\u{ord(c):04x}" for c in SECRET)
    body = f'print(\'{{"reply": "{escaped}"}}\')'
    said = process(tmp_path / "keyed", body).resolve(MATCH)
    assert said == Failure("plugin keyed: its handler gave no valid answer")
