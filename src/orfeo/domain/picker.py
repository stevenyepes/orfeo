"""A page that only asks whose profile or account to use (D-251): "¿Quién está viendo
ahora?". Nothing else on it can carry out a request, so who is asked needs no model. Pure."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from orfeo.domain.page import Page, PlacedControl
from orfeo.domain.pressing import MAX_CHOICES, ChoiceKind
from orfeo.domain.transcript import folded, says

_PICK = r"(?:elige|elegir|selecciona|seleccionar|escoge|escoger)(?: (?:un|una|el|la|tu))?"
_PICK_EN = r"(?:choose|select|pick)(?: (?:a|an|the|your))?"
_ASKS: tuple[tuple[ChoiceKind, re.Pattern[str]], ...] = (
    (
        ChoiceKind.PROFILE,
        re.compile(
            r"quien (?:esta viendo|va a ver|eres)\b|who(?: i)? ?s watching\b"
            + rf"|{_PICK} perfil\b|{_PICK_EN} profile\b"
        ),
    ),
    (ChoiceKind.ACCOUNT, re.compile(rf"{_PICK} cuenta\b|{_PICK_EN} account\b(?! type)")),
)
"""How the heading above the names asks for each, from its first word."""
_KEEPS = re.compile(
    r"(?:agregar|anadir|crear|nuevo|nueva|administrar|gestionar|editar|usar otra?|otra?"
    + r"|add|create|new|manage|edit|use another|another)\b.*"
    + r"\b(?:perfil(?:es)?|cuentas?|profiles?|accounts?)\b"
)
"""The control that adds or manages them: it ends the names, and its being there is what
tells a picker from a heading that reads like one."""
_ABOUT_THEM = re.compile(
    r"\b(?:perfiles|cuentas|profiles|accounts)\b"
    + r"|\b(?:agrega|anade|crea|edita|borra|elimina|quita|cambia|add|create|edit|delete|remove"
    + r"|change)\w*\b.*\b(?:perfil|cuenta|profile|account)\b"
)
"""A request about the profiles themselves, which picking one would not carry out."""
MIN_SAID_NAME = 3
"""Letters a name needs before a request's words name it: "me" in "me pones Naruto" is
no profile called "Me"."""


@dataclass(frozen=True, slots=True)
class Picker:
    kind: ChoiceKind
    controls: tuple[int, ...]
    """The numbers in the page's list of those to pick from."""


def picker(page: Page, request: str) -> Picker | None:
    """The choice `page` puts before everything else, None when it is no such page, has a
    field to fill, offers more than can be asked, or `request` is about the profiles."""
    if page.fields or page.left_out or _ABOUT_THEM.search(folded(request)):
        return None
    for n, placed in enumerate(page.controls, 1):
        kind = _asked_by(placed.heading)
        if kind is not None:
            return _named(kind, page.controls[n - 1 :], n)
    return None


def named_in(request: str, name: str) -> bool:
    """Whether `request` says the whole of `name`, one long enough not to be a word it
    says for something else."""
    return len(folded(name)) >= MIN_SAID_NAME and says(request, name)


def _asked_by(heading: str) -> ChoiceKind | None:
    asked = folded(heading)
    return next((kind for kind, pattern in _ASKS if pattern.match(asked)), None)


def _named(kind: ChoiceKind, controls: Sequence[PlacedControl], first: int) -> Picker | None:
    names: list[str] = []
    for placed in controls:
        control = placed.control
        if placed.heading != controls[0].heading:
            return None
        if _KEEPS.match(folded(control.name)):
            distinct = len(set(names)) == len(names)
            if not distinct or not 1 < len(names) <= MAX_CHOICES:
                return None
            return Picker(kind, tuple(range(first, first + len(names))))
        if not control.enabled or control.role is not controls[0].control.role:
            return None
        names.append(folded(control.name))
    return None
