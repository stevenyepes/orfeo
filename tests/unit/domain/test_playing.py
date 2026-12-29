"""Whether a request to play something in a page is still to be carried out (D-252)."""

from dataclasses import replace

import pytest

from orfeo.domain.agent import PAGE_SEEN, Course
from orfeo.domain.catalog import Match
from orfeo.domain.controls import Control, ControlRole
from orfeo.domain.desktop import Desktop
from orfeo.domain.intent import Command, Meta, MetaKind
from orfeo.domain.media import NowPlaying, PlayerStatus
from orfeo.domain.page import Page, PlacedControl
from orfeo.domain.playing import (
    asks_play,
    asks_search,
    owes_play,
    plays_in_page,
    resumes_player,
)
from orfeo.domain.pressing import pressed_of
from tests.factories import make_intent

ACT = make_intent("act", action=Meta(MetaKind.ACT), slots={}, templates={})
REQUEST = "abre Netflix, busca Naruto y dale play"


def page(*names: str, enabled: bool = True) -> Page:
    controls = tuple(PlacedControl(Control(n, ControlRole.LINK, enabled=enabled)) for n in names)
    return Page("Inicio", "cine.example", "", controls)


def course(seen: Page, request: str = REQUEST) -> Course:
    return Course(act=Match(ACT, {}, "es"), request=request, left=30.0).paged(seen, PAGE_SEEN, 0.0)


@pytest.mark.parametrize(
    "request_", [REQUEST, "Reproduce el primero", "open it and press Play", "reprodúcela"]
)
def test_a_request_to_play(request_: str) -> None:
    assert asks_play(request_)


@pytest.mark.parametrize(
    "request_",
    ["busca Naruto", "ábrela sin darle play", "open it but don't play it", "abre mi playlist"],
)
def test_no_request_to_play(request_: str) -> None:
    assert not asks_play(request_)


def test_a_request_that_searches() -> None:
    assert asks_search("Busca Naruto")
    assert asks_search("search for Naruto")
    assert not asks_search("en el asunto pon prueba")


def test_play_is_owed_from_what_was_typed_until_a_press() -> None:
    typed = replace(course(page("Naruto")), typed=True)
    assert owes_play(typed)
    assert not owes_play(typed.presses(pressed_of(page("Naruto").controls[0], page("Naruto"))))
    assert not owes_play(replace(course(page("Naruto"), "busca Naruto"), typed=True))
    assert not owes_play(replace(course(page()), typed=True))


def test_play_is_owed_while_the_page_offers_it_unpressed() -> None:
    offers = page("Mi lista", "Reanudar")
    assert owes_play(course(offers))
    assert not owes_play(course(offers).presses(pressed_of(offers.controls[1], offers)))
    assert owes_play(course(offers).presses(pressed_of(offers.controls[0], offers)))
    assert not owes_play(course(page("Reanudar", enabled=False)))
    assert not owes_play(course(page("Reproducir Mi lista Voto")))


def test_the_page_is_what_plays_once_the_plan_acted_in_it() -> None:
    seen, other = page("Naruto"), "abre la primera"
    fresh = course(seen, other)
    pressed = fresh.presses(pressed_of(seen.controls[0], seen))
    assert not plays_in_page(fresh)
    assert plays_in_page(pressed)
    assert plays_in_page(replace(fresh, typed=True))
    assert plays_in_page(course(page("Reproducir")))
    assert not plays_in_page(replace(pressed, page=None))
    assert not plays_in_page(replace(pressed, page=page()))


@pytest.mark.parametrize(
    "request_", ["ábrela y quita la pausa de la música", "open it, then music"]
)
def test_music_the_request_names_is_not_the_page_s(request_: str) -> None:
    assert not plays_in_page(replace(course(page("Naruto"), request_), typed=True))


def test_only_the_active_player_s_play_resumes_it() -> None:
    assert resumes_player(make_intent(action=Command(("playerctl", "play"))))
    assert not resumes_player(make_intent(action=Command(("playerctl", "pause"))))
    assert not resumes_player(ACT)


# --- what the players say (D-254) ---------------------------------------------------------

QUIET = Desktop()
PAUSED = Desktop(playing=NowPlaying("zen", PlayerStatus.PAUSED, "Niebla"))
SOUNDS = Desktop(playing=NowPlaying("zen", PlayerStatus.PLAYING, "Niebla"))
UNHEARD = Desktop(heard=False)


@pytest.mark.parametrize("desktop", [QUIET, PAUSED])
def test_play_is_owed_while_nothing_plays_whatever_the_page_calls_it(desktop: Desktop) -> None:
    title, panel = page("Niebla"), page("Ir al capítulo pendiente", "Cerrar")
    opened = course(title).presses(pressed_of(title.controls[0], title)).seeing(desktop)
    opened = replace(opened, page=panel)
    assert owes_play(opened)
    assert not owes_play(opened.presses(pressed_of(panel.controls[0], panel)))
    assert not owes_play(replace(opened, request="busca Naruto"))


@pytest.mark.parametrize("desktop", [SOUNDS, UNHEARD, None])
def test_only_a_player_that_says_so_is_silent(desktop: Desktop | None) -> None:
    assert not owes_play(course(page("Ir al capítulo pendiente")).seeing(desktop))


def test_typing_again_counts_the_presses_anew() -> None:
    seen = page("Niebla", "Bruma")
    twice = course(seen).seeing(QUIET)
    for control in seen.controls:
        twice = twice.presses(pressed_of(control, seen))
    assert not owes_play(twice)
    assert owes_play(twice.types().presses(pressed_of(seen.controls[0], seen)))
