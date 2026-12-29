"""The models page's logic (D-213): a value per profile and where it comes from, the
changes as `set` / `clear` operations, and each problem next to its field."""

import pytest

from orfeo.application.ports import Failure
from orfeo.entrypoints.app.settings_model import (
    Clear,
    Draft,
    Origin,
    Shown,
    Snapshot,
    fallback_entry,
    file_label,
    layer_default,
    layer_fields,
    layer_path,
    lookup,
    place,
    problem_path,
    same,
    shown,
    source_label,
)
from orfeo.entrypoints.app.strings import Lang, Strings
from tests.unit.app.answers import FRAGMENT, snapshot

ES = Strings(Lang.ES)


def test_a_snapshot_reads_config_get() -> None:
    found = snapshot()
    assert found.profiles == ("default", "gaming")
    assert found.fragment == FRAGMENT
    assert found.value("layers.slot.model") == "gemma3"
    assert found.value("layers.slot.nothing") is None
    assert found.app_holds("layers.slot.model")
    assert not found.app_holds("layers.slot.provider")
    assert sorted(found.providers()) == ["cloud", "ollama"]
    assert found.providers()["cloud"].trust == "cloud"


def test_a_refused_config_get_is_a_failure_with_its_problems() -> None:
    found = Snapshot.of({"ok": False, "error": "unreadable", "problems": ["config.toml: bad"]})
    assert found == Failure("unreadable; config.toml: bad")


def test_odd_shapes_read_as_absent() -> None:
    found = Snapshot.of({"ok": True, "settings": [], "sources": {"a": 1}, "profiles": "x"})
    assert isinstance(found, Snapshot)
    assert found.settings == {}
    assert found.sources == {}
    assert found.profiles == ("default",)
    assert found.fragment == "conf.d/90-ui.toml"
    assert lookup({"a": 1}, "a.b") is None


def test_a_layer_is_written_on_the_base_for_default_and_in_the_profile_else() -> None:
    assert layer_path("default", "slot", "model") == "layers.slot.model"
    assert layer_path("gaming", "slot", "model") == "profiles.gaming.layers.slot.model"
    assert layer_path("gaming", "slot") == "profiles.gaming.layers.slot"


def test_json_equality_tells_true_from_one() -> None:
    assert same([1, "a"], [1, "a"])
    assert not same(True, 1)
    assert not same(1.0, 1)


def test_a_draft_keeps_only_what_changes_and_says_it_as_operations() -> None:
    found = snapshot()
    draft = Draft()
    draft.set(found, "layers.slot.model", "gemma3")
    assert len(draft) == 0
    draft.set(found, "layers.slot.model", "qwen3")
    draft.set(found, "profiles.gaming.layers.slot.enabled", True)
    draft.clear(found, "layers.agent.model")
    draft.clear(found, "profiles.gaming.layers.agent.provider")
    assert draft.edit() == [
        {"op": "set", "path": "layers.slot.model", "value": "qwen3"},
        {"op": "set", "path": "profiles.gaming.layers.slot.enabled", "value": True},
        {"op": "clear", "path": "profiles.gaming.layers.agent.provider"},
    ]
    assert draft.value(found, "layers.slot.model") == "qwen3"
    assert draft.value(found, "profiles.gaming.layers.agent.provider") is None
    assert draft.value(found, "layers.agent.model") == "qwen3"
    draft.set(found, "layers.slot.model", "gemma3")
    draft.drop("profiles.gaming.layers.slot.enabled")
    assert draft.changes == {"profiles.gaming.layers.agent.provider": Clear()}
    draft.discard()
    assert len(draft) == 0


def test_a_value_shows_where_it_comes_from_for_each_profile() -> None:
    found = snapshot()
    draft = Draft()
    assert shown(found, draft, "default", "slot", "model") == Shown(
        "gemma3", Origin.HERE, "layers.slot.model", FRAGMENT
    )
    assert shown(found, draft, "gaming", "slot", "model") == Shown(
        "gemma3", Origin.INHERITED, "profiles.gaming.layers.slot.model", FRAGMENT
    )
    assert shown(found, draft, "gaming", "agent", "provider") == Shown(
        "cloud", Origin.HERE, "profiles.gaming.layers.agent.provider", FRAGMENT
    )
    assert shown(found, draft, "default", "vision", "model").origin is Origin.UNSET
    assert shown(found, draft, "gaming", "vision", "model").origin is Origin.UNSET


def test_a_pending_change_shows_first_and_a_clear_brings_the_value_below() -> None:
    found = snapshot()
    draft = Draft()
    draft.set(found, "layers.slot.model", "qwen3")
    assert shown(found, draft, "gaming", "slot", "model") == Shown(
        "qwen3", Origin.INHERITED, "profiles.gaming.layers.slot.model", None
    )
    assert shown(found, draft, "default", "slot", "model").origin is Origin.PENDING
    draft.clear(found, "profiles.gaming.layers.agent.provider")
    assert shown(found, draft, "gaming", "agent", "provider") == Shown(
        "ollama", Origin.CLEARED, "profiles.gaming.layers.agent.provider"
    )
    draft.drop("layers.slot.model")
    draft.clear(found, "layers.slot.model")
    assert shown(found, draft, "default", "slot", "model") == Shown(
        None, Origin.CLEARED, "layers.slot.model"
    )


@pytest.mark.parametrize(
    ("item", "profile", "said"),
    [
        (Shown("x", Origin.HERE, "p", "config.toml"), "default", "De tu config.toml"),
        (Shown("x", Origin.HERE, "p", FRAGMENT), "default", f"De la app · {FRAGMENT}"),
        (Shown("x", Origin.HERE, "p", "conf.d/10-llm.toml"), "default", "De conf.d/10-llm.toml"),
        (Shown("x", Origin.HERE, "p", "config.toml"), "gaming", "Cambiado en gaming · config.toml"),
        (Shown("x", Origin.INHERITED, "p", "config.toml"), "gaming", "Heredado de default"),
        (Shown(None, Origin.UNSET, "p"), "default", "Valor por defecto de Orfeo"),
        (Shown("x", Origin.PENDING, "p"), "gaming", "Cambio pendiente"),
        (Shown(None, Origin.CLEARED, "p"), "default", "Pendiente: vuelve el valor de abajo"),
    ],
)
def test_a_source_is_said_in_words(item: Shown, profile: str, said: str) -> None:
    assert source_label(item, profile, ES, FRAGMENT) == said


def test_a_file_label_in_english() -> None:
    assert file_label(None, Strings(Lang.EN), FRAGMENT) == "From your config.toml"


def test_a_layer_s_defaults_are_orfeo_s_own() -> None:
    assert layer_default("agent", "timeout_seconds") == 8.0
    assert layer_default("slot", "enabled") is True
    assert layer_default("slot", "model") is None


def test_a_fallback_needs_both_halves() -> None:
    assert fallback_entry(" cloud ", " big ") == "cloud:big"
    assert fallback_entry("cloud", " ") is None


@pytest.mark.parametrize(
    ("problem", "path"),
    [
        ("edit[0] layers.slot.model: a string must be valid Unicode", "layers.slot.model"),
        (
            "/home/u/.config/orfeo/config.toml + conf.d/90-ui.toml: layers.vision.needs both"
            + " provider and model, or neither",
            "layers.vision.needs",
        ),
        (
            "config.toml: profiles.gaming.layers.slot.fallback: 'cloud:big': 'cloud' is trust"
            + " cloud, but privacy.max_trust.transcript is local",
            "profiles.gaming.layers.slot.fallback",
        ),
        (
            "edit[1] providers.x.api_key: a provider's api_key must be a reference",
            "providers.x.api_key",
        ),
        ("plugins.config.weather.home: must be a finite number", "plugins.config.weather.home"),
        ("plugins.enabled: a path must not be empty", "plugins.enabled"),
        ("edit[0] privacy.max_trust.plugin: the app may not change it", None),
        ("the settings have problems", None),
    ],
)
def test_a_problem_names_its_settings_path(problem: str, path: str | None) -> None:
    assert problem_path(problem) == path


def test_problems_go_next_to_the_field_or_card_they_name_and_the_rest_to_the_banner() -> None:
    fields = list(layer_fields("default"))
    placed = place(
        [
            "x: layers.slot.model: must not be empty",
            "x: layers.vision.needs both provider and model, or neither",
            "x: layers.slot.fallback: 'a:b': no provider 'a'",
            "x: profiles.gaming.layers.slot.provider: no provider 'z'",
            "x: privacy.max_trust.plugin: refused",
        ],
        fields,
    )
    assert placed.by_field == {
        "layers.slot.model": ["x: layers.slot.model: must not be empty"],
        "layers.vision": ["x: layers.vision.needs both provider and model, or neither"],
        "layers.slot.fallback": ["x: layers.slot.fallback: 'a:b': no provider 'a'"],
    }
    assert placed.banner == [
        "x: profiles.gaming.layers.slot.provider: no provider 'z'",
        "x: privacy.max_trust.plugin: refused",
    ]
