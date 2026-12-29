"""The app's stylesheet (D-218) on a display of its own: its surfaces follow the
desktop turning dark or light, since a mix that lifts a surface in the dark sinks it
in the light. The colours compared are the theme's own, whatever theme is installed."""

from pathlib import Path

import pytest

from tests.app.conftest import DISPLAY

if isinstance(DISPLAY, str):
    pytest.skip(DISPLAY, allow_module_level=True)

from orfeo.entrypoints.app.ui import style
from orfeo.entrypoints.app.ui.gtk import Adw, Gdk, GLib, Gtk
from tests.app.test_window import settle

pytestmark = pytest.mark.filterwarnings(
    "ignore:'asyncio.get_event_loop_policy' is deprecated:DeprecationWarning"
)

PROBES = """
.probe-panel { color: var(--o-panel); }
.probe-view { color: var(--view-bg-color); }
.probe-window { color: var(--window-bg-color); }
"""
"""Surfaces as labels' colours: GTK reads a colour back, not a background."""


def colours() -> dict[str, Gdk.RGBA]:
    labels = {
        name: Gtk.Label(css_classes=[f"probe-{name}"]) for name in ("panel", "view", "window")
    }
    box = Gtk.Box()
    for label in labels.values():
        box.append(label)
    window = Gtk.Window(child=box)
    window.present()
    settle()
    found = {name: label.get_color() for name, label in labels.items()}
    window.destroy()
    return found


def test_the_raised_panel_is_the_view_in_the_light_and_the_window_in_the_dark() -> None:
    style.install()
    display = Gdk.Display.get_default()
    assert display is not None
    probes = Gtk.CssProvider()
    probes.load_from_string(PROBES)
    Gtk.StyleContext.add_provider_for_display(
        display, probes, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
    )
    manager = Adw.StyleManager.get_default()
    try:
        manager.set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
        light = colours()
        manager.set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        dark = colours()
    finally:
        manager.set_color_scheme(Adw.ColorScheme.DEFAULT)
        Gtk.StyleContext.remove_provider_for_display(display, probes)
    assert light["view"].to_string() != light["window"].to_string()
    assert light["panel"].to_string() == light["view"].to_string()
    assert dark["panel"].to_string() == dark["window"].to_string()


def test_the_display_reads_no_stylesheet_of_the_machine_s_own() -> None:
    """GTK loads `gtk-4.0/gtk.css` from the user's config directory: here that is the
    display's own empty one, so no colour compared depends on the machine's theme."""
    assert not isinstance(DISPLAY, str)
    config = Path(GLib.get_user_config_dir())
    assert config.is_relative_to(DISPLAY.runtime)
    assert not (config / "gtk-4.0").exists()
