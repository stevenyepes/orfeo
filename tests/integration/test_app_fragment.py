"""The app's fragment, `conf.d/90-ui.toml` (D-211): written whole and atomically by Orfeo,
read with the rest, and a candidate of it checked as a load is."""

import tomllib
from pathlib import Path

import pytest

from orfeo.adapters.config.toml_files import UI_HEADER, TomlConfig, UiFragment
from orfeo.application.ports import ConfigProblem, Failure
from orfeo.domain.config import Config
from orfeo.domain.settings_edit import Table

USER = '[providers.ollama]\nkind = "ollama"\nbase_url = "http://127.0.0.1:11434"\ntrust = "local"\n'


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    _ = path.write_text(USER, encoding="utf-8")
    return path


def test_the_fragment_is_written_whole_with_its_header_beside_config_toml(config: Path) -> None:
    fragment = UiFragment(config)
    assert fragment.read() == {}
    assert fragment.write({"layers": {"slot": {"provider": "ollama", "model": "q"}}}) is None
    written = (config.parent / "conf.d" / "90-ui.toml").read_text(encoding="utf-8")
    assert written.startswith(UI_HEADER)
    assert "do not edit by hand" in written
    assert tomllib.loads(written) == {"layers": {"slot": {"provider": "ollama", "model": "q"}}}
    assert fragment.read() == {"layers": {"slot": {"provider": "ollama", "model": "q"}}}
    assert fragment.name == "conf.d/90-ui.toml"
    assert config.read_text(encoding="utf-8") == USER


def test_a_rewrite_replaces_it_and_leaves_no_temporary_file(config: Path) -> None:
    fragment = UiFragment(config)
    assert fragment.write({"layers": {"slot": {"model": "a"}}}) is None
    assert fragment.write({"plugins": {"enabled": []}}) is None
    assert fragment.read() == {"plugins": {"enabled": []}}
    assert [path.name for path in (config.parent / "conf.d").iterdir()] == ["90-ui.toml"]


def test_a_fragment_that_cannot_be_written_says_why_and_never_the_value(config: Path) -> None:
    _ = (config.parent / "conf.d").write_text("a file, not a directory", encoding="utf-8")
    failure = UiFragment(config).write({"providers": {"x": {"api_key": "env:VAR"}}})
    assert isinstance(failure, Failure)
    assert failure.message.startswith(f"cannot save {config.parent / 'conf.d' / '90-ui.toml'}")
    assert "VAR" not in failure.message


def test_an_unwritable_value_is_a_failure_and_nothing_is_written(config: Path) -> None:
    failure = UiFragment(config).write({"layers": {"slot": {"x": float("nan")}}})
    assert isinstance(failure, Failure)
    assert not (config.parent / "conf.d" / "90-ui.toml").exists()


def test_an_unreadable_fragment_is_a_failure(config: Path) -> None:
    (config.parent / "conf.d").mkdir()
    _ = (config.parent / "conf.d" / "90-ui.toml").write_text("= broken", encoding="utf-8")
    assert isinstance(UiFragment(config).read(), Failure)


def test_documents_name_each_file_beside_config_toml_in_merge_order(config: Path) -> None:
    (config.parent / "conf.d").mkdir()
    _ = (config.parent / "conf.d" / "95-late.toml").write_text("earcons = true\n", "utf-8")
    assert UiFragment(config).write({"earcons": False}) is None
    documents = TomlConfig(config).documents()
    assert [found[0] for found in documents if isinstance(found, tuple)] == [
        "config.toml",
        "conf.d/90-ui.toml",
        "conf.d/95-late.toml",
    ]


def test_documents_name_every_file_that_cannot_be_read(config: Path) -> None:
    (config.parent / "conf.d").mkdir()
    _ = (config.parent / "conf.d" / "10-a.toml").write_text("= x", "utf-8")
    _ = (config.parent / "conf.d" / "20-b.toml").write_text("= y", "utf-8")
    documents = TomlConfig(config).documents()
    assert [
        str(found).split(":")[0] for found in documents if isinstance(found, ConfigProblem)
    ] == [
        str(config.parent / "conf.d" / "10-a.toml"),
        str(config.parent / "conf.d" / "20-b.toml"),
    ]


def test_a_candidate_stands_for_the_fragment_written_or_not(config: Path) -> None:
    files = TomlConfig(config)
    slot: Table = {"layers": {"slot": {"provider": "ollama", "model": "q"}}}
    candidate = files.candidate(slot)
    assert isinstance(candidate, Config)
    assert candidate.settings.slot.model == "q"
    assert (
        UiFragment(config).write({"layers": {"slot": {"provider": "nope", "model": "q"}}}) is None
    )
    replaced = files.candidate(slot)
    assert isinstance(replaced, Config)
    assert replaced.settings.slot.model == "q"
    assert not (config.parent / "conf.d" / ".90-ui.toml").exists()


def test_a_later_fragment_still_wins_over_a_candidate(config: Path) -> None:
    (config.parent / "conf.d").mkdir()
    _ = (config.parent / "conf.d" / "95-late.toml").write_text("earcons = true\n", "utf-8")
    candidate = TomlConfig(config).candidate({"earcons": False})
    assert isinstance(candidate, Config)
    assert candidate.settings.earcons is True


def test_a_candidate_has_every_problem_a_load_would_name_with_its_file(config: Path) -> None:
    candidate = TomlConfig(config).candidate(
        {"layers": {"slot": {"provider": "nope", "model": "q"}}, "earcons": 3}
    )
    assert candidate == [
        ConfigProblem(f"{config} + conf.d/90-ui.toml", "earcons: Input should be a valid boolean")
    ]
    privacy = TomlConfig(config).candidate(
        {
            "providers": {
                "cloud": {"kind": "openai", "base_url": "https://x.example", "trust": "cloud"}
            },
            "profiles": {"heavy": {"layers": {"slot": {"provider": "cloud", "model": "m"}}}},
        }
    )
    assert isinstance(privacy, list)
    assert [problem.message.split(":")[0] for problem in privacy] == [
        "profiles.heavy.layers.slot.provider"
    ]
