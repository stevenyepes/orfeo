"""What a media player is playing (`now_playing`, D-073)."""

from dataclasses import dataclass
from enum import StrEnum

from orfeo.domain.language import Language


class PlayerStatus(StrEnum):
    PLAYING = "Playing"
    PAUSED = "Paused"
    STOPPED = "Stopped"


@dataclass(frozen=True, slots=True)
class NowPlaying:
    player: str
    status: PlayerStatus
    title: str = ""
    artist: str = ""


_NOTHING = {Language.ES: "No suena nada.", Language.EN: "Nothing is playing."}
_UNTITLED = {
    Language.ES: "algo sin título en {player}",
    Language.EN: "something untitled in {player}",
}
_STATUS = {
    Language.ES: {
        PlayerStatus.PLAYING: "Suena",
        PlayerStatus.PAUSED: "En pausa",
        PlayerStatus.STOPPED: "Detenido",
    },
    Language.EN: {
        PlayerStatus.PLAYING: "Playing",
        PlayerStatus.PAUSED: "Paused",
        PlayerStatus.STOPPED: "Stopped",
    },
}


def now_playing_text(playing: NowPlaying | None, language: Language) -> str:
    """ "Suena: La Tóxica — Farruko", in the language asked; a stopped player plays nothing."""
    if playing is None or playing.status is PlayerStatus.STOPPED:
        return _NOTHING[language]
    what = playing.title or _UNTITLED[language].format(player=playing.player)
    if playing.artist and playing.artist not in what:
        what = f"{what} — {playing.artist}"
    return f"{_STATUS[language][playing.status]}: {what}"


def pick_player(players: list[NowPlaying]) -> NowPlaying | None:
    """The player the question is about: the first one playing, else the first listed."""
    playing = [p for p in players if p.status is PlayerStatus.PLAYING]
    return (playing or players or [None])[0]


class PlayerFault(StrEnum):
    """Why a media player did not do what playerctl asked (D-105)."""

    NO_PLAYER = "no_player"
    """No MPRIS player is running."""
    REFUSED = "refused"
    """A player is running but cannot do it now, as a page with no next track."""


_NO_PLAYER = {
    Language.ES: "No hay ningún reproductor abierto.",
    Language.EN: "No media player is open.",
}
_REFUSED = {
    Language.ES: {
        "play": "El reproductor no puede reproducir ahora.",
        "pause": "El reproductor no puede pausar ahora.",
        "next": "El reproductor no puede pasar a la siguiente.",
        "previous": "El reproductor no puede volver a la anterior.",
    },
    Language.EN: {
        "play": "The player can't play right now.",
        "pause": "The player can't pause right now.",
        "next": "The player can't skip to the next track.",
        "previous": "The player can't go back to the previous track.",
    },
}
_REFUSED_ANY = {
    Language.ES: "El reproductor no puede hacerlo ahora.",
    Language.EN: "The player can't do that right now.",
}


def fault_text(fault: PlayerFault, argv: tuple[str, ...], language: Language) -> str:
    """What the user is told when a player refuses `argv`, in the language asked."""
    if fault is PlayerFault.NO_PLAYER:
        return _NO_PLAYER[language]
    said = _REFUSED[language]
    verb = next((word for word in argv[1:] if word in said), None)
    return _REFUSED_ANY[language] if verb is None else said[verb]
