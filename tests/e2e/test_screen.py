"""Controls on screen by name (D-220), against the fixture window on its own bus: G0
points (`point_at`), G1 presses through the control's own action (`press_control`).
Each starts with the dry-run match; `test_screen_rig.py` says the rig itself works.

The daemon finds the window by the fake `hyprctl activewindow -j` (the fixture's pid,
at `AT`) and reads its tree off the screen's bus. A box is the control's own in window
coordinates offset by `AT`; the history keeps the target as said, never the tree."""

import json
import time

import pytest

from tests.e2e.conftest import Rig
from tests.e2e.harness import App, entries
from tests.e2e.screen import AT, Screen

pytestmark = [
    pytest.mark.filterwarnings(
        "ignore:'asyncio.get_event_loop_policy' is deprecated:DeprecationWarning"
    ),
]

OTHER_NAMES = ("Exportar", "Enviar", "Eliminar", "Recordar", "Ayuda")


def matched(app: App, line: str, intent: str, risk: str) -> None:
    found = app.ask({"cmd": "match", "text": line, "lang": "es"})
    assert (found.get("outcome"), found.get("intent"), found.get("risk")) == (
        "match",
        intent,
        risk,
    ), found


def say(app: App, line: str) -> dict[str, object]:
    return app.ask({"cmd": "transcript", "text": line, "typed": True})


def history(rig: Rig) -> list[dict[str, object]]:
    return entries(rig.dirs.state / "orfeo" / "history.jsonl")


def on_screen(screen: Screen, name: str) -> list[int]:
    box = screen.control(name, "button")["box"]
    assert isinstance(box, list)
    x, y, width, height = (int(v) for v in box)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return [AT[0] + x, AT[1] + y, width, height]


def told(app: App, word: str) -> bool:
    """An event other than `heard` that says `word`: what the user is told."""
    return any(
        event.get("event") != "heard" and word in json.dumps(event, ensure_ascii=False)
        for event in app.observer.events
    )


def kept_nothing_else(rig: Rig, *names: str) -> None:
    kept = json.dumps(history(rig), ensure_ascii=False)
    for name in names:
        assert name not in kept, (name, kept)


# --- G0: pointing --------------------------------------------------------------------


def test_where_is_a_control_points_at_its_box_and_presses_nothing(
    screen_rig: Rig, screen: Screen
) -> None:
    app = screen_rig.app
    matched(app, "¿dónde está el botón Guardar?", "point_at", "green")
    _ = say(app, "¿dónde está el botón Guardar?")
    app.until(lambda: app.observer.named("pointed"), "the pointed event")
    (event,) = app.observer.named("pointed")
    assert event["label"] == "Guardar"
    assert event["boxes"] == [{"n": 1, "box": on_screen(screen, "Guardar")}]
    app.turn(0.5)
    assert screen.pressed() == []
    assert ["activewindow", "-j"] in screen_rig.programs.called("hyprctl")
    assert history(screen_rig)[-1]["intent"] == "point_at"
    kept_nothing_else(screen_rig, *OTHER_NAMES)


def test_two_controls_that_share_a_word_are_pointed_at_numbered(
    screen_rig: Rig, screen: Screen
) -> None:
    app = screen_rig.app
    matched(app, "señala Exportar", "point_at", "green")
    _ = say(app, "señala Exportar")
    app.until(lambda: app.observer.named("pointed"), "the pointed event")
    (event,) = app.observer.named("pointed")
    assert event["boxes"] == [
        {"n": 1, "box": on_screen(screen, "Exportar PDF")},
        {"n": 2, "box": on_screen(screen, "Exportar PNG")},
    ]
    assert screen.pressed() == []


def test_a_name_nothing_on_screen_carries_is_told_and_nothing_is_pointed(
    screen_rig: Rig, screen: Screen
) -> None:
    app = screen_rig.app
    matched(app, "¿dónde está el botón Imprimir?", "point_at", "green")
    _ = say(app, "¿dónde está el botón Imprimir?")
    app.until(lambda: told(app, "Imprimir"), "being told nothing carries that name")
    assert app.observer.named("pointed") == []
    assert screen.pressed() == []


# --- G1: pressing by name ------------------------------------------------------------


def test_press_runs_the_controls_own_action(screen_rig: Rig, screen: Screen) -> None:
    app = screen_rig.app
    matched(app, "pulsa Guardar", "press_control", "yellow")
    _ = say(app, "pulsa Guardar")
    assert screen.pressed_at_least(1) == [{"pressed": "Guardar"}]
    app.until(lambda: told(app, "Pulsé «Guardar»"), "being told it was pressed")
    entry = history(screen_rig)[-1]
    assert (entry["text"], entry["intent"]) == ("pulsa Guardar", "press_control")
    kept_nothing_else(screen_rig, *OTHER_NAMES)


def test_an_ambiguous_press_points_at_each_and_presses_none_until_named_whole(
    screen_rig: Rig, screen: Screen
) -> None:
    """D-223: several by that name are pointed at, numbered, and none pressed; the
    whole name presses the one. "la dos" is not taken yet."""
    app = screen_rig.app
    matched(app, "pulsa Exportar", "press_control", "yellow")
    _ = say(app, "pulsa Exportar")
    app.until(lambda: app.observer.named("pointed"), "the numbered rings")
    (event,) = app.observer.named("pointed")
    assert [box["n"] for box in event["boxes"]] == [1, 2]  # pyright: ignore[reportUnknownVariableType, reportGeneralTypeIssues]
    assert told(app, "No pulsé nada")
    app.turn(0.3)
    assert screen.pressed() == []
    _ = say(app, "pulsa Exportar PNG")
    assert screen.pressed_at_least(1) == [{"pressed": "Exportar PNG"}]


def test_a_press_the_red_lexicon_names_is_held_until_confirmed(
    screen_rig: Rig, screen: Screen
) -> None:
    app = screen_rig.app
    matched(app, "pulsa Enviar", "press_control", "yellow")
    answer = say(app, "pulsa Enviar")
    assert answer["outcome"] == "pending"
    items = app.ask({"cmd": "inbox"})["items"]
    assert isinstance(items, list)
    (item,) = items  # pyright: ignore[reportUnknownVariableType]
    assert isinstance(item, dict)
    assert (item["intent"], item["risk"]) == ("press_control", "red")
    ask = str(item["ask"])  # pyright: ignore[reportUnknownArgumentType]
    assert all(word in ask for word in ("Fixture", "botón", "Enviar")), ask
    app.turn(0.6)
    assert screen.pressed() == []
    _ = app.ask({"cmd": "confirm", "held": item["id"], "click": True})
    assert screen.pressed_at_least(1) == [{"pressed": "Enviar"}]


def test_a_control_with_no_action_is_refused(screen_rig: Rig, screen: Screen) -> None:
    app = screen_rig.app
    matched(app, "pulsa Ayuda", "press_control", "yellow")
    _ = say(app, "pulsa Ayuda")
    app.until(lambda: told(app, "ratón"), "being told it needs the mouse")
    assert screen.pressed() == []


def test_a_gtk4_check_box_is_refused_until_the_pointer(screen_rig: Rig, screen: Screen) -> None:
    """GTK 4 gives a check box no AT-SPI action (`test_screen_rig.py`), so ticking one
    waits for G2's pointer, as any control without an action does."""
    app = screen_rig.app
    matched(app, "marca la casilla Recordar sesión", "press_control", "yellow")
    _ = say(app, "marca la casilla Recordar sesión")
    app.until(lambda: told(app, "ratón"), "being told it needs the mouse")
    assert screen.pressed() == []


# --- G1b: a place in a list (D-225) ---------------------------------------------------

MAILS = ("Ana: la reunión del lunes", "Luis: fotos del viaje", "Banco: pagar la tarjeta")


def test_a_place_in_the_list_presses_that_item_and_keeps_its_place_not_its_text(
    screen_rig: Rig, screen: Screen
) -> None:
    app = screen_rig.app
    matched(app, "pulsa el segundo correo", "press_control", "yellow")
    _ = say(app, "pulsa el segundo correo")
    assert screen.pressed_at_least(1) == [{"pressed": MAILS[1]}]
    app.until(lambda: told(app, "Pulsé el 2 de 3"), "being told its place")
    assert history(screen_rig)[-1]["detail"] == "pressed row 2 of 3"
    kept_nothing_else(screen_rig, "Luis", "fotos", *MAILS)


def test_abre_el_ultimo_opens_the_last_and_its_subject_holds_nothing(
    screen_rig: Rig, screen: Screen
) -> None:
    """The last mail's subject says "pagar": a list's text is content, never the red
    lexicon's."""
    app = screen_rig.app
    matched(app, "abre el último", "press_control", "yellow")
    _ = say(app, "abre el último")
    assert screen.pressed_at_least(1) == [{"pressed": MAILS[2]}]
    kept_nothing_else(screen_rig, *MAILS)


def test_a_place_past_the_list_is_told_and_nothing_pressed(screen_rig: Rig, screen: Screen) -> None:
    app = screen_rig.app
    _ = say(app, "pulsa el quinto correo")
    app.until(lambda: told(app, "La lista solo tiene 3"), "being told the list's length")
    assert screen.pressed() == []


# --- F1: filling a form (D-226) -------------------------------------------------------


def field_text(screen: Screen, name: str, wanted: str) -> None:
    """Wait until the fixture recorded `name` holding `wanted` last."""
    deadline = time.monotonic() + 5
    last: object = None
    while time.monotonic() < deadline:
        changes = [one for one in screen.pressed() if one.get("field") == name]
        last = changes[-1].get("text") if changes else None
        if last == wanted:
            return
        time.sleep(0.02)
    msg = f"{name} holds {last!r}, not {wanted!r}"
    raise AssertionError(msg)


def test_a_field_is_filled_by_name_said_by_name_and_its_text_is_kept_out(
    screen_rig: Rig, screen: Screen
) -> None:
    app = screen_rig.app
    matched(app, "en el asunto pon reunión urgente", "fill_field", "yellow")
    _ = say(app, "en el asunto pon reunión urgente")
    field_text(screen, "Asunto", "reunión urgente")
    app.until(lambda: told(app, "Escrito en «Asunto»"), "being told the field was filled")
    entry = history(screen_rig)[-1]
    assert (entry["intent"], entry["detail"]) == ("fill_field", "filled text 'Asunto'")
    kept_nothing_else(screen_rig, "reunión", "urgente", "Borrador")
    assert not told(app, "urgente")


def test_deshaz_puts_back_what_the_field_held(screen_rig: Rig, screen: Screen) -> None:
    app = screen_rig.app
    _ = say(app, "en el asunto pon prueba")
    field_text(screen, "Asunto", "prueba")
    _ = say(app, "deshaz")
    field_text(screen, "Asunto", "Borrador")
    kept_nothing_else(screen_rig, "prueba", "Borrador")


def test_anade_adds_to_what_a_text_area_holds(screen_rig: Rig, screen: Screen) -> None:
    app = screen_rig.app
    _ = say(app, "en el mensaje escribe hola")
    field_text(screen, "Mensaje", "hola")
    matched(app, "añade nos vemos al mensaje", "fill_field", "yellow")
    _ = say(app, "añade nos vemos al mensaje")
    field_text(screen, "Mensaje", "hola nos vemos")
    app.until(lambda: told(app, "Añadido a «Mensaje»"), "being told it was added")


def test_a_password_field_is_refused_and_left_alone(screen_rig: Rig, screen: Screen) -> None:
    app = screen_rig.app
    _ = say(app, "en la contraseña pon hunter2")
    app.until(lambda: told(app, "contraseñas no las escribo"), "being told passwords are refused")
    assert [one for one in screen.pressed() if one.get("field") == "Contraseña"] == []
    kept_nothing_else(screen_rig, "hunter2")


# --- F1b: the held form (D-226) -------------------------------------------------------


def test_a_held_form_takes_a_field_named_then_its_value(screen_rig: Rig, screen: Screen) -> None:
    app = screen_rig.app
    _ = say(app, "en el asunto pon reunión")
    field_text(screen, "Asunto", "reunión")
    _ = say(app, "Mensaje: llego a las tres.")
    field_text(screen, "Mensaje", "llego a las tres")
    entry = history(screen_rig)[-1]
    assert (entry["intent"], entry["layer"], entry["detail"]) == (
        "fill_field",
        "form",
        "filled text 'Mensaje'",
    )
    _ = say(app, "qué he puesto")
    app.until(
        lambda: told(app, "Has rellenado «Asunto» y «Mensaje»."), "being told the fields filled"
    )
    kept_nothing_else(screen_rig, "reunión", "llego", "tres")
