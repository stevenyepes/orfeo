"""*Bandeja* built for real (D-216), over a daemon that answers only what it was set up
for: a card per held item with its exact action, buttons that wake only after the card
has been shown long enough, a «No» sent as a click by id, a refusal that keeps the card,
the tabs by source, today's decided items and the sidebar's count."""

import time

import pytest

from tests.app.conftest import DISPLAY

if isinstance(DISPLAY, str):
    pytest.skip(DISPLAY, allow_module_level=True)

import asyncio

from orfeo.entrypoints.app.inbox_model import (
    APPEAR_GRACE,
    Card,
    cancel_request,
    card_of,
    confirm_request,
)
from orfeo.entrypoints.app.ui.gtk import Gtk
from tests.app.test_window import Window, button, labels, settle
from tests.unit.app.test_inbox_model import DECIDED, QUESTION, RED, SIGN_IN, TOOL

pytestmark = pytest.mark.filterwarnings(
    "ignore:'asyncio.get_event_loop_policy' is deprecated:DeprecationWarning"
)

LISTED: dict[str, object] = {"ok": True, "items": [RED, TOOL, QUESTION, SIGN_IN], "decided": []}
AFTER: dict[str, object] = {
    "ok": True,
    "items": [TOOL, QUESTION, SIGN_IN],
    "decided": [{**DECIDED, "id": RED["id"]}],
}


def card(raw: dict[str, object]) -> Card:
    found = card_of(raw)
    assert found is not None
    return found


def buttons(window: Window, label: str) -> list[Gtk.Button]:
    return [w for w in window.widgets() if isinstance(w, Gtk.Button) and w.get_label() == label]


def opened(window: Window) -> None:
    asyncio.run(window.desk.inbox.refresh())
    window.shell.show("inbox")
    settle()


def woken() -> None:
    time.sleep(APPEAR_GRACE + 0.3)
    settle()


def test_each_held_item_is_a_card_with_its_action_and_why_it_waits() -> None:
    window = Window(({"cmd": "inbox"}, LISTED))
    opened(window)
    shown = labels(window)
    for said in (
        "Bandeja",
        "Todo lo que espera tu permiso, venga de donde venga.",
        "Claude Code · sesión orfeo (en segundo plano)",
        "systemctl reboot",
        "rm -rf build",
        "roja",
        "permiso",
        "Es una acción roja: no corre sin tu «confirmo».",
        "Plugin · mailspring",
        "orfeo mcp login mailspring",
        "en cola",
    ):
        assert said in shown, said
    assert "4" in shown
    window.daemon.done()


def test_a_card_s_buttons_wake_only_after_it_has_been_shown() -> None:
    window = Window(({"cmd": "inbox"}, LISTED))
    opened(window)
    confirm = button(window, "Confirmo")
    assert not confirm.get_sensitive()
    woken()
    assert confirm.get_sensitive()
    assert button(window, "Permitir").get_sensitive()
    queued = button(window, "1. Reiniciar")
    assert not queued.get_sensitive()


def test_no_is_a_click_by_id_and_the_card_goes_to_decided_today() -> None:
    window = Window(
        ({"cmd": "inbox"}, LISTED),
        (cancel_request(card(RED).id), {"ok": True, "outcome": "cancelled", "intent": "reboot"}),
        ({"cmd": "inbox"}, AFTER),
    )
    opened(window)
    buttons(window, "No")[0].emit("clicked")
    window.run_spawned()
    window.daemon.done()
    shown = labels(window)
    assert "systemctl reboot" not in shown
    assert "Decididas hoy · 1" in shown
    assert "Denegada con un clic · 10:42" in shown
    assert "3" in labels(window)


def test_a_click_the_daemon_finds_too_soon_keeps_the_card() -> None:
    window = Window(
        ({"cmd": "inbox"}, LISTED),
        (confirm_request(card(TOOL).id), {"ok": False, "error": "too soon"}),
        ({"cmd": "inbox"}, LISTED),
    )
    opened(window)
    woken()
    button(window, "Permitir").emit("clicked")
    window.run_spawned()
    window.daemon.done()
    assert "rm -rf build" in labels(window)


def test_the_tabs_show_one_source_at_a_time() -> None:
    window = Window(({"cmd": "inbox"}, LISTED))
    opened(window)
    tab = next(
        w
        for w in window.widgets()
        if isinstance(w, Gtk.ToggleButton) and w.get_label() == "Plugins"
    )
    tab.set_active(True)
    settle()
    shown = labels(window)
    assert "orfeo mcp login mailspring" in shown
    assert "systemctl reboot" not in shown
    assert "rm -rf build" not in shown
