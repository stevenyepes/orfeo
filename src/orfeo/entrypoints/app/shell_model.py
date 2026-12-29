"""The sidebar's foot, without a widget (D-213): the daemon's state from `status`, and
the profiles from `profile`."""

from dataclasses import dataclass

from orfeo.application.ports import Failure
from orfeo.entrypoints.app.answers import Answer, flag, text, texts
from orfeo.entrypoints.app.strings import Strings


@dataclass(frozen=True, slots=True)
class DaemonState:
    up: bool
    line: str
    """What the status line says."""
    detail: str = ""
    """Why it is down, for the line's tooltip."""


def daemon_state(answer: Answer | Failure, strings: Strings) -> DaemonState:
    if isinstance(answer, Failure):
        return DaemonState(up=False, line=strings.get("status.down"), detail=answer.message)
    if answer.get("ok") is not True:
        detail = text(answer.get("error")) or ""
        return DaemonState(up=False, line=strings.get("status.down"), detail=detail)
    return DaemonState(up=True, line=strings.get("status.active"))


@dataclass(frozen=True, slots=True)
class Profiles:
    active: str | None
    names: tuple[str, ...]
    auto: bool = False

    def label(self, strings: Strings) -> str:
        if self.active is None:
            return strings.get("profile.unknown")
        return strings.get("profile.auto" if self.auto else "profile.button", name=self.active)


def profiles_of(answer: Answer | Failure) -> Profiles | Failure:
    """The `profile` request's answer; a `status`'s gives the active one alone."""
    if isinstance(answer, Failure):
        return answer
    if answer.get("ok") is not True:
        return Failure(text(answer.get("error")) or "the daemon refused the request")
    return Profiles(
        text(answer.get("profile")), tuple(texts(answer.get("profiles"))), flag(answer.get("auto"))
    )
