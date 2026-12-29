"""`[plugins.config.<name>]` (D-153): read from config.toml and conf.d, checked, shown by
`orfeo config check`, and given on stdin to the enabled plugin of that name alone."""

import sys
from pathlib import Path

from typer.testing import CliRunner

from orfeo.adapters.config.toml_files import TomlConfig, TomlState
from orfeo.application.config import LiveSettings
from orfeo.application.ports import ConfigProblem, Reply
from orfeo.domain.catalog import Match
from orfeo.domain.config import Config
from orfeo.entrypoints import cli
from orfeo.entrypoints.bootstrap import build_assembly
from tests.integration.test_cli_run import BUILTINS

ECHO_MANIFEST = (
    "id: {name}_now\nrisk: green\ntemplates: {{es: [eco {name}], en: [echo {name}]}}\n"
    + "handler: {name}:now\n"
)


def echo_plugin(root: Path, name: str = "echo") -> Path:
    """A plugin that replies with the settings it was given, as JSON."""
    root.mkdir()
    _ = (root / f"{name}_now.yaml").write_text(ECHO_MANIFEST.format(name=name), encoding="utf-8")
    _ = (root / "h.py").write_text(
        "import json, sys\n"
        + 'print(json.dumps({"reply": json.dumps(json.load(sys.stdin)["settings"])}))\n',
        encoding="utf-8",
    )
    _ = (root / "plugin.toml").write_text(
        f'name = "{name}"\n[handler]\ncommand = ["{sys.executable}", "h.py"]\n', encoding="utf-8"
    )
    return root


def configure(directory: Path, text: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "config.toml"
    _ = path.write_text(text, encoding="utf-8")
    return path


def test_settings_load_as_plain_data_merged_from_conf_d(tmp_path: Path) -> None:
    path = configure(
        tmp_path,
        '[plugins.config.weather]\ncity = "Bogotá"\ndays = 3\nunits = {wind = "km/h"}\n',
    )
    (tmp_path / "conf.d").mkdir()
    _ = (tmp_path / "conf.d" / "10-weather.toml").write_text(
        '[plugins.config.weather]\ndays = 5\npairs = ["USD/COP"]\n[plugins.config.weather.units]\n'
        + 'rain = "mm"\n',
        encoding="utf-8",
    )
    config = TomlConfig(path).load()
    assert isinstance(config, Config)
    assert config.plugin_settings == {
        "weather": {
            "city": "Bogotá",
            "days": 5,
            "units": {"wind": "km/h", "rain": "mm"},
            "pairs": ["USD/COP"],
        }
    }


def test_every_bad_setting_is_a_config_problem(tmp_path: Path) -> None:
    path = configure(
        tmp_path,
        '[plugins.config.weather]\nkey = "env:WEATHER_KEY"\ntoken = ["secret:a=b"]\n'
        + "[plugins.config.stocks]\nsince = 2026-11-25\n",
    )
    assert TomlConfig(path).load() == [
        ConfigProblem(
            str(path),
            "plugins.config: Value error, a date or time is not a plugin setting: stocks.since",
        )
    ]
    _ = path.write_text(
        '[plugins.config.weather]\nkey = "env:WEATHER KEY"\ntoken = ["secret:a=b"]\n',
        encoding="utf-8",
    )
    assert TomlConfig(path).load() == [
        ConfigProblem(
            str(path),
            "plugins.config.weather.key: must be a reference, 'env:VAR' or"
            + " 'secret:attribute=value', never the secret itself",
        ),
        ConfigProblem(
            str(path),
            "plugins.config.weather.token.0: a plugin is given a secret only as a top-level"
            + " key's value",
        ),
    ]


def test_only_the_enabled_plugin_of_that_name_is_given_its_settings(
    private_config: Path, tmp_path: Path
) -> None:
    echo = echo_plugin(tmp_path / "echo")
    other = echo_plugin(tmp_path / "other", "other")
    _ = configure(
        private_config / "orfeo",
        f'[plugins]\nenabled = ["{echo}", "{other}"]\n'
        + '[plugins.config.echo]\ncity = "Cali"\nunits = {wind = "km/h"}\n',
    )
    assembly = build_assembly((), BUILTINS)
    echoed = assembly.handlers["echo:now"].resolve(
        Match(assembly.catalog.get("echo_now"), {}, "es")
    )
    assert echoed == Reply('{"city": "Cali", "units": {"wind": "km/h"}}')
    elsewhere = assembly.handlers["other:now"].resolve(
        Match(assembly.catalog.get("other_now"), {}, "es")
    )
    assert elsewhere == Reply("{}")


def test_a_reload_gives_the_plugin_its_new_settings(tmp_path: Path) -> None:
    echo = echo_plugin(tmp_path / "echo")
    path = configure(
        tmp_path / "config", f'[plugins]\nenabled = ["{echo}"]\n[plugins.config.echo]\nn = 1\n'
    )
    live = LiveSettings(TomlConfig(path), TomlState(tmp_path / "state.toml"))

    def said() -> Reply | object:
        executor = cli.build_executor((), settings=live)
        match = Match(executor.catalog.get("echo_now"), {}, "en")
        return executor.handlers["echo:now"].resolve(match)

    assert said() == Reply('{"n": 1}')
    _ = path.write_text(
        f'[plugins]\nenabled = ["{echo}"]\n[plugins.config.echo]\nn = 2\n', encoding="utf-8"
    )
    assert live.reload() is None
    assert said() == Reply('{"n": 2}')


def test_config_check_shows_each_plugin_s_settings_and_names_a_table_no_plugin_gets(
    private_config: Path, tmp_path: Path
) -> None:
    echo = echo_plugin(tmp_path / "echo")
    _ = configure(
        private_config / "orfeo",
        f'[plugins]\nenabled = ["{echo}"]\n'
        + '[plugins.config.echo]\ncity = "Bogotá"\nunits = {wind = "km/h"}\n'
        + "[plugins.config.weather]\ndays = 3\n",
    )
    result = CliRunner().invoke(cli.app, ["config", "check"])
    assert result.exit_code == 1
    shown = result.stdout.splitlines()
    assert 'plugins.echo.config.city  "Bogotá"' in shown
    assert 'plugins.echo.config.units  {"wind": "km/h"}' in shown
    assert not any(line.startswith("plugins.weather") for line in shown)
    assert result.stderr.splitlines() == [
        "plugins.config.weather: no enabled plugin is named 'weather'; it is given to none"
    ]
