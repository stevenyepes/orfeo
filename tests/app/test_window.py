"""The app's window built for real (D-213), over a daemon that answers only what it was
set up for: the sections, each settings page drawn from the daemon's answers, a change
applied through `config_check` and `config_set`, a key emptied out of its field before
it reaches the keyring, and a plugin enabled as an edit."""

import asyncio
from collections.abc import Coroutine, Iterator

import pytest

from tests.app.conftest import DISPLAY

if isinstance(DISPLAY, str):
    pytest.skip(DISPLAY, allow_module_level=True)

from orfeo.adapters.ipc.protocol import Json
from orfeo.entrypoints.app.desk import Desk
from orfeo.entrypoints.app.strings import Lang, Strings
from orfeo.entrypoints.app.ui.gtk import Adw, GLib, Gtk
from orfeo.entrypoints.app.ui.window import Shell
from tests.unit.app.answers import CONFIG_GET, PROFILE, STATUS, Daemon, Reply

# PyGObject turns GLib's main loop by asking asyncio for its loop policy, which Python
# 3.14 deprecates; nothing here uses one.
pytestmark = pytest.mark.filterwarnings(
    "ignore:'asyncio.get_event_loop_policy' is deprecated:DeprecationWarning"
)

WEATHER: dict[str, object] = {
    "name": "weather",
    "root": "/p/weather",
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
        {"id": "weather_rain", "risk": "green", "phrases": {"es": "va a llover"}, "idle": "x"}
    ],
    "problems": [],
}
MAIL: dict[str, object] = {
    **WEATHER,
    "name": "mailspring",
    "root": "/p/mailspring",
    "enabled": False,
    "entry": None,
    "handler": False,
    "reaches": "local",
    "refused": [],
    "secrets": ["token"],
    "mcp": {"url": "http://127.0.0.1:2587/mcp", "auth": "bearer", "sign_in": "orfeo mcp login x"},
    "intents": [],
}
PLUGINS: dict[str, object] = {"ok": True, "plugins": [WEATHER, MAIL]}


def refreshed() -> list[tuple[dict[str, Json], Reply]]:
    return [
        ({"cmd": "config_get"}, CONFIG_GET),
        ({"cmd": "plugins"}, PLUGINS),
        ({"cmd": "status"}, STATUS),
        ({"cmd": "profile"}, PROFILE),
    ]


class Window:
    """The shell over a scripted daemon; what the widgets spawn is kept, to be run."""

    def __init__(self, *script: tuple[dict[str, Json], Reply]) -> None:
        self.daemon: Daemon = Daemon(*refreshed(), *script)
        self.desk: Desk = Desk(self.daemon, Strings(Lang.ES))
        self.spawned: list[Coroutine[None, None, None]] = []
        self.shell: Shell = Shell(None, self.desk, self.spawned.append)
        asyncio.run(self.desk.refresh())
        settle()

    def run_spawned(self) -> None:
        async def all_of(coroutines: list[Coroutine[None, None, None]]) -> None:
            for coroutine in coroutines:
                await coroutine

        # Cleared in place: the shell holds this list's `append`.
        while self.spawned:
            taken = list(self.spawned)
            self.spawned.clear()
            asyncio.run(all_of(taken))
            settle()

    def widgets(self) -> Iterator[Gtk.Widget]:
        return walk(self.shell.window)


def settle() -> None:
    """The main loop turned until nothing waits: a page redrawn after a change."""
    context = GLib.MainContext.default()
    while context.pending():
        _ = context.iteration(False)


def walk(widget: Gtk.Widget) -> Iterator[Gtk.Widget]:
    yield widget
    child = widget.get_first_child()
    while child is not None:
        yield from walk(child)
        child = child.get_next_sibling()


def labels(window: Window) -> list[str]:
    found: list[str] = []
    for widget in window.widgets():
        if isinstance(widget, Gtk.Label):
            found.append(widget.get_label())
        elif isinstance(widget, Adw.PreferencesRow):
            found.append(widget.get_title())
    return found


def entry(window: Window, title: str) -> Adw.EntryRow:
    return next(
        w for w in window.widgets() if isinstance(w, Adw.EntryRow) and w.get_title() == title
    )


def button(window: Window, label: str) -> Gtk.Button:
    return next(w for w in window.widgets() if isinstance(w, Gtk.Button) and w.get_label() == label)


def test_the_models_page_shows_each_layer() -> None:
    window = Window()
    window.shell.show("models")
    settle()
    shown = labels(window)
    for said in ("Inicio", "Bandeja", "Configuración", "Modelos", "Proveedores", "Plugins"):
        assert said in shown
    for layer in ("Interpretar", "Responder y actuar", "Dictado", "Pantalla", "Lector de correo"):
        assert layer in shown
    assert "orfeod activo" in shown
    assert entry(window, "Modelo").get_text() == "gemma3"
    assert "De la app · conf.d/90-ui.toml" in shown
    assert "De conf.d/10-llm.toml" in shown
    assert "cloud:big" in shown


def test_a_section_not_built_yet_says_so() -> None:
    window = Window()
    window.shell.show("notes")
    assert "Llega en una próxima fase" in labels(window)


def test_a_change_is_checked_set_and_read_again() -> None:
    edit: list[Json] = [{"op": "set", "path": "layers.slot.model", "value": "qwen3"}]
    window = Window(
        ({"cmd": "config_check", "edit": edit}, {"ok": True, "valid": True, "problems": []}),
        ({"cmd": "config_set", "edit": edit}, {"ok": True}),
        ({"cmd": "config_get"}, CONFIG_GET),
        ({"cmd": "plugins"}, PLUGINS),
    )
    window.shell.show("models")
    model = entry(window, "Modelo")
    model.set_text("qwen3")
    model.emit("apply")
    settle()
    assert "1 cambio sin aplicar" in labels(window)
    assert "Cambio pendiente" in labels(window)
    button(window, "Validar y aplicar").emit("clicked")
    window.run_spawned()
    window.daemon.done()
    assert len(window.desk.draft) == 0


def test_a_refused_change_shows_the_daemon_s_problem_under_its_field() -> None:
    edit: list[Json] = [{"op": "set", "path": "layers.slot.model", "value": "x"}]
    problem = "config.toml: layers.slot.model: no such model"
    window = Window(
        (
            {"cmd": "config_check", "edit": edit},
            {"ok": True, "valid": False, "problems": [problem, "privacy: elsewhere"]},
        ),
    )
    window.shell.show("models")
    model = entry(window, "Modelo")
    model.set_text("x")
    model.emit("apply")
    button(window, "Validar y aplicar").emit("clicked")
    window.run_spawned()
    shown = labels(window)
    assert problem in shown
    assert "privacy: elsewhere" in shown
    assert "El daemon no lo acepta; no se escribió nada." in shown


def test_a_typed_key_leaves_its_field_before_the_keyring_gets_it() -> None:
    reference = "secret:provider=box"
    candidate: dict[str, Json] = {
        "kind": "ollama",
        "base_url": "http://127.0.0.1:11434",
        "trust": "local",
        "api_key": reference,
    }
    written: list[Json] = [{"op": "set", "path": "providers.box", "value": candidate}]
    window = Window(
        (
            {"cmd": "secret_store", "name": "box", "value": "sk-typed"},
            {"ok": True, "reference": reference},
        ),
        ({"cmd": "config_check", "edit": written}, {"ok": True, "valid": True}),
        ({"cmd": "config_set", "edit": written}, {"ok": True}),
        ({"cmd": "config_get"}, CONFIG_GET),
    )
    window.shell.show("providers")
    settle()
    shown = labels(window)
    assert "Usado en: Interpretar (default), Responder y actuar (default)" in " ".join(shown)
    assert "Nuevo proveedor" in shown
    entry(window, "Nombre").set_text("box")
    key = entry(window, "Clave de API")
    key.set_text("sk-typed")
    button(window, "Guardar proveedor").emit("clicked")
    assert key.get_text() == ""
    window.run_spawned()
    window.daemon.done()
    assert entry(window, "Nombre").get_text() == ""


def test_plugins_are_listed_and_one_enabled_as_an_edit() -> None:
    window = Window()
    window.shell.show("plugins")
    settle()
    shown = labels(window)
    assert "weather" in shown
    assert "La política de privacidad no lo deja correr" in shown
    assert "«va a llover»" in shown
    switches = [w for w in window.widgets() if isinstance(w, Gtk.Switch)]
    plugin_switches = [s for s in switches if s.get_ancestor(Gtk.ListBoxRow) is not None]
    plugin_switches[1].set_active(True)
    settle()
    assert window.desk.draft.edit() == [
        {"op": "set", "path": "plugins.enabled", "value": ["~/plugins/weather", "/p/mailspring"]}
    ]
    plugin_list = next(
        w
        for w in window.widgets()
        if isinstance(w, Gtk.ListBox) and w.get_selection_mode() is Gtk.SelectionMode.SINGLE
        if w.has_css_class("rows")
    )
    row = plugin_list.get_row_at_index(1)
    assert row is not None
    plugin_list.select_row(row)
    settle()
    shown = labels(window)
    assert "token · Secreto" in shown
    assert "Necesita que inicies sesión: ejecuta «orfeo mcp login x»." in shown


@pytest.mark.parametrize("name", ["gaming"])
def test_a_profile_is_switched_from_the_sidebar_s_foot(name: str) -> None:
    window = Window(({"cmd": "profile", "name": name}, {**PROFILE, "profile": name}))
    button(window, name).emit("clicked")
    window.run_spawned()
    window.daemon.done()
    assert "Perfil: gaming" in labels(window)
