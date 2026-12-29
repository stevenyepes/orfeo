import pytest

from orfeo.application.dictate import Dictator, TextTools, Unerased
from orfeo.application.ports import ClipboardContents, Failure
from orfeo.application.typing import CLIPBOARD_SYNC, RESTORE_AFTER, WindowTyper
from orfeo.domain.apps import Window, paste_argvs, shift_tap_argvs, tap_argvs
from orfeo.domain.dictation import CHAT_CLASSES, PASTE_CLASSES, Key
from tests.fakes import (
    ManualClock,
    ScriptedClipboard,
    ScriptedNotifier,
    ScriptedRewriter,
    ScriptedRunner,
    ScriptedTyper,
    Shifted,
)

RDP = Window(window_class="xfreerdp", address="0xbeef")
KITTY = Window(window_class="kitty", address="0x1")
SLACK = Window(window_class="Slack", address="0x2")
ZAPZAP = Window(window_class="com.rtosta.zapzap", address="0x4")
PASTE = paste_argvs(RDP)
PICTURE = ClipboardContents("image/png", b"\x89PNG...")
NO_HYPRCTL = Failure("hyprctl: program not found")


class Focus:
    def __init__(self, window: Window | Failure | None) -> None:
        self._window: Window | Failure | None = window

    def focused(self) -> Window | Failure | None:
        return self._window


class Store:
    """The user's clipboard before each paste: saved once per paste it expects, and put
    back (restored, or emptied if it was empty) at most once per save."""

    def __init__(self, saved: ClipboardContents | Failure | None, pastes: int = 1) -> None:
        self._saved: ClipboardContents | Failure | None = saved
        self._pastes: int = pastes
        self.saves: int = 0
        self.restored: list[ClipboardContents] = []
        self.clears: int = 0

    def save(self) -> ClipboardContents | Failure | None:
        self.saves += 1
        if self.saves > self._pastes:
            pytest.fail(f"the clipboard was saved {self.saves} times")
        return self._saved

    def restore(self, contents: ClipboardContents) -> Failure | None:
        if len(self.restored) + self.clears >= self.saves:
            pytest.fail("the clipboard was put back more often than it was saved")
        self.restored.append(contents)
        return None

    def clear(self) -> Failure | None:
        if self._saved is not None or len(self.restored) + self.clears >= self.saves:
            pytest.fail("a clipboard that held something was emptied")
        self.clears += 1
        return None


class Rig:
    def __init__(
        self,
        window: Window | Failure | None,
        *,
        typer: ScriptedTyper | None = None,
        clipboard: ScriptedClipboard | None = None,
        saved: ClipboardContents | Failure | None = None,
        pastes: int = 1,
        runner: ScriptedRunner | None = None,
        paste_classes: frozenset[str] = PASTE_CLASSES,
        chat_classes: frozenset[str] = CHAT_CLASSES,
    ) -> None:
        self.typer: ScriptedTyper = typer or ScriptedTyper()
        self.clipboard: ScriptedClipboard = clipboard or ScriptedClipboard()
        self.store: Store = Store(saved, pastes)
        self.runner: ScriptedRunner = runner or ScriptedRunner()
        self.sleeps: list[float] = []
        self.typing: WindowTyper = WindowTyper(
            self.typer,
            Focus(window),
            self.clipboard,
            self.store,
            self.runner,
            paste_classes=paste_classes,
            chat_classes=chat_classes,
            sleep=self.sleeps.append,
        )


def ran(*results: Failure | None) -> ScriptedRunner:
    return ScriptedRunner(*results)


@pytest.mark.parametrize("window", [KITTY, None, NO_HYPRCTL])
def test_types_with_wtype_unless_a_remote_desktop_has_focus(
    window: Window | Failure | None,
) -> None:
    rig = Rig(window, typer=ScriptedTyper(None, None))
    assert rig.typing.type("hola") is None
    assert rig.typing.press(Key.RETURN, 2) is None
    assert rig.typer.calls == ["hola", (Key.RETURN, 2)]
    assert rig.store.saves == 0


def test_pastes_into_a_remote_desktop_then_puts_the_clipboard_back() -> None:
    rig = Rig(RDP, clipboard=ScriptedClipboard(None), saved=PICTURE, runner=ran(*[None] * 4))
    assert rig.typing.type(" hola") is None
    assert rig.clipboard.calls == [" hola"]
    assert rig.runner.calls == PASTE
    assert rig.store.restored == [PICTURE]
    assert rig.sleeps == [CLIPBOARD_SYNC, RESTORE_AFTER]


def test_a_clipboard_that_could_not_be_saved_is_left_as_it_is() -> None:
    saved = Failure("wl-paste: timed out after 2s")
    rig = Rig(RDP, clipboard=ScriptedClipboard(None), saved=saved, runner=ran(*[None] * 4))
    assert rig.typing.type("hola") is None
    assert (rig.store.restored, rig.store.clears) == ([], 0)
    assert rig.sleeps == [CLIPBOARD_SYNC]


@pytest.mark.parametrize("window", [RDP, ZAPZAP])
def test_a_clipboard_that_was_empty_is_emptied_again_after_a_paste(window: Window) -> None:
    rig = Rig(window, clipboard=ScriptedClipboard(None), saved=None, runner=ran(*[None] * 4))
    assert rig.typing.type("hola") is None
    assert (rig.store.restored, rig.store.clears) == ([], 1)
    assert rig.sleeps == [CLIPBOARD_SYNC, RESTORE_AFTER]


def test_a_paste_that_fails_leaves_the_dictation_on_the_clipboard() -> None:
    rig = Rig(RDP, clipboard=ScriptedClipboard(None), saved=PICTURE, runner=ran(NO_HYPRCTL))
    assert rig.typing.type("hola") == NO_HYPRCTL
    assert rig.runner.calls == PASTE[:1]
    assert rig.store.restored == []


def test_ctrl_is_released_even_when_the_v_fails() -> None:
    rig = Rig(RDP, clipboard=ScriptedClipboard(None), runner=ran(None, NO_HYPRCTL, None))
    assert rig.typing.type("hola") == NO_HYPRCTL
    assert rig.runner.calls == [PASTE[0], PASTE[1], PASTE[3]]


def test_a_copy_that_fails_sends_no_paste() -> None:
    no_copy = Failure("wl-copy: program not found")
    rig = Rig(RDP, clipboard=ScriptedClipboard(no_copy), saved=PICTURE)
    assert rig.typing.type("hola") == no_copy
    assert rig.runner.calls == []


def test_keys_go_to_a_remote_desktop_as_key_events() -> None:
    rig = Rig(RDP, runner=ran(*[None] * 6))
    assert rig.typing.press(Key.BACKSPACE, 3) is None
    assert rig.runner.calls == tap_argvs(RDP, "BackSpace") * 3


def test_a_key_that_fails_stops_the_rest() -> None:
    rig = Rig(RDP, runner=ran(NO_HYPRCTL))
    assert rig.typing.press(Key.BACKSPACE, 3) == NO_HYPRCTL
    assert len(rig.runner.calls) == 1


def test_types_into_a_remote_desktop_left_out_of_the_paste_classes() -> None:
    rig = Rig(RDP, typer=ScriptedTyper(None), paste_classes=frozenset({"remmina"}))
    assert rig.typing.type("hola") is None
    assert rig.typer.calls == ["hola"]
    assert rig.store.saves == 0


# --- a chat app: pasted text (D-108), Shift+Return for a line break (D-101) ----------


def test_text_into_a_chat_is_pasted_then_the_clipboard_put_back() -> None:
    rig = Rig(ZAPZAP, clipboard=ScriptedClipboard(None), saved=PICTURE, runner=ran(*[None] * 4))
    assert rig.typing.type(" Hola, ¿cómo estás? ¿Qué haces?") is None
    assert rig.clipboard.calls == [" Hola, ¿cómo estás? ¿Qué haces?"]
    assert rig.runner.calls == paste_argvs(ZAPZAP)
    assert rig.store.restored == [PICTURE]
    assert rig.sleeps == [CLIPBOARD_SYNC, RESTORE_AFTER]
    assert rig.typer.calls == []


def test_text_of_several_lines_into_a_chat_is_pasted_whole() -> None:
    rig = Rig(SLACK, clipboard=ScriptedClipboard(None), saved=PICTURE, runner=ran(*[None] * 4))
    assert rig.typing.type(" Hola,\nmañana no puedo.\n\nUn abrazo") is None
    assert rig.clipboard.calls == [" Hola,\nmañana no puedo.\n\nUn abrazo"]
    assert rig.runner.calls == paste_argvs(SLACK)


@pytest.mark.parametrize("window", [KITTY, None, NO_HYPRCTL])
def test_text_of_several_lines_elsewhere_is_typed_as_it_is(
    window: Window | Failure | None,
) -> None:
    rig = Rig(window, typer=ScriptedTyper(None))
    assert rig.typing.type("Hola,\nadiós") is None
    assert rig.typer.calls == ["Hola,\nadiós"]


def test_return_into_a_chat_is_shift_return_and_other_keys_are_as_they_are() -> None:
    rig = Rig(SLACK, typer=ScriptedTyper(None, None))
    assert rig.typing.press(Key.RETURN) is None
    assert rig.typing.press(Key.BACKSPACE, 2) is None
    assert rig.typer.calls == [Shifted(Key.RETURN, 1), (Key.BACKSPACE, 2)]


def chat_dictator(rig: Rig, notifier: ScriptedNotifier | None = None) -> Dictator:
    return Dictator(rig.typing, ScriptedClipboard(), notifier or ScriptedNotifier(), ManualClock())


def test_a_spoken_new_line_in_a_chat_is_shift_return_and_erased_by_one_backspace() -> None:
    rig = Rig(
        SLACK,
        typer=ScriptedTyper(None, None),
        clipboard=ScriptedClipboard(None),
        saved=PICTURE,
        runner=ran(*[None] * 4),
    )
    dictating = chat_dictator(rig)
    _ = dictating.dictate("Hola.")
    _ = dictating.dictate("Nueva línea.")
    _ = dictating.dictate("Borra eso.")
    assert rig.clipboard.calls == ["Hola."]
    assert rig.typer.calls == [Shifted(Key.RETURN, 1), (Key.BACKSPACE, 1)]


def test_a_pasted_dictation_is_erased_by_as_many_backspaces_as_it_left() -> None:
    rig = Rig(
        ZAPZAP,
        typer=ScriptedTyper(None, None),
        clipboard=ScriptedClipboard(None, None),
        saved=PICTURE,
        pastes=2,
        runner=ran(*[None] * 8),
    )
    dictating = chat_dictator(rig)
    _ = dictating.dictate("Hola,¿cómo estás?")
    _ = dictating.dictate("¡Qué bien!¿Y tú?")
    _ = dictating.dictate("Borra eso.")
    _ = dictating.dictate("Borra eso.")
    assert rig.clipboard.calls == ["Hola, ¿cómo estás?", " ¡Qué bien! ¿Y tú?"]
    assert rig.typer.calls == [
        (Key.BACKSPACE, len(" ¡Qué bien! ¿Y tú?")),
        (Key.BACKSPACE, len("Hola, ¿cómo estás?")),
    ]


def test_a_class_the_config_adds_is_a_chat() -> None:
    beeper = Window(window_class="Beeper", address="0x3")
    rig = Rig(
        beeper,
        clipboard=ScriptedClipboard(None),
        saved=PICTURE,
        runner=ran(*[None] * 4),
        chat_classes=CHAT_CLASSES | {"beeper"},
    )
    assert rig.typing.type("uno\ndos") is None
    assert rig.clipboard.calls == ["uno\ndos"]
    assert rig.runner.calls == paste_argvs(beeper)


def test_a_paste_into_a_chat_that_fails_is_its_failure() -> None:
    rig = Rig(SLACK, clipboard=ScriptedClipboard(None), saved=PICTURE, runner=ran(NO_HYPRCTL))
    assert rig.typing.type("hola") == NO_HYPRCTL
    assert rig.typer.calls == []


def test_shift_held_into_a_remote_desktop_is_pressed_as_a_key_and_always_released() -> None:
    rig = Rig(RDP, runner=ran(*[None] * 6))
    assert rig.typing.press(Key.RETURN, 2, shift=True) is None
    assert rig.runner.calls == shift_tap_argvs(RDP, "Return", 2)
    failing = Rig(RDP, runner=ran(None, NO_HYPRCTL, None))
    assert failing.typing.press(Key.RETURN, shift=True) == NO_HYPRCTL
    argvs = shift_tap_argvs(RDP, "Return")
    assert failing.runner.calls == [argvs[0], argvs[1], argvs[-1]]


def test_a_rewrite_of_two_lines_in_a_chat_is_erased_as_it_was_counted() -> None:
    rig = Rig(
        SLACK,
        typer=ScriptedTyper(None, None),
        clipboard=ScriptedClipboard(None, None),
        saved=PICTURE,
        pastes=2,
        runner=ran(*[None] * 8),
    )
    rewriter = ScriptedRewriter("Buenos días,\nhasta luego.")
    dictating = Dictator(
        rig.typing,
        ScriptedClipboard(),
        ScriptedNotifier(),
        ManualClock(),
        text=TextTools(rewriter, None, frozenset),
    )
    _ = dictating.dictate("Hola.")
    assert dictating.edit("hazlo más formal") is not None
    _ = dictating.dictate("Borra eso.")
    assert rig.clipboard.calls == ["Hola.", "Buenos días,\nhasta luego."]
    assert rig.typer.calls == [
        (Key.BACKSPACE, 5),
        (Key.BACKSPACE, len("Buenos días,\nhasta luego.")),
    ]


# --- the Return that sends (D-104) -----------------------------------------------------


def test_a_return_pressed_exact_into_a_chat_is_return_not_a_line_break() -> None:
    rig = Rig(SLACK, typer=ScriptedTyper(None, None))
    assert rig.typing.press(Key.RETURN, exact=True) is None
    assert rig.typing.press(Key.RETURN) is None
    assert rig.typer.calls == [(Key.RETURN, 1), Shifted(Key.RETURN, 1)]


def test_a_spoken_send_in_a_chat_presses_return_and_leaves_nothing_to_erase() -> None:
    rig = Rig(
        SLACK,
        typer=ScriptedTyper(None, None),
        clipboard=ScriptedClipboard(None),
        saved=PICTURE,
        runner=ran(*[None] * 4),
    )
    notifier = ScriptedNotifier(None)
    dictating = chat_dictator(rig, notifier)
    _ = dictating.dictate("Hola.")
    _ = dictating.dictate("Nueva línea.")
    _ = dictating.dictate("Envía.")
    _ = dictating.dictate("Borra eso.")
    assert rig.clipboard.calls == ["Hola."]
    assert rig.typer.calls == [Shifted(Key.RETURN, 1), (Key.RETURN, 1)]
    assert notifier.calls == [("Nada que borrar", "Este dictado no ha escrito nada.")]


def test_send_from_a_command_presses_return_in_a_chat_and_forgets_the_dictation() -> None:
    rig = Rig(
        SLACK,
        typer=ScriptedTyper(None),
        clipboard=ScriptedClipboard(None),
        saved=PICTURE,
        runner=ran(*[None] * 4),
    )
    dictating = chat_dictator(rig, ScriptedNotifier(None))
    _ = dictating.dictate("Hola.")
    assert dictating.send() is None
    assert isinstance(dictating.dictate("Borra eso."), Unerased)
    assert rig.clipboard.calls == ["Hola."]
    assert rig.typer.calls == [(Key.RETURN, 1)]
