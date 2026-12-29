"""A chain of sources tried in order within one deadline, as Orfeo's own fallback
chains are (D-095): the first that answers is used, and the answer names it."""

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from plugin_kit.web import FetchError

BUDGET_SECONDS = 4.0
"""The whole chain's time: Orfeo kills a handler at 5 s by default, and starting the
interpreter and answering take some of it."""


class Deadline:
    """When the chain must have answered, on a monotonic clock."""

    def __init__(
        self, seconds: float = BUDGET_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._clock: Callable[[], float] = clock
        self._end: float = clock() + seconds

    def left(self) -> float:
        return max(0.0, self._end - self._clock())


@dataclass(frozen=True, slots=True)
class Attempt[T]:
    """One source: its name, and how to ask it given the seconds left."""

    name: str
    fetch: Callable[[float], T]


@dataclass(frozen=True, slots=True)
class Answered[T]:
    """The value, and which source gave it."""

    source: str
    value: T


class AllFailed(Exception):  # noqa: N818 - "all failed" is what happened, not an error kind
    """Every source failed, or the time ran out; `failures` says why, per source."""

    def __init__(self, failures: list[tuple[str, str]]) -> None:
        super().__init__("; ".join(f"{name}: {why}" for name, why in failures) or "no source")
        self.failures: list[tuple[str, str]] = failures


def first_answer[T](attempts: Iterable[Attempt[T]], deadline: Deadline) -> Answered[T]:
    """The first source that answers within `deadline`, each given the time left. A
    call that fails, or answers in a shape its `fetch` cannot read (a missing key, a
    wrong type), passes to the next."""
    failures: list[tuple[str, str]] = []
    for attempt in attempts:
        left = deadline.left()
        if left <= 0:
            failures.append((attempt.name, "no time left"))
            continue
        try:
            return Answered(attempt.name, attempt.fetch(left))
        except FetchError as failed:
            failures.append((attempt.name, str(failed)))
        except (LookupError, TypeError, ValueError) as failed:
            failures.append((attempt.name, f"unexpected answer ({type(failed).__name__})"))
    raise AllFailed(failures)
