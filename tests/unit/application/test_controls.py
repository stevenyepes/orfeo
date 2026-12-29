from orfeo.application.controls import FieldStep, FillField, PointAtReply, PressControl, TypedFields
from orfeo.application.ports import Failure, Fill, Press, Reply, Steps
from orfeo.domain.apps import Window
from orfeo.domain.catalog import Match
from orfeo.domain.controls import Control, ControlRole, Pointed, Pressable, Seen
from orfeo.domain.dictation import Key
from orfeo.domain.intent import Handler
from orfeo.domain.screen import Region
from orfeo.domain.slots import TextSlot
from tests.factories import make_intent

POINT_AT = make_intent(
    "point_at",
    action=Handler("orfeo.screen:point"),
    slots={"target": TextSlot(name="target")},
    templates={},
)
WINDOW = Region(200, 100, 600, 300)
SAVE = Control("Guardar", ControlRole.BUTTON, Region(10, 10, 80, 30), actions=1)
PDF = Control("Exportar PDF", ControlRole.BUTTON, Region(100, 10, 120, 30), actions=1)
PNG = Control("Exportar PNG", ControlRole.BUTTON, Region(230, 10, 120, 30), actions=1)


class OneRead:
    """Answers one read with what it was given; a second read is a test error."""

    def __init__(self, seen: Seen | Failure) -> None:
        self._seen: Seen | Failure | None = seen

    def read(self) -> Seen | Failure:
        seen, self._seen = self._seen, None
        assert seen is not None, "read twice"
        return seen


class NoRead:
    def read(self) -> Seen | Failure:
        raise AssertionError("the screen was read")


def point(said: object, seen: Seen | Failure, language: str = "es") -> Reply | Failure:
    slots = {} if said is None else {"target": said}
    return PointAtReply(OneRead(seen)).resolve(Match(POINT_AT, slots, language))  # pyright: ignore[reportArgumentType]


def test_one_control_is_pointed_at_by_its_box_on_screen() -> None:
    assert point("Guardar", Seen(WINDOW, "Fixture", (SAVE, PDF))) == Reply(
        "Guardar, arriba a la izquierda.",
        pointed=Pointed("Guardar", (Region(210, 110, 80, 30),)),
    )


def test_several_are_numbered_in_words_and_in_boxes() -> None:
    reply = point("Exportar", Seen(WINDOW, "Fixture", (SAVE, PDF, PNG)), "en")
    assert reply == Reply(
        "There are 2: 1 Exportar PDF, 2 Exportar PNG.",
        pointed=Pointed("Exportar", (Region(300, 110, 120, 30), Region(430, 110, 120, 30))),
    )


def test_nothing_named_fails_with_the_target_and_none_of_the_rest() -> None:
    failure = point("Imprimir", Seen(WINDOW, "Fixture", (SAVE, PDF)))
    assert isinstance(failure, Failure)
    assert failure.message == "nothing on screen is called 'Imprimir'"
    assert failure.said == "Nada en pantalla se llama «Imprimir»."
    assert "Guardar" not in failure.message + failure.said


def test_a_window_that_cannot_be_read_says_so_and_keeps_why() -> None:
    failure = point("Guardar", Failure("process 7 is not on the accessibility bus"), "en")
    assert isinstance(failure, Failure)
    assert failure.message == "process 7 is not on the accessibility bus"
    assert failure.said == "I can't read this window's controls."


def test_no_target_reads_nothing() -> None:
    for said in (None, "  ", 3):
        slots = {} if said is None else {"target": said}
        failure = PointAtReply(NoRead()).resolve(Match(POINT_AT, slots, "es"))
        assert isinstance(failure, Failure)


# --- press_control (D-223) -------------------------------------------------------------

PRESS_CONTROL = make_intent(
    "press_control",
    action=Handler("orfeo.screen:press"),
    slots={"target": TextSlot(name="target")},
    templates={},
)
SEND = Control("Enviar", ControlRole.BUTTON, Region(10, 50, 80, 30), actions=1, path=(0, 4))


def press(said: str, seen: Seen | Failure, language: str = "es") -> Press | Reply | Failure:
    return PressControl(OneRead(seen)).resolve(Match(PRESS_CONTROL, {"target": said}, language))


def test_one_control_is_the_press_with_its_process_place_and_window() -> None:
    assert press("Enviar", Seen(WINDOW, "Fixture", (SAVE, SEND), pid=42)) == Press(
        Pressable(42, (0, 4), "Enviar", ControlRole.BUTTON, window="Fixture")
    )


def test_several_are_pointed_at_and_none_pressed() -> None:
    placed = tuple(
        Control(c.name, c.role, c.box, actions=1, path=(0, n)) for n, c in enumerate((PDF, PNG))
    )
    reply = press("Exportar", Seen(WINDOW, "Fixture", placed, pid=42), "en")
    assert reply == Reply(
        "There are 2: 1 Exportar PDF, 2 Exportar PNG. I pressed nothing; say which by name.",
        pointed=Pointed("Exportar", (Region(300, 110, 120, 30), Region(430, 110, 120, 30))),
    )


def test_a_disabled_control_or_one_with_no_action_is_refused_in_words() -> None:
    greyed = Control("Enviar", ControlRole.BUTTON, actions=1, path=(0, 1), enabled=False)
    inert = Control("Recordar", ControlRole.CHECK_BOX, path=(0, 2))
    for control, message, said in (
        (greyed, "button 'Enviar' is disabled", "«Enviar» está desactivado."),
        (
            inert,
            "check box 'Recordar' has no action to run",
            "«Recordar» no se puede pulsar sin mover el ratón.",
        ),
    ):
        failure = press(control.name, Seen(WINDOW, "Fixture", (control,), pid=42))
        assert isinstance(failure, Failure)
        assert (failure.message, failure.said) == (message, said)


def test_a_control_whose_process_is_unknown_is_not_pressed() -> None:
    failure = press("Enviar", Seen(WINDOW, "Fixture", (SEND,)))
    assert isinstance(failure, Failure)
    assert failure.message == "the control's process or place in the tree is not known"


def test_a_press_without_a_target_reads_nothing() -> None:
    failure = PressControl(NoRead()).resolve(Match(PRESS_CONTROL, {}, "es"))
    assert isinstance(failure, Failure)
    assert failure.message == "press_control needs a target"


def test_abre_el_primer_correo_fills_the_place_and_presses_the_first_row() -> None:
    first = Control("Ana: hola", ControlRole.ROW, Region(0, 0, 100, 20), actions=1, path=(0, 2, 0))
    second = Control(
        "Luis: fotos", ControlRole.ROW, Region(0, 20, 100, 20), actions=1, path=(0, 2, 1)
    )
    seen = Seen(WINDOW, "Gmail", (SAVE, first, second), pid=42)
    for place, picked in (("1", first), ("-1", second)):
        pressed = PressControl(OneRead(seen)).resolve(Match(PRESS_CONTROL, {"place": place}, "es"))
        assert isinstance(pressed, Press)
        assert pressed.control.path == picked.path
        assert pressed.control.private


def test_a_row_refused_says_its_place_not_its_text() -> None:
    inert = Control("Banco: pagar", ControlRole.ROW, Region(0, 0, 100, 20), path=(0, 2, 0))
    failure = press("el primer correo", Seen(WINDOW, "Gmail", (inert,), pid=42))
    assert isinstance(failure, Failure)
    assert (failure.message, failure.said) == (
        "row 1 of 1 has no action to run",
        "El 1 de 1 no se puede pulsar sin mover el ratón.",
    )


# --- fill_field (D-226) ---------------------------------------------------------------

FILL_FIELD = make_intent(
    "fill_field",
    action=Handler("orfeo.screen:fill"),
    slots={"field": TextSlot(name="field"), "value": TextSlot(name="value", private=True)},
    templates={},
)
SUBJECT = Control(
    "Asunto", ControlRole.TEXT, Region(0, 148, 168, 34), path=(0, 2, 1), editable=True
)
MESSAGE = Control("Mensaje", ControlRole.TEXT, path=(0, 2, 2), editable=True)
HIDDEN = Control("Contraseña", ControlRole.PASSWORD, path=(0, 2, 3), editable=True)
SUBJECT_LABEL = Control("Asunto", ControlRole.BUTTON, path=(0, 1), actions=1)


def fill(slots: dict[str, object], seen: Seen | Failure) -> Fill | Reply | Failure:
    match_ = Match(FILL_FIELD, slots, "es")  # pyright: ignore[reportArgumentType]
    return FillField(OneRead(seen)).resolve(match_)


def form(*controls: Control) -> Seen:
    return Seen(WINDOW, "Correo", controls, 42)


def test_a_field_is_found_by_name_among_fields_only() -> None:
    found = fill({"field": "asunto", "value": "Hola"}, form(SUBJECT_LABEL, SUBJECT, MESSAGE))
    assert found == Fill(
        Pressable(42, (0, 2, 1), "Asunto", ControlRole.TEXT, window="Correo"), "Hola"
    )


def test_anade_appends() -> None:
    found = fill({"field": "mensaje", "value": "Hola", "mode": "append"}, form(MESSAGE))
    assert isinstance(found, Fill)
    assert found.append


def test_a_password_field_is_refused_and_nothing_is_typed() -> None:
    failure = fill({"field": "contraseña", "value": "1234"}, form(HIDDEN))
    assert failure == Failure(
        "a password field is never filled by voice",
        said="Las contraseñas no las escribo por voz.",
    )


def test_a_field_that_cannot_be_edited_is_refused_by_name() -> None:
    read_only = Control("Asunto", ControlRole.TEXT, path=(0, 2, 1))
    failure = fill({"field": "asunto", "value": "Hola"}, form(read_only))
    assert failure == Failure("text 'Asunto' cannot be edited", said="«Asunto» no se puede editar.")


def test_no_field_by_that_name_says_so_and_names_nothing_else() -> None:
    failure = fill({"field": "cuerpo", "value": "Hola"}, form(SUBJECT, MESSAGE))
    assert isinstance(failure, Failure)
    assert failure.said == "No veo ningún campo que se llame «cuerpo»."
    assert "Asunto" not in failure.message + failure.said


def test_several_fields_by_one_name_are_pointed_at_and_none_filled() -> None:
    other = Control("Asunto", ControlRole.TEXT, Region(0, 200, 168, 34), path=(0, 3), editable=True)
    reply = fill({"field": "asunto", "value": "Hola"}, form(SUBJECT, other))
    assert isinstance(reply, Reply)
    assert reply.text == "Hay 2: 1 Asunto, 2 Asunto. No escribí nada; dime cuál: uno, dos…"
    assert reply.pointed is not None


def test_nothing_to_type_reads_nothing() -> None:
    for slots in ({"field": "asunto"}, {"field": "asunto", "value": "  "}, {"value": "Hola"}):
        failure = FillField(NoRead()).resolve(Match(FILL_FIELD, slots, "es"))
        assert isinstance(failure, Failure)


FIELD = Pressable(42, (0, 2, 1), "Asunto", ControlRole.TEXT)


class ScriptedFields:
    """Answers only the writes and focuses it was given results for; any other call
    fails the test."""

    def __init__(
        self,
        writes: tuple[str | Failure | None, ...] = (),
        focuses: tuple[str | Failure, ...] = (),
    ) -> None:
        self._writes: list[str | Failure | None] = list(writes)
        self._focuses: list[str | Failure] = list(focuses)
        self.calls: list[tuple[str, str | bool, bool]] = []

    def write(self, field: Pressable, text: str, *, append: bool) -> str | Failure | None:
        assert self._writes, f"unexpected write into {field.name!r}"
        self.calls.append(("write", text, append))
        return self._writes.pop(0)

    def focus(self, field: Pressable, *, select: bool) -> str | Failure:
        assert self._focuses, f"unexpected focus of {field.name!r}"
        self.calls.append(("focus", select, False))
        return self._focuses.pop(0)


class ScriptedTyper:
    def __init__(self, *results: Failure | None) -> None:
        self._results: list[Failure | None] = list(results)
        self.calls: list[str] = []

    def type(self, text: str) -> Failure | None:
        assert self._results, f"unexpected typing of {text!r}"
        self.calls.append(text)
        return self._results.pop(0)

    def press(
        self, key: Key, times: int = 1, *, shift: bool = False, exact: bool = False
    ) -> Failure | None:
        assert self._results, f"unexpected press of {key}"
        del times, shift, exact
        self.calls.append(f"<{key.value}>")
        return self._results.pop(0)


def test_a_field_written_through_the_tree_is_never_typed_into() -> None:
    fields, typer = ScriptedFields(writes=("Borrador",)), ScriptedTyper()
    assert TypedFields(fields, typer).fill(FIELD, "Hola", append=False) == "Borrador"
    assert fields.calls == [("write", "Hola", False)]
    assert typer.calls == []


def test_a_toolkit_that_takes_no_text_is_focused_selected_and_typed_into() -> None:
    fields, typer = ScriptedFields(writes=(None,), focuses=("Borrador",)), ScriptedTyper(None)
    assert TypedFields(fields, typer).fill(FIELD, "Hola", append=False) == "Borrador"
    assert fields.calls == [("write", "Hola", False), ("focus", True, False)]
    assert typer.calls == ["Hola"]


def test_appending_by_typing_puts_a_space_between() -> None:
    fields, typer = ScriptedFields(writes=(None,), focuses=("Hola",)), ScriptedTyper(None)
    assert TypedFields(fields, typer).fill(FIELD, "Ana", append=True) == "Hola"
    assert fields.calls == [("write", "Ana", True), ("focus", False, False)]
    assert typer.calls == [" Ana"]


def test_a_field_that_will_not_focus_types_nothing() -> None:
    failure = Failure("the field did not take the keyboard focus")
    fields, typer = ScriptedFields(writes=(None,), focuses=(failure,)), ScriptedTyper()
    assert TypedFields(fields, typer).fill(FIELD, "Hola", append=False) == failure


def test_restoring_an_empty_field_by_typing_clears_its_selection() -> None:
    fields, typer = ScriptedFields(writes=(None,), focuses=("Hola",)), ScriptedTyper(None)
    assert TypedFields(fields, typer).restore(FIELD, "") is None
    assert typer.calls == ["<BackSpace>"]


def test_restoring_through_the_tree_writes_the_old_text_whole() -> None:
    fields, typer = ScriptedFields(writes=("Hola",)), ScriptedTyper()
    assert TypedFields(fields, typer).restore(FIELD, "Borrador") is None
    assert fields.calls == [("write", "Borrador", False)]


class Focused:
    def __init__(self, windows: list[Window] | Failure) -> None:
        self._windows: list[Window] | Failure = windows

    def windows(self) -> list[Window] | Failure:
        return self._windows


def test_next_field_presses_tab_in_the_focused_window_and_previous_shift_tab() -> None:
    windows = [
        Window(window_class="firefox", address="0xa1"),
        Window(window_class="kitty", address="0xb2"),
    ]
    step = Match(FILL_FIELD, {}, "es")
    ahead = FieldStep(Focused(windows)).resolve(step)
    assert isinstance(ahead, Steps)
    down, up = ahead.argvs
    assert 'key = "Tab", state = "down", window = "address:0xa1"' in down[2]
    assert 'mods = ""' in up[2]
    back = FieldStep(Focused(windows), back=True).resolve(step)
    assert isinstance(back, Steps)
    assert all('mods = "SHIFT"' in argv[2] for argv in back.argvs)
    assert isinstance(FieldStep(Focused([])).resolve(step), Failure)
