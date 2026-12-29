from orfeo.application.media import NowPlayingReply
from orfeo.application.ports import Failure, Reply
from orfeo.domain.catalog import Match
from orfeo.domain.intent import Handler
from orfeo.domain.media import NowPlaying, PlayerStatus
from tests.factories import make_intent
from tests.fakes import FixedPlayers

NOW_PLAYING = make_intent(
    "now_playing", action=Handler("orfeo.media:now_playing"), slots={}, templates={}
)


def test_the_reply_tells_what_plays_in_the_language_of_the_match() -> None:
    players = FixedPlayers([NowPlaying("spotify", PlayerStatus.PLAYING, "Song", "Band")])
    handler = NowPlayingReply(players)
    assert handler.resolve(Match(NOW_PLAYING, {}, "es")) == Reply("Suena: Song — Band")
    assert handler.resolve(Match(NOW_PLAYING, {}, "en")) == Reply("Playing: Song — Band")
    assert players.calls == 2


def test_no_player_is_an_answer_not_a_failure() -> None:
    handler = NowPlayingReply(FixedPlayers([]))
    assert handler.resolve(Match(NOW_PLAYING, {}, "es")) == Reply("No suena nada.")


def test_players_that_cannot_be_listed_fail() -> None:
    failure = Failure("playerctl: program not found")
    assert NowPlayingReply(FixedPlayers(failure)).resolve(Match(NOW_PLAYING, {}, "en")) == failure
