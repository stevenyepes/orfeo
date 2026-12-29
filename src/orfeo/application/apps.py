"""Built-in handlers `orfeo.apps:open`, `orfeo.apps:open_on`, `orfeo.apps:focus` and
`orfeo.apps:kill`.

All read the `app` slot (a desktop id); `open` and `open_on` also read the optional
`new` slot, and `open_on` the `ws` slot.
"""

from orfeo.application.ports import AppDirectory, Failure, Steps, WindowLister
from orfeo.domain.apps import App, focus_argv, kill_plan, kill_text, open_argv, open_on_argvs
from orfeo.domain.catalog import Match
from orfeo.domain.errors import AppError
from orfeo.domain.language import Language


def _app(match: Match, apps: AppDirectory) -> App | Failure:
    desktop_id = match.slots.get("app")
    if not isinstance(desktop_id, str):
        return Failure(f"{match.intent.id}: no app slot")
    app = apps.app(desktop_id)
    return Failure(f"{desktop_id}: no such app") if app is None else app


class OpenApp:
    """Focus the app if it already has a window; launch it otherwise or on "new window"."""

    def __init__(self, apps: AppDirectory, windows: WindowLister) -> None:
        self._apps: AppDirectory = apps
        self._windows: WindowLister = windows

    def resolve(self, match: Match) -> tuple[str, ...] | Failure:
        app = _app(match, self._apps)
        if isinstance(app, Failure):
            return app
        new_window = "new" in match.slots
        if new_window:
            return open_argv(app, (), new_window=True)
        windows = self._windows.windows()
        if isinstance(windows, Failure):
            return windows
        return open_argv(app, windows, new_window=False)


class OpenAppOn:
    """Open the app on a workspace: switch there, then launch it (D-087). A running
    instance is focused where it is instead, unless a new window was asked for."""

    def __init__(self, apps: AppDirectory, windows: WindowLister) -> None:
        self._apps: AppDirectory = apps
        self._windows: WindowLister = windows

    def resolve(self, match: Match) -> Steps | Failure:
        app = _app(match, self._apps)
        if isinstance(app, Failure):
            return app
        workspace = match.slots.get("ws")
        if not isinstance(workspace, int):
            return Failure(f"{match.intent.id}: no ws slot")
        new_window = "new" in match.slots
        windows = () if new_window else self._windows.windows()
        if isinstance(windows, Failure):
            return windows
        try:
            return Steps(open_on_argvs(app, windows, workspace, new_window=new_window))
        except AppError as error:
            return Failure(str(error))


class FocusApp:
    """Focus the app's window; fail when it has none rather than launching it."""

    def __init__(self, apps: AppDirectory, windows: WindowLister) -> None:
        self._apps: AppDirectory = apps
        self._windows: WindowLister = windows

    def resolve(self, match: Match) -> tuple[str, ...] | Failure:
        app = _app(match, self._apps)
        if isinstance(app, Failure):
            return app
        windows = self._windows.windows()
        if isinstance(windows, Failure):
            return windows
        argv = focus_argv(app, windows)
        return Failure(f"{app.name} is not running") if argv is None else argv


class KillApp:
    """Kill the processes that own the app's windows (D-110), through Hyprland; the
    steps say which, for the red question. An app with no window fails: nothing is
    found to kill, and a windowless process is never looked for by name."""

    def __init__(self, apps: AppDirectory, windows: WindowLister) -> None:
        self._apps: AppDirectory = apps
        self._windows: WindowLister = windows

    def resolve(self, match: Match) -> Steps | Failure:
        app = _app(match, self._apps)
        if isinstance(app, Failure):
            return app
        windows = self._windows.windows()
        if isinstance(windows, Failure):
            return windows
        try:
            kill = kill_plan(app, windows)
        except AppError as error:
            return Failure(str(error))
        if kill is None:
            return Failure(f"{app.name} is not running")
        return Steps(kill.argvs, kill_text(kill, Language(match.language)))
