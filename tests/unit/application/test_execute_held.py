"""`confirm` and `cancel` by a held item's id, a click's confirmation, a typed line and the
templates' dry run (D-212)."""

from dataclasses import replace

from orfeo.application.execute import Asked, Ran, Settled
from orfeo.application.interpret import preview
from orfeo.domain.catalog import Match
from orfeo.domain.history import CONFIRMED, Entered, HistoryEntry, Outcome
from orfeo.domain.inbox import CLICK_GRACE, Unanswered, held
from orfeo.domain.intent import Handler, MetaKind
from tests.factories import make_intent
from tests.fakes import ScriptedNotifier, ScriptedRunner, TableMatcher
from tests.unit.application.test_session import ARGV, CONFIRM, RED, Daemonish

GRACE = CLICK_GRACE.total_seconds()


def held_red(orfeo: Daemonish) -> str:
    report = orfeo.say("borra todo")
    assert isinstance(report.execution, Asked)
    (item,) = held(orfeo.session, (), orfeo.clock.now())
    return item.id


def test_a_click_too_soon_is_refused_and_the_match_stays_held() -> None:
    orfeo = Daemonish(notifier=ScriptedNotifier(None))
    held_id = held_red(orfeo)
    orfeo.clock.advance(GRACE / 2)
    settled = orfeo.executor.confirm_held(orfeo.session, held_id, click=True)
    assert settled == Settled(orfeo.session, refused=Unanswered.TOO_SOON)
    assert settled.session.pending is not None


def test_a_click_runs_the_match_and_is_recorded_as_confirmo_said() -> None:
    runner = ScriptedRunner(None)
    orfeo = Daemonish(runner=runner, notifier=ScriptedNotifier(None, None))
    held_id = held_red(orfeo)
    orfeo.clock.advance(GRACE)
    settled = orfeo.executor.confirm_held(orfeo.session, held_id, click=True)
    assert settled.refused is None
    assert settled.session.pending is None
    assert runner.calls == [ARGV]
    assert isinstance(settled.execution, Ran)
    assert settled.execution.via == Match(CONFIRM, {}, "es")
    assert orfeo.last() == HistoryEntry(
        at=orfeo.clock.now(),
        text="confirm es",
        outcome=Outcome.RAN,
        intent_id="confirm",
        language=orfeo.last().language,
        argv=ARGV,
        detail=f"{CONFIRMED} red_test",
        meta=MetaKind.CONFIRM,
        via=Entered.CLICK,
    )


def test_otra_vez_after_a_click_asks_for_the_red_action_again() -> None:
    runner = ScriptedRunner(None)
    orfeo = Daemonish(runner=runner, notifier=ScriptedNotifier(None, None, None))
    held_id = held_red(orfeo)
    orfeo.clock.advance(GRACE)
    orfeo.session = orfeo.executor.confirm_held(orfeo.session, held_id, click=True).session
    again = orfeo.say("otra vez")
    assert isinstance(again.execution, Asked)
    assert again.execution.match.intent == RED
    assert runner.calls == [ARGV]


def test_a_confirm_without_a_click_is_not_recorded() -> None:
    history_before = 1
    orfeo = Daemonish(runner=ScriptedRunner(None), notifier=ScriptedNotifier(None, None))
    held_id = held_red(orfeo)
    settled = orfeo.executor.confirm_held(orfeo.session, held_id)
    assert isinstance(settled.execution, Ran)
    assert len(orfeo.history.entries) == history_before


def test_an_id_no_longer_held_does_nothing() -> None:
    orfeo = Daemonish(notifier=ScriptedNotifier(None))
    held_id = held_red(orfeo)
    gone = held_id + "0"
    assert orfeo.executor.confirm_held(orfeo.session, gone, click=True).refused is (Unanswered.GONE)
    assert orfeo.executor.cancel_held(orfeo.session, gone).refused is Unanswered.GONE
    assert orfeo.session.pending is not None


def test_cancel_by_id_drops_the_held_match() -> None:
    orfeo = Daemonish(notifier=ScriptedNotifier(None, None))
    held_id = held_red(orfeo)
    settled = orfeo.executor.cancel_held(orfeo.session, held_id)
    assert settled.dropped is not None
    assert settled.session.pending is None


def test_a_typed_line_is_heard_as_words_and_recorded_as_typed() -> None:
    orfeo = Daemonish(notifier=ScriptedNotifier(None))
    orfeo.executor = replace(orfeo.executor, typed=True)
    report = orfeo.say("borra todo")
    assert isinstance(report.execution, Asked)
    assert (orfeo.last().outcome, orfeo.last().via) == (Outcome.PENDING, Entered.TYPED)


def test_a_preview_renders_a_command_and_asks_no_handler() -> None:
    by_handler = make_intent("app_open", action=Handler("orfeo.builtins:app_open"))
    matcher = TableMatcher(
        {"borra todo": Match(RED, {"ws": 3}, "es"), "abre": Match(by_handler, {}, "es")}
    )
    shown = preview("Orfeo, borra todo", matcher)
    assert shown is not None
    assert (shown.match.intent, shown.argv) == (RED, ARGV)
    opened = preview("abre", matcher)
    assert opened is not None
    assert (opened.argv, opened.failure) == (None, None)
    assert preview("nada", matcher) is None
