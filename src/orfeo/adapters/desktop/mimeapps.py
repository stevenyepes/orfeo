import os
from collections.abc import Iterator, Sequence
from pathlib import Path

from orfeo.application.ports import AppDirectory
from orfeo.domain.apps import App

_HTTPS = "x-scheme-handler/https"
_DEFAULTS = "[Default Applications]"


def xdg_mimeapps_lists() -> list[Path]:
    """The `mimeapps.list` files in the XDG spec's lookup order, most important first."""
    config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    config_dirs = os.environ.get("XDG_CONFIG_DIRS") or "/etc/xdg"
    data_home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    desktops = [d.lower() for d in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":") if d]
    lists: list[Path] = []
    for root in (config_home, *config_dirs.split(":")):
        if root:
            lists.extend(Path(root) / f"{d}-mimeapps.list" for d in desktops)
            lists.append(Path(root) / "mimeapps.list")
    for root in (data_home, *data_dirs.split(":")):
        if root:
            lists.extend(Path(root) / "applications" / f"{d}-mimeapps.list" for d in desktops)
            lists.append(Path(root) / "applications" / "mimeapps.list")
    return lists


class MimeAppsBrowser:
    """The default browser: the first installed app named for https links under
    `[Default Applications]` in the `mimeapps.list` files, read on every call so a
    browser changed in the settings is the one focused (D-088)."""

    def __init__(self, apps: AppDirectory, lists: Sequence[Path] | None = None) -> None:
        self._apps: AppDirectory = apps
        self._lists: Sequence[Path] | None = lists

    def browser(self) -> App | None:
        lists = xdg_mimeapps_lists() if self._lists is None else self._lists
        for path in lists:
            for desktop_id in _https_handlers(path):
                if (app := self._apps.app(desktop_id)) is not None:
                    return app
        return None


def _https_handlers(path: Path) -> Iterator[str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return
    section = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("["):
            section = line
        elif section == _DEFAULTS and "=" in line:
            key, _, value = line.partition("=")
            if key.strip() == _HTTPS:
                yield from (d.strip() for d in value.split(";") if d.strip())
