"""The voice session on screen (D-138): a terminal running herdr's attach, which Hyprland
finds again by the window class the terminal was given."""

import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass

from orfeo.application.ports import CommandRunner, Failure, WindowLister
from orfeo.domain.apps import Window, window_close_argv, window_focus_argv
from orfeo.domain.conversation import Conversation


@dataclass(frozen=True, slots=True, kw_only=True)
class TerminalWindow:
    """A `SessionWindow`: `terminal`, then the attach command as further argv elements.
    Only one is open at a time: a window of `window_class` is the session's, whichever
    session it shows, since the daemon closes or reattaches it whenever the focus moves
    to another session (D-175)."""

    terminal: tuple[str, ...]
    window_class: str
    attach: Callable[[Conversation], tuple[str, ...]]
    windows: WindowLister
    runner: CommandRunner
    """Runs the Hyprland dispatches that focus and close the window."""

    def show(self, conversation: Conversation) -> Failure | None:
        shown = self._shown()
        if isinstance(shown, Failure):
            return shown
        if shown:
            return self.runner.run(window_focus_argv(shown[0]))
        return self._open([*self.terminal, *self.attach(conversation)])

    def hide(self) -> Failure | None:
        shown = self._shown()
        if isinstance(shown, Failure):
            return shown
        for window in shown:
            if (failure := self.runner.run(window_close_argv(window))) is not None:
                return failure
        return None

    def reopen(self, conversation: Conversation) -> Failure | None:
        shown = self._shown()
        if isinstance(shown, Failure):
            return shown
        return self._reattached(shown, conversation)

    def follow(self, conversation: Conversation) -> Failure | None:
        shown = self._shown()
        if isinstance(shown, Failure):
            return shown
        if not shown:
            return None
        return self._reattached(shown, conversation)

    def _reattached(self, shown: list[Window], conversation: Conversation) -> Failure | None:
        # Not `hide` then `show`: Hyprland closes a window after the dispatch returns,
        # so `show` could still find the old one and focus it.
        for window in shown:
            if (failure := self.runner.run(window_close_argv(window))) is not None:
                return failure
        return self._open([*self.terminal, *self.attach(conversation)])

    def _shown(self) -> list[Window] | Failure:
        listed = self.windows.windows()
        if isinstance(listed, Failure):
            return listed
        return [window for window in listed if window.window_class == self.window_class]

    @staticmethod
    def _open(argv: list[str]) -> Failure | None:
        """Start the terminal and return at once: it runs until the window closes, in a
        session of its own, waited for by a thread so it is reaped when it exits."""
        program = argv[0]
        try:
            # argv only (AGENTS.md §2): the configured terminal, then herdr's attach.
            child = subprocess.Popen(  # noqa: S603
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except FileNotFoundError:
            return Failure(f"{program}: program not found")
        except OSError as error:
            return Failure(f"{program}: {error.strerror or error}")
        threading.Thread(target=child.wait, name="orfeo-session-window", daemon=True).start()
        return None
