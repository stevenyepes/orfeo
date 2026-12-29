"""The executor with a session, as the daemon drives it: confirmation and undo (D-048)."""

from collections.abc import Mapping
from datetime import timedelta

import pytest

from orfeo.application.execute import (
    Asked,
    Cancelled,
    Dropped,
    Executor,
    Failed,
    Handled,
    Offered,
    Ran,
    Refused,
    Report,
)
from orfeo.application.ports import Failure, Reply, Steps
from orfeo.domain.catalog import Catalog, Choice, Layer, Match
from orfeo.domain.execution import Refusal
from orfeo.domain.history import HistoryEntry, Outcome
from orfeo.domain.intent import OPTION_SLOT, Command, Handler, Intent, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.session import Choosing, Pending, Session
from orfeo.domain.slots import ChoiceSlot
from tests.factories import OPTION_VALUES, make_intent
from tests.fakes import (
    START,
    ManualClock,
    MemoryHistory,
    NoMisroutes,
    NoPicks,
    RecordingPicks,
    ScriptedHandler,
    ScriptedNotifier,
    ScriptedRunner,
    TableMatcher,
)

ARGV = ("hyprctl", "dispatch", "movetoworkspace", "3")
RED = make_intent("red_test", risk=Risk.RED)
MOVE = make_intent()
FLOAT = make_intent(
    "window_float",
    action=Command(("hyprctl", "dispatch", "float", "{ws}")),
    undo=Command(("hyprctl", "dispatch", "unfloat", "{ws}")),
)


def meta(kind: MetaKind) -> Intent:
    return make_intent(
        kind.value,
        action=Meta(kind),
        slots={},
        templates={Language.ES: (f"{kind} es",), Language.EN: (f"{kind} en",)},
    )


CONFIRM, CANCEL, UNDO, REPEAT = (meta(MetaKind(k)) for k in ("confirm", "cancel", "undo", "repeat"))
TABLE: Mapping[str, Match] = {
    "borra todo": Match(RED, {"ws": 3}, "es"),
    "delete all": Match(RED, {"ws": 3}, "en"),
    "mueve al 2": Match(MOVE, {"ws": 2}, "es"),
    "flota 5": Match(FLOAT, {"ws": 5}, "es"),
    "flota 6": Match(FLOAT, {"ws": 6}, "en"),
    "sí": Match(CONFIRM, {}, "es"),
    "yes": Match(CONFIRM, {}, "en"),
    "no": Match(CANCEL, {}, "es"),
    "deshaz": Match(UNDO, {}, "es"),
    "undo": Match(UNDO, {}, "en"),
    "otra vez": Match(REPEAT, {}, "es"),
}


class Daemonish:
    """An executor with a session, threaded from one utterance to the next."""

    def __init__(
        self,
        *,
        runner: ScriptedRunner | None = None,
        notifier: ScriptedNotifier | None = None,
        history: MemoryHistory | None = None,
        handlers: Mapping[str, ScriptedHandler] | None = None,
        table: Mapping[str, Match | Choice] = TABLE,
        picks: RecordingPicks | None = None,
    ) -> None:
        self.clock: ManualClock = ManualClock()
        self.history: MemoryHistory = history or MemoryHistory()
        self.executor: Executor = Executor(
            catalog=Catalog(
                {
                    m.intent.id: m.intent
                    for found in table.values()
                    for m in (found.options if isinstance(found, Choice) else (found,))
                }.values()
            ),
            matcher=TableMatcher(table),
            runner=runner or ScriptedRunner(),
            notifier=notifier or ScriptedNotifier(),
            history=self.history,
            misroutes=NoMisroutes(),
            picks=picks or NoPicks(),
            clock=self.clock,
            handlers=handlers or {},
            confirms=True,
        )
        self.session: Session = Session()

    def say(self, text: str) -> Report:
        report = self.executor.run(text, self.session)
        self.session = report.session
        return report

    def last(self) -> HistoryEntry:
        return self.history.entries[-1]


ASK_ES = (
    "¿Confirmas?",
    "\n".join(
        (
            "red_test: hyprctl dispatch movetoworkspace 3",
            "Di «confirmo» en 5 s para hacerlo; cualquier otra cosa lo cancela.",
        )
    ),
)


# --- asking --------------------------------------------------------------------------


def test_red_is_held_runs_nothing_and_asks_with_the_exact_action() -> None:
    notifier = ScriptedNotifier(None)
    orfeo = Daemonish(notifier=notifier)
    report = orfeo.say("borra todo")
    assert report.execution == Asked(Match(RED, {"ws": 3}, "es"), ARGV)
    assert notifier.calls == [ASK_ES]
    assert report.session.pending == Pending(
        Match(RED, {"ws": 3}, "es"), START + timedelta(seconds=5)
    )


def test_the_question_is_asked_in_the_language_it_was_heard_in() -> None:
    notifier = ScriptedNotifier(None)
    Daemonish(notifier=notifier).say("delete all")
    assert notifier.calls[0][0] == "Confirm?"
    assert notifier.calls[0][1].endswith(
        "Say “confirm” within 5 s to do it; anything else cancels it."
    )


def test_a_question_that_cannot_be_shown_still_holds_the_match() -> None:
    orfeo = Daemonish(notifier=ScriptedNotifier(Failure("no daemon")))
    report = orfeo.say("borra todo")
    assert isinstance(report.execution, Asked)
    assert report.execution.toast_failure == Failure("no daemon")
    assert report.session.pending is not None
    assert orfeo.last().detail == "awaiting confirmation; toast not shown: no daemon"


APP_KILL = make_intent(
    "app_kill", risk=Risk.RED, action=Handler("orfeo.apps:kill"), slots={}, templates={}
)
KILL_STEPS = (
    ("hyprctl", "dispatch", 'hl.dsp.window.kill({ window = "address:0x1" })'),
    ("hyprctl", "dispatch", 'hl.dsp.window.kill({ window = "address:0x2" })'),
)
KILL_SUMMARY = "Firefox: mata 2 procesos (pid 10, 11)"
KILLS = Steps(KILL_STEPS, KILL_SUMMARY)


def killing(
    handler: ScriptedHandler,
    *,
    runner: ScriptedRunner | None = None,
    notifier: ScriptedNotifier | None = None,
) -> Daemonish:
    table = {**TABLE, "mata firefox": Match(APP_KILL, {}, "es")}
    return Daemonish(
        runner=runner, notifier=notifier, handlers={"orfeo.apps:kill": handler}, table=table
    )


def test_a_held_handler_is_resolved_first_and_the_question_says_what_it_does() -> None:
    notifier, handler = ScriptedNotifier(None), ScriptedHandler(KILLS)
    orfeo = killing(handler, notifier=notifier)
    report = orfeo.say("mata firefox")
    assert report.execution == Asked(
        Match(APP_KILL, {}, "es"), None, steps=KILL_STEPS, summary=KILL_SUMMARY
    )
    assert notifier.calls[0][1].startswith(f"app_kill: {KILL_SUMMARY}\n")
    assert report.session.pending == Pending(
        Match(APP_KILL, {}, "es"), START + timedelta(seconds=5), KILL_STEPS, KILL_SUMMARY
    )
    assert orfeo.last().detail == "awaiting confirmation"


def test_a_confirmed_handler_runs_the_steps_it_asked_about_without_resolving_again() -> None:
    runner = ScriptedRunner(None, None)
    orfeo = killing(ScriptedHandler(KILLS), runner=runner, notifier=ScriptedNotifier(None, None))
    orfeo.say("mata firefox")
    report = orfeo.say("sí")
    assert report.execution == Ran(
        Match(APP_KILL, {}, "es"), KILL_STEPS[1], None, via=TABLE["sí"], before=KILL_STEPS[:1]
    )
    assert runner.calls == list(KILL_STEPS)
    assert report.session.pending is None


def test_a_held_handler_cancelled_runs_nothing() -> None:
    orfeo = killing(ScriptedHandler(KILLS), notifier=ScriptedNotifier(None, None))
    orfeo.say("mata firefox")
    assert isinstance(orfeo.say("mueve al 2").execution, Cancelled)
    confirmed = orfeo.say("sí").execution
    assert confirmed == Failed(TABLE["sí"], None, Failure("nothing to confirm"))
    assert isinstance(confirmed, Failed)
    assert confirmed.shown == "No hay nada que confirmar."


def test_a_handler_without_words_shows_its_one_argv() -> None:
    notifier = ScriptedNotifier(None)
    orfeo = killing(ScriptedHandler(KILL_STEPS[0]), notifier=notifier)
    report = orfeo.say("mata firefox")
    assert isinstance(report.execution, Asked)
    assert report.execution.argv == KILL_STEPS[0]
    shown = "app_kill: hyprctl dispatch 'hl.dsp.window.kill({ window = \"address:0x1\" })'\n"
    assert notifier.calls[0][1].startswith(shown)


def test_a_red_handler_that_fails_or_replies_asks_nothing() -> None:
    failure = Failure("Firefox is not running")
    orfeo = killing(ScriptedHandler(failure, Reply("hi")))
    first = orfeo.say("mata firefox")
    assert first.execution == Failed(Match(APP_KILL, {}, "es"), None, failure)
    assert first.session.pending is None
    second = orfeo.say("mata firefox")
    assert second.execution == Failed(
        Match(APP_KILL, {}, "es"), None, Failure("orfeo.apps:kill: a red intent replied")
    )
    assert second.session.pending is None


def test_the_held_utterance_is_recorded_as_pending() -> None:
    orfeo = Daemonish(notifier=ScriptedNotifier(None))
    orfeo.say("borra todo")
    entry = orfeo.last()
    assert (entry.outcome, entry.intent_id, entry.argv, entry.detail) == (
        Outcome.PENDING,
        "red_test",
        None,
        "awaiting confirmation",
    )


# --- confirming ----------------------------------------------------------------------


def held(
    runner: ScriptedRunner | None = None, notifier: ScriptedNotifier | None = None
) -> Daemonish:
    orfeo = Daemonish(runner=runner, notifier=notifier)
    orfeo.say("borra todo")
    return orfeo


def test_yes_within_the_deadline_runs_it_and_toasts_what_ran() -> None:
    runner, notifier = ScriptedRunner(None), ScriptedNotifier(None, None)
    orfeo = held(runner=runner, notifier=notifier)
    orfeo.clock.advance(4.9)
    report = orfeo.say("sí")
    assert report.execution == Ran(Match(RED, {"ws": 3}, "es"), ARGV, None, via=TABLE["sí"])
    assert runner.calls == [ARGV]
    assert notifier.calls[1] == ("Orfeo", "Ran red_test")
    assert report.session.pending is None


def test_a_confirmation_is_recorded_once_under_confirm() -> None:
    orfeo = held(runner=ScriptedRunner(None), notifier=ScriptedNotifier(None, None))
    orfeo.say("sí")
    assert len(orfeo.history.entries) == 2
    entry = orfeo.last()
    assert (entry.intent_id, entry.meta, entry.outcome, entry.argv, entry.detail) == (
        "confirm",
        MetaKind.CONFIRM,
        Outcome.RAN,
        ARGV,
        "confirmed red_test",
    )


def test_a_confirmed_command_that_fails_is_reported_and_settles() -> None:
    failure = Failure("hyprctl: exit status 1")
    orfeo = held(runner=ScriptedRunner(failure), notifier=ScriptedNotifier(None))
    report = orfeo.say("sí")
    assert report.execution == Failed(Match(RED, {"ws": 3}, "es"), ARGV, failure, via=TABLE["sí"])
    assert report.session.pending is None


def test_yes_at_the_deadline_is_too_late_and_runs_nothing() -> None:
    orfeo = held(notifier=ScriptedNotifier(None))
    orfeo.clock.advance(5)
    report = orfeo.say("sí")
    assert report.execution == Failed(TABLE["sí"], None, Failure("nothing to confirm"))
    assert report.session.pending is None


@pytest.mark.parametrize(
    ("text", "detail", "shown"),
    [
        ("sí", "nothing to confirm", "No hay nada que confirmar."),
        ("no", "nothing to cancel", "No hay nada que cancelar."),
    ],
)
def test_yes_or_no_with_nothing_pending_fails_saying_so(text: str, detail: str, shown: str) -> None:
    report = Daemonish().say(text)
    assert isinstance(report.execution, Failed)
    assert report.execution.failure == Failure(detail)
    assert report.execution.shown == shown
    assert report.execution.match == TABLE[text]


# --- cancelling ----------------------------------------------------------------------


def test_no_drops_it_runs_nothing_and_says_so() -> None:
    notifier = ScriptedNotifier(None, None)
    orfeo = held(notifier=notifier)
    report = orfeo.say("no")
    assert report.execution == Handled(TABLE["no"], "cancelled red_test")
    assert notifier.calls[1] == ("Orfeo", "Cancelado: red_test")
    assert report.session.pending is None
    assert orfeo.last().meta is MetaKind.CANCEL


@pytest.mark.parametrize("text", ["mueve al 2", "otra vez", "deshaz", "something unheard"])
def test_anything_else_cancels_and_is_not_carried_out(text: str) -> None:
    notifier = ScriptedNotifier(None, None)
    orfeo = held(notifier=notifier)
    report = orfeo.say(text)
    assert isinstance(report.execution, Cancelled)
    assert report.execution.match == TABLE.get(text)
    assert notifier.calls[1] == ("Orfeo", "Cancelado: red_test")
    assert report.session.pending is None
    # The strict runner would fail the test on any run; a later "sí" finds nothing.
    assert orfeo.say("sí").execution == Failed(TABLE["sí"], None, Failure("nothing to confirm"))


def test_an_interruption_is_recorded_as_running_nothing() -> None:
    orfeo = held(notifier=ScriptedNotifier(None, None, None, None))
    orfeo.say("mueve al 2")
    entry = orfeo.last()
    assert (entry.outcome, entry.intent_id, entry.argv) == (
        Outcome.REFUSED,
        "window_move_ws",
        None,
    )
    assert entry.detail == "cancelled pending red_test; ran nothing"
    orfeo.say("borra todo")
    orfeo.say("bla bla")
    entry = orfeo.last()
    assert (entry.outcome, entry.intent_id) == (Outcome.NO_MATCH, None)
    assert entry.detail == "cancelled pending red_test; ran nothing"


# --- without an utterance: the daemon's confirm, cancel and timer ----------------------


def test_confirm_without_an_utterance_runs_it_unrecorded() -> None:
    runner = ScriptedRunner(None)
    orfeo = held(runner=runner, notifier=ScriptedNotifier(None, None))
    execution, session = orfeo.executor.confirm(orfeo.session)
    assert execution == Ran(Match(RED, {"ws": 3}, "es"), ARGV, None)
    assert (runner.calls, session.pending) == ([ARGV], None)
    assert len(orfeo.history.entries) == 1


def test_confirm_without_an_utterance_after_the_deadline_runs_nothing() -> None:
    orfeo = held(notifier=ScriptedNotifier(None))
    orfeo.clock.advance(6)
    assert orfeo.executor.confirm(orfeo.session) == (None, Session())


def test_cancel_without_an_utterance_drops_it() -> None:
    notifier = ScriptedNotifier(None, None)
    orfeo = held(notifier=notifier)
    pending = orfeo.session.pending
    assert pending is not None
    assert orfeo.executor.cancel(orfeo.session) == (Dropped(pending), Session())
    assert notifier.calls[1] == ("Orfeo", "Cancelado: red_test")
    assert orfeo.executor.cancel(Session()) == (None, Session())


def test_expiry_drops_it_only_once_the_deadline_has_passed() -> None:
    notifier = ScriptedNotifier(None, Failure("no daemon"))
    orfeo = held(notifier=notifier)
    pending = orfeo.session.pending
    assert pending is not None
    orfeo.clock.advance(4)
    assert orfeo.executor.expire(orfeo.session) == (None, orfeo.session)
    orfeo.clock.advance(1)
    assert orfeo.executor.expire(orfeo.session) == (
        Dropped(pending, Failure("no daemon")),
        Session(),
    )
    assert notifier.calls[1] == ("Orfeo", "Sin confirmar: red_test")


def test_a_one_shot_executor_still_refuses_red() -> None:
    executor = Daemonish().executor
    one_shot = Executor(
        catalog=executor.catalog,
        matcher=executor.matcher,
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=ManualClock(),
    )
    report = one_shot.run("borra todo")
    assert isinstance(report.execution, Refused)
    assert report.execution.reason is Refusal.NEEDS_CONFIRMATION
    assert report.session == Session()


# --- undo ----------------------------------------------------------------------------

UNFLOAT_5 = ("hyprctl", "dispatch", "unfloat", "5")


def test_undo_runs_the_undo_with_the_slots_it_ran_with_and_toasts() -> None:
    runner, notifier = ScriptedRunner(None, None), ScriptedNotifier(None)
    orfeo = Daemonish(runner=runner, notifier=notifier)
    orfeo.say("flota 5")
    report = orfeo.say("deshaz")
    assert report.execution == Ran(TABLE["flota 5"], UNFLOAT_5, None, via=TABLE["deshaz"])
    assert runner.calls == [("hyprctl", "dispatch", "float", "5"), UNFLOAT_5]
    assert notifier.calls == [("Orfeo", "Deshecho: window_float")]
    entry = orfeo.last()
    assert (entry.intent_id, entry.meta, entry.argv, entry.detail) == (
        "undo",
        MetaKind.UNDO,
        UNFLOAT_5,
        "undo of window_float",
    )


def test_undo_happens_once() -> None:
    orfeo = Daemonish(runner=ScriptedRunner(None, None), notifier=ScriptedNotifier(None))
    orfeo.say("flota 5")
    orfeo.say("deshaz")
    report = orfeo.say("undo")
    assert report.execution == Failed(TABLE["undo"], None, Failure("nothing to undo"))


def test_nothing_to_undo_fails_clearly() -> None:
    report = Daemonish().say("deshaz")
    assert report.execution == Failed(TABLE["deshaz"], None, Failure("nothing to undo"))


def test_an_action_without_undo_leaves_nothing_to_undo() -> None:
    orfeo = Daemonish(runner=ScriptedRunner(None, None))
    orfeo.say("flota 5")
    orfeo.say("mueve al 2")
    assert orfeo.say("deshaz").execution == Failed(
        TABLE["deshaz"], None, Failure("nothing to undo")
    )


def test_a_failed_action_keeps_the_previous_undo() -> None:
    runner = ScriptedRunner(None, Failure("hyprctl: exit status 1"), None)
    orfeo = Daemonish(runner=runner, notifier=ScriptedNotifier(None))
    orfeo.say("flota 5")
    orfeo.say("flota 6")
    orfeo.say("deshaz")
    assert runner.calls[-1] == UNFLOAT_5


def test_the_newest_undoable_action_is_the_one_undone() -> None:
    runner = ScriptedRunner(None, None, None)
    orfeo = Daemonish(runner=runner, notifier=ScriptedNotifier(None))
    orfeo.say("flota 5")
    orfeo.say("flota 6")
    orfeo.say("undo")
    assert runner.calls[-1] == ("hyprctl", "dispatch", "unfloat", "6")
    assert orfeo.session.undoable is None


def test_a_failed_undo_is_reported_and_not_offered_again() -> None:
    failure = Failure("hyprctl: exit status 1")
    orfeo = Daemonish(runner=ScriptedRunner(None, failure))
    orfeo.say("flota 5")
    report = orfeo.say("deshaz")
    assert report.execution == Failed(TABLE["flota 5"], UNFLOAT_5, failure, via=TABLE["deshaz"])
    assert orfeo.last().detail == "undo of window_float; hyprctl: exit status 1"
    assert orfeo.session.undoable is None


def test_a_repeat_makes_the_repeated_action_undoable_again() -> None:
    runner = ScriptedRunner(None, None, None, None)
    orfeo = Daemonish(runner=runner, notifier=ScriptedNotifier(None, None))
    orfeo.say("flota 5")
    orfeo.say("deshaz")
    orfeo.say("otra vez")
    assert orfeo.session.undoable == Match(FLOAT, {"ws": 5}, "es")
    orfeo.say("deshaz")
    assert runner.calls == [
        ("hyprctl", "dispatch", "float", "5"),
        UNFLOAT_5,
        ("hyprctl", "dispatch", "float", "5"),
        UNFLOAT_5,
    ]


def test_a_confirmed_red_action_with_an_undo_becomes_undoable() -> None:
    red_float = make_intent(
        "red_float",
        risk=Risk.RED,
        action=Command(("hyprctl", "dispatch", "float", "{ws}")),
        undo=Command(("hyprctl", "dispatch", "unfloat", "{ws}")),
    )
    table = {**TABLE, "flota rojo": Match(red_float, {"ws": 5}, "es")}
    runner = ScriptedRunner(None, None)
    orfeo = Daemonish(runner=runner, notifier=ScriptedNotifier(None, None, None), table=table)
    orfeo.say("flota rojo")
    orfeo.say("sí")
    orfeo.say("deshaz")
    assert runner.calls[-1] == UNFLOAT_5


def test_undo_whose_slot_value_is_missing_fails_instead_of_raising() -> None:
    table = {**TABLE, "flota": Match(FLOAT, {}, "es")}
    orfeo = Daemonish(table=table)
    orfeo.session = Session().ran(table["flota"])
    report = orfeo.say("deshaz")
    assert isinstance(report.execution, Failed)
    assert report.execution.failure == Failure(
        "cannot undo: ws: no value for a slot the command needs"
    )


CLOSE_TAB = make_intent(
    "tab_close",
    risk=Risk.YELLOW,
    action=Handler("orfeo.browser:tab_close"),
    slots={},
    templates={Language.ES: ("cierra la pestaña",), Language.EN: ("close the tab",)},
    undo=Handler("orfeo.browser:tab_reopen"),
)
TAB_TABLE = {**TABLE, "cierra la pestaña": Match(CLOSE_TAB, {}, "es")}
CLOSE_KEYS = (("press", "w"), ("release", "w"))
REOPEN_KEYS = (("press", "T"), ("release", "T"))


def test_an_undo_handler_resolves_from_the_match_that_ran_and_runs_its_steps() -> None:
    """D-089: tab_close is undone by the steps tab_reopen's handler resolves."""
    reopen = ScriptedHandler(Steps(REOPEN_KEYS))
    handlers = {
        "orfeo.browser:tab_close": ScriptedHandler(Steps(CLOSE_KEYS)),
        "orfeo.browser:tab_reopen": reopen,
    }
    runner = ScriptedRunner(None, None, None, None)
    orfeo = Daemonish(
        runner=runner,
        notifier=ScriptedNotifier(None, None),
        handlers=handlers,
        table=TAB_TABLE,
    )
    orfeo.say("cierra la pestaña")
    report = orfeo.say("deshaz")
    closed = TAB_TABLE["cierra la pestaña"]
    assert report.execution == Ran(
        closed, REOPEN_KEYS[1], None, via=TAB_TABLE["deshaz"], before=REOPEN_KEYS[:1]
    )
    assert reopen.calls == [closed]
    assert runner.calls == [*CLOSE_KEYS, *REOPEN_KEYS]
    assert orfeo.session.undoable is None


@pytest.mark.parametrize(
    ("resolved", "failure"),
    [
        (Failure("no browser window is open"), "cannot undo: no browser window is open"),
        (Reply("nada"), "orfeo.browser:tab_reopen: undid nothing"),
        (Steps(()), "cannot undo: orfeo.browser:tab_reopen: resolved to no command"),
    ],
)
def test_an_undo_handler_that_resolves_no_steps_fails_and_runs_nothing(
    resolved: Failure | Reply | Steps, failure: str
) -> None:
    handlers = {
        "orfeo.browser:tab_close": ScriptedHandler(("close",)),
        "orfeo.browser:tab_reopen": ScriptedHandler(resolved),
    }
    runner = ScriptedRunner(None)
    orfeo = Daemonish(
        runner=runner, notifier=ScriptedNotifier(None), handlers=handlers, table=TAB_TABLE
    )
    orfeo.say("cierra la pestaña")
    report = orfeo.say("deshaz")
    assert report.execution == Failed(
        TAB_TABLE["cierra la pestaña"], None, Failure(failure), via=TAB_TABLE["deshaz"]
    )
    assert runner.calls == [("close",)]
    assert orfeo.session.undoable is None


def test_an_undo_handler_that_is_not_built_in_is_refused() -> None:
    handlers = {"orfeo.browser:tab_close": ScriptedHandler(("close",))}
    orfeo = Daemonish(
        runner=ScriptedRunner(None),
        notifier=ScriptedNotifier(None),
        handlers=handlers,
        table=TAB_TABLE,
    )
    orfeo.say("cierra la pestaña")
    report = orfeo.say("deshaz")
    assert isinstance(report.execution, Failed)
    assert report.execution.failure == Failure(f"cannot undo: {Refusal.UNKNOWN_HANDLER}")


def test_an_undo_step_that_fails_stops_the_undo() -> None:
    failure = Failure("hyprctl: exit status 1")
    handlers = {
        "orfeo.browser:tab_close": ScriptedHandler(("close",)),
        "orfeo.browser:tab_reopen": ScriptedHandler(Steps(REOPEN_KEYS)),
    }
    runner = ScriptedRunner(None, failure)
    orfeo = Daemonish(
        runner=runner, notifier=ScriptedNotifier(None), handlers=handlers, table=TAB_TABLE
    )
    orfeo.say("cierra la pestaña")
    report = orfeo.say("deshaz")
    assert report.execution == Failed(
        TAB_TABLE["cierra la pestaña"], REOPEN_KEYS[0], failure, via=TAB_TABLE["deshaz"]
    )


# --- choosing between two readings (D-069) --------------------------------------------

CHOOSE = make_intent(
    "choose_option",
    action=Meta(MetaKind.CHOOSE_OPTION),
    slots={OPTION_SLOT: ChoiceSlot(name=OPTION_SLOT, values=OPTION_VALUES)},
    templates={Language.ES: ("{option}",), Language.EN: ("{option}",)},
)
TO_2 = Match(MOVE, {"ws": 2}, "es", Layer.LLM)
FLOAT_5 = Match(FLOAT, {"ws": 5}, "es", Layer.LLM)
READINGS = Choice((TO_2, FLOAT_5))
PICK_1 = Match(CHOOSE, {OPTION_SLOT: "1"}, "es")
PICK_2 = Match(CHOOSE, {OPTION_SLOT: "2"}, "es")
PICK_NONE = Match(CHOOSE, {}, "es")
CHOICES: Mapping[str, Match | Choice] = {
    **TABLE,
    "bájalo": READINGS,
    "quítalo": Choice((Match(RED, {"ws": 3}, "es", Layer.LLM), TO_2)),
    "which": Choice((Match(MOVE, {"ws": 2}, "en", Layer.LLM), Match(FLOAT, {"ws": 5}, "en"))),
    "uno": PICK_1,
    "dos": PICK_2,
    "elige": PICK_NONE,
}
TO_2_ARGV = ("hyprctl", "dispatch", "movetoworkspace", "2")
FLOAT_ARGV = ("hyprctl", "dispatch", "float", "5")
WHICH_ES = (
    "¿Cuál?",
    "1. window_move_ws 2\n2. window_float 5\nDi «uno» o «dos» en 8 s; otra orden la deja.",
)


def offering(
    *,
    runner: ScriptedRunner | None = None,
    notifier: ScriptedNotifier | None = None,
    picks: RecordingPicks | None = None,
) -> Daemonish:
    orfeo = Daemonish(
        runner=runner, notifier=notifier or ScriptedNotifier(None), picks=picks, table=CHOICES
    )
    assert isinstance(orfeo.say("bájalo").execution, Offered)
    return orfeo


def test_a_choice_runs_nothing_and_offers_both_readings() -> None:
    notifier = ScriptedNotifier(None)
    orfeo = offering(notifier=notifier)
    assert notifier.calls == [WHICH_ES]
    assert orfeo.session.choosing == Choosing(
        READINGS, "bájalo", START, START + timedelta(seconds=8)
    )
    assert orfeo.session.pending is None
    entry = orfeo.last()
    assert (entry.outcome, entry.intent_id, entry.layer) == (
        Outcome.PENDING,
        "window_move_ws",
        Layer.LLM,
    )
    assert entry.detail == "offered window_move_ws / window_float"


def test_the_choice_is_offered_in_the_language_it_was_heard_in() -> None:
    notifier = ScriptedNotifier(None)
    Daemonish(notifier=notifier, table=CHOICES).say("which")
    assert notifier.calls[0][0] == "Which one?"
    assert notifier.calls[0][1].endswith(
        "Say “one” or “two” within 8 s; another command sets it aside."
    )


def test_a_pick_runs_that_option_as_if_heard_alone_and_labels_it() -> None:
    runner, picks = ScriptedRunner(None), RecordingPicks()
    orfeo = offering(runner=runner, picks=picks)
    orfeo.clock.advance(3)
    report = orfeo.say("dos")
    assert report.execution == Ran(FLOAT_5, FLOAT_ARGV, via=PICK_2)
    assert runner.calls == [FLOAT_ARGV]
    assert (report.session.choosing, report.session.undoable) == (None, FLOAT_5)
    assert report.unrecorded is None
    entry = orfeo.last()
    assert (entry.intent_id, entry.meta, entry.argv, entry.detail) == (
        "choose_option",
        MetaKind.CHOOSE_OPTION,
        FLOAT_ARGV,
        "chose window_float",
    )
    [pick] = picks.picks
    assert pick.at == START + timedelta(seconds=3)
    assert pick.rejected == "window_move_ws"
    assert pick.chosen == HistoryEntry(
        at=START,
        text="bájalo",
        outcome=Outcome.RAN,
        intent_id="window_float",
        language=Language.ES,
        slots={"ws": 5},
        layer=Layer.LLM,
    )


def test_a_red_pick_still_waits_for_confirmation() -> None:
    runner, picks = ScriptedRunner(None), RecordingPicks()
    notifier = ScriptedNotifier(None, None, None)
    orfeo = Daemonish(runner=runner, notifier=notifier, picks=picks, table=CHOICES)
    orfeo.say("quítalo")
    report = orfeo.say("uno")
    assert isinstance(report.execution, Asked)
    assert report.execution.via == PICK_1
    assert (report.session.choosing, runner.calls) == (None, [])
    assert report.session.pending is not None
    assert picks.picks[0].chosen.outcome is Outcome.PENDING
    assert isinstance(orfeo.say("sí").execution, Ran)
    assert runner.calls == [ARGV]


def test_another_command_sets_the_choice_aside_and_runs() -> None:
    runner = ScriptedRunner(None)
    orfeo = offering(runner=runner)
    report = orfeo.say("mueve al 2")
    assert report.execution == Ran(Match(MOVE, {"ws": 2}, "es"), TO_2_ARGV)
    assert report.session.choosing is None


def test_unheard_speech_sets_the_choice_aside() -> None:
    orfeo = offering()
    report = orfeo.say("hola qué tal")
    assert (report.execution, report.session) == (None, Session())


def test_no_drops_the_choice_and_says_so() -> None:
    notifier = ScriptedNotifier(None, None)
    orfeo = offering(notifier=notifier)
    report = orfeo.say("no")
    assert report.execution == Handled(Match(CANCEL, {}, "es"), "cancelled the choice")
    assert notifier.calls[1] == ("Orfeo", "Cancelado: window_move_ws / window_float")
    assert report.session == Session()


def test_a_pick_without_an_option_fails_and_labels_nothing() -> None:
    orfeo = offering()
    report = orfeo.say("elige")
    assert report.execution == Failed(PICK_NONE, None, Failure("no option 1 or 2 was named"))
    assert report.session == Session()


def test_a_pick_with_no_choice_open_fails() -> None:
    report = Daemonish(table=CHOICES).say("uno")
    assert report.execution == Failed(
        PICK_1, None, Failure("no choice is open, and no list was shown in the last 5 minutes")
    )


def test_a_pick_after_the_deadline_is_too_late() -> None:
    orfeo = offering()
    orfeo.clock.advance(8)
    report = orfeo.say("uno")
    assert report.execution == Failed(
        PICK_1, None, Failure("no choice is open, and no list was shown in the last 5 minutes")
    )


def test_a_pick_that_cannot_be_labelled_still_runs_and_says_so() -> None:
    runner = ScriptedRunner(None)
    orfeo = offering(runner=runner, picks=RecordingPicks(PermissionError(13, "Permission denied")))
    report = orfeo.say("uno")
    assert isinstance(report.execution, Ran)
    assert runner.calls == [TO_2_ARGV]
    assert report.unrecorded == Failure("choice not recorded: Permission denied")


def test_a_pick_unrecorded_twice_reports_both() -> None:
    history = MemoryHistory(append_error=OSError(28, "No space left on device"))
    orfeo = Daemonish(
        runner=ScriptedRunner(None),
        notifier=ScriptedNotifier(None),
        history=history,
        picks=RecordingPicks(OSError(28, "No space left on device")),
        table=CHOICES,
    )
    orfeo.say("bájalo")
    assert orfeo.say("uno").unrecorded == Failure(
        "choice not recorded: No space left on device; "
        + "history not recorded: No space left on device"
    )


def test_a_tap_cannot_answer_a_choice_and_leaves_it_open() -> None:
    orfeo = offering()
    assert orfeo.executor.confirm(orfeo.session) == (None, orfeo.session)


def test_cancel_without_an_utterance_drops_the_choice() -> None:
    notifier = ScriptedNotifier(None, None)
    orfeo = offering(notifier=notifier)
    choosing = orfeo.session.choosing
    assert choosing is not None
    assert orfeo.executor.cancel(orfeo.session) == (Dropped(choosing), Session())
    assert notifier.calls[1] == ("Orfeo", "Cancelado: window_move_ws / window_float")


def test_an_unanswered_choice_expires_after_its_window() -> None:
    notifier = ScriptedNotifier(None, None)
    orfeo = offering(notifier=notifier)
    choosing = orfeo.session.choosing
    assert choosing is not None
    orfeo.clock.advance(7)
    assert orfeo.executor.expire(orfeo.session) == (None, orfeo.session)
    orfeo.clock.advance(1)
    assert orfeo.executor.expire(orfeo.session) == (Dropped(choosing), Session())
    assert notifier.calls[1] == ("Orfeo", "Sin elegir: window_move_ws / window_float")


def test_a_choice_heard_while_red_is_held_cancels_it_and_offers_nothing() -> None:
    notifier = ScriptedNotifier(None, None)
    orfeo = Daemonish(notifier=notifier, table=CHOICES)
    orfeo.say("borra todo")
    report = orfeo.say("bájalo")
    assert isinstance(report.execution, Cancelled)
    assert report.execution.match == TO_2
    assert report.session == Session()
