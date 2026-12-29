"""*Inicio*, *Tareas* and *Recordatorios* built for real (D-214), over a daemon that
answers only what it was set up for: the window opens on *Inicio*, a to-do checked or
acted on sends the daemon's phrase naming its listing, one typed is added and taken back,
and a timer is cancelled by `timer_cancel`'s phrase."""

import asyncio

import pytest

from tests.app.conftest import DISPLAY

if isinstance(DISPLAY, str):
    pytest.skip(DISPLAY, allow_module_level=True)

from orfeo.adapters.ipc.protocol import Json
from orfeo.entrypoints.app.day_desk import HOME, DayDesk, Read, day_of
from orfeo.entrypoints.app.ui.gtk import Gtk
from tests.app.test_window import Window, button, labels, settle
from tests.unit.app.answers import Reply
from tests.unit.app.day_answers import HISTORY, INBOX, STATUS_DAY, TIMERS, TODOS

pytestmark = pytest.mark.filterwarnings(
    "ignore:'asyncio.get_event_loop_policy' is deprecated:DeprecationWarning"
)

ASK_TODOS: dict[str, Json] = {"cmd": "todos", "lang": "es"}
HANDLED: dict[str, object] = {"ok": True, "outcome": "handled", "intent": "todo_done"}


def home_reads() -> list[tuple[dict[str, Json], Reply]]:
    return [
        ({"cmd": "status"}, STATUS_DAY),
        ({"cmd": "history", "limit": 8}, HISTORY),
        (ASK_TODOS, TODOS),
        ({"cmd": "inbox"}, INBOX),
    ]


def day(window: Window) -> DayDesk:
    return day_of(window.desk)


def pressed(text: str) -> dict[str, Json]:
    return {"cmd": "transcript", "text": text, "button": True, "listing": 4}


def test_the_window_opens_on_home_with_the_day_s_state() -> None:
    window = Window(*home_reads(), (pressed("la uno hecha"), HANDLED))
    asyncio.run(day(window).want(HOME))
    settle()
    shown = labels(window)
    for said in ("Micrófono", "Listo", "En pausa", "Otra app usa el micrófono: zoom"):
        assert said in shown
    assert "Para hoy" in shown
    assert "1 cosa espera tu respuesta" in shown
    assert "Una sesión de voz te pregunta algo." in shown
    assert "pagar la luz" in shown
    assert "llamar al banco" in shown
    assert "sacar la basura" not in shown
    assert "«sube el volumen»" in shown
    repeat = [
        w
        for w in window.widgets()
        if isinstance(w, Gtk.Button) and w.get_tooltip_text() == "Repetir"
    ]
    assert len(repeat) == 1
    today = [
        w
        for w in window.widgets()
        if isinstance(w, Gtk.CheckButton) and w.get_tooltip_text() == "«la uno hecha»"
    ]
    today[0].set_active(True)
    window.run_spawned()
    window.daemon.done()
    assert window.daemon.asked[-1] == pressed("la uno hecha")


def test_a_typed_to_do_is_added_and_taken_back_from_tareas() -> None:
    added: dict[str, object] = {"ok": True, "todo": 9, "title": "pagar", "undo_seconds": 60}
    window = Window(
        (ASK_TODOS, TODOS),
        ({"cmd": "todo_add", "title": "pagar el 15", "lang": "es", "listing": 4}, added),
        (ASK_TODOS, TODOS),
        ({"cmd": "todo_undo", "todo": 9, "listing": 4}, {"ok": True, "todo": 9}),
        (ASK_TODOS, TODOS),
    )
    window.shell.show("tasks")
    asyncio.run(day(window).want((Read.TODOS,)))
    settle()
    shown = labels(window)
    for said in ("Vencidos", "Hoy", "Esta semana", "Sin fecha", "pagar la luz"):
        assert said in shown
    assert "Por voz: «la uno hecha» · «la uno para mañana»" in shown
    field = next(
        w
        for w in window.widgets()
        if isinstance(w, Gtk.Entry)
        and (w.get_placeholder_text() or "").startswith("Añade una tarea")
    )
    field.set_text("pagar el 15")
    field.emit("activate")
    window.run_spawned()
    assert field.get_text() == ""
    assert "Añadido: «pagar»" in labels(window)
    button(window, "Deshacer").emit("clicked")
    window.run_spawned()
    window.daemon.done()


def test_a_picked_to_do_s_pane_acts_through_the_daemon_s_phrases() -> None:
    typed: dict[str, Json] = {"cmd": "transcript", "text": "pospónla al lunes", "typed": True}
    window = Window(
        (ASK_TODOS, TODOS),
        (pressed("la cuatro ábrela"), HANDLED),
        (pressed("la cuatro"), HANDLED),
        (typed, HANDLED),
    )
    window.shell.show("tasks")
    asyncio.run(day(window).want((Read.TODOS,)))
    settle()
    # Each section of the listing is a list of its own; a pick is a row of one of them.
    listing, row = next(
        (w, r)
        for w in window.widgets()
        if isinstance(w, Gtk.ListBox) and w.has_css_class("rows")
        if w.get_selection_mode() is Gtk.SelectionMode.SINGLE
        for r in (w.get_row_at_index(i) for i in range(12))
        if r is not None and r.get_selectable() and "Factura de octubre" in _texts(r)
    )
    listing.select_row(row)
    settle()
    shown = labels(window)
    assert "Viene de" in shown
    assert "Abrir correo" in [w.get_label() for w in window.widgets() if isinstance(w, Gtk.Button)]
    button(window, "Abrir correo").emit("clicked")
    window.run_spawned()
    move = next(
        w
        for w in window.widgets()
        if isinstance(w, Gtk.Entry)
        and (w.get_placeholder_text() or "").startswith("Dilo con tus palabras")
    )
    move.set_text("pospónla al lunes")
    move.emit("activate")
    window.run_spawned()
    window.daemon.done()
    assert window.daemon.asked[-3:] == [pressed("la cuatro ábrela"), pressed("la cuatro"), typed]


def test_the_reminders_are_listed_and_the_newest_cancelled_by_its_phrase() -> None:
    cancel: dict[str, Json] = {
        "cmd": "transcript",
        "text": "cancela el temporizador",
        "button": True,
    }
    window = Window(
        ({"cmd": "timers", "lang": "es"}, TIMERS),
        (cancel, {"ok": True, "outcome": "handled", "intent": "timer_cancel"}),
        ({"cmd": "timers", "lang": "es"}, TIMERS),
    )
    window.shell.show("reminders")
    asyncio.run(day(window).want((Read.TIMERS,)))
    settle()
    shown = labels(window)
    assert "Temporizador de 5 min" in shown
    assert "sacar la ropa" in shown
    shown_buttons = [w.get_label() for w in window.widgets() if isinstance(w, Gtk.Button)]
    assert "Cancelar todos" in shown_buttons
    button(window, "Cancelar").emit("clicked")
    window.run_spawned()
    window.daemon.done()


def _texts(widget: Gtk.Widget) -> str:
    found: list[str] = []
    stack: list[Gtk.Widget] = [widget]
    while stack:
        current = stack.pop()
        if isinstance(current, Gtk.Label):
            found.append(current.get_label())
        child = current.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    return " ".join(found)
