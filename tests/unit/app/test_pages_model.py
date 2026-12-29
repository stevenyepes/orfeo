"""The providers and plugins pages' logic, the sidebar's foot, the strings and the
sections (D-213)."""

import re
from pathlib import Path

import pytest

from orfeo.application.ports import Failure
from orfeo.entrypoints.app.plugins_model import (
    IntentInfo,
    Kind,
    PluginInfo,
    Setting,
    is_on,
    kind_of,
    new_key_problem,
    parsed,
    plugins_of,
    settings_of,
    shown_value,
    status_key,
    toggled,
)
from orfeo.entrypoints.app.providers_model import (
    Allowance,
    NewProvider,
    Use,
    allowance,
    allowance_text,
    forced_trust,
    layer_probe,
    uses,
    uses_text,
)
from orfeo.entrypoints.app.sections import FIRST, SECTIONS, section
from orfeo.entrypoints.app.settings_model import LAYERS, Draft
from orfeo.entrypoints.app.shell_model import DaemonState, Profiles, daemon_state, profiles_of
from orfeo.entrypoints.app.strings import TABLES, Lang, Strings, locale_language
from tests.unit.app.answers import snapshot

ES = Strings(Lang.ES)
EN = Strings(Lang.EN)
APP = Path(__file__).parents[3] / "src" / "orfeo" / "entrypoints" / "app"

WEATHER: dict[str, object] = {
    "name": "weather",
    "root": "/home/u/plugins/weather",
    "enabled": True,
    "entry": "~/plugins/weather",
    "declared": True,
    "handler": True,
    "reaches": "cloud",
    "sends": ["plugin"],
    "refused": ["plugin 'weather' reaches cloud, but privacy.max_trust.plugin is local"],
    "secrets": [],
    "mcp": None,
    "intents": [
        {
            "id": "weather_forecast",
            "risk": "green",
            "phrases": {"es": "qué tiempo hace", "en": "what's the weather"},
            "idle": "refused",
        },
        {"id": "weather_rain", "risk": "green", "phrases": {"es": "va a llover"}, "idle": None},
    ],
    "problems": [],
}
MAIL: dict[str, object] = {
    "name": "mailspring",
    "root": "/opt/mailspring",
    "enabled": False,
    "entry": None,
    "declared": True,
    "handler": False,
    "reaches": "local",
    "sends": ["plugin"],
    "refused": [],
    "secrets": ["token", "other"],
    "mcp": {"url": "http://127.0.0.1:2587/mcp", "auth": "bearer", "sign_in": None},
    "intents": [],
    "problems": [],
}


def plugins() -> list[PluginInfo]:
    found = plugins_of({"ok": True, "plugins": [WEATHER, MAIL, "junk"]})
    assert isinstance(found, list)
    return found


# --- providers ------------------------------------------------------------------------


def test_a_provider_is_used_by_the_base_and_by_a_profile_only_where_it_sets_it() -> None:
    found = snapshot()
    assert uses(found, Draft(), "ollama") == [
        Use("default", "slot", fallback=False),
        Use("default", "agent", fallback=False),
    ]
    assert uses(found, Draft(), "cloud") == [
        Use("default", "slot", fallback=True),
        Use("gaming", "agent", fallback=False),
    ]
    assert uses(found, Draft(), "nobody") == []


def test_where_a_provider_is_used_in_words() -> None:
    found = [Use("default", "slot", fallback=False), Use("gaming", "agent", fallback=True)]
    assert uses_text(found, ES) == (
        "Usado en: Interpretar (default), respaldo de Responder y actuar (gaming)"
    )
    assert uses_text([], EN) == "Not used"


def test_anthropic_is_always_cloud() -> None:
    assert forced_trust("anthropic", "local") == "cloud"
    assert forced_trust("ollama", "lan") == "lan"


def test_a_new_provider_is_tried_and_written_with_its_reference_only() -> None:
    bare = NewProvider("anthropic", " claude ", " https://api.anthropic.com/v1 ", "local")
    assert bare.candidate() == {
        "kind": "anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "trust": "cloud",
    }
    keyed = NewProvider("openai", "or", "https://x/v1", "cloud", "secret:provider=or")
    assert keyed.edit() == [
        {
            "op": "set",
            "path": "providers.or",
            "value": {
                "kind": "openai",
                "base_url": "https://x/v1",
                "trust": "cloud",
                "api_key": "secret:provider=or",
            },
        }
    ]
    assert layer_probe(keyed, "vision", "m")[1:] == [
        {"op": "set", "path": "layers.vision.provider", "value": "or"},
        {"op": "set", "path": "layers.vision.model", "value": "m"},
    ]


def test_a_layer_is_allowed_when_its_probe_brings_no_problem_of_its_own() -> None:
    found = allowance(
        ["providers.or: shared"],
        {
            "slot": ["providers.or: shared"],
            "vision": ["providers.or: shared", "layers.vision.provider: past max_trust"],
            "agent": [],
        },
    )
    assert found == Allowance(
        ("slot", "agent"), {"vision": ("layers.vision.provider: past max_trust",)}
    )
    assert allowance_text(found, ES) == [
        "La política de privacidad permite usarlo en: Interpretar, Responder y actuar",
        "No lo permite en: Pantalla",
    ]
    assert allowance_text(Allowance((), {}), EN) == ["The privacy policy lets it serve: no layer"]


# --- plugins --------------------------------------------------------------------------


def test_the_plugins_answer_is_read() -> None:
    weather, mail = plugins()[:2]
    assert weather.reaches == "cloud"
    assert weather.intents[0] == IntentInfo(
        "weather_forecast",
        "green",
        {"es": "qué tiempo hace", "en": "what's the weather"},
        "refused",
    )
    assert weather.phrases("en") == ["what's the weather"]
    assert weather.phrases("es") == ["qué tiempo hace", "va a llover"]
    assert mail.mcp_url == "http://127.0.0.1:2587/mcp"
    assert mail.sign_in is None
    assert plugins()[2].name == ""
    assert plugins_of({"ok": False, "error": "no settings"}) == Failure("no settings")


def test_a_plugin_is_disabled_by_its_entry_and_enabled_by_its_directory() -> None:
    found = snapshot()
    draft = Draft()
    weather, mail = plugins()[:2]
    assert toggled(found, draft, weather, on=False) == []
    assert toggled(found, draft, mail, on=True) == ["~/plugins/weather", "/opt/mailspring"]
    assert toggled(found, draft, weather, on=True) == ["~/plugins/weather"]
    draft.set(found, "plugins.enabled", toggled(found, draft, mail, on=True))
    assert is_on(found, draft, mail)
    assert is_on(found, draft, weather)
    draft.set(found, "plugins.enabled", toggled(found, draft, weather, on=False))
    assert not is_on(found, draft, weather)
    assert is_on(found, Draft(), weather)


def test_a_plugin_s_settings_are_its_table_then_its_secrets_and_pending_keys() -> None:
    found = snapshot()
    draft = Draft()
    mail = plugins()[1]
    draft.set(found, "plugins.config.mailspring.folder", "INBOX")
    assert settings_of(found, draft, mail) == [
        Setting("token", "secret:plugin=mailspring", Kind.TEXT, secret=True),
        Setting("limit", 20, Kind.INT, secret=False),
        Setting("folder", "INBOX", Kind.TEXT, secret=False),
        Setting("other", None, Kind.TEXT, secret=True),
    ]


@pytest.mark.parametrize(
    ("value", "kind"),
    [(True, Kind.BOOL), (3, Kind.INT), (2.5, Kind.FLOAT), ("x", Kind.TEXT), ([1], Kind.OTHER)],
)
def test_a_setting_s_kind_is_its_value_s(value: object, kind: Kind) -> None:
    assert kind_of(value) is kind


@pytest.mark.parametrize(
    ("kind", "typed", "value"),
    [
        (Kind.INT, " 12 ", 12),
        (Kind.INT, "1.5", None),
        (Kind.FLOAT, "1.5", 1.5),
        (Kind.FLOAT, "x", None),
        (Kind.BOOL, "TRUE", True),
        (Kind.BOOL, "false", False),
        (Kind.BOOL, "yes", None),
        (Kind.TEXT, " Bogotá ", "Bogotá"),
        (Kind.OTHER, "[1]", None),
    ],
)
def test_a_typed_value_is_read_as_its_kind(kind: Kind, typed: str, value: object) -> None:
    assert parsed(kind, typed) == value


def test_a_value_is_shown_as_typed() -> None:
    assert [shown_value(v) for v in (None, True, False, "x", 3, [1])] == [
        "",
        "true",
        "false",
        "x",
        "3",
        "[1]",
    ]


def test_a_new_key_is_top_level_and_new() -> None:
    assert new_key_problem(" ", []) == "empty"
    assert new_key_problem("a.b", []) == "dotted"
    assert new_key_problem("home", ["home"]) == "taken"
    assert new_key_problem("home", []) is None


def test_a_plugin_s_line_says_what_keeps_it_from_running_first() -> None:
    weather, mail = plugins()[:2]
    assert status_key(weather, on=True) == "plugins.refused"
    assert status_key(weather, on=False) == "plugins.off"
    assert status_key(mail, on=True) == "plugins.on"
    bare = plugins_of(
        {"ok": True, "plugins": [{"name": "x", "declared": False}, {"problems": ["bad"]}]}
    )
    assert isinstance(bare, list)
    assert status_key(bare[0], on=True) == "plugins.manifests_only"
    assert status_key(bare[1], on=True) == "plugins.problems"


# --- the sidebar's foot ---------------------------------------------------------------


def test_the_daemon_s_state() -> None:
    assert daemon_state({"ok": True, "state": "idle"}, ES) == DaemonState(
        up=True, line="orfeod activo"
    )
    assert daemon_state(Failure("not running"), EN) == DaemonState(
        up=False, line="orfeod is not answering", detail="not running"
    )
    assert daemon_state({"ok": False, "error": "x"}, ES).detail == "x"
    assert daemon_state({"ok": False}, ES).detail == ""


def test_the_profiles() -> None:
    found = profiles_of({"ok": True, "profile": "gaming", "profiles": ["default", "gaming"]})
    assert found == Profiles("gaming", ("default", "gaming"))
    assert isinstance(found, Profiles)
    assert found.label(ES) == "Perfil: gaming"
    assert Profiles("gaming", (), auto=True).label(EN) == "Profile: gaming (auto rule)"
    assert Profiles(None, ()).label(ES) == "Perfil"
    assert profiles_of({"ok": False, "error": "no such profile"}) == Failure("no such profile")
    assert profiles_of({"ok": False}) == Failure("the daemon refused the request")
    assert profiles_of(Failure("down")) == Failure("down")


# --- strings and sections -------------------------------------------------------------


@pytest.mark.parametrize(
    ("environ", "lang"),
    [
        ({}, Lang.ES),
        ({"LANG": "C"}, Lang.ES),
        ({"LANG": "en_US.UTF-8"}, Lang.EN),
        ({"LANG": "en_US.UTF-8", "LC_ALL": "es_CO.UTF-8"}, Lang.ES),
        ({"LANGUAGE": "en_GB:es", "LANG": "es_CO.UTF-8"}, Lang.EN),
        ({"LC_MESSAGES": "de_DE.UTF-8"}, Lang.ES),
    ],
)
def test_the_language_comes_from_the_locale(environ: dict[str, str], lang: Lang) -> None:
    assert locale_language(environ) is lang


def test_both_languages_have_every_string() -> None:
    assert set(TABLES[Lang.ES]) == set(TABLES[Lang.EN])


def test_every_key_a_page_names_has_a_string() -> None:
    pattern = re.compile(r"""strings\.get\(\s*["']([a-z_.]+)["']""")
    named = {
        str(found.group(1))
        for path in APP.rglob("*.py")
        for found in pattern.finditer(path.read_text())
    }
    names = {f"section.{found.id}" for found in SECTIONS}
    names |= {f"layer.{layer}" for layer in LAYERS} | {f"layer.{layer}.about" for layer in LAYERS}
    names |= {
        f"trust.{t}{part}" for t in ("local", "lan", "cloud") for part in ("", ".title", ".body")
    }
    names |= {f"kind.{kind}" for kind in ("ollama", "openai", "anthropic")}
    names |= {
        f"field.{key}" for key in ("provider", "model", "fallback", "timeout_seconds", "enabled")
    }
    assert len(named) > 40
    assert (named | names) - set(TABLES[Lang.ES]) == set()


def test_a_count_of_changes() -> None:
    assert ES.changes(1) == "1 cambio sin aplicar"
    assert EN.changes(3) == "3 unapplied changes"


def test_the_sections_are_unique_and_the_window_opens_on_a_built_one() -> None:
    assert len({found.id for found in SECTIONS}) == len(SECTIONS)
    assert section(FIRST).module is not None
    built = [found.id for found in SECTIONS if found.module is not None]
    assert {"home", "chat", "inbox", "tasks", "reminders", "models", "providers", "plugins"} <= set(
        built
    )
    for found in SECTIONS:
        if found.module is not None:
            assert (APP / "ui" / "pages" / f"{found.module}.py").is_file()
