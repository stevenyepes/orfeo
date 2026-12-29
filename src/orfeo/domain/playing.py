"""Playing something in a page: whether it is still to be done (D-252), and by what (D-253).
Pure."""

import re
from collections.abc import Mapping

from orfeo.domain.agent import Course
from orfeo.domain.intent import Command, Intent
from orfeo.domain.language import Language
from orfeo.domain.media import PlayerStatus
from orfeo.domain.transcript import folded, says

PLAY_NAMES: Mapping[Language, tuple[str, ...]] = {
    Language.ES: ("Reproducir", "Reanudar", "Ver ahora", "Continuar viendo"),
    Language.EN: ("Resume", "Watch now", "Continue watching"),
}
"""What a page calls "play", in either language: a page is not always in the user's."""
_PLAYS = frozenset({"play", *(folded(name) for names in PLAY_NAMES.values() for name in names)})
_ASKS = re.compile(r"\b(?:play|reproduce(?:lo|la|los|las|me)?|reproducir(?:lo|la|los|las)?)\b")
_NOT = re.compile(r"\b(?:no|sin|not|never|don t|dont|without)(?: \w+){0,2} $")
"""What turns it down right before: "sin darle play", "don't press play"."""


_SEARCHES = re.compile(r"\b(?:busc|encuentr|encontr|search|find|look (?:for|up))\w*")


def asks_search(request: str) -> bool:
    """Whether the request searches for something: a site's own search box often does not
    say it is one (D-252)."""
    return _SEARCHES.search(folded(request)) is not None


def asks_play(request: str) -> bool:
    text = folded(request)
    return any(_NOT.search(text[: found.start()]) is None for found in _ASKS.finditer(text))


MAX_SILENT_PRESSES = 2
"""The presses since the plan last typed after which a silent player is no longer proof
that nothing plays: a title, then what plays it (D-254)."""


def silent(course: Course) -> bool:
    """Whether the media players say that nothing plays; False when they cannot tell."""
    desktop = course.desktop
    if desktop is None or not desktop.heard:
        return False
    return desktop.playing is None or desktop.playing.status is not PlayerStatus.PLAYING


def owes_play(course: Course) -> bool:
    """Whether the plan was asked to play something in the page it reads and has yet to:
    nothing was pressed since it typed there, or it pressed nothing named "play" and
    either the page offers it or nothing plays (D-254), whatever the page calls it."""
    page = course.page
    if page is None or not page.controls or not asks_play(course.request):
        return False
    if course.typed:
        return True
    if any(folded(done.name) in _PLAYS for done in course.pressed):
        return False
    if silent(course) and course.presses_since_typed < MAX_SILENT_PRESSES:
        return True
    return any(
        placed.control.enabled and folded(placed.control.name) in _PLAYS for placed in page.controls
    )


_RESUMES_PLAYER = ("playerctl", "play")
_MUSIC = ("música", "music")


def resumes_player(intent: Intent) -> bool:
    """Whether `intent` resumes whatever media player is active, not one it names."""
    return isinstance(intent.action, Command) and intent.action.argv == _RESUMES_PLAYER


def plays_in_page(course: Course) -> bool:
    """Whether what the plan plays is the page's to play (D-253): it acted in the page it
    reads, or owes it a play, and the request names no music to resume besides."""
    page = course.page
    if page is None or not page.controls or any(says(course.request, w) for w in _MUSIC):
        return False
    return course.typed or bool(course.pressed) or owes_play(course)
