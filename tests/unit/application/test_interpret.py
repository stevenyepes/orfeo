from orfeo.application.interpret import Alternatives, Interpretation, interpret
from orfeo.application.ports import Failure, Steps
from orfeo.domain.catalog import Choice, Match
from orfeo.domain.intent import Handler, Meta, MetaKind
from tests.factories import make_intent
from tests.fakes import ScriptedHandler

HANDLER_INTENT = make_intent(action=Handler("orfeo.apps:open"), slots={}, templates={})
ARGV = ("gtk-launch", "firefox.desktop")


class StubMatcher:
    def __init__(self, result: Match | Choice | None) -> None:
        self._result: Match | Choice | None = result

    def match(self, text: str) -> Match | Choice | None:
        del text
        return self._result


def test_no_match_interprets_to_none() -> None:
    assert interpret("hola", StubMatcher(None)) is None


def test_command_intent_renders_argv() -> None:
    result = interpret("x", StubMatcher(Match(make_intent(), {"ws": 2}, "es")))
    assert isinstance(result, Interpretation)
    assert (result.argv, result.failure) == (("hyprctl", "dispatch", "movetoworkspace", "2"), None)


def test_handler_intent_shows_what_its_handler_resolves() -> None:
    handler = ScriptedHandler(ARGV)
    result = interpret(
        "x", StubMatcher(Match(HANDLER_INTENT, {}, "en")), handlers={"orfeo.apps:open": handler}
    )
    assert isinstance(result, Interpretation)
    assert (result.argv, result.failure) == (ARGV, None)


SWITCH = ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 3 })")


def test_handler_steps_show_every_argv_in_order() -> None:
    handler = ScriptedHandler(Steps((SWITCH, ARGV)))
    result = interpret(
        "x", StubMatcher(Match(HANDLER_INTENT, {}, "en")), handlers={"orfeo.apps:open": handler}
    )
    assert isinstance(result, Interpretation)
    assert (result.before, result.argv, result.failure) == ((SWITCH,), ARGV, None)


def test_handler_steps_with_no_argv_are_a_failure() -> None:
    handler = ScriptedHandler(Steps(()))
    result = interpret(
        "x", StubMatcher(Match(HANDLER_INTENT, {}, "en")), handlers={"orfeo.apps:open": handler}
    )
    assert isinstance(result, Interpretation)
    assert (result.argv, result.failure) == (
        None,
        Failure("orfeo.apps:open: resolved to no command"),
    )


def test_handler_failure_is_reported_without_argv() -> None:
    failure = Failure("Firefox is not running")
    result = interpret(
        "x",
        StubMatcher(Match(HANDLER_INTENT, {}, "en")),
        handlers={"orfeo.apps:open": ScriptedHandler(failure)},
    )
    assert isinstance(result, Interpretation)
    assert (result.argv, result.failure) == (None, failure)


def test_unknown_handler_is_reported_without_argv() -> None:
    result = interpret("x", StubMatcher(Match(HANDLER_INTENT, {}, "en")))
    assert isinstance(result, Interpretation)
    assert (result.argv, result.failure) == (
        None,
        Failure("no built-in handler 'orfeo.apps:open'"),
    )


def test_meta_intent_interprets_to_its_kind_without_argv() -> None:
    intent = make_intent("help", action=Meta(MetaKind.HELP), slots={}, templates={})
    result = interpret("ayuda", StubMatcher(Match(intent, {}, "es")))
    assert isinstance(result, Interpretation)
    assert (result.meta, result.argv, result.failure) == (MetaKind.HELP, None, None)


def test_a_question_pointing_at_the_focus_item_says_where_it_goes_without_one() -> None:
    intent = make_intent("focus_read", action=Meta(MetaKind.FOCUS_READ), slots={}, templates={})
    result = interpret("y qué dice ese", StubMatcher(Match(intent, {}, "es")))
    assert isinstance(result, Interpretation)
    assert result.meta is MetaKind.FOCUS_READ
    assert result.note == (
        "reads the item last read or picked; with none, the slot LLM hears it (D-203)"
    )


def test_a_choice_interprets_each_reading() -> None:
    opener = make_intent("app_open", action=Handler("orfeo.apps:open"), slots={}, templates={})
    choice = Choice((Match(make_intent(), {"ws": 2}, "es"), Match(opener, {}, "es")))
    handlers = {"orfeo.apps:open": ScriptedHandler(ARGV)}
    result = interpret("x", StubMatcher(choice), handlers=handlers)
    assert isinstance(result, Alternatives)
    first, second = result.options
    assert first.argv == ("hyprctl", "dispatch", "movetoworkspace", "2")
    assert (first.match, second.match, second.argv) == (*choice.options, ARGV)
