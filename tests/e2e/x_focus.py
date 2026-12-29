"""Gives the X keyboard focus to a window by its name, as a window manager would: the rig's
Xvfb has none, and Firefox, unlike Zen, never takes the focus itself, so its page would
hold no caret. Run as a program, `x_focus.py DISPLAY NAME`."""

import ctypes
import sys
import time

START_SECONDS = 25.0
REVERT_TO_PARENT = 2
CURRENT_TIME = 0

Window = ctypes.c_ulong
ErrorHandler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)


@ErrorHandler
def _ignored(_display: int, _event: int) -> int:
    """A window not shown yet refuses the focus, and Xlib's own handler would exit."""
    return 0


def main(display_name: str, wanted: str) -> None:
    x11 = ctypes.CDLL("libX11.so.6")
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XDefaultRootWindow.restype = Window
    x11.XSetErrorHandler(_ignored)
    display = ctypes.c_void_p(x11.XOpenDisplay(display_name.encode()))  # pyright: ignore[reportAny]
    if not display:
        raise SystemExit(f"no display {display_name}")
    root = Window(x11.XDefaultRootWindow(display))  # pyright: ignore[reportAny]
    unused, count, revert = Window(), ctypes.c_uint(), ctypes.c_int()
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline:
        children = ctypes.POINTER(Window)()
        x11.XQueryTree(
            display,
            root,
            ctypes.byref(unused),
            ctypes.byref(unused),
            ctypes.byref(children),
            ctypes.byref(count),
        )
        for index in range(count.value):
            window = Window(children[index])  # pyright: ignore[reportAny]
            name, holder = ctypes.c_char_p(), Window()
            x11.XFetchName(display, window, ctypes.byref(name))
            if name.value != wanted.encode():
                continue
            x11.XSetInputFocus(display, window, REVERT_TO_PARENT, CURRENT_TIME)
            x11.XGetInputFocus(display, ctypes.byref(holder), ctypes.byref(revert))
            if holder.value == window.value:
                return
        time.sleep(0.1)
    raise SystemExit(f"no window named {wanted!r} took the focus")


if __name__ == "__main__":
    main(*sys.argv[1:])
