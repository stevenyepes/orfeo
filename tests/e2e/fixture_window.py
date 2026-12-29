"""The window D-220's tests address by name: run as a program on the rig's Xvfb display,
it records every press and toggle to the JSON-lines file named by its first argument,
and creates the file named by its second once it is shown. Its controls cover the
cases: a plain button, two that share a word, two the red lexicon names, a check box,
a control a person calls a button that has no action to run, a list of mails, one
whose subject says "pagar" (D-225), and a form: a subject that holds a draft, a message
and a password (D-226).

The rig has no keyboard: the fake `wtype` writes each keystroke it is given to the
JSON-lines file named by the third argument, and the window types it into the widget
that has the focus, as a keyboard would, in place of the selection. Each change to a
field is recorded with the field's text, a password's without it."""

import json
import sys
from collections.abc import Callable
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
# The typelibs are generated at run time: only pygobject-stubs describes them.
from gi.repository import GLib, Gtk  # noqa: E402  # pyright: ignore[reportMissingModuleSource]

TITLE = "Fixture"
BUTTONS = ("Guardar", "Exportar PDF", "Exportar PNG", "Enviar", "Eliminar")
CHECK = "Recordar sesión"
NO_ACTION = "Ayuda"
MAILS = ("Ana: la reunión del lunes", "Luis: fotos del viaje", "Banco: pagar la tarjeta")
SUBJECT = "Asunto"
DRAFT = "Borrador"
MESSAGE = "Mensaje"
HIDDEN = "Contraseña"
KEYS_EVERY_MS = 20


def _typed(widget: Gtk.Widget | None, key: dict[str, str]) -> None:
    """One keystroke from the fake `wtype` into the focused widget, as a keyboard types:
    text in place of the selection, BackSpace the selection or the character before."""
    match widget:
        case Gtk.TextView():
            buffer = widget.get_buffer()
            if buffer.delete_selection(True, True) and "key" in key:
                return
            if "key" in key:
                end = buffer.get_iter_at_mark(buffer.get_insert())
                start = end.copy()
                if start.backward_char():
                    buffer.delete(start, end)
                return
            buffer.insert_at_cursor(key["type"])
        case Gtk.Text():
            selected = widget.get_selection_bounds()
            if selected:
                widget.delete_selection()
            position = widget.get_position()
            if "key" in key:
                if not selected and position > 0:
                    widget.delete_text(position - 1, position)
                return
            # The stubs leave Editable.insert_text untyped.
            _ = widget.insert_text(key["type"], position)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
            widget.set_position(position + len(key["type"]))
        case _:
            pass


def _form(kept: Callable[[dict[str, object]], None]) -> Gtk.Box:
    form = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    subject = Gtk.Entry(text=DRAFT)
    subject.update_property([Gtk.AccessibleProperty.LABEL], [SUBJECT])
    message = Gtk.TextView()
    message.update_property([Gtk.AccessibleProperty.LABEL], [MESSAGE])
    buffer = message.get_buffer()
    secret = Gtk.PasswordEntry()
    secret.update_property([Gtk.AccessibleProperty.LABEL], [HIDDEN])

    def subject_changed(_entry: Gtk.Entry) -> None:
        kept({"field": SUBJECT, "text": subject.get_text()})

    def message_changed(_buffer: Gtk.TextBuffer) -> None:
        start, end = buffer.get_start_iter(), buffer.get_end_iter()
        kept({"field": MESSAGE, "text": buffer.get_text(start, end, False)})

    def secret_changed(_entry: Gtk.PasswordEntry) -> None:
        kept({"field": HIDDEN, "changed": True})

    _ = subject.connect("changed", subject_changed)
    _ = buffer.connect("changed", message_changed)
    _ = secret.connect("changed", secret_changed)
    for field in (subject, message, secret):
        form.append(field)
    return form


def main(record: Path, ready: Path, keys: Path) -> None:
    def kept(entry: dict[str, object]) -> None:
        with record.open("a", encoding="utf-8") as out:
            _ = out.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def pressed(button: Gtk.Button) -> None:
        kept({"pressed": button.get_label()})

    def toggled(check: Gtk.CheckButton) -> None:
        kept({"toggled": check.get_label(), "active": check.get_active()})

    _ = Gtk.init_check()
    loop = GLib.MainLoop()
    window = Gtk.Window(title=TITLE, default_width=640, default_height=260)
    column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
    for label in BUTTONS:
        button = Gtk.Button(label=label)
        _ = button.connect("clicked", pressed)
        box.append(button)
    check = Gtk.CheckButton(label=CHECK)
    _ = check.connect("toggled", toggled)
    box.append(check)
    # A role and a name alone: GTK gives a Box no AT-SPI action, so it is a "button"
    # with nothing to press, as a custom widget drawn by hand often is.
    helper = Gtk.Box(accessible_role=Gtk.AccessibleRole.BUTTON)
    helper.append(Gtk.Label(label=NO_ACTION))
    helper.update_property([Gtk.AccessibleProperty.LABEL], [NO_ACTION])
    box.append(helper)
    column.append(box)
    # Rows as Gmail shows them: a row role with an action of its own. A GTK 4 list box
    # row has no AT-SPI action, as its check box has none (D-221).
    mails = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, accessible_role=Gtk.AccessibleRole.LIST)
    for subject in MAILS:
        row = Gtk.Button(label=subject, accessible_role=Gtk.AccessibleRole.ROW)
        _ = row.connect("clicked", pressed)
        mails.append(row)
    column.append(mails)
    form = _form(kept)
    column.append(form)
    window.set_child(column)
    read = [0]

    def keyboard() -> bool:
        if keys.exists():
            lines = keys.read_text(encoding="utf-8").splitlines()
            for line in lines[read[0] :]:
                key: dict[str, str] = json.loads(line)  # pyright: ignore[reportAny]
                _typed(window.get_focus(), key)
            read[0] = len(lines)
        return True

    _ = GLib.timeout_add(KEYS_EVERY_MS, keyboard)

    def closed(_window: Gtk.Window) -> bool:
        loop.quit()
        return False

    _ = window.connect("close-request", closed)
    window.present()
    ready.touch()
    loop.run()


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
