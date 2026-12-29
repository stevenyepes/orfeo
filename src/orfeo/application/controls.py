"""Built-in handlers `orfeo.screen:point` and `orfeo.screen:press` (D-220): point at a
control in the focused window by its name, or find the one to press; and
`orfeo.screen:fill`, `orfeo.screen:next_field` and `orfeo.screen:previous_field`
(D-226): find the field to type into, or move to the next one."""

from orfeo.application.ports import (
    EditableFields,
    Failure,
    Fill,
    Press,
    Reply,
    ScreenControls,
    Steps,
    TextTyper,
    WindowLister,
)
from orfeo.domain.apps import key_argv
from orfeo.domain.catalog import Match
from orfeo.domain.controls import (
    Control,
    ControlRole,
    Pressable,
    Seen,
    disabled_text,
    find_fields,
    find_folded,
    joined,
    kept_as,
    no_field_text,
    no_list_text,
    nothing_named_text,
    ordinal_of,
    out_of_list_text,
    password_text,
    picked_controls,
    pointed,
    pointed_text,
    pressable,
    read_only_text,
    several_fields_text,
    several_text,
    spoken_address,
    unpressable_text,
    unread_text,
)
from orfeo.domain.dictation import Key
from orfeo.domain.language import Language
from orfeo.domain.page import Page, PlacedControl
from orfeo.domain.screen import Region

PRESS_HANDLER = "orfeo.screen:press"
FILL_HANDLER = "orfeo.screen:fill"
TARGET = "target"
PLACE = "place"
_PLACE_SAID = {
    Language.ES: {-1: "el último", -2: "el penúltimo"},
    Language.EN: {-1: "the last", -2: "the second to last"},
}


def _said(match: Match, language: Language) -> str | None:
    """The target as said, or the place a `place` slot holds said as the target would
    say it ("abre el primer correo", D-225)."""
    match match.slots.get(TARGET), match.slots.get(PLACE):
        case str() as said, _ if said.strip():
            return said
        case _, str() as place if place.lstrip("-").isdigit():
            n = int(place)
            fallback = f"el número {n}" if language is Language.ES else f"number {n}"
            return _PLACE_SAID[language].get(n, fallback)
        case _:
            return None


class PointAtReply:
    def __init__(self, controls: ScreenControls) -> None:
        self._controls: ScreenControls = controls

    def resolve(self, match: Match) -> Reply | Failure:
        found = _found(self._controls, match)
        if isinstance(found, Failure):
            return found
        seen, said, controls = found
        text = pointed_text(controls, seen.window, Language(match.language))
        return Reply(text, pointed=pointed(controls, seen.window, said))


class PressControl:
    """Finds the one control a `press_control` names; the executor presses it, or holds
    it first (D-223). Several by that name are pointed at, and none pressed."""

    def __init__(self, controls: ScreenControls) -> None:
        self._controls: ScreenControls = controls

    def resolve(self, match: Match) -> Press | Reply | Failure:
        language = Language(match.language)
        found = _found(self._controls, match)
        if isinstance(found, Failure):
            return found
        seen, said, controls = found
        match controls:
            case (control,):
                held = pressable(seen, control, by_place=ordinal_of(said, language) is not None)
                if held is None:
                    return Failure(
                        "the control's process or place in the tree is not known",
                        said=unread_text(language),
                    )
                # A refusal names it as a press would: a row by its place (D-225).
                if not control.enabled:
                    return Failure(
                        f"{kept_as(held)} is disabled", said=disabled_text(held, language)
                    )
                if control.actions == 0:
                    return Failure(
                        f"{kept_as(held)} has no action to run",
                        said=unpressable_text(held, language),
                    )
                return Press(held)
            case _:
                return Reply(
                    several_text(controls, language, seen.controls),
                    pointed=pointed(controls, seen.window, said),
                )


def _found(
    controls: ScreenControls, match: Match
) -> tuple[Seen, str, tuple[Control, ...]] | Failure:
    """The focused window and the controls `match`'s target names in it, at least one;
    else why there are none."""
    language = Language(match.language)
    said = _said(match, language)
    if said is None:
        return Failure(f"{match.intent.id} needs a target", said=unread_text(language))
    seen = controls.read()
    if isinstance(seen, Failure):
        return Failure(seen.message, said=seen.said or unread_text(language))
    shown = tuple(c for c in seen.controls if c.role is not ControlRole.FOLDED)
    found = picked_controls(said, language, shown)
    match found:
        case ():
            # The history keeps the target as said, never what else the window shows.
            return Failure(
                f"nothing on screen is called {said.strip()!r}",
                said=nothing_named_text(said, language),
            )
        case 0:
            return Failure(f"no list on screen for {said.strip()!r}", said=no_list_text(language))
        case int() as count:
            return Failure(
                f"{said.strip()!r} is past the list's {count}",
                said=out_of_list_text(count, language),
            )
        case _:
            return seen, said, found


FIELD = "field"
VALUE = "value"
MODE = "mode"
APPEND = "append"
NOWHERE = Region(0, 0, 1, 1)
"""Stands for the window's place, which a fill never uses."""
"""`fill_field`'s `mode` when "añade … al asunto" adds to the field's text."""


class FillField:
    """Finds the one field a `fill_field` names (D-226); the executor types into it.
    A password field is refused, and several by that name are pointed at."""

    def __init__(self, controls: ScreenControls) -> None:
        self._controls: ScreenControls = controls

    def resolve(self, match: Match) -> Fill | Reply | Failure:  # noqa: PLR0911 - one return per way a field is not filled
        language = Language(match.language)
        said, value = match.slots.get(FIELD), match.slots.get(VALUE)
        if not isinstance(said, str) or not said.strip():
            return Failure(f"{match.intent.id} needs a field", said=unread_text(language))
        if not isinstance(value, str) or not value.strip():
            return Failure(f"{match.intent.id}: nothing to type")
        value = spoken_address(value.strip(), language)
        seen = self._controls.read()
        if isinstance(seen, Failure):
            return Failure(seen.message, said=seen.said or unread_text(language))
        found = find_fields(said, language, seen.controls)
        usable = tuple(c for c in found if c.role is not ControlRole.PASSWORD and c.editable)
        match found, usable:
            case (), _ if len(folded := find_folded(said, language, seen.controls)) == 1 and (
                label := pressable(seen, folded[0])
            ):
                # Pressed open first, then filled: the field it opens is named alike.
                return Fill(label, value.strip(), append=match.slots.get(MODE) == APPEND)
            case (), _:
                return Failure(
                    f"no field on screen is called {said.strip()!r}",
                    said=no_field_text(said, language),
                )
            case _, () if any(c.role is ControlRole.PASSWORD for c in found):
                return Failure(
                    "a password field is never filled by voice", said=password_text(language)
                )
            case (control, *_), ():
                return _unfillable(seen, control, language)
            case _, (control,):
                field = pressable(seen, control)
                if field is None:
                    return Failure(
                        "the field's process or place in the tree is not known",
                        said=unread_text(language),
                    )
                if not control.enabled:
                    return _unfillable(seen, control, language)
                return Fill(field, value.strip(), append=match.slots.get(MODE) == APPEND)
            case _, several:
                held = tuple(field for control in several if (field := pressable(seen, control)))
                return Reply(
                    several_fields_text(several, language),
                    pointed=pointed(several, seen.window, said),
                    fills=tuple(
                        Fill(field, value.strip(), append=match.slots.get(MODE) == APPEND)
                        for field in held
                    )
                    if len(held) == len(several)
                    else (),
                )


def listed_fill(page: Page, name: str, match: Match) -> Fill | Failure:
    """The fill of the field a plan picked from `page`'s list by its exact name (D-246):
    that field and no other, never one behind a dialog or found by a word of its name."""
    language = Language(match.language)
    value = match.slots.get(VALUE)
    if not isinstance(value, str) or not value.strip():
        return Failure(f"{match.intent.id}: nothing to type")
    match page.fields_named(name):
        case ():
            return Failure("the window changed: the field is gone")
        case (control,):
            field = pressable(Seen(NOWHERE, page.title, (), page.pid), control)
        case several:
            return Failure(f"{len(several)} fields of the page have that name: nothing was typed")
    if field is None:
        return Failure("the field's process or place in the tree is not known")
    typed = spoken_address(value.strip(), language)
    return Fill(field, typed, append=match.slots.get(MODE) == APPEND)


def listed_press(page: Page, wanted: PlacedControl) -> tuple[PlacedControl, Pressable] | Failure:
    """The control a plan picked from an earlier read, found again in `page` (D-249): at
    the same place, of the same role and name, under the same heading. One gone, moved or
    that cannot be pressed is a failure, which names nothing the page wrote."""
    same = [
        placed
        for placed in page.controls
        if (placed.control.path, placed.control.role, placed.control.name, placed.heading)
        == (wanted.control.path, wanted.control.role, wanted.control.name, wanted.heading)
    ]
    match same:
        case [placed]:
            control = placed.control
        case _:
            return Failure(
                "the page changed: that control is not where it was; nothing was pressed"
            )
    if not control.enabled:
        return Failure("the control is disabled; nothing was pressed")
    if control.actions == 0:
        return Failure("the control has no action to run; nothing was pressed")
    # A row is kept by its place in its list, which controls left out would falsify.
    listed = () if page.left_out else tuple(one.control for one in page.controls)
    held = pressable(Seen(NOWHERE, page.title, listed, page.pid), control)
    if held is None:
        return Failure("the control's process or place in the tree is not known")
    return placed, held


def _unfillable(seen: Seen, control: Control, language: Language) -> Failure:
    field = pressable(seen, control)
    if field is None:
        return Failure(
            "the field's process or place in the tree is not known", said=unread_text(language)
        )
    return Failure(f"{kept_as(field)} cannot be edited", said=read_only_text(field, language))


class TypedFields:
    """A `FieldWriter`: the text set through the field's accessibility tree, which
    GTK 4 takes (D-226); where its toolkit takes none that way, the field focused, its
    text selected or the caret at its end, and the text typed as dictation types it."""

    def __init__(self, fields: EditableFields, typer: TextTyper) -> None:
        self._fields: EditableFields = fields
        self._typer: TextTyper = typer

    def fill(self, field: Pressable, text: str, *, append: bool) -> str | Failure:
        written = self._fields.write(field, text, append=append)
        if written is not None:
            return written
        before = self._fields.focus(field, select=not append)
        if isinstance(before, Failure):
            return before
        typed = joined(before, text)[len(before) :] if append else text
        failure = self._typer.type(typed)
        return before if failure is None else failure

    def restore(self, field: Pressable, before: str) -> Failure | None:
        written = self._fields.write(field, before, append=False)
        if written is not None:
            return written if isinstance(written, Failure) else None
        now = self._fields.focus(field, select=True)
        if isinstance(now, Failure):
            return now
        if before:
            return self._typer.type(before)
        # Selected whole, so one BackSpace empties it.
        return None if not now else self._typer.press(Key.BACKSPACE)


class FieldStep:
    """Tab, or Shift+Tab with `back`, in the focused window (D-226): Hyprland presses
    it there, so it reaches the window the user looks at and no other."""

    def __init__(self, windows: WindowLister, *, back: bool = False) -> None:
        self._windows: WindowLister = windows
        self._back: bool = back

    def resolve(self, match: Match) -> Steps | Failure:
        windows = self._windows.windows()
        if isinstance(windows, Failure):
            return windows
        if not windows:
            return Failure(f"{match.intent.id}: no window has the focus")
        window, mods = windows[0], "SHIFT" if self._back else ""
        return Steps((key_argv(window, "Tab", "down", mods), key_argv(window, "Tab", "up", mods)))
