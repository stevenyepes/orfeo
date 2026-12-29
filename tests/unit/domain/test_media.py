import pytest

from orfeo.domain.language import Language
from orfeo.domain.media import (
    NowPlaying,
    PlayerFault,
    PlayerStatus,
    fault_text,
    now_playing_text,
    pick_player,
)

SONG = NowPlaying("spotify", PlayerStatus.PLAYING, "La Tóxica", "Farruko")


@pytest.mark.parametrize(
    ("playing", "language", "text"),
    [
        (SONG, Language.ES, "Suena: La Tóxica — Farruko"),
        (SONG, Language.EN, "Playing: La Tóxica — Farruko"),
        (
            NowPlaying("mpv", PlayerStatus.PAUSED, "Farruko - La Tóxica", "Farruko"),
            Language.ES,
            "En pausa: Farruko - La Tóxica",
        ),
        (NowPlaying("mpv", PlayerStatus.PLAYING, "Podcast"), Language.EN, "Playing: Podcast"),
        (
            NowPlaying("firefox", PlayerStatus.PLAYING),
            Language.ES,
            "Suena: algo sin título en firefox",
        ),
        (NowPlaying("vlc", PlayerStatus.STOPPED, "Old"), Language.ES, "No suena nada."),
        (None, Language.EN, "Nothing is playing."),
    ],
)
def test_what_is_playing_is_told_in_the_language_asked(
    playing: NowPlaying | None, language: Language, text: str
) -> None:
    assert now_playing_text(playing, language) == text


def test_the_player_that_is_playing_wins_over_one_listed_first() -> None:
    paused = NowPlaying("mpv", PlayerStatus.PAUSED, "Old song")
    assert pick_player([paused, SONG]) == SONG
    assert pick_player([paused]) == paused
    assert pick_player([]) is None


@pytest.mark.parametrize(
    ("verb", "language", "text"),
    [
        ("next", Language.ES, "El reproductor no puede pasar a la siguiente."),
        ("next", Language.EN, "The player can't skip to the next track."),
        ("previous", Language.ES, "El reproductor no puede volver a la anterior."),
        ("previous", Language.EN, "The player can't go back to the previous track."),
        ("play", Language.ES, "El reproductor no puede reproducir ahora."),
        ("play", Language.EN, "The player can't play right now."),
        ("pause", Language.ES, "El reproductor no puede pausar ahora."),
        ("pause", Language.EN, "The player can't pause right now."),
        ("stop", Language.ES, "El reproductor no puede hacerlo ahora."),
        ("stop", Language.EN, "The player can't do that right now."),
    ],
)
def test_a_refusal_says_what_the_player_could_not_do(
    verb: str, language: Language, text: str
) -> None:
    assert fault_text(PlayerFault.REFUSED, ("playerctl", verb), language) == text


def test_a_refusal_finds_the_verb_after_options() -> None:
    argv = ("playerctl", "--player=spotify", "next")
    assert fault_text(PlayerFault.REFUSED, argv, Language.EN) == (
        "The player can't skip to the next track."
    )


def test_the_program_name_is_never_taken_for_the_verb() -> None:
    assert fault_text(PlayerFault.REFUSED, ("play",), Language.EN) == (
        "The player can't do that right now."
    )


@pytest.mark.parametrize(
    ("language", "text"),
    [
        (Language.ES, "No hay ningún reproductor abierto."),
        (Language.EN, "No media player is open."),
    ],
)
@pytest.mark.parametrize("verb", ["play", "pause", "next", "previous"])
def test_no_player_is_said_the_same_whatever_was_asked(
    verb: str, language: Language, text: str
) -> None:
    assert fault_text(PlayerFault.NO_PLAYER, ("playerctl", verb), language) == text
