"""Orfeo's own window (D-213) as `screen.py` runs its fixture: a program on the rig's
Xvfb display, with the fixture's arguments, which creates the file named by its second
once the window is shown. No daemon answers it: only its sidebar is pressed. Its words
are the locale's, as `orfeo app`'s are."""

import os
import sys
from collections.abc import Coroutine
from pathlib import Path

from orfeo.adapters.ipc.async_client import AsyncDaemon
from orfeo.entrypoints.app.desk import Desk
from orfeo.entrypoints.app.strings import Strings, locale_language
from orfeo.entrypoints.app.ui.gtk import Adw, GLib
from orfeo.entrypoints.app.ui.window import Shell


def unasked(coroutine: Coroutine[None, None, None]) -> None:
    coroutine.close()


def main(ready: Path) -> None:
    Adw.init()
    desk = Desk(
        AsyncDaemon(ready.with_name("no-daemon.sock")), Strings(locale_language(os.environ))
    )
    shell = Shell(None, desk, unasked)
    shell.window.present()
    ready.touch()
    GLib.MainLoop().run()


if __name__ == "__main__":
    main(Path(sys.argv[2]))
