"""Where a voice session with the coding agent starts (D-137): `[session]`, a directory
by default and projects said by name. Every profile shares it."""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from orfeo.domain.conversation import pet
from orfeo.domain.errors import ConfigError

_NAME = re.compile(r"[a-z][a-z0-9_-]*")
_ICON_LIMIT = 16
"""Code points an icon may take: an emoji with joiners and modifiers, never a phrase."""
WINDOW_CLASS = "orfeo-session"
TERMINAL = ("kitty", "-o", "confirm_os_window_close=0", "--class", WINDOW_CLASS, "-e")
"""kitty, as measured (D-138): without the option it asks before a window running a
program closes, so hiding the session would leave a question on screen instead."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Project:
    """`[session.projects]`: a directory a session can start in, `path` absolute, and
    how it is said besides its name: Parakeet writes "Demeteo" as "Dimitrio". `icon`
    replaces the pet its name picks (D-169)."""

    name: str
    path: str
    say: tuple[str, ...] = ()
    icon: str | None = None

    def __post_init__(self) -> None:
        problems: list[str] = []
        if not _NAME.fullmatch(self.name):
            problems.append(
                f"{self.name!r} is not a project name: lower-case letters, digits, '-' and"
                + " '_', starting with a letter"
            )
        if not self.path.startswith("/"):
            problems.append(f"path: {self.path!r} is not absolute")
        if not all(phrase.strip() for phrase in self.say):
            problems.append("say: a phrase must not be empty")
        if self.icon is not None and (
            not self.icon or len(self.icon) > _ICON_LIMIT or any(c.isspace() for c in self.icon)
        ):
            problems.append(f"icon: {self.icon!r} is not an emoji")
        if problems:
            raise ConfigError(problems)
        object.__setattr__(self, "say", tuple(phrase.strip().casefold() for phrase in self.say))

    @property
    def said(self) -> tuple[str, ...]:
        """Its name with spaces for '-' and '_', then each phrase of `say`, once each."""
        spoken = self.name.replace("_", " ").replace("-", " ")
        return tuple(dict.fromkeys((spoken, *self.say)))

    @property
    def pet(self) -> str:
        """The icon it is shown with: `icon`, else the pet its name picks."""
        return self.icon or pet(self.name)


@dataclass(frozen=True, slots=True)
class SessionSettings:
    """`[session]`: where a session without a project starts, None for the home
    directory, and the projects one can start in. Raises `ConfigError` with every
    problem."""

    directory: str | None = None
    projects: tuple[Project, ...] = ()
    herdr: str = "herdr"
    """The herdr program the daemon calls: a name on its PATH, or an absolute path, since a
    version manager's shim may not run outside the directory that pins it."""
    terminal: tuple[str, ...] = TERMINAL
    """The terminal that shows the session (D-138), up to the option before the program
    it runs: herdr's attach, as further arguments."""
    window_class: str = WINDOW_CLASS
    """The class of that terminal's window, as `terminal` sets it: how it is found again
    to focus or close."""
    show_window: bool = False
    """Show the window whenever a session opens or resumes, not only when asked."""

    def __post_init__(self) -> None:
        problems: list[str] = []
        if self.directory is not None and not self.directory.startswith("/"):
            problems.append(f"directory: {self.directory!r} is not absolute")
        if not _program(self.herdr):
            problems.append(f"herdr: {self.herdr!r} is neither a program name nor absolute")
        if not self.terminal or not _program(self.terminal[0]):
            first = self.terminal[0] if self.terminal else ""
            problems.append(f"terminal: {first!r} is neither a program name nor absolute")
        if not self.window_class.strip() or self.window_class != self.window_class.strip():
            problems.append(f"window_class: {self.window_class!r} is not a window class")
        names: set[str] = set()
        said: dict[str, str] = {}
        for project in self.projects:
            where = f"projects.{project.name}"
            if project.name in names:
                problems.append(f"{where}: named twice")
            names.add(project.name)
            for phrase in project.said:
                owner = said.setdefault(phrase, project.name)
                if owner != project.name:
                    problems.append(f"{where}: {phrase!r} also says project {owner!r}")
        if problems:
            raise ConfigError(problems)

    @property
    def paths(self) -> Mapping[str, str]:
        """Each project's name, mapped to its directory."""
        return {project.name: project.path for project in self.projects}

    @property
    def pets(self) -> Mapping[str, str]:
        """Each project's name, mapped to the icon it is shown with."""
        return {project.name: project.pet for project in self.projects}

    def phrases(self) -> dict[str, str]:
        """How each project is said, mapped to its name: the values of the `project`
        slot."""
        return {phrase: project.name for project in self.projects for phrase in project.said}


def _program(name: str) -> bool:
    """A program name looked up on PATH, or an absolute path."""
    return bool(name.strip()) and ("/" not in name or name.startswith("/"))
