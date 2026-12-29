import re
from collections.abc import Iterable
from dataclasses import dataclass

from orfeo.domain.errors import AppError
from orfeo.domain.language import Language

# A desktop id becomes a gtk-launch argument: a leading "-" would read as an option.
_DESKTOP_ID = re.compile(r"[A-Za-z0-9_][^\s/]*\.desktop")
_SUFFIX = ".desktop"
# An address is spliced into a Lua expression for hyprctl (D-043), so it is a hex
# number or nothing.
_ADDRESS = re.compile(r"0x[0-9a-fA-F]+")
# A program run as argv[0] (D-135): a bare name looked up on PATH, or an absolute path.
# Never a leading "-", and nothing a reader of the argv would see differently.
_PROGRAM = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*|/[^\s/][^\s]*")
_FIELD_CODES = frozenset(
    {"%f", "%F", "%u", "%U", "%d", "%D", "%n", "%N", "%i", "%c", "%k", "%v", "%m"}
)


@dataclass(frozen=True, slots=True, kw_only=True)
class App:
    """An installed application, known by its XDG desktop id (`org.gnome.Nautilus.desktop`)."""

    desktop_id: str
    name: str
    wm_class: str | None = None
    program: str | None = None
    """The program its desktop entry runs (`exec_program`), when that is all it runs."""

    def __post_init__(self) -> None:
        if not _DESKTOP_ID.fullmatch(self.desktop_id):
            raise AppError(f"{self.desktop_id!r} is not a usable desktop id")
        if self.program is not None and not is_program(self.program):
            raise AppError(f"{self.program!r} is not a program Orfeo runs")

    def owns(self, window_class: str) -> bool:
        """Whether a window of this class belongs to the app (case-insensitive)."""
        stem = self.desktop_id.removesuffix(_SUFFIX)
        names = {stem, stem.rsplit(".", 1)[-1]}
        if self.wm_class:
            names.add(self.wm_class)
        return window_class.casefold() in {name.casefold() for name in names}


def is_program(program: str) -> bool:
    """A bare name or an absolute path, never an option ("-…"), without spaces or
    control characters."""
    return _PROGRAM.fullmatch(program) is not None and program.isprintable()


def exec_program(command: str) -> str | None:
    """The program a desktop entry's `Exec` runs, when it runs that program and nothing
    else but field codes (`%u`, `%U`, …), which are dropped: `/usr/lib/firefox/firefox
    %u` gives `/usr/lib/firefox/firefox`. None for a wrapper with arguments of its own
    (`env X=1 firefox %u`, `flatpak run … %u`), whose first word alone is not the app,
    for an option or anything `is_program` refuses, and for quoting left open.

    Only split into words, as the desktop entry spec quotes them; never run by a shell."""
    words = _exec_words(command)
    if not words:
        return None
    program, *rest = words
    if any(word not in _FIELD_CODES for word in rest) or not is_program(program):
        return None
    return program


def _exec_words(command: str) -> list[str] | None:
    """`Exec` split at spaces outside double quotes; inside them a backslash keeps the
    next character. None when a quote is left open."""
    words: list[str] = []
    word: list[str] = []
    quoted = escaped = started = False
    for char in command:
        if escaped:
            word.append(char)
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
            started = True
        elif char == " " and not quoted:
            if started:
                words.append("".join(word))
            word, started = [], False
        else:
            word.append(char)
            started = True
    if quoted:
        return None
    if started:
        words.append("".join(word))
    return words


@dataclass(frozen=True, slots=True, kw_only=True)
class Window:
    """An open window: its class, the compositor address that identifies it, and the
    process that owns it, when the compositor says (D-110)."""

    window_class: str
    address: str
    pid: int | None = None

    def __post_init__(self) -> None:
        if not is_address(self.address):
            raise AppError(f"{self.address!r} is not a window address")


def is_address(text: str) -> bool:
    """Whether `text` may name a window in hyprctl's Lua (D-043): `0x` and hex."""
    return _ADDRESS.fullmatch(text) is not None


def focus_argv(app: App, windows: Iterable[Window]) -> tuple[str, ...] | None:
    """Focus the app's first open window, or None when it has none.

    Built here rather than by `Command.render`: only the validated address reaches the
    Lua expression, never the class, which any program can set.
    """
    for window in windows:
        if app.owns(window.window_class):
            return window_focus_argv(window)
    return None


def window_focus_argv(window: Window) -> tuple[str, ...]:
    """Focus `window`, by its address, which `Window` has already validated (D-043)."""
    return ("hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{window.address}" }})')


def window_close_argv(window: Window) -> tuple[str, ...]:
    """Ask `window` to close, as its own close button would; a program may still ask
    first, which `hl.dsp.window.kill` would not let it."""
    return (
        "hyprctl",
        "dispatch",
        f'hl.dsp.window.close({{ window = "address:{window.address}" }})',
    )


def open_argv(app: App, windows: Iterable[Window], *, new_window: bool) -> tuple[str, ...]:
    """D-026: focus a running instance unless a new window was asked for."""
    if not new_window and (focus := focus_argv(app, windows)) is not None:
        return focus
    return ("gtk-launch", app.desktop_id)


def workspace_argv(workspace: int) -> tuple[str, ...]:
    """Switch to workspace `workspace`, as `workspace_go` does.

    The number is spliced into a Lua expression (D-043): `int()` renders a bool as 1,
    never as `True`.
    """
    if workspace < 1:
        raise AppError(f"{workspace!r} is not a workspace number")
    return ("hyprctl", "dispatch", f"hl.dsp.focus({{ workspace = {int(workspace)} }})")


def open_on_argvs(
    app: App, windows: Iterable[Window], workspace: int, *, new_window: bool
) -> tuple[tuple[str, ...], ...]:
    """D-087: switch to the workspace, then launch the app there, in that order.

    A running instance is focused where it is, as `open_argv` does, unless a new window
    was asked for: switching first would only be undone by the focus. No Hyprland
    `[workspace N] exec` rule: it would put the desktop id in code hyprctl evaluates.
    """
    switch = workspace_argv(workspace)
    if not new_window and (focus := focus_argv(app, windows)) is not None:
        return (focus,)
    return (switch, open_argv(app, (), new_window=True))


@dataclass(frozen=True, slots=True)
class Kill:
    """What `app_kill` does to an app (D-110): one Hyprland kill (SIGKILL to the
    window's process) per process that owns a window of the app."""

    app: App
    pids: tuple[int, ...]
    windows: int
    """How many windows those processes own, of any class, all of which go."""
    argvs: tuple[tuple[str, ...], ...]
    others: tuple[str, ...] = ()
    """The classes of those windows that are not the app's: a PWA in a browser's
    process, or a single-instance terminal, takes them down too."""


def kill_plan(app: App, windows: Iterable[Window]) -> Kill | None:
    """Kill the app's processes through its windows; None when it has no window.

    One kill per process, by the address of its first window: the kill takes every
    window of that process, so a second one for the same process would find nothing,
    and is counted, whatever its class. A window whose process is unknown, or is 0 or 1
    or below, is never a target: Hyprland hands the pid to kill(2), where -1 means
    every process the user owns.
    """
    every = list(windows)
    owned = [window for window in every if app.owns(window.window_class)]
    if not owned:
        return None
    first: dict[int, Window] = {}
    for window in owned:
        if window.pid is not None and window.pid > 1:
            _ = first.setdefault(window.pid, window)
    if not first:
        raise AppError(f"no window of {app.name} names its process")
    taken = [window for window in every if window.pid in first]
    others = sorted({window.window_class for window in taken if not app.owns(window.window_class)})
    argvs = tuple(
        ("hyprctl", "dispatch", f'hl.dsp.window.kill({{ window = "address:{window.address}" }})')
        for window in first.values()
    )
    return Kill(app, tuple(first), len(taken), argvs, tuple(others))


_KILL = {
    Language.ES: (
        "{app}: mata {processes} (pid {pids}) con {windows}, {others}sin esperar: "
        + "lo no guardado se pierde"
    ),
    Language.EN: (
        "{app}: kills {processes} (pid {pids}) with {windows}, {others}without waiting: "
        + "unsaved work is lost"
    ),
}
_ALSO = {Language.ES: "también de {classes}, ", Language.EN: "also of {classes}, "}
_COUNTED = {
    Language.ES: (("proceso", "procesos"), ("ventana", "ventanas")),
    Language.EN: (("process", "processes"), ("window", "windows")),
}


def kill_text(kill: Kill, language: Language) -> str:
    """What a red confirmation of `app_kill` states: the app, which processes, how many
    windows, of which other apps, and that nothing is saved."""
    process, window = _COUNTED[language]
    others = _ALSO[language].format(classes=", ".join(kill.others)) if kill.others else ""
    return _KILL[language].format(
        app=kill.app.name,
        processes=_counted(len(kill.pids), process),
        pids=", ".join(str(pid) for pid in kill.pids),
        windows=_counted(kill.windows, window),
        others=others,
    )


def _counted(count: int, forms: tuple[str, str]) -> str:
    return f"{count} {forms[0] if count == 1 else forms[1]}"


# Keyboard modifiers and xkb key names spliced into a Lua expression for hyprctl: bare
# names only, and never from user input.
_KEY_NAME = re.compile(r"[A-Za-z0-9_]+")
_MODS = re.compile(r"[A-Z]*")
_STATES = frozenset({"down", "up"})


def key_argv(window: Window, key: str, state: str, mods: str = "") -> tuple[str, ...]:
    """Press or release one key in one window through Hyprland (`hl.dsp.send_key_state`).

    Hyprland sends real key positions from its own keymap, which a remote-desktop client
    forwards intact, unlike wtype's keystrokes (D-054). A modifier must be pressed as a
    key of its own: such a client builds its key events from presses, so a modifier that
    is only declared held (`send_shortcut`) never reaches the other side.
    """
    if not _MODS.fullmatch(mods) or not _KEY_NAME.fullmatch(key) or state not in _STATES:
        raise AppError(f"{mods!r} + {key!r} {state!r} is not a key event Orfeo sends")
    return (
        "hyprctl",
        "dispatch",
        f'hl.dsp.send_key_state({{ mods = "{mods}", key = "{key}", state = "{state}",'
        + f' window = "address:{window.address}" }})',
    )


def tap_argvs(window: Window, key: str) -> list[tuple[str, ...]]:
    """Press and release `key` in `window`."""
    return [key_argv(window, key, "down"), key_argv(window, key, "up")]


def shift_tap_argvs(window: Window, key: str, times: int = 1) -> list[tuple[str, ...]]:
    """Shift+`key` `times` times in `window`, with Shift pressed as a key of its own."""
    taps = [
        argv
        for _ in range(times)
        for argv in (key_argv(window, key, "down", "SHIFT"), key_argv(window, key, "up", "SHIFT"))
    ]
    return [key_argv(window, "Shift_L", "down"), *taps, key_argv(window, "Shift_L", "up")]


def paste_argvs(window: Window) -> list[tuple[str, ...]]:
    """Ctrl+V in `window`, with Ctrl pressed as a key of its own."""
    return [
        key_argv(window, "Control_L", "down"),
        key_argv(window, "v", "down", "CTRL"),
        key_argv(window, "v", "up", "CTRL"),
        key_argv(window, "Control_L", "up"),
    ]
