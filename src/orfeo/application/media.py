"""Built-in handler `orfeo.media:now_playing` (D-073): tells, runs nothing."""

from orfeo.application.ports import Failure, MediaPlayers, Reply
from orfeo.domain.catalog import Match
from orfeo.domain.language import Language
from orfeo.domain.media import now_playing_text, pick_player


class NowPlayingReply:
    def __init__(self, players: MediaPlayers) -> None:
        self._players: MediaPlayers = players

    def resolve(self, match: Match) -> Reply | Failure:
        players = self._players.players()
        if isinstance(players, Failure):
            return players
        return Reply(now_playing_text(pick_player(players), Language(match.language)))
