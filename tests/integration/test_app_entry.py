"""`orfeo app` and what the daemon reads for it (D-213): the plugin directories on the
shelf, and a clear way out when PyGObject or the runtime dir is missing."""

import importlib.util
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.entrypoints import cli
from orfeo.entrypoints.bootstrap import build_app_client, plugin_shelf

TOML = 'name = "{name}"\n\n[handler]\ncommand = ["python3", "handler.py"]\n'


def plugin(directory: Path, name: str) -> Path:
    directory.mkdir()
    _ = (directory / "plugin.toml").write_text(TOML.format(name=name), encoding="utf-8")
    return directory


def test_the_shelf_has_each_enabled_directory_then_each_given_one_once(tmp_path: Path) -> None:
    sky = plugin(tmp_path / "sky", "sky")
    sea = plugin(tmp_path / "sea", "sea")
    (tmp_path / "links").mkdir()
    (tmp_path / "links" / "sky").symlink_to(sky)
    shelved = plugin_shelf([tmp_path / "links" / "sky", sea])([str(sky)])
    assert [(found.root, found.enabled_as) for found in shelved] == [
        (str(sky.resolve()), str(sky)),
        (str(sea.resolve()), None),
    ]
    assert [found.loaded.plugin.name for found in shelved if found.loaded.plugin] == ["sky", "sea"]
    assert shelved[0].loaded.plugin is not None
    assert shelved[0].loaded.plugin.enabled
    assert shelved[1].loaded.plugin is not None
    assert not shelved[1].loaded.plugin.enabled


def test_the_app_s_client_is_on_the_daemon_s_socket(private_runtime: Path) -> None:
    client, _events = build_app_client({"XDG_RUNTIME_DIR": str(private_runtime)})
    assert client.path == private_runtime / "orfeo" / "orfeo.sock"


def test_without_pygobject_the_app_says_how_to_install_it(monkeypatch: pytest.MonkeyPatch) -> None:
    real = importlib.util.find_spec

    def find_spec(name: str, package: str | None = None) -> object:
        return None if name == "gi" else real(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", find_spec)
    result = CliRunner().invoke(cli.app, ["app"])
    assert result.exit_code == 1
    assert "add `--extra app` to your `uv sync`" in result.output


def test_without_a_runtime_dir_the_app_does_not_start(monkeypatch: pytest.MonkeyPatch) -> None:
    if importlib.util.find_spec("gi") is None:
        pytest.skip("PyGObject (the `app` extra) is not installed")
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    result = CliRunner().invoke(cli.app, ["app"])
    assert result.exit_code == 1
    assert "XDG_RUNTIME_DIR is not set" in result.output
