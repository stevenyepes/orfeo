import os
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path

from orfeo.domain.apps import App, exec_program
from orfeo.domain.errors import AppError

# Hassil parses list values as templates, so these would change what a name means.
_TEMPLATE_SYNTAX = frozenset("()[]{}|<>")
_ESCAPES = {"s": " ", "n": " ", "t": " ", "r": " ", "\\": "\\"}


def xdg_application_dirs() -> list[Path]:
    """`$XDG_DATA_HOME` then each of `$XDG_DATA_DIRS`, most important first."""
    home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return [Path(d) / "applications" for d in (home, *dirs.split(":")) if d]


class DesktopEntries:
    """Installed apps from XDG `.desktop` files; spoken name -> desktop id.

    Read once, on first use. For one desktop id the earliest directory wins, even when
    that entry hides the app. A phrase shared by two apps is dropped: guessing would
    open the wrong one.
    """

    def __init__(self, dirs: Sequence[Path] | None = None) -> None:
        self._dirs: Sequence[Path] | None = dirs
        self._apps: dict[str, App] | None = None
        self._phrases: dict[str, str] | None = None

    def values(self) -> Mapping[str, str]:
        self._load()
        return self._phrases or {}

    def app(self, desktop_id: str) -> App | None:
        self._load()
        return (self._apps or {}).get(desktop_id)

    def _load(self) -> None:
        if self._apps is not None:
            return
        entries: dict[str, dict[str, str]] = {}
        for root in self._dirs if self._dirs is not None else xdg_application_dirs():
            for desktop_id, path in _desktop_files(root):
                if desktop_id not in entries and (entry := _read_entry(path)) is not None:
                    entries[desktop_id] = entry
        apps: dict[str, App] = {}
        owners: defaultdict[str, set[str]] = defaultdict(set)
        for desktop_id, entry in entries.items():
            if (app := _app(desktop_id, entry)) is None:
                continue
            apps[desktop_id] = app
            for phrase in _phrases(desktop_id, entry):
                owners[phrase].add(desktop_id)
        self._apps = apps
        self._phrases = {
            phrase: next(iter(ids)) for phrase, ids in sorted(owners.items()) if len(ids) == 1
        }


def _desktop_files(root: Path) -> Iterator[tuple[str, Path]]:
    """Desktop ids per the XDG spec: the path under `applications/`, `/` -> `-`."""
    if not root.is_dir():
        return
    for path in sorted(root.rglob("*.desktop")):
        if path.is_file():
            yield "-".join(path.relative_to(root).parts), path


def _read_entry(path: Path) -> dict[str, str] | None:
    """The `[Desktop Entry]` group's keys, or None if the file cannot be read."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    entry: dict[str, str] = {}
    in_group = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            in_group = line == "[Desktop Entry]"
            continue
        key, sep, value = line.partition("=")
        if in_group and sep and key.strip() not in entry:
            entry[key.strip()] = _unescape(value.strip())
    return entry


def _unescape(value: str) -> str:
    out: list[str] = []
    chars = iter(value)
    for char in chars:
        if char == "\\":
            following = next(chars, "")
            out.append(_ESCAPES.get(following, following))
        else:
            out.append(char)
    return "".join(out)


def _app(desktop_id: str, entry: Mapping[str, str]) -> App | None:
    if entry.get("Type") != "Application" or not entry.get("Name"):
        return None
    if entry.get("NoDisplay") == "true" or entry.get("Hidden") == "true":
        return None
    try:
        return App(
            desktop_id=desktop_id,
            name=entry["Name"],
            wm_class=entry.get("StartupWMClass") or None,
            program=exec_program(entry.get("Exec", "")),
        )
    except AppError:
        return None


def _phrases(desktop_id: str, entry: Mapping[str, str]) -> set[str]:
    stem = desktop_id.removesuffix(".desktop")
    candidates = [entry.get(key, "") for key in ("Name", "Name[es]", "Name[en]")]
    candidates.append(stem.rsplit(".", 1)[-1])
    phrases = {" ".join(c.lower().split()) for c in candidates}
    return {p for p in phrases if p and not _TEMPLATE_SYNTAX.intersection(p)}
