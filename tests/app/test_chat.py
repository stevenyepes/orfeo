"""The chat page and the quick bar built for real (D-215), over a daemon that answers
only what it was set up for: a typed line sent, a voice turn and an answer drawn with
who answered, a red question confirmed by click, the ledger, and the bar's preview."""

import asyncio
import time
from collections.abc import Coroutine
from datetime import UTC, datetime

import pytest

from tests.app.conftest import DISPLAY

if isinstance(DISPLAY, str):
    pytest.skip(DISPLAY, allow_module_level=True)

from orfeo.adapters.ipc.async_client import Connected, Event
from orfeo.adapters.ipc.protocol import Json
from orfeo.entrypoints.app.bar_model import Bar, Debounce
from orfeo.entrypoints.app.desk import Desk
from orfeo.entrypoints.app.inbox_model import APPEAR_GRACE
from orfeo.entrypoints.app.strings import Lang, Strings
from orfeo.entrypoints.app.talk import Talk
from orfeo.entrypoints.app.ui.bar import QuickBar
from orfeo.entrypoints.app.ui.gtk import GLib, Gtk
from orfeo.entrypoints.app.ui.window import Shell
from tests.app.test_window import settle, walk
from tests.unit.app.answers import CONFIG_GET, PROFILE, STATUS, Daemon, Reply

pytestmark = pytest.mark.filterwarnings(
    "ignore:'asyncio.get_event_loop_policy' is deprecated:DeprecationWarning"
)

FRAMES_WITHIN = 8.0
AT = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
HELP: dict[str, object] = {
    "ok": True,
    "intents": [
        {"id": "undo", "phrases": ["deshaz"]},
        {"id": "timer_set", "phrases": ["pon un temporizador de <minutes> minutos"]},
    ],
}


class Chat:
    def __init__(self, *script: tuple[dict[str, Json], Reply]) -> None:
        self.daemon: Daemon = Daemon(
            ({"cmd": "config_get"}, CONFIG_GET),
            ({"cmd": "plugins"}, {"ok": True, "plugins": []}),
            ({"cmd": "status"}, STATUS),
            ({"cmd": "profile"}, PROFILE),
            ({"cmd": "history", "limit": 200}, {"ok": True, "entries": []}),
            ({"cmd": "help", "lang": "es"}, HELP),
            ({"cmd": "help", "lang": "en"}, HELP),
            *script,
        )
        self.desk: Desk = Desk(self.daemon, Strings(Lang.ES))
        self.talk: Talk = Talk(self.desk, clock=lambda: AT, monotonic=lambda: 10.0)
        self.spawned: list[Coroutine[None, None, None]] = []
        self.shell: Shell = Shell(None, self.desk, self.spawned.append, self.talk)
        asyncio.run(self.desk.refresh())
        asyncio.run(self.talk.heard(Connected()))
        self.shell.show("chat")
        self.shell.window.present()
        settle()

    def hear(self, *bodies: dict[str, object]) -> None:
        for body in bodies:
            asyncio.run(self.talk.heard(Event(body)))
        settle()

    def run_spawned(self) -> None:
        async def all_of(coroutines: list[Coroutine[None, None, None]]) -> None:
            for coroutine in coroutines:
                await coroutine

        while self.spawned:
            taken = list(self.spawned)
            self.spawned.clear()
            asyncio.run(all_of(taken))
            settle()


def labels(root: Gtk.Widget) -> list[str]:
    return [w.get_label() for w in walk(root) if isinstance(w, Gtk.Label)]


def button(root: Gtk.Widget, said: str) -> Gtk.Button:
    return next(
        w
        for w in walk(root)
        if isinstance(w, Gtk.Button) and (w.get_label() == said or said in labels(w))
    )


def test_a_typed_line_is_sent_and_the_thread_draws_voice_and_typed_turns() -> None:
    chat = Chat(
        (
            {"cmd": "transcript", "text": "qué es un quásar", "typed": True},
            {"ok": True, "outcome": "answered"},
        ),
    )
    window = chat.shell.window
    assert "Hoy" in labels(window)
    assert chat.talk.ui_wanted
    entry = next(
        w
        for w in walk(window)
        if isinstance(w, Gtk.Entry)
        and w.get_placeholder_text() == "Escribe o mantén F13 para hablar…"
    )
    entry.set_text("qué es un quásar")
    entry.emit("activate")
    assert entry.get_text() == ""
    chat.run_spawned()
    chat.daemon.done()
    chat.hear(
        {"event": "heard", "text": "qué es un quásar", "typed": True},
        {"event": "thinking", "layer": "agent", "trust": "local"},
        {
            "event": "answered",
            "intent": "ask_general",
            "question": "qué es un quásar",
            "answer": "Un núcleo galáctico muy brillante.",
            "trust": "local",
            "sources": [{"url": "https://es.wikipedia.org/wiki/Quasar", "title": "Cuásar"}],
        },
        {"event": "heard", "text": "abre firefox"},
        {"event": "ran", "intent": "app_open", "label": "Firefox abierto", "undo": True},
    )
    shown = labels(window)
    assert "Escrito · 09:30" in shown
    assert "Por voz · 09:30" in shown
    assert "Un núcleo galáctico muy brillante." in shown
    assert "Respondió Responder y actuar · qwen3" in shown
    assert "Cuásar" in shown
    assert "Firefox abierto" in shown
    assert "Qué salió de esta conversación" in shown
    assert "1 turno se quedó en las plantillas de esta máquina." in shown


def test_undo_and_a_source_send_the_daemon_s_phrases() -> None:
    chat = Chat(
        ({"cmd": "transcript", "text": "deshaz", "button": True}, {"ok": True}),
    )
    chat.hear(
        {"event": "heard", "text": "abre firefox"},
        {"event": "ran", "intent": "app_open", "label": "Firefox abierto", "undo": True},
    )
    button(chat.shell.window, "Deshacer").emit("clicked")
    chat.run_spawned()
    chat.daemon.done()


def test_a_red_question_is_confirmed_by_click_and_too_soon_stays_on_the_card() -> None:
    chat = Chat(
        (
            {"cmd": "inbox"},
            {"ok": True, "items": [{"id": "orfeo:1", "source": "orfeo", "kind": "confirm"}]},
        ),
        ({"cmd": "confirm", "held": "orfeo:1", "click": True}, {"ok": False, "error": "too soon"}),
    )
    chat.hear(
        {"event": "heard", "text": "reinicia el equipo"},
        {
            "event": "pending",
            "intent": "reboot",
            "label": "Reiniciar el equipo",
            "argv": ["systemctl", "reboot"],
            "seconds_left": 5,
        },
    )
    window = chat.shell.window
    shown = labels(window)
    assert "systemctl reboot" in shown
    assert "5 s para confirmar" in shown
    assert not button(window, "Confirmo").get_sensitive()
    button(window, "Confirmo").emit("clicked")
    chat.run_spawned()
    chat.daemon.done()
    assert "Demasiado pronto: espera medio segundo y vuelve a pulsar." in labels(window)
    assert any(w.get_label() == "Confirmo" for w in walk(window) if isinstance(w, Gtk.Button))


def test_a_choice_offers_a_button_per_option_that_wakes_then_sends_its_number() -> None:
    chat = Chat(
        (
            {"cmd": "inbox"},
            {"ok": True, "items": [{"id": "orfeo:9", "source": "orfeo", "kind": "choice"}]},
        ),
        (
            {"cmd": "confirm", "held": "orfeo:9", "click": True, "option": 2},
            {"ok": False, "error": "too soon"},
        ),
    )
    chat.hear(
        {"event": "heard", "text": "abre fire"},
        {"event": "choice", "intent": "app_open", "options": ["abrir Firefox", "abrir Files"]},
    )
    chat.run_spawned()
    window = chat.shell.window
    assert "¿Cuál querías?" in labels(window)
    second = button(window, "2. abrir Files")
    assert not second.get_sensitive()
    time.sleep(APPEAR_GRACE + 0.3)
    settle()
    assert second.get_sensitive()
    assert button(window, "1. abrir Firefox").get_sensitive()
    second.emit("clicked")
    chat.run_spawned()
    chat.daemon.done()
    assert "Demasiado pronto: espera medio segundo y vuelve a pulsar." in labels(window)
    assert any(w.get_label() == "2. abrir Files" for w in walk(window) if isinstance(w, Gtk.Button))


def test_a_choice_no_longer_open_keeps_its_options_as_pills_not_to_be_pressed() -> None:
    chat = Chat(
        (
            {"cmd": "inbox"},
            {"ok": True, "items": [{"id": "orfeo:9", "source": "orfeo", "kind": "choice"}]},
        ),
        ({"cmd": "inbox"}, {"ok": True, "items": []}),
    )
    chat.hear(
        {"event": "heard", "text": "abre fire"},
        {"event": "choice", "intent": "app_open", "options": ["abrir Firefox", "abrir Files"]},
        {"event": "cancelled", "intent": "app_open"},
    )
    chat.run_spawned()
    window = chat.shell.window
    for said in ("1. abrir Firefox", "2. abrir Files"):
        option = button(window, said)
        assert option.has_css_class("btn-tonal")
        assert not option.get_sensitive()


def test_an_attachment_says_how_far_it_goes_before_it_is_sent() -> None:
    chat = Chat()
    window = chat.shell.window
    toggle = next(
        w for w in walk(window) if isinstance(w, Gtk.ToggleButton) and "Selección" in labels(w)
    )
    toggle.set_active(True)
    settle()
    assert (
        "Irá a «Responder y actuar»: qwen3 en ollama (local). Tu política permite hasta: local."
        in labels(window)
    )


def test_the_quick_bar_previews_and_takes_a_line_to_the_chat() -> None:
    match: dict[str, object] = {
        "ok": True,
        "outcome": "match",
        "intent": "timer_set",
        "risk": "green",
        "label": "Temporizador de 5 minutos",
    }
    chat = Chat(
        ({"cmd": "history", "limit": 200}, {"ok": True, "entries": [{"text": "abre firefox"}]}),
        ({"cmd": "match", "text": "pon un temporizador de 5 minutos", "lang": "es"}, match),
    )
    taken: list[str] = []
    quick = QuickBar(
        None, chat.talk, chat.spawned.append, taken.append, Bar(chat.talk, Debounce(0.0))
    )
    quick.present()
    chat.run_spawned()
    assert "abre firefox" in labels(quick.window)
    quick.entry.set_text("pon un temporizador de 5 minutos")
    chat.run_spawned()
    shown = labels(quick.window)
    assert "verde" in shown
    assert "Temporizador de 5 minutos" in shown
    assert "Preguntar a Orfeo" in shown
    chat.daemon.done()
    quick.to_chat()
    assert taken == ["pon un temporizador de 5 minutos"]


def test_the_composer_s_round_button_holds_to_talk_until_there_is_something_to_send() -> None:
    chat = Chat(
        ({"cmd": "ptt_down", "mode": "command"}, {"ok": True}),
        ({"cmd": "ptt_up"}, {"ok": True}),
    )
    window = chat.shell.window
    mic = next(
        w
        for w in walk(window)
        if isinstance(w, Gtk.Button) and w.get_tooltip_text() == "Mantén pulsado para hablar"
    )
    send = next(
        w for w in walk(window) if isinstance(w, Gtk.Button) and w.get_tooltip_text() == "Enviar"
    )
    assert mic.get_visible()
    assert not send.get_visible()
    controllers = mic.observe_controllers()
    held = next(
        found
        for i in range(controllers.get_n_items())
        if isinstance(found := controllers.get_item(i), Gtk.GestureClick)
    )
    held.emit("pressed", 1, 0.0, 0.0)
    held.emit("released", 1, 0.0, 0.0)
    chat.run_spawned()
    chat.daemon.done()
    entry = next(w for w in walk(window) if isinstance(w, Gtk.Entry))
    entry.set_text("hola")
    settle()
    assert send.get_visible()
    assert not mic.get_visible()


def test_the_newest_turn_is_fully_on_screen_once_it_arrives() -> None:
    """The adjustment reading as at the bottom is not enough: the content must have been
    moved there too."""
    chat = Chat()
    window = chat.shell.window
    window.set_default_size(1000, 600)
    turned(0.3)
    for n in range(1, 7):
        chat.hear(
            {"event": "heard", "text": f"pon la nota {n}", "typed": True},
            {
                "event": "ran",
                "intent": "demo_note",
                "label": f"Nota {n}",
                "argv": ["notify-send", "--", "Orfeo", "Nota de prueba del plugin " * 3],
            },
        )
        turned(0.1)
    thread = next(w for w in walk(window) if w.has_css_class("thread"))
    scroll = thread.get_ancestor(Gtk.ScrolledWindow)
    assert isinstance(scroll, Gtk.ScrolledWindow)
    adjustment = scroll.get_vadjustment()
    newest = thread.get_last_child()
    assert newest is not None

    def bottom() -> float:
        _, bounds = newest.compute_bounds(scroll)
        return bounds.get_y() + bounds.get_height()

    def settled() -> bool:
        at_bottom = adjustment.get_upper() - adjustment.get_page_size()
        return (
            adjustment.get_upper() > adjustment.get_page_size()
            and adjustment.get_value() == at_bottom
            and bottom() <= scroll.get_height()
        )

    # Broadway paints a frame about once a second.
    end = time.monotonic() + FRAMES_WITHIN
    while not settled() and time.monotonic() < end:
        turned(0.05)
    assert adjustment.get_upper() > adjustment.get_page_size()
    assert adjustment.get_value() == adjustment.get_upper() - adjustment.get_page_size()
    assert bottom() <= scroll.get_height(), (bottom(), scroll.get_height())


def turned(seconds: float) -> None:
    """The main loop turned for a while: layout runs on the frame clock, not when idle."""
    context = GLib.MainContext.default()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while context.pending():
            _ = context.iteration(False)
        time.sleep(0.01)
