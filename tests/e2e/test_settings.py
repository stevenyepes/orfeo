"""The app's settings pages against the real daemon (D-211, D-213): a change written to
`conf.d/90-ui.toml` and reloaded, a change the privacy policy refuses written nowhere,
a profile's own value set and reset, a provider added with its key in the (fake)
keyring and nowhere else, a plugin disabled and enabled, and the profile switched."""

import hashlib
import tomllib

import pytest

from orfeo.adapters.config.toml_files import UI_HEADER
from orfeo.entrypoints.app.answers import items, table
from orfeo.entrypoints.app.ui.gtk import Adw, Gtk
from tests.e2e.conftest import Rig
from tests.e2e.harness import (
    DEMO_PLUGIN,
    App,
    button,
    buttons,
    entry_row,
    group,
    has_text,
    of_type,
    toggle,
    walk,
)

pytestmark = pytest.mark.filterwarnings(
    "ignore:'asyncio.get_event_loop_policy' is deprecated:DeprecationWarning"
)

FRAGMENT = "conf.d/90-ui.toml"


def digest(rig: Rig) -> str:
    return hashlib.sha256(rig.dirs.config_toml.read_bytes()).hexdigest()


def fragment(rig: Rig) -> dict[str, object]:
    text = rig.dirs.fragment.read_text(encoding="utf-8")
    assert text.startswith(UI_HEADER)
    return tomllib.loads(text)


def ready(app: App) -> None:
    """Everything the window asks for when the daemon is up: settings, plugins, status
    and profiles, read side by side."""
    app.until(
        lambda: (
            app.desk.snapshot is not None
            and app.desk.state.up
            and bool(app.desk.profiles.names)
            and bool(app.desk.plugins)
        ),
        "the daemon's settings, plugins, status and profiles",
    )


def layer_entry(app: App, layer: str, field: str = "field.model") -> Adw.EntryRow:
    card = group(app.shell.window, app.strings.get(f"layer.{layer}"))
    return entry_row(card, app.strings.get(field))


def apply(app: App) -> None:
    app.click(button(app.shell.window, app.strings.get("footer.apply")))


def reloaded_by_app(app: App) -> bool:
    return any(event.get("via") == "app" for event in app.observer.named("reloaded"))


def test_a_model_changed_in_the_app_goes_to_the_fragment_and_the_daemon_reloads(
    rig: Rig,
) -> None:
    app = rig.app
    before = digest(rig)
    ready(app)
    app.act(lambda: app.shell.show("models"))
    model = layer_entry(app, "slot")
    assert model.get_text() == "qwen3:4b"
    app.type_in(model, "gemma4", "apply")
    apply(app)
    app.until(lambda: reloaded_by_app(app), "a reload made by the app")
    source = app.strings.get("source.app", file=FRAGMENT)
    app.until(
        lambda: (
            layer_entry(app, "slot").get_text() == "gemma4"
            and has_text(group(app.shell.window, app.strings.get("layer.slot")), source)
        ),
        "the slot model shown as the app's",
    )
    assert fragment(rig) == {"layers": {"slot": {"model": "gemma4"}}}
    assert digest(rig) == before
    status = app.ask({"cmd": "status"})
    assert status["layers"] == {"slot": {"model": "gemma4", "trust": "local"}}


def test_a_change_the_privacy_policy_refuses_is_shown_and_written_nowhere(rig: Rig) -> None:
    app = rig.app
    before = digest(rig)
    ready(app)
    app.act(lambda: app.shell.show("models"))
    vision = group(app.shell.window, app.strings.get("layer.vision"))
    provider = next(
        row
        for row in walk(vision)
        if isinstance(row, Adw.ComboRow) and row.get_title() == app.strings.get("field.provider")
    )
    model = entry_row(vision, app.strings.get("field.model"))
    choices = provider.get_model()
    assert isinstance(choices, Gtk.StringList)
    names = [choices.get_string(i) for i in range(choices.get_n_items())]
    app.act(lambda: provider.set_selected(names.index("cloud")))
    app.type_in(model, "big", "apply")
    apply(app)
    refused = app.strings.get("apply.refused")
    app.until(lambda: has_text(app.shell.window, refused), "the daemon's refusal")
    problems = app.desk.verdict.problems
    assert problems
    assert any("max_trust.screenshot" in problem for problem in problems), problems
    vision = group(app.shell.window, app.strings.get("layer.vision"))
    mine = [problem for problem in problems if ": layers.vision.provider: " in problem]
    assert mine, problems
    for problem in mine:
        assert has_text(vision, problem), problem
    assert not rig.dirs.fragment.exists()
    assert digest(rig) == before
    assert not reloaded_by_app(app)
    shown = app.ask({"cmd": "config_get"})
    settings = shown["settings"]
    assert isinstance(settings, dict)
    assert "vision" not in settings.get("layers", {})  # pyright: ignore[reportUnknownMemberType]


def test_a_profile_s_own_value_lands_under_it_and_the_reset_takes_it_out(rig: Rig) -> None:
    app = rig.app
    ready(app)
    app.act(lambda: app.shell.show("models"))
    gaming = toggle(app.shell.window, "gaming")
    app.act(lambda: gaming.set_active(True))
    app.until(lambda: layer_entry(app, "slot").get_text() == "qwen3:1.7b", "the gaming profile")
    model = layer_entry(app, "slot")
    app.type_in(model, "gemma4", "apply")
    apply(app)
    app.until(lambda: reloaded_by_app(app), "a reload made by the app")
    assert fragment(rig) == {"profiles": {"gaming": {"layers": {"slot": {"model": "gemma4"}}}}}
    shown = app.ask({"cmd": "config_get"})
    slot = table(table(table(shown["settings"]).get("layers")).get("slot"))
    assert slot["model"] == "qwen3:4b"
    app.until(lambda: layer_entry(app, "slot").get_text() == "gemma4", "the new gaming value")
    reset = [
        widget
        for widget in walk(group(app.shell.window, app.strings.get("layer.slot")))
        if isinstance(widget, Gtk.Button)
        and widget.get_tooltip_text() == app.strings.get("action.reset")
        and widget.get_mapped()
    ]
    assert len(reset) == 1
    app.click(reset[0])
    apply(app)
    app.until(
        lambda: (
            len(app.observer.named("reloaded")) >= 2
            and layer_entry(app, "slot").get_text() == "qwen3:1.7b"
        ),
        "the gaming value back from config.toml",
    )
    assert fragment(rig) == {}


KEY = "sk-e2e-do-not-leak-6f1d2c9a"


def test_a_new_provider_is_tried_and_saved_with_its_key_only_in_the_keyring(rig: Rig) -> None:
    app = rig.app
    ready(app)
    app.act(lambda: app.shell.show("providers"))
    window = app.shell.window
    name = entry_row(window, app.strings.get("providers.name"))
    url = entry_row(window, app.strings.get("providers.url"))
    key = next(w for w in of_type(window, Adw.PasswordEntryRow))
    app.act(lambda: (name.set_text("lanbox"), url.set_text(rig.ollama.url)))
    app.click(button(window, app.strings.get("providers.test")))
    listed = [app.strings.counted("providers.test.count", 3), "gemma4", "qwen3:1.7b", "qwen3:4b"]
    app.until(
        lambda: all(has_text(window, said) for said in listed), "the fake Ollama's models listed"
    )
    assert rig.programs.called("secret-tool") == []
    app.act(lambda: key.set_text(KEY))
    app.click(button(window, app.strings.get("providers.save")))
    assert key.get_text() == "", "the key must leave its field before the request goes"
    app.until(lambda: reloaded_by_app(app), "the provider saved and the daemon reloaded")
    app.until(lambda: has_text(window, "cloud.invalid") and has_text(window, "lanbox"), "the list")
    assert key.get_text() == ""
    assert rig.programs.called("secret-tool") == [
        ["store", "--label=Orfeo: lanbox", "provider", "lanbox"]
    ]
    kept = rig.programs.kept()
    assert [(one["attributes"], one["secret"]) for one in kept] == [(["provider", "lanbox"], KEY)]
    assert fragment(rig) == {
        "providers": {
            "lanbox": {
                "kind": "ollama",
                "base_url": rig.ollama.url,
                "trust": "local",
                "api_key": "secret:provider=lanbox",
            }
        }
    }
    models = app.ask({"cmd": "provider_models", "provider": "lanbox"})
    assert models["models"] == ["gemma4", "qwen3:1.7b", "qwen3:4b"]
    assert rig.ollama.asked[-1].authorization == f"Bearer {KEY}"
    rig.daemon.stop()
    for path in rig.dirs.written():
        assert KEY.encode() not in path.read_bytes(), path
    assert KEY not in rig.daemon.log()


def demo(app: App) -> dict[str, object]:
    found = map(table, items(app.ask({"cmd": "plugins"})["plugins"]))
    (named,) = [one for one in found if one.get("name") == "demo"]
    return named


def test_the_demo_plugin_is_disabled_and_enabled_again_as_an_edit(rig: Rig) -> None:
    app = rig.app
    ready(app)
    assert demo(app)["enabled"] is True
    app.act(lambda: app.shell.show("plugins"))
    app.until(lambda: any(p.name == "demo" for p in app.desk.plugins), "the plugins listed")

    def switch() -> Gtk.Switch:
        rows = [r for r in of_type(app.shell.window, Gtk.ListBoxRow) if has_text(r, "demo")]
        return next(w for w in walk(rows[0]) if isinstance(w, Gtk.Switch))

    assert switch().get_active()
    app.act(lambda: switch().set_active(False))
    apply(app)
    app.until(lambda: reloaded_by_app(app), "the plugin disabled and the catalog reloaded")
    assert fragment(rig) == {"plugins": {"enabled": []}}
    assert demo(app)["enabled"] is False
    app.until(lambda: not switch().get_active(), "the switch shown off")
    app.act(lambda: switch().set_active(True))
    apply(app)
    app.until(lambda: len(app.observer.named("reloaded")) >= 2, "the plugin enabled again")
    assert fragment(rig) == {"plugins": {"enabled": [str(DEMO_PLUGIN)]}}
    assert demo(app)["enabled"] is True


def test_the_profile_switched_from_the_sidebar_is_the_daemon_s(rig: Rig) -> None:
    app = rig.app
    ready(app)
    window = app.shell.window
    default = app.strings.get("profile.button", name="default")

    def foot() -> list[Gtk.MenuButton]:
        return [w for w in of_type(window, Gtk.MenuButton) if w.get_label() == default]

    app.until(lambda: foot() and app.desk.profiles.names, "the sidebar's foot naming the profile")
    (menu,) = foot()
    app.act(menu.popup)
    app.until(lambda: buttons(window, "gaming"), "the profiles offered")
    app.click(button(window, "gaming"))
    app.until(
        lambda: menu.get_label() == app.strings.get("profile.button", name="gaming"),
        "the sidebar's foot naming the new profile",
    )
    assert app.ask({"cmd": "status"})["profile"] == "gaming"
    assert app.ask({"cmd": "profile"})["profile"] == "gaming"
    assert [e["name"] for e in app.observer.named("profile")] == ["gaming"]
    status = app.ask({"cmd": "status"})
    assert status["layers"] == {"slot": {"model": "qwen3:1.7b", "trust": "local"}}
