"""A section a later phase builds (D-210, D-219): says so calmly, and nothing more."""

from orfeo.entrypoints.app.ui.common import PageContext
from orfeo.entrypoints.app.ui.gtk import Gtk
from orfeo.entrypoints.app.ui.style import empty_state


def build_soon(context: PageContext, icon: str) -> Gtk.Widget:
    strings = context.strings
    soon = empty_state(icon, strings.get("soon.title"), strings.get("soon.body"))
    soon.set_vexpand(True)
    return soon
