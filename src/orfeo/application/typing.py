"""Typing that suits the focused window: wtype, or a paste for remote desktops (D-054)
and chat apps (D-108), where Shift+Return is a line break, since Return sends (D-101)."""

import time
from collections.abc import Callable, Collection, Sequence

from orfeo.application.ports import (
    Clipboard,
    ClipboardContents,
    ClipboardStore,
    CommandRunner,
    Failure,
    FocusedWindow,
    TextTyper,
)
from orfeo.domain.apps import Window, paste_argvs, shift_tap_argvs, tap_argvs
from orfeo.domain.dictation import Key, pastes_into, soft_returns

# A remote-desktop client, or a chat app, learns of the new clipboard asynchronously;
# pasting at once can paste the previous one.
CLIPBOARD_SYNC = 0.15
# The window fetches the clipboard when the paste arrives, after the keys have been sent
# (the remote side, for a remote desktop); restoring too soon would hand it the old one.
RESTORE_AFTER = 1.0


class WindowTyper:
    """A `TextTyper` that types with `typer`, except into windows that would mangle typed
    keys: a remote desktop (`pastes_into` one of `paste_classes`, D-054) or a chat app
    (`soft_returns` in one of `chat_classes`, D-108). There it pastes, then puts the
    user's clipboard back. A pasted "\\n" breaks the line in a chat without sending; a
    Return pressed there is Shift+Return (D-101), unless it is pressed `exact`, to send
    (D-104). Keys still go through `typer` into a chat, and through Hyprland into a
    remote desktop.

    When the focused window cannot be found out, it types, and Return is Return: that is
    right everywhere except a remote desktop or a chat.
    """

    def __init__(  # noqa: PLR0913 - each is a separate port
        self,
        typer: TextTyper,
        windows: FocusedWindow,
        clipboard: Clipboard,
        store: ClipboardStore,
        runner: CommandRunner,
        *,
        paste_classes: Collection[str],
        chat_classes: Collection[str],
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._typer: TextTyper = typer
        self._windows: FocusedWindow = windows
        self._clipboard: Clipboard = clipboard
        self._store: ClipboardStore = store
        self._runner: CommandRunner = runner
        self._paste_classes: Collection[str] = paste_classes
        self._chat_classes: Collection[str] = chat_classes
        self._sleep: Callable[[float], None] = sleep

    def type(self, text: str) -> Failure | None:
        window = self._focused()
        if window is not None and (self._remote(window) or self._chat(window)):
            return self._paste_text(window, text)
        return self._typer.type(text)

    def press(
        self, key: Key, times: int = 1, *, shift: bool = False, exact: bool = False
    ) -> Failure | None:
        window = self._focused()
        if window is not None and self._remote(window):
            if shift:
                return self._held(shift_tap_argvs(window, key.value, times))
            return self._run(tap_argvs(window, key.value) * times)
        shift = shift or (key is Key.RETURN and not exact and self._chat(window))
        return self._typer.press(key, times, shift=shift)

    def _paste_text(self, window: Window, text: str) -> Failure | None:
        saved = self._store.save()
        if (failure := self._clipboard.copy(text)) is not None:
            return failure
        self._sleep(CLIPBOARD_SYNC)
        if (failure := self._held(paste_argvs(window))) is not None:
            return failure
        # The dictation is in; a clipboard that cannot be put back is not a failure of
        # the dictation. One that could not be saved is left with the dictation on it.
        match saved:
            case ClipboardContents():
                self._sleep(RESTORE_AFTER)
                _ = self._store.restore(saved)
            case None:
                self._sleep(RESTORE_AFTER)
                _ = self._store.clear()
            case Failure():
                pass
        return None

    def _held(self, argvs: Sequence[tuple[str, ...]]) -> Failure | None:
        """A modifier pressed, keys, the modifier released: once it is down it is
        released whatever else fails, or the remote machine would keep it held."""
        mod_down, *keys, mod_up = argvs
        if (failure := self._runner.run(mod_down)) is not None:
            return failure
        failure = self._run(keys)
        released = self._runner.run(mod_up)
        return failure or released

    def _run(self, argvs: Sequence[tuple[str, ...]]) -> Failure | None:
        """Run each in turn, stopping at the first that fails."""
        for argv in argvs:
            if (failure := self._runner.run(argv)) is not None:
                return failure
        return None

    def _focused(self) -> Window | None:
        window = self._windows.focused()
        return window if isinstance(window, Window) else None

    def _remote(self, window: Window) -> bool:
        return pastes_into(window.window_class, self._paste_classes)

    def _chat(self, window: Window | None) -> bool:
        return window is not None and soft_returns(window.window_class, self._chat_classes)
