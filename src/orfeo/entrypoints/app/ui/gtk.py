"""GTK 4 and libadwaita, the versions the app is written for, loaded once: every
widget module imports them from here. PyGObject is the `app` extra (D-213), so this
module is imported only once `orfeo app` has checked it is installed."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

# The typelibs are generated at run time: only pygobject-stubs describes them.
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402  # pyright: ignore[reportMissingModuleSource]

__all__ = ["Adw", "GLib", "Gdk", "Gio", "Gtk"]
