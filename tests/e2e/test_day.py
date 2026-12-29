"""*Tareas*, *Recordatorios* and *Inicio* against the real daemon (D-214): a to-do typed
with a date, taken back, put off and done; a timer set by a typed line and cancelled;
the home's tiles, a typed line in what was said, and «Repetir»."""

from datetime import datetime, timedelta

import pytest

from orfeo.entrypoints.app.ui.gtk import Adw, Gtk
from tests.e2e.conftest import Rig
from tests.e2e.harness import (
    App,
    button,
    entries,
    entry,
    has_text,
    of_type,
    shown_texts,
    walk,
)

pytestmark = pytest.mark.filterwarnings(
    "ignore:'asyncio.get_event_loop_policy' is deprecated:DeprecationWarning"
)

BANK = "llamar al banco el viernes a las 9"


def todos(app: App) -> list[dict[str, object]]:
    """The open to-dos as the daemon lists them."""
    listing = app.ask({"cmd": "todos", "lang": "es"})["listing"]
    assert isinstance(listing, dict)
    items = listing["items"]  # pyright: ignore[reportUnknownVariableType]
    assert isinstance(items, list)
    return [item for item in items if isinstance(item, dict)]  # pyright: ignore[reportUnknownVariableType]


def shown_todos(app: App) -> list[str]:
    listing = app.day.listing
    return [] if listing is None else [row.label for row in listing.rows]


def add(app: App, title: str) -> None:
    field = entry(app.shell.window, app.strings.get("todos.add.title"))
    app.type_in(field, title, "activate")


def pick(app: App, label: str) -> None:
    lists = of_type(app.shell.window, Gtk.ListBox)
    for listing in lists:
        for row in walk(listing):
            if isinstance(row, Gtk.ListBoxRow) and has_text(row, label) and row.get_selectable():
                app.act(lambda listing=listing, row=row: listing.select_row(row))
                return
    msg = f"no to-do «{label}» on screen"
    raise AssertionError(msg)


def test_a_to_do_typed_is_taken_back_put_off_and_done(rig: Rig) -> None:
    app = rig.app
    app.act(lambda: app.shell.show("tasks"))
    app.until(lambda: app.day.listing is not None, "the to-dos listed")
    add(app, BANK)
    app.until(lambda: shown_todos(app) == ["llamar al banco"], "the to-do listed")
    listing = app.day.listing
    assert listing is not None
    (row,) = listing.rows
    assert row.label == "llamar al banco"
    assert row.due
    today = datetime.now().astimezone()
    if today.weekday() == 4:
        # "el viernes" said on a Friday is a week out, which the list shows by its date.
        assert str((today + timedelta(days=7)).day) in row.due, row.due
    else:
        assert "viernes" in row.due or "9" in row.due, row.due
    assert has_text(app.shell.window, row.due)
    added = app.strings.get("todos.added", title="llamar al banco")
    assert has_text(app.shell.window, added)
    app.click(button(app.shell.window, app.strings.get("todos.undo")))
    app.until(lambda: shown_todos(app) == [], "the to-do taken back")
    assert todos(app) == []

    add(app, "comprar pan")
    app.until(lambda: shown_todos(app) == ["comprar pan"], "the second to-do")
    pick(app, "comprar pan")
    later = app.day.listing
    assert later is not None
    put_off = later.rows[0].action("later")
    assert put_off is not None
    app.click(button(app.shell.window, put_off.label))
    app.until(
        lambda: (
            (listing := app.day.listing) is not None
            and bool(listing.rows)
            and bool(listing.rows[0].due)
        ),
        "the to-do put off",
    )
    after = app.day.listing
    assert after is not None
    assert after.rows[0].due
    assert has_text(app.shell.window, after.rows[0].due)
    (open_one,) = todos(app)
    assert open_one["label"] == "comprar pan"
    assert open_one.get("due")
    pick(app, "comprar pan")
    done = after.rows[0].action("done")
    assert done is not None
    app.click(button(app.shell.window, done.label))
    app.until(lambda: shown_todos(app) == [], "the to-do done")
    assert todos(app) == []
    history = entries(rig.dirs.state / "orfeo" / "history.jsonl")
    assert [entry.get("intent") for entry in history][-2:] == ["todo_later", "todo_done"]


def typed(app: App, line: str) -> None:
    """A line typed into the chat and sent, as Enter sends it."""
    app.act(lambda: app.shell.show("chat"))
    field = next(
        w
        for w in of_type(app.shell.window, Gtk.Entry)
        if w.get_placeholder_text() == app.strings.get("chat.placeholder")
    )
    app.type_in(field, line, "activate")


def timers(app: App) -> list[object]:
    found = app.ask({"cmd": "timers", "lang": "es"})["timers"]
    assert isinstance(found, list)
    return found  # pyright: ignore[reportUnknownVariableType]


def test_a_timer_set_by_a_typed_line_counts_down_and_is_cancelled(rig: Rig) -> None:
    app = rig.app
    typed(app, "pon un temporizador de 5 minutos")
    app.until(
        lambda: len(app.observer.named("ran") + app.observer.named("handled")) > 0, "the timer set"
    )
    assert len(timers(app)) == 1
    app.act(lambda: app.shell.show("reminders"))
    title = app.strings.get("timers.timer", length=app.strings.get("timers.minutes", m=5))
    app.until(lambda: has_text(app.shell.window, title), "the timer on the page")
    row = next(r for r in of_type(app.shell.window, Gtk.ListBoxRow) if title in shown_texts(r))
    (due,) = [said for said in shown_texts(row) if said.startswith("Suena a las ")]
    assert " · en " in due, due
    app.click(button(app.shell.window, app.strings.get("timers.cancel_last")))
    app.until(lambda: has_text(app.shell.window, app.strings.get("timers.empty")), "no timer left")
    assert timers(app) == []


def test_home_shows_the_tiles_and_a_typed_line_which_is_repeated(rig: Rig) -> None:
    app = rig.app
    window = app.shell.window
    for tile in ("home.tile.mic", "home.tile.models"):
        app.until(lambda tile=tile: has_text(window, app.strings.get(tile)), f"the tile {tile}")
    assert has_text(window, app.strings.counted("home.models.count", 1, profile="default"))
    assert has_text(window, app.strings.get("home.audio.off"))
    typed(app, "tira un dado")
    app.until(lambda: app.observer.named("answered"), "the die rolled")
    app.act(lambda: app.shell.show("home"))
    line = "«tira un dado»"
    app.until(lambda: has_text(window, line), "the typed line in what was said")
    row = next(r for r in of_type(window, Adw.ActionRow) if r.get_title() == line)
    assert app.strings.get("home.said.typed") in (row.get_subtitle() or "")
    history = rig.dirs.state / "orfeo" / "history.jsonl"
    assert [(e["text"], e.get("via")) for e in entries(history)] == [("tira un dado", "typed")]
    again = next(
        w
        for w in walk(row)
        if isinstance(w, Gtk.Button) and w.get_tooltip_text() == app.strings.get("home.repeat")
    )
    app.click(again)
    app.until(lambda: len(app.observer.named("answered")) == 2, "the die rolled again")
    app.until(lambda: len(entries(history)) == 2, "the repeat recorded")
