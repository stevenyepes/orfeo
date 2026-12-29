"""The profile auto-rule (D-117): while a fullscreen window of a listed class has the
focus, the rule's profile is in force instead of the one chosen.

Pure: each look at the focus carries its time, in seconds of a monotonic clock.
"""

import re
from dataclasses import dataclass, replace

from orfeo.domain.apps import Window, is_address
from orfeo.domain.errors import AppError, ConfigError

GRACE_SECONDS = 5.0
"""How long the rule's window may stop matching before the chosen profile comes back:
an alt-tab out of a game and back must not unload and reload its models."""


@dataclass(frozen=True, slots=True)
class Focus:
    """The focused window, as far as the rule cares, and its address, which names it to
    act on (D-166): None when the compositor gave none."""

    window_class: str
    fullscreen: bool
    address: str | None = None

    def __post_init__(self) -> None:
        if self.address is not None and not is_address(self.address):
            raise AppError(f"{self.address!r} is not a window address")

    @property
    def window(self) -> Window | None:
        """The window to act on, or None without an address."""
        if self.address is None:
            return None
        return Window(window_class=self.window_class, address=self.address)


@dataclass(frozen=True, slots=True)
class AutoProfile:
    """`[auto_profile]`: the profile in force while a fullscreen window whose class is in
    `classes` has the focus. A class may hold `*`, any run of characters
    (`steam_app_*`); classes are compared without case. No classes, or no profile, is
    no rule."""

    profile: str | None = None
    classes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        problems: list[str] = []
        classes = tuple(dict.fromkeys(name.strip().casefold() for name in self.classes))
        if "" in classes:
            problems.append("classes: a window class must not be empty")
        if classes and self.profile is None:
            problems.append("profile: needed when classes are named")
        if problems:
            raise ConfigError(problems)
        object.__setattr__(self, "classes", classes)

    @property
    def active(self) -> bool:
        return self.profile is not None and bool(self.classes)

    def matches(self, focus: Focus | None) -> bool:
        if focus is None or not focus.fullscreen or not self.active:
            return False
        window_class = focus.window_class.casefold()
        return any(_pattern(name).fullmatch(window_class) for name in self.classes)


def _pattern(name: str) -> re.Pattern[str]:
    return re.compile(".*".join(map(re.escape, name.split("*"))))


@dataclass(frozen=True, slots=True)
class RuleState:
    """Where the rule stands. `held` is the profile it put in force, or None. `quiet`:
    a manual switch was made while it matched, so it does nothing until its window
    stops matching. `until` is when the hold or the quiet ends, set when the window
    stops matching, unless it comes back first."""

    held: str | None = None
    quiet: bool = False
    until: float | None = None
    matching: bool = False

    def seen(
        self, rule: AutoProfile, focus: Focus | None, now: float, grace: float = GRACE_SECONDS
    ) -> RuleState:
        """The focus as it is at `now`, under the rule in force (a reload may change it)."""
        if rule.matches(focus):
            if self.quiet:
                return replace(self, until=None, matching=True)
            return RuleState(held=rule.profile, matching=True)
        until = self.until
        if until is None and (self.held is not None or self.quiet):
            until = now + grace
        return replace(self, until=until, matching=False).due(now)

    def due(self, now: float) -> RuleState:
        """Once the window has stayed away for the grace, the hold and the quiet end."""
        if self.until is not None and now >= self.until:
            return RuleState()
        return self

    def overruled(self) -> RuleState:
        """A manual switch: it replaces the rule's profile, and the rule stays quiet
        while its window still matches."""
        return RuleState(quiet=self.matching, matching=self.matching)
