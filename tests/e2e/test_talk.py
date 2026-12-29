"""The chat, the bandeja and the quick bar against the real daemon (D-212, D-215 to
D-217): a typed line heard as typed and undone, the demo plugin's harmless red intent
refused too soon, confirmed by click and cancelled, the bandeja's «No», the bar's dry
run and its Enter and Ctrl+Enter, a choice picked by click, and the daemon restarted
under the open window."""

import pytest

from orfeo.entrypoints.app.answers import items, table
from orfeo.entrypoints.app.chat_model import Choice, Question, Turn, Via
from orfeo.entrypoints.app.ui.gtk import Gdk, Gtk
from tests.e2e.conftest import Rig
from tests.e2e.fakes import Body
from tests.e2e.harness import App, button, buttons, entries, has_text, of_type

pytestmark = pytest.mark.filterwarnings(
    "ignore:'asyncio.get_event_loop_policy' is deprecated:DeprecationWarning"
)

RED_DETAIL = "red_test: notify-send --app-name=Orfeo -- Orfeo 'Red test confirmed'"
RED_ARGV = ["--app-name=Orfeo", "--", "Orfeo", "Red test confirmed"]


def chat_field(app: App) -> Gtk.Entry:
    return next(
        w
        for w in of_type(app.shell.window, Gtk.Entry)
        if w.get_placeholder_text() == app.strings.get("chat.placeholder")
    )


def send(app: App, line: str) -> None:
    app.act(lambda: app.shell.show("chat"))
    field = chat_field(app)
    app.type_in(field, line, "activate")


def talking(app: App) -> None:
    """The conversation loaded over a live stream, as it is a moment after the window
    opens: a card drawn before then is drawn again once the events come."""
    app.until(lambda: app.talk.ready and app.talk.connected, "the conversation loaded")


def history(rig: Rig) -> list[dict[str, object]]:
    return entries(rig.dirs.state / "orfeo" / "history.jsonl")


def turns(app: App, via: Via) -> list[Turn]:
    return [turn for turn in app.talk.thread.turns if turn.via is via]


def asking(app: App) -> Question | None:
    found = app.talk.thread.asking()
    return found if isinstance(found, Question) else None


def held(app: App) -> list[dict[str, object]]:
    items = app.ask({"cmd": "inbox"})["items"]
    assert isinstance(items, list)
    return [item for item in items if isinstance(item, dict)]  # pyright: ignore[reportUnknownVariableType]


def notified(rig: Rig) -> list[list[str]]:
    return rig.programs.called("notify-send")


def test_a_typed_line_is_heard_as_typed_and_its_action_undone_by_click(rig: Rig) -> None:
    app = rig.app
    send(app, "nota de prueba")
    app.until(lambda: app.observer.named("ran"), "the demo note run")
    typed = app.strings.get("via.typed")
    app.until(
        lambda: (
            any(has_text(w, typed) for w in of_type(app.shell.window, Gtk.Label))
            and buttons(app.shell.window, app.strings.get("chat.undo"))
        ),
        "the typed turn and its outcome card",
    )
    (turn,) = app.talk.thread.turns
    assert turn.via is Via.TYPED
    assert turn.text == "nota de prueba"
    assert has_text(app.shell.window, f"{typed} · {turn.at.strftime('%H:%M')}")
    assert has_text(
        app.shell.window, "notify-send --app-name=Orfeo -- Orfeo Nota de prueba del plugin"
    )
    (entry,) = history(rig)
    assert (entry["text"], entry["intent"], entry.get("via")) == (
        "nota de prueba",
        "demo_note",
        "typed",
    )
    assert app.observer.named("heard")[0].get("typed") is True
    app.click(button(app.shell.window, app.strings.get("chat.undo")))
    app.until(lambda: app.observer.named("undone"), "the note undone")
    app.until(lambda: has_text(app.shell.window, app.strings.get("chat.undone")), "the undo card")
    assert [argv[-1] for argv in notified(rig)] == ["Nota de prueba del plugin", "Nota deshecha"]


def test_a_red_action_in_the_chat_waits_for_a_click_after_the_grace(rig: Rig) -> None:
    app = rig.app
    window = app.shell.window
    confirm = app.strings.get("chat.question.confirm")
    talking(app)
    send(app, "prueba roja")

    def press_at_once() -> bool:
        found = buttons(window, confirm)
        if not found or asking(app) is None:
            return False
        # The app wakes the button only APPEAR_GRACE after the card shows; a click
        # forced through before then is the daemon's to refuse.
        assert not found[-1].get_sensitive()
        found[-1].emit("clicked")
        return True

    app.until(press_at_once, "the red question's card")
    too_soon = app.strings.get("inbox.too_soon")
    app.until(lambda: has_text(window, too_soon), "the daemon's too soon on the card")
    (item,) = held(app)
    assert (item["intent"], item["detail"]) == ("red_test", RED_DETAIL)
    assert notified(rig) == [] or all("Red test confirmed" not in a for a in notified(rig))
    app.until(lambda: button(window, confirm).get_sensitive(), "the button awake")
    app.click(button(window, confirm))
    app.until(lambda: app.observer.named("confirmed"), "the red action confirmed")
    app.until(lambda: has_text(window, app.strings.get("chat.question.confirmed")), "the card")
    assert held(app) == []
    assert notified(rig)[-1] == RED_ARGV
    clicked = [e for e in history(rig) if e.get("via") == "click"]
    assert len(clicked) == 1
    assert clicked[0]["intent"] == "confirm"

    send(app, "prueba roja")
    app.until(lambda: (q := asking(app)) is not None and q.held is not None, "the second question")
    no = app.strings.get("chat.question.no")
    app.until(lambda: bool(buttons(window, no)), "its «No»")
    app.click(button(window, no))
    app.until(lambda: app.observer.named("cancelled"), "the red action cancelled")
    app.until(lambda: has_text(window, app.strings.get("chat.question.cancelled")), "the card")
    assert held(app) == []
    assert [argv for argv in notified(rig) if argv == RED_ARGV] == [RED_ARGV]


def test_the_bandeja_shows_the_held_item_and_its_no_decides_it(rig: Rig) -> None:
    app = rig.app
    window = app.shell.window
    app.act(lambda: app.shell.show("inbox"))
    answer = app.ask({"cmd": "transcript", "text": "prueba roja", "typed": True})
    assert answer["outcome"] == "pending"
    app.until(lambda: has_text(window, RED_DETAIL), "the held item's card with its detail")
    (item,) = held(app)
    app.click(button(window, app.strings.get("inbox.no")))
    decided = app.strings.get("inbox.decided", n=1)
    app.until(lambda: has_text(window, decided), "the item under «Decididas hoy»")
    inbox = app.ask({"cmd": "inbox"})
    assert inbox["items"] == []
    (one,) = map(table, items(inbox["decided"]))
    assert (one["id"], one["decision"], one["via"]) == (item["id"], "denied", "click")
    assert not any(argv == RED_ARGV for argv in notified(rig))


def bar_preview(app: App, line: str) -> None:
    bar = app.open_bar()
    app.act(lambda: bar.entry.set_text(line))
    app.until(lambda: bar.bar.previewed == line, f"the preview of «{line}»")


def test_the_quick_bar_previews_without_running_then_enters_and_hands_to_the_chat(
    rig: Rig,
) -> None:
    app = rig.app
    talking(app)
    bar_preview(app, "prueba roja")
    assert app.bar is not None
    window = app.bar.window
    red = app.strings.get("bar.risk.red")
    chips = [w for w in of_type(window, Gtk.Label) if w.get_label() == red]
    assert len(chips) == 1
    assert chips[0].has_css_class("risk-red")
    assert has_text(window, "notify-send --app-name=Orfeo -- Orfeo Red test confirmed")
    bar_preview(app, "tira un dado")
    green = app.strings.get("bar.risk.green")
    chips = [w for w in of_type(window, Gtk.Label) if w.get_label() == green]
    assert len(chips) == 1
    assert chips[0].has_css_class("risk-green")
    app.turn(0.3)
    assert history(rig) == []
    assert held(app) == []
    assert not app.observer.named("heard")
    assert app.bar is not None
    app.type_in(app.bar.entry, "tira un dado", "activate")
    app.until(lambda: app.observer.named("answered"), "the line run as typed")
    app.until(lambda: has_text(window, "Ha salido un"), "the answer in the bar")
    assert [(e["text"], e.get("via")) for e in history(rig)] == [("tira un dado", "typed")]

    line = "pon un temporizador de 3 minutos"
    bar_preview(app, line)
    controllers = window.observe_controllers()
    keys = next(
        found
        for i in range(controllers.get_n_items())
        if isinstance(found := controllers.get_item(i), Gtk.EventControllerKey)
    )
    app.emit(keys, "key-pressed", Gdk.KEY_Return, 0, Gdk.ModifierType.CONTROL_MASK)
    app.until(
        lambda: app.bar is None and chat_field(app).get_text() == line, "the line in the chat"
    )
    app.turn(0.3)
    assert len(history(rig)) == 1
    assert app.ask({"cmd": "timers", "lang": "es"})["timers"] == []


def two_readings(body: Body) -> Body | None:
    """The slot LLM's answer for a line no template matches: two readings (D-069)."""
    if "alternative" not in str(body.get("format")):
        return None
    return {"intent": "demo_note", "alternative": "red_test", "language": "es"}


def test_a_choice_from_the_slot_llm_is_picked_by_click(rig: Rig) -> None:
    app = rig.app
    rig.ollama.chat = two_readings
    talking(app)
    send(app, "haz eso del plugin de prueba")
    app.until(
        lambda: isinstance(c := app.talk.thread.asking(), Choice) and c.held is not None,
        "the choice held",
    )
    choice = app.talk.thread.asking()
    assert isinstance(choice, Choice)
    first = app.strings.get("inbox.option", n=1, label=choice.options[0])
    app.until(lambda: bool(buttons(app.shell.window, first)), "the options on the card")
    app.until(lambda: button(app.shell.window, first).get_sensitive(), "the options awake")
    app.click(button(app.shell.window, first))
    app.until(lambda: app.observer.named("ran"), "the first reading run")
    picked = app.strings.get("chat.choice.picked", n=1, label=choice.options[0])
    app.until(lambda: has_text(app.shell.window, picked), "the card saying what was picked")
    assert [argv[-1] for argv in notified(rig)] == ["Nota de prueba del plugin"]
    clicked = [e for e in history(rig) if e.get("via") == "click"]
    assert [e["intent"] for e in clicked] == ["choose_option"]
    assert held(app) == []
    assert len(rig.ollama.chats()) == 1


def test_the_app_follows_the_daemon_down_and_back(rig: Rig) -> None:
    app = rig.app
    window = app.shell.window
    active, down = app.strings.get("status.active"), app.strings.get("status.down")
    app.until(lambda: has_text(window, active), "the daemon shown active")
    rig.daemon.stop()
    app.until(lambda: has_text(window, down) and not app.desk.state.up, "the daemon shown down")
    rig.daemon.start()
    app.until(lambda: has_text(window, active) and app.desk.state.up, "the daemon back", within=15)
    talking(app)
    send(app, "tira un dado")
    app.until(lambda: app.observer.named("answered"), "a line answered after the restart")
    app.until(lambda: has_text(window, "Ha salido un"), "the answer in the chat")
    assert [turn.text for turn in turns(app, Via.TYPED)] == ["tira un dado"]
