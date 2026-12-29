from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import timedelta

import pytest

from orfeo.application.execute import (
    Answered,
    Asked,
    Executor,
    Failed,
    Handled,
    Ran,
    Refused,
    Repetition,
    Report,
)
from orfeo.application.interpret import NO_HANDLERS
from orfeo.application.ports import (
    Answer,
    Controls,
    Failure,
    IntentHandler,
    MisrouteLog,
    PickLog,
    QuestionAnswerer,
    Reply,
    Steps,
)
from orfeo.domain.answer import Exchange
from orfeo.domain.catalog import Catalog, Choice, Layer, Match
from orfeo.domain.conversation import Conversation
from orfeo.domain.execution import Refusal
from orfeo.domain.history import HistoryEntry, Misroute, Outcome
from orfeo.domain.intent import (
    ANSWERING,
    ITEM_NUMBER_SLOT,
    ITEM_ROLE_SLOT,
    OPTION_SLOT,
    PROFILE_SLOT,
    PROFILE_SOURCE,
    SCENE_SLOT,
    SCENE_SOURCE,
    Command,
    Handler,
    Intent,
    Meta,
    MetaKind,
    Risk,
)
from orfeo.domain.items import Role
from orfeo.domain.language import Language
from orfeo.domain.media import PlayerFault
from orfeo.domain.notes import NOTE_LIMIT, NOTE_QUERY_SLOT, NOTE_TEXT_SLOT, QUERY_LIMIT
from orfeo.domain.providers import Trust
from orfeo.domain.session import Session
from orfeo.domain.slots import ChoiceSlot, DynamicSlot, RefSlot, SlotSpec, TextSlot
from orfeo.domain.timers import NOTE_SLOT, WHICH_SLOT
from orfeo.domain.todos import TITLE_LIMIT, TODO_KIND, TODO_TITLE_SLOT
from tests.factories import OPTION_VALUES, TIMER_SLOTS, make_intent
from tests.fakes import (
    START,
    MemoryHistory,
    NoMisroutes,
    NoPicks,
    RecordingMisroutes,
    RecordingPicks,
    ScriptedAnswers,
    ScriptedHandler,
    ScriptedNotifier,
    ScriptedRunner,
    SteppingClock,
    TableMatcher,
)

ARGV = ("hyprctl", "dispatch", "movetoworkspace", "2")
MOVE = make_intent()
OPEN = make_intent(
    "app_open",
    action=Handler("orfeo.apps:open"),
    slots={"app": DynamicSlot(name="app", source="apps")},
    templates={},
)


def meta(kind: MetaKind, risk: Risk = Risk.GREEN) -> Intent:  # noqa: PLR0912 - one branch per meta kind with slots
    slots: dict[str, SlotSpec] = {}
    if kind is MetaKind.PROFILE_SET:
        slots[PROFILE_SLOT] = DynamicSlot(name=PROFILE_SLOT, source=PROFILE_SOURCE)
    if kind is MetaKind.SCENE_SET:
        slots[SCENE_SLOT] = DynamicSlot(name=SCENE_SLOT, source=SCENE_SOURCE)
    if kind is MetaKind.CHOOSE_OPTION:
        slots[OPTION_SLOT] = ChoiceSlot(name=OPTION_SLOT, values=OPTION_VALUES)
    if kind in {MetaKind.TIMER_SET, MetaKind.REMIND}:
        slots.update(TIMER_SLOTS)
    if kind is MetaKind.REMIND:
        slots[NOTE_SLOT] = TextSlot(name=NOTE_SLOT)
    if kind is MetaKind.ITEM_ACT:
        slots[ITEM_NUMBER_SLOT] = ChoiceSlot(
            name=ITEM_NUMBER_SLOT, values={str(n): str(n) for n in range(1, 21)}
        )
        slots[ITEM_ROLE_SLOT] = ChoiceSlot(name=ITEM_ROLE_SLOT, values={"hecha": "done"})
    if kind is MetaKind.FOCUS_ACT:
        slots[ITEM_ROLE_SLOT] = ChoiceSlot(name=ITEM_ROLE_SLOT, values={"hecho": "done"})
    if kind is MetaKind.TIMER_CANCEL:
        slots[WHICH_SLOT] = ChoiceSlot(name=WHICH_SLOT, values={"el": "last", "todos": "all"})
    if kind is MetaKind.TRANSLATE_TYPE:
        slots["lang"] = ChoiceSlot(name="lang", values={"inglés": "en"})
        slots["text"] = TextSlot(name="text")
    if kind is MetaKind.TODO_ADD:
        slots[TODO_TITLE_SLOT] = TextSlot(name=TODO_TITLE_SLOT, max_length=TITLE_LIMIT)
    if kind is MetaKind.NOTE_ADD:
        slots[NOTE_TEXT_SLOT] = TextSlot(name=NOTE_TEXT_SLOT, max_length=NOTE_LIMIT)
    if kind is MetaKind.NOTE_SEARCH:
        slots[NOTE_QUERY_SLOT] = TextSlot(name=NOTE_QUERY_SLOT, max_length=QUERY_LIMIT)
    role = TODO_ROLES.get(kind)
    if kind in REF_METAS:
        slots["todo"] = RefSlot(name="todo", kind=TODO_KIND)
    return make_intent(
        kind.value,
        risk=risk,
        action=Meta(kind),
        slots=slots,
        templates={Language.ES: (f"meta {kind} es",), Language.EN: (f"meta {kind} en",)},
        acts_on=TODO_KIND if role is not None else "",
        role=role,
    )


TODO_ROLES = {
    MetaKind.TODO_LIST: Role.LIST,
    MetaKind.TODO_DONE: Role.DONE,
    MetaKind.TODO_LATER: Role.LATER,
}
"""The role each to-do meta must declare for the to-dos it lists or acts on (D-200)."""
REF_METAS = frozenset(
    {*(kind for kind, role in TODO_ROLES.items() if role is not Role.LIST), MetaKind.TODO_STOP}
)
"""The to-do metas that act on one to-do, named by a ref slot (D-200, D-208)."""


REPEAT, MISROUTE, HELP = meta(MetaKind.REPEAT), meta(MetaKind.MISROUTE), meta(MetaKind.HELP)


def heard(intent: Intent, language: str = "es", **slots: int | str) -> Match:
    return Match(intent, slots, language)


def executor(
    table: Mapping[str, Match | Choice],
    *,
    catalog: Iterable[Intent] = (),
    runner: ScriptedRunner | None = None,
    notifier: ScriptedNotifier | None = None,
    history: MemoryHistory | None = None,
    misroutes: MisrouteLog | None = None,
    picks: PickLog | None = None,
    handlers: Mapping[str, IntentHandler] = NO_HANDLERS,
    controls: Controls | None = None,
    answers: QuestionAnswerer | None = None,
) -> Executor:
    in_table = {
        m.intent.id: m.intent
        for found in table.values()
        for m in (found.options if isinstance(found, Choice) else (found,))
    }
    return Executor(
        catalog=Catalog({**in_table, **{i.id: i for i in catalog}}.values()),
        matcher=TableMatcher(table),
        runner=runner or ScriptedRunner(),
        notifier=notifier or ScriptedNotifier(),
        history=history or MemoryHistory(),
        misroutes=misroutes or NoMisroutes(),
        picks=picks or NoPicks(),
        clock=SteppingClock(),
        handlers=handlers,
        controls=controls,
        answers=answers,
    )


def ran(
    intent: Intent, text: str = "x", language: Language = Language.ES, **slots: int | str
) -> HistoryEntry:
    return HistoryEntry(
        at=START - timedelta(minutes=1),
        text=text,
        outcome=Outcome.RAN,
        intent_id=intent.id,
        language=language,
        slots=slots,
    )


def recorded(history: MemoryHistory) -> HistoryEntry:
    (entry,) = history.entries
    return entry


# --- the risk policy, carried out ---------------------------------------------------


def test_no_match_runs_nothing() -> None:
    assert executor({}).run("hola").execution is None


def test_green_runs_without_a_toast() -> None:
    runner = ScriptedRunner(None)
    result = executor({"x": heard(MOVE, ws=2)}, runner=runner).run("x").execution
    assert isinstance(result, Ran)
    assert (result.argv, result.toast_failure) == (ARGV, None)
    assert runner.calls == [ARGV]


def test_yellow_runs_then_toasts_the_intent_id() -> None:
    runner, notifier = ScriptedRunner(None), ScriptedNotifier(None)
    yellow = make_intent(risk=Risk.YELLOW)
    result = executor({"x": heard(yellow, ws=2)}, runner=runner, notifier=notifier).run("x")
    assert isinstance(result.execution, Ran)
    assert result.execution.toast_failure is None
    assert runner.calls == [ARGV]
    assert notifier.calls == [("Orfeo", "Ran window_move_ws")]


def test_a_failed_toast_does_not_hide_a_successful_run() -> None:
    toast_failure = Failure("notify-send: program not found")
    result = executor(
        {"x": heard(make_intent(risk=Risk.YELLOW), ws=2)},
        runner=ScriptedRunner(None),
        notifier=ScriptedNotifier(toast_failure),
    ).run("x")
    assert isinstance(result.execution, Ran)
    assert (result.execution.argv, result.execution.toast_failure) == (ARGV, toast_failure)


def test_red_is_refused_and_runs_nothing() -> None:
    result = executor({"x": heard(make_intent(risk=Risk.RED), ws=2)}).run("x").execution
    assert isinstance(result, Refused)
    assert result.reason is Refusal.NEEDS_CONFIRMATION


def handler_match(risk: Risk = Risk.GREEN) -> Match:
    intent = make_intent(
        "app_open", risk=risk, action=Handler("orfeo.apps:open"), slots={}, templates={}
    )
    return Match(intent, {}, "en")


def test_unknown_handler_is_refused_and_runs_nothing() -> None:
    result = (
        executor({"x": handler_match()}, handlers={"orfeo.apps:focus": ScriptedHandler()})
        .run("x")
        .execution
    )
    assert isinstance(result, Refused)
    assert result.reason is Refusal.UNKNOWN_HANDLER


@pytest.mark.parametrize(("risk", "toasts"), [(Risk.GREEN, []), (Risk.YELLOW, [None])])
def test_handler_argv_runs_like_a_command(risk: Risk, toasts: list[Failure | None]) -> None:
    handler, runner = ScriptedHandler(ARGV), ScriptedRunner(None)
    notifier = ScriptedNotifier(*toasts)
    result = executor(
        {"x": handler_match(risk)},
        runner=runner,
        notifier=notifier,
        handlers={"orfeo.apps:open": handler},
    ).run("x")
    assert isinstance(result.execution, Ran)
    assert runner.calls == [ARGV]
    assert len(handler.calls) == 1
    assert len(notifier.calls) == len(toasts)


def test_red_handler_is_refused_before_it_resolves() -> None:
    result = executor(
        {"x": handler_match(Risk.RED)}, handlers={"orfeo.apps:open": ScriptedHandler()}
    ).run("x")
    assert isinstance(result.execution, Refused)
    assert result.execution.reason is Refusal.NEEDS_CONFIRMATION


@pytest.mark.parametrize(
    ("resolved", "failure"),
    [
        (Failure("Firefox is not running"), Failure("Firefox is not running")),
        ((), Failure("orfeo.apps:open: resolved to no command")),
    ],
)
def test_handler_failure_runs_nothing(
    resolved: tuple[str, ...] | Failure, failure: Failure
) -> None:
    result = executor(
        {"x": handler_match(Risk.YELLOW)},
        handlers={"orfeo.apps:open": ScriptedHandler(resolved)},
    ).run("x")
    assert isinstance(result.execution, Failed)
    assert (result.execution.argv, result.execution.failure) == (None, failure)


SWITCH = ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 3 })")
LAUNCH = ("gtk-launch", "firefox.desktop")


@pytest.mark.parametrize(("risk", "toasts"), [(Risk.GREEN, []), (Risk.YELLOW, [None])])
def test_handler_steps_run_in_order_under_one_risk(
    risk: Risk, toasts: list[Failure | None]
) -> None:
    runner, notifier, history = (
        ScriptedRunner(None, None),
        ScriptedNotifier(*toasts),
        MemoryHistory(),
    )
    result = executor(
        {"x": handler_match(risk)},
        runner=runner,
        notifier=notifier,
        history=history,
        handlers={"orfeo.apps:open": ScriptedHandler(Steps((SWITCH, LAUNCH)))},
    ).run("x")
    assert result.execution == Ran(handler_match(risk), LAUNCH, before=(SWITCH,))
    assert runner.calls == [SWITCH, LAUNCH]
    assert len(notifier.calls) == len(toasts)
    entry = recorded(history)
    assert (entry.outcome, entry.argv) == (Outcome.RAN, LAUNCH)
    assert entry.detail == "after hyprctl dispatch 'hl.dsp.focus({ workspace = 3 })'"


def test_the_first_failing_step_stops_the_rest_and_says_how_far_it_got() -> None:
    runner = ScriptedRunner(None, Failure("gtk-launch: exit status 1"))
    result = executor(
        {"x": handler_match(Risk.YELLOW)},
        runner=runner,
        handlers={"orfeo.apps:open": ScriptedHandler(Steps((SWITCH, LAUNCH, ARGV)))},
    ).run("x")
    assert result.execution == Failed(
        handler_match(Risk.YELLOW),
        LAUNCH,
        Failure("gtk-launch: exit status 1 (after 1 of 3 steps ran)"),
    )
    assert runner.calls == [SWITCH, LAUNCH]


def test_a_first_step_that_fails_runs_nothing_else() -> None:
    runner = ScriptedRunner(Failure("hyprctl: exit status 1"))
    result = executor(
        {"x": handler_match()},
        runner=runner,
        handlers={"orfeo.apps:open": ScriptedHandler(Steps((SWITCH, LAUNCH)))},
    ).run("x")
    assert result.execution == Failed(handler_match(), SWITCH, Failure("hyprctl: exit status 1"))
    assert runner.calls == [SWITCH]


@pytest.mark.parametrize(
    ("steps", "failure"),
    [
        (Steps(()), "orfeo.apps:open: resolved to no command"),
        (Steps((SWITCH, ())), "orfeo.apps:open: resolved to an empty step"),
    ],
)
def test_steps_with_nothing_to_run_run_nothing(steps: Steps, failure: str) -> None:
    result = executor(
        {"x": handler_match()}, handlers={"orfeo.apps:open": ScriptedHandler(steps)}
    ).run("x")
    assert result.execution == Failed(handler_match(), None, Failure(failure))


def test_repeat_of_steps_resolves_and_runs_them_again() -> None:
    handler, runner = ScriptedHandler(Steps((SWITCH, LAUNCH))), ScriptedRunner(None, None)
    result = executor(
        {"otra vez": heard(REPEAT)},
        catalog=[OPEN],
        runner=runner,
        history=MemoryHistory(ran(OPEN, app="firefox.desktop")),
        handlers={"orfeo.apps:open": handler},
    ).run("otra vez")
    assert isinstance(result.execution, Ran)
    assert (result.execution.argv, result.execution.before) == (LAUNCH, (SWITCH,))
    assert runner.calls == [SWITCH, LAUNCH]


def test_a_handler_reply_is_answered_and_runs_nothing() -> None:
    handler, notifier = ScriptedHandler(Reply("Suena: Song")), ScriptedNotifier(None)
    history = MemoryHistory()
    result = executor(
        {"qué suena?": handler_match()},
        notifier=notifier,
        history=history,
        handlers={"orfeo.apps:open": handler},
    ).run("Orfeo, ¿qué suena?")
    assert result.execution == Answered(handler_match(), "qué suena?", "Suena: Song")
    assert notifier.calls == [("qué suena?", "Suena: Song")]
    assert (history.entries[-1].outcome, history.entries[-1].detail) == (Outcome.RAN, "answered")


def test_a_reply_never_reaches_the_history() -> None:
    # A reply may be the clipboard's text (D-079): private, like dictation (D-053).
    history = MemoryHistory()
    _ = executor(
        {"qué tengo copiado?": handler_match()},
        notifier=ScriptedNotifier(None),
        history=history,
        handlers={"orfeo.apps:open": ScriptedHandler(Reply("Tienes copiado: «clave»"))},
    ).run("¿qué tengo copiado?")
    assert history.entries
    assert all("clave" not in repr(entry) for entry in history.entries)


def test_a_reply_with_its_own_toast_keeps_its_text_out_of_the_toast() -> None:
    # notify-send's argv is readable in /proc; the copied text stays in the OSD (D-079).
    notifier = ScriptedNotifier(None)
    reply = Reply("Tienes copiado: «clave»", toast="Tienes copiado un texto de 5 caracteres")
    result = executor(
        {"qué tengo copiado?": handler_match()},
        notifier=notifier,
        handlers={"orfeo.apps:open": ScriptedHandler(reply)},
    ).run("¿qué tengo copiado?")
    assert isinstance(result.execution, Answered)
    assert result.execution.answer == "Tienes copiado: «clave»"
    assert notifier.calls == [("qué tengo copiado?", "Tienes copiado un texto de 5 caracteres")]
    # Kept out of the toast, kept out of the room: never said aloud (D-096).
    assert result.execution.private


def test_repeat_of_a_reply_answers_again() -> None:
    match_ = handler_match()
    handler = ScriptedHandler(Reply("Playing: Other"))
    result = executor(
        {"otra vez": heard(REPEAT)},
        catalog=[match_.intent],
        notifier=ScriptedNotifier(None),
        history=MemoryHistory(ran(match_.intent, text="what's playing", language=Language.EN)),
        handlers={"orfeo.apps:open": handler},
    ).run("otra vez")
    assert isinstance(result.execution, Answered)
    assert (result.execution.question, result.execution.answer) == (
        "what's playing",
        "Playing: Other",
    )


def test_a_failed_yellow_command_is_reported_and_not_toasted() -> None:
    failure = Failure("hyprctl: exit status 1")
    result = executor(
        {"x": heard(make_intent(risk=Risk.YELLOW), ws=2)}, runner=ScriptedRunner(failure)
    ).run("x")
    assert isinstance(result.execution, Failed)
    assert (result.execution.argv, result.execution.failure) == (ARGV, failure)


NEXT = make_intent(
    "next",
    action=Command(("playerctl", "next")),
    slots={},
    templates={Language.ES: ("siguiente",), Language.EN: ("next",)},
)


@pytest.mark.parametrize(
    ("fault", "language", "told"),
    [
        (PlayerFault.REFUSED, "es", "El reproductor no puede pasar a la siguiente."),
        (PlayerFault.REFUSED, "en", "The player can't skip to the next track."),
        (PlayerFault.NO_PLAYER, "es", "No hay ningún reproductor abierto."),
        (PlayerFault.NO_PLAYER, "en", "No media player is open."),
    ],
)
def test_a_player_refusal_is_told_plainly_and_recorded_raw(
    fault: PlayerFault, language: str, told: str
) -> None:
    failure = Failure("playerctl: exit status 1: No player could handle this command", fault)
    history = MemoryHistory()
    result = executor(
        {"x": heard(NEXT, language)}, runner=ScriptedRunner(failure), history=history
    ).run("x")
    assert isinstance(result.execution, Failed)
    assert result.execution.told == told
    assert recorded(history).detail == failure.message


def test_any_other_failure_is_told_as_it_is() -> None:
    failure = Failure("playerctl: exit status 1: Could not connect to bus")
    result = executor({"x": heard(NEXT)}, runner=ScriptedRunner(failure)).run("x")
    assert isinstance(result.execution, Failed)
    assert result.execution.told == failure.message


def test_a_step_count_keeps_the_player_fault() -> None:
    failure = Failure("playerctl: exit status 1: No players found", PlayerFault.NO_PLAYER)
    result = executor(
        {"x": handler_match()},
        runner=ScriptedRunner(None, failure),
        handlers={"orfeo.apps:open": ScriptedHandler(Steps((SWITCH, ("playerctl", "play"))))},
    ).run("x")
    assert isinstance(result.execution, Failed)
    assert result.execution.failure.fault is PlayerFault.NO_PLAYER
    assert result.execution.told == "No media player is open."


def test_a_slot_the_command_needs_but_did_not_get_fails_instead_of_raising() -> None:
    result = executor({"x": heard(MOVE)}).run("x").execution
    assert isinstance(result, Failed)
    assert result.failure == Failure("ws: no value for a slot the command needs")


# --- every utterance is recorded ----------------------------------------------------


def test_no_match_is_recorded_with_its_text_and_time() -> None:
    history = MemoryHistory()
    executor({}, history=history).run("abre la puerta")
    assert recorded(history) == HistoryEntry(
        at=START, text="abre la puerta", outcome=Outcome.NO_MATCH
    )


def test_a_run_is_recorded_with_intent_slots_and_argv() -> None:
    history = MemoryHistory()
    executor({"x": heard(MOVE, ws=2)}, runner=ScriptedRunner(None), history=history).run("x")
    assert recorded(history) == HistoryEntry(
        at=START,
        text="x",
        outcome=Outcome.RAN,
        intent_id="window_move_ws",
        language=Language.ES,
        slots={"ws": 2},
        argv=ARGV,
    )


def test_a_refusal_is_recorded_with_its_reason() -> None:
    history = MemoryHistory()
    executor({"x": heard(make_intent(risk=Risk.RED), ws=2)}, history=history).run("x")
    entry = recorded(history)
    assert (entry.outcome, entry.intent_id, entry.argv) == (
        Outcome.REFUSED,
        "window_move_ws",
        None,
    )
    assert entry.detail == Refusal.NEEDS_CONFIRMATION.value


def test_a_failure_is_recorded_with_argv_and_why() -> None:
    history = MemoryHistory()
    failure = Failure("hyprctl: exit status 1")
    executor({"x": heard(MOVE, ws=2)}, runner=ScriptedRunner(failure), history=history).run("x")
    entry = recorded(history)
    assert (entry.outcome, entry.argv, entry.detail) == (Outcome.FAILED, ARGV, str(failure))


def test_a_toast_that_was_not_shown_is_noted_in_the_entry() -> None:
    history = MemoryHistory()
    executor(
        {"x": heard(make_intent(risk=Risk.YELLOW), ws=2)},
        runner=ScriptedRunner(None),
        notifier=ScriptedNotifier(Failure("no daemon")),
        history=history,
    ).run("x")
    assert recorded(history).detail == "toast not shown: no daemon"


@pytest.mark.parametrize(
    ("table", "runs", "expected"),
    [({}, [], type(None)), ({"x": heard(MOVE, ws=2)}, [None], Ran)],
)
def test_a_history_write_failure_never_changes_the_outcome(
    table: Mapping[str, Match], runs: list[Failure | None], expected: type
) -> None:
    runner = ScriptedRunner(*runs)
    history = MemoryHistory(append_error=PermissionError(13, "Permission denied"))
    result = executor(table, runner=runner, history=history).run("x")
    assert isinstance(result.execution, expected)
    assert result.unrecorded == Failure("history not recorded: Permission denied")
    assert len(runner.calls) == len(runs)


def test_a_recorded_utterance_reports_nothing_unrecorded() -> None:
    assert executor({}).run("x") == Report(None, None)


# --- repeat ---------------------------------------------------------------------------


def test_repeat_with_nothing_to_repeat_fails_and_is_recorded_as_meta() -> None:
    history = MemoryHistory()
    result = executor({"otra vez": heard(REPEAT)}, history=history).run("otra vez")
    assert isinstance(result.execution, Failed)
    assert result.execution.failure == Failure("nothing to repeat")
    assert result.execution.shown == "No hay nada que repetir."
    entry = recorded(history)
    assert (entry.intent_id, entry.meta, entry.outcome) == ("repeat", MetaKind.REPEAT, "failed")


def test_repeat_passes_over_repeats_and_stray_speech() -> None:
    again = HistoryEntry(
        at=START,
        text="otra vez",
        outcome=Outcome.RAN,
        intent_id="repeat",
        language=Language.ES,
        meta=MetaKind.REPEAT,
    )
    stray = HistoryEntry(at=START, text="bla", outcome=Outcome.NO_MATCH)
    runner = ScriptedRunner(None)
    history = MemoryHistory(ran(MOVE, ws=7), again, stray)
    result = executor(
        {"otra vez": heard(REPEAT)}, catalog=[MOVE], runner=runner, history=history
    ).run("otra vez")
    assert isinstance(result.execution, Ran)
    assert runner.calls == [("hyprctl", "dispatch", "movetoworkspace", "7")]


TODO_LIST = meta(MetaKind.TODO_LIST)


@pytest.mark.parametrize(
    ("last", "failure", "shown"),
    [
        (
            HistoryEntry(
                at=START,
                text="¿qué tengo pendiente?",
                outcome=Outcome.RAN,
                intent_id="todo_list",
                language=Language.ES,
                meta=MetaKind.TODO_LIST,
            ),
            "cannot repeat todo_list: it was about Orfeo itself",
            {
                "es": "No puedo repetir eso: era algo para Orfeo.",
                "en": "I can't repeat that: it was for Orfeo itself.",
            },
        ),
        (
            HistoryEntry(
                at=START, text="r", outcome=Outcome.REFUSED, intent_id="lock", language=Language.ES
            ),
            "cannot repeat lock: it did not run",
            {
                "es": "No puedo repetir eso: no llegó a hacerse.",
                "en": "I can't repeat that: it was never done.",
            },
        ),
    ],
)
@pytest.mark.parametrize("language", ["es", "en"])
def test_repeat_after_a_command_it_cannot_repeat_runs_nothing_and_says_why(
    last: HistoryEntry, failure: str, shown: dict[str, str], language: str
) -> None:
    runner, history = ScriptedRunner(), MemoryHistory(ran(MOVE, ws=7), last)
    result = executor(
        {"again": heard(REPEAT, language)},
        catalog=[MOVE, TODO_LIST],
        runner=runner,
        history=history,
    ).run("again")
    done = result.execution
    assert isinstance(done, Failed)
    assert (str(done.failure), done.told, done.shown) == (failure, failure, shown[language])
    assert runner.calls == []
    assert history.entries[-1].detail == failure


REBOOT = make_intent("reboot", risk=Risk.RED)
REBOOT_ARGV = ("hyprctl", "dispatch", "movetoworkspace", "2")


def confirming(runner: ScriptedRunner, history: MemoryHistory) -> Executor:
    table = {
        "reinicia": heard(REBOOT, ws=2),
        "sí": heard(meta(MetaKind.CONFIRM)),
        "no": heard(meta(MetaKind.CANCEL)),
        "otra vez": heard(REPEAT),
    }
    notifier = ScriptedNotifier(*(None,) * 6)
    built = executor(table, runner=runner, notifier=notifier, history=history)
    return replace(built, confirms=True)


def test_again_after_a_confirmed_red_action_holds_it_for_confirmation_again() -> None:
    runner, history = ScriptedRunner(None, None), MemoryHistory(ran(MOVE, ws=7))
    orfeo, session = confirming(runner, history), Session()
    for said in ("reinicia", "sí"):
        session = orfeo.run(said, session).session
    held = orfeo.run("otra vez", session)
    assert isinstance(held.execution, Asked)
    assert held.execution.match == heard(REBOOT, ws=2)
    assert runner.calls == [REBOOT_ARGV]
    confirmed = orfeo.run("sí", held.session)
    assert isinstance(confirmed.execution, Ran)
    assert runner.calls == [REBOOT_ARGV, REBOOT_ARGV]
    assert isinstance(orfeo.run("otra vez", confirmed.session).execution, Asked)


def test_again_after_a_cancelled_red_action_runs_nothing_and_says_so() -> None:
    runner, history = ScriptedRunner(), MemoryHistory(ran(MOVE, ws=7))
    orfeo, session = confirming(runner, history), Session()
    for said in ("reinicia", "no"):
        session = orfeo.run(said, session).session
    done = orfeo.run("otra vez", session).execution
    assert isinstance(done, Failed)
    assert done.shown == "No puedo repetir eso: se canceló."
    assert str(done.failure) == "cannot repeat the last command: it was cancelled"
    assert runner.calls == []


def test_saying_again_twice_repeats_the_original_twice() -> None:
    runner, history = ScriptedRunner(None, None, None), MemoryHistory()
    orfeo = executor(
        {"mueve al 2": heard(MOVE, ws=2), "otra vez": heard(REPEAT)},
        runner=runner,
        history=history,
    )
    for text in ("mueve al 2", "otra vez", "otra vez"):
        orfeo.run(text)
    assert runner.calls == [ARGV, ARGV, ARGV]
    first, *repeats = history.entries
    assert first.meta is None
    for entry in repeats:
        assert (entry.intent_id, entry.meta, entry.outcome) == ("repeat", "repeat", "ran")
        assert (entry.argv, entry.detail) == (ARGV, "repeat of window_move_ws")


def test_repeat_reports_the_original_match_and_the_repeat_that_ran_it() -> None:
    history = MemoryHistory(ran(MOVE, language=Language.EN, ws=2))
    result = executor(
        {"again": heard(REPEAT, "en")},
        catalog=[MOVE],
        runner=ScriptedRunner(None),
        history=history,
    ).run("again")
    assert result.execution == Ran(
        Match(MOVE, {"ws": 2}, "en"), ARGV, None, via=heard(REPEAT, "en")
    )


def test_repeat_of_an_intent_no_longer_in_the_catalog_fails() -> None:
    result = executor({"otra vez": heard(REPEAT)}, history=MemoryHistory(ran(MOVE, ws=2))).run(
        "otra vez"
    )
    assert isinstance(result.execution, Failed)
    assert result.execution.failure == Failure(
        "cannot repeat window_move_ws: it is no longer in the catalog"
    )


def test_repeat_of_a_yellow_intent_toasts_again() -> None:
    yellow = make_intent(risk=Risk.YELLOW)
    notifier = ScriptedNotifier(None)
    executor(
        {"otra vez": heard(REPEAT)},
        catalog=[yellow],
        runner=ScriptedRunner(None),
        notifier=notifier,
        history=MemoryHistory(ran(yellow, ws=2)),
    ).run("otra vez")
    assert notifier.calls == [("Orfeo", "Ran window_move_ws")]


def test_repeat_asks_the_handler_again_with_the_recorded_slots() -> None:
    focus = ("hyprctl", "dispatch", "focuswindow", "class:^(firefox)$")
    handler, runner = ScriptedHandler(focus), ScriptedRunner(None)
    executor(
        {"otra vez": heard(REPEAT)},
        catalog=[OPEN],
        runner=runner,
        history=MemoryHistory(ran(OPEN, app="firefox.desktop")),
        handlers={"orfeo.apps:open": handler},
    ).run("otra vez")
    assert [dict(m.slots) for m in handler.calls] == [{"app": "firefox.desktop"}]
    assert runner.calls == [focus]


def test_repeat_of_an_intent_that_became_red_is_refused() -> None:
    history = MemoryHistory(ran(MOVE, ws=2))
    result = executor(
        {"otra vez": heard(REPEAT)}, catalog=[make_intent(risk=Risk.RED)], history=history
    ).run("otra vez")
    assert isinstance(result.execution, Refused)
    assert result.execution.via == heard(REPEAT)
    assert history.entries[-1].detail == (
        f"repeat of window_move_ws; {Refusal.NEEDS_CONFIRMATION.value}"
    )


@pytest.mark.parametrize(
    ("now", "failure"),
    [
        (
            make_intent(slots={"ws": ChoiceSlot(name="ws", values={"uno": "1"})}),
            "cannot repeat window_move_ws: ws: 2 is not one of ['1']",
        ),
        (
            make_intent(action=Meta(MetaKind.HELP), slots={}, templates={}),
            "cannot repeat window_move_ws: it is a meta intent",
        ),
    ],
)
def test_repeat_of_an_intent_that_changed_shape_fails(now: Intent, failure: str) -> None:
    result = executor(
        {"otra vez": heard(REPEAT)}, catalog=[now], history=MemoryHistory(ran(MOVE, ws=2))
    ).run("otra vez")
    assert isinstance(result.execution, Failed)
    assert result.execution.failure == Failure(failure)


def test_repeat_of_a_command_whose_slot_disappeared_fails() -> None:
    history = MemoryHistory(ran(MOVE))
    result = executor({"otra vez": heard(REPEAT)}, catalog=[MOVE], history=history).run("otra vez")
    assert isinstance(result.execution, Failed)
    assert result.execution.via == heard(REPEAT)
    assert history.entries[-1].meta is MetaKind.REPEAT


def test_repeat_that_fails_to_run_records_what_it_repeated() -> None:
    history = MemoryHistory(ran(MOVE, ws=2))
    executor(
        {"otra vez": heard(REPEAT)},
        catalog=[MOVE],
        runner=ScriptedRunner(Failure("hyprctl: exit status 1")),
        history=history,
    ).run("otra vez")
    entry = history.entries[-1]
    assert (entry.outcome, entry.argv) == (Outcome.FAILED, ARGV)
    assert entry.detail == "repeat of window_move_ws; hyprctl: exit status 1"


@pytest.mark.parametrize("phrase", ["otra vez", "eso no"])
def test_an_unreadable_history_fails_repeat_and_misroute(phrase: str) -> None:
    history = MemoryHistory(read_error=PermissionError(13, "Permission denied"))
    table = {"otra vez": heard(REPEAT), "eso no": heard(MISROUTE)}
    result = executor(table, history=history).run(phrase)
    assert isinstance(result.execution, Failed)
    assert result.execution.failure == Failure("cannot read history: Permission denied")


# --- a repeat request naming an entry (D-146) -------------------------------------------

EARLIER = START - timedelta(minutes=5)


def test_a_named_entry_is_repeated_though_a_newer_one_ran() -> None:
    older = replace(ran(MOVE, ws=7), at=EARLIER)
    runner, history = ScriptedRunner(None), MemoryHistory(older, ran(MOVE, ws=2))
    orfeo = executor({}, catalog=[MOVE, REPEAT], runner=runner, history=history)
    repetition = orfeo.repetition(EARLIER)
    assert isinstance(repetition, Repetition)
    result = orfeo.repeat(repetition, Session())
    assert result.execution == Ran(
        Match(MOVE, {"ws": 7}, "es"), (*ARGV[:-1], "7"), via=heard(REPEAT)
    )
    assert runner.calls == [("hyprctl", "dispatch", "movetoworkspace", "7")]
    entry = history.entries[-1]
    assert (entry.text, entry.intent_id, entry.meta) == ("meta repeat es", "repeat", "repeat")
    assert entry.detail == "repeat of window_move_ws"


def test_a_named_entry_is_heard_in_its_own_language() -> None:
    older = replace(ran(MOVE, language=Language.EN, ws=2), at=EARLIER)
    orfeo = executor({}, catalog=[MOVE, REPEAT], history=MemoryHistory(older))
    repetition = orfeo.repetition(EARLIER)
    assert isinstance(repetition, Repetition)
    assert (repetition.text, repetition.heard) == ("meta repeat en", heard(REPEAT, "en"))


def test_a_named_red_entry_is_held_for_confirmation() -> None:
    red = make_intent(risk=Risk.RED)
    history = MemoryHistory(replace(ran(red, ws=2), at=EARLIER), ran(MOVE, ws=3))
    notifier = ScriptedNotifier(None)
    orfeo = executor({}, catalog=[red, REPEAT], notifier=notifier, history=history)
    orfeo = replace(orfeo, confirms=True)
    repetition = orfeo.repetition(EARLIER)
    assert isinstance(repetition, Repetition)
    result = orfeo.repeat(repetition, Session())
    assert isinstance(result.execution, Asked)
    assert result.execution.via == heard(REPEAT)
    assert result.session.pending is not None
    assert result.session.pending.match == Match(red, {"ws": 2}, "es")
    assert history.entries[-1].outcome is Outcome.PENDING


def test_a_named_entry_in_a_voice_session_is_repeated_not_sent_as_a_turn() -> None:
    runner = ScriptedRunner(None)
    history = MemoryHistory(replace(ran(MOVE, ws=2), at=EARLIER))
    orfeo = executor({}, catalog=[MOVE, REPEAT], runner=runner, history=history)
    talk = Conversation("0b6f1c9e-0000-4000-8000-000000000001", "los logs", "/home/user")
    repetition = orfeo.repetition(EARLIER)
    assert isinstance(repetition, Repetition)
    result = orfeo.repeat(repetition, Session().converse(talk, Language.ES))
    assert isinstance(result.execution, Ran)
    assert runner.calls == [ARGV]


@pytest.mark.parametrize(
    ("entries", "failure"),
    [
        ((), "no history entry at 2026-11-18T08:55:00+00:00"),
        (
            (replace(ran(MOVE, ws=2), at=EARLIER, outcome=Outcome.FAILED),),
            "cannot repeat the entry at 2026-11-18T08:55:00+00:00: "
            + "only one that ran and was not about Orfeo can be",
        ),
        (
            (replace(ran(HELP), at=EARLIER, meta=MetaKind.HELP),),
            "cannot repeat the entry at 2026-11-18T08:55:00+00:00: "
            + "only one that ran and was not about Orfeo can be",
        ),
        (
            (replace(ran(MOVE, ws=2), at=EARLIER), replace(ran(MOVE, ws=3), at=EARLIER)),
            "2 entries at 2026-11-18T08:55:00+00:00: cannot tell which",
        ),
    ],
)
def test_a_named_entry_that_cannot_be_repeated_is_an_error_and_not_recorded(
    entries: tuple[HistoryEntry, ...], failure: str
) -> None:
    history = MemoryHistory(*entries, ran(MOVE, ws=4))
    orfeo = executor({}, catalog=[MOVE, REPEAT, HELP], history=history)
    assert orfeo.repetition(EARLIER) == Failure(failure)
    assert len(history.entries) == len(entries) + 1


def test_one_repeatable_entry_among_others_at_its_instant_is_named() -> None:
    step = replace(ran(MOVE, ws=2), at=EARLIER)
    plan = replace(ran(HELP), at=EARLIER, meta=MetaKind.HELP)
    orfeo = executor({}, catalog=[MOVE, REPEAT, HELP], history=MemoryHistory(step, plan))
    repetition = orfeo.repetition(EARLIER)
    assert isinstance(repetition, Repetition)
    assert repetition.entry == step


def test_a_named_entry_needs_a_repeat_intent_in_the_catalog() -> None:
    history = MemoryHistory(replace(ran(MOVE, ws=2), at=EARLIER))
    orfeo = executor({}, catalog=[MOVE], history=history)
    assert orfeo.repetition(EARLIER) == Failure("cannot repeat: the catalog has no repeat intent")


def test_an_unreadable_history_fails_a_named_repeat() -> None:
    history = MemoryHistory(read_error=PermissionError(13, "Permission denied"))
    orfeo = executor({}, catalog=[REPEAT], history=history)
    assert orfeo.repetition(EARLIER) == Failure("cannot read history: Permission denied")


# --- misroute -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("language", "toast"),
    [("es", "Anotado: no era window_move_ws"), ("en", "Noted: it wasn't window_move_ws")],
)
def test_misroute_labels_the_last_routed_utterance_and_toasts(language: str, toast: str) -> None:
    target = ran(MOVE, text="mueve al dos", ws=2)
    repeated = HistoryEntry(
        at=START,
        text="otra vez",
        outcome=Outcome.RAN,
        intent_id="repeat",
        language=Language.ES,
        meta=MetaKind.REPEAT,
    )
    unmatched = HistoryEntry(at=START, text="bla", outcome=Outcome.NO_MATCH)
    misroutes, notifier = RecordingMisroutes(), ScriptedNotifier(None)
    history = MemoryHistory(target, repeated, unmatched)
    result = executor(
        {"no": heard(MISROUTE, language)},
        history=history,
        misroutes=misroutes,
        notifier=notifier,
    ).run("no")
    assert misroutes.labels == [Misroute(at=START, entry=target)]
    assert notifier.calls == [("Orfeo", toast)]
    assert result.execution == Handled(heard(MISROUTE, language), "misroute of window_move_ws")
    entry = history.entries[-1]
    assert (entry.intent_id, entry.meta, entry.outcome) == ("misroute", "misroute", "ran")


def test_misroute_labels_refused_and_failed_utterances_too() -> None:
    refused = HistoryEntry(
        at=START, text="apaga", outcome=Outcome.REFUSED, intent_id="lock", detail="red"
    )
    misroutes = RecordingMisroutes()
    executor(
        {"eso no": heard(MISROUTE)},
        history=MemoryHistory(refused),
        misroutes=misroutes,
        notifier=ScriptedNotifier(None),
    ).run("eso no")
    assert [label.entry for label in misroutes.labels] == [refused]


def test_misroute_with_nothing_to_label_fails_and_writes_nothing() -> None:
    history = MemoryHistory(
        HistoryEntry(at=START, text="bla", outcome=Outcome.NO_MATCH),
        HistoryEntry(
            at=START,
            text="ayuda",
            outcome=Outcome.RAN,
            intent_id="help",
            meta=MetaKind.HELP,
        ),
    )
    result = executor({"eso no": heard(MISROUTE)}, history=history).run("eso no")
    assert isinstance(result.execution, Failed)
    assert result.execution.failure == Failure("nothing to mark as misrouted")


def test_a_misroute_label_that_cannot_be_written_fails() -> None:
    result = executor(
        {"eso no": heard(MISROUTE)},
        history=MemoryHistory(ran(MOVE, ws=2)),
        misroutes=RecordingMisroutes(OSError(28, "No space left on device")),
    ).run("eso no")
    assert isinstance(result.execution, Failed)
    assert result.execution.failure == Failure("misroute not recorded: No space left on device")


def test_a_misroute_toast_that_fails_keeps_the_label() -> None:
    misroutes = RecordingMisroutes()
    result = executor(
        {"eso no": heard(MISROUTE)},
        history=MemoryHistory(ran(MOVE, ws=2)),
        misroutes=misroutes,
        notifier=ScriptedNotifier(Failure("no daemon")),
    ).run("eso no")
    assert isinstance(result.execution, Handled)
    assert result.execution.toast_failure == Failure("no daemon")
    assert len(misroutes.labels) == 1


# --- help -----------------------------------------------------------------------------


def help_catalog() -> list[Intent]:
    volume = make_intent(
        "volume_step",
        action=Command(("wpctl", "{dir}")),
        slots={
            "dir": ChoiceSlot(
                name="dir",
                phrases={
                    Language.ES: {"sube": "+", "baja": "-"},
                    Language.EN: {"up": "+", "down": "-"},
                },
            )
        },
        templates={Language.ES: ("{dir} el volumen",), Language.EN: ("turn it {dir}",)},
    )
    return [MOVE, volume]


@pytest.mark.parametrize(
    ("language", "summary", "body"),
    [
        ("es", "Puedes decir", "meta help es\nsube el volumen\nmueve esto al workspace 5"),
        ("en", "You can say", "meta help en\nturn it up\nmove this to workspace 5"),
    ],
)
def test_help_toasts_one_phrase_per_intent_in_the_utterance_language(
    language: str, summary: str, body: str
) -> None:
    notifier = ScriptedNotifier(None)
    result = executor(
        {"help": heard(HELP, language)}, catalog=help_catalog(), notifier=notifier
    ).run("help")
    assert notifier.calls == [(summary, body)]
    assert isinstance(result.execution, Handled)


def test_help_whose_toast_fails_has_failed() -> None:
    result = executor({"help": heard(HELP)}, notifier=ScriptedNotifier(Failure("no daemon"))).run(
        "help"
    )
    assert isinstance(result.execution, Failed)
    assert result.execution.failure == Failure("no daemon")


def test_a_yellow_meta_intent_also_toasts_that_it_ran() -> None:
    notifier = ScriptedNotifier(None, Failure("no daemon"))
    result = executor({"help": heard(meta(MetaKind.HELP, Risk.YELLOW))}, notifier=notifier).run(
        "help"
    )
    assert notifier.calls[1] == ("Orfeo", "Ran help")
    assert isinstance(result.execution, Handled)
    assert result.execution.toast_failure == Failure("no daemon")


@pytest.mark.parametrize(
    "kind",
    [
        k
        for k in MetaKind
        if k not in ANSWERING
        and k not in {MetaKind.ACT, MetaKind.ITEM_ACT, MetaKind.FOCUS_ACT, MetaKind.FOCUS_READ}
    ],
)
def test_a_red_meta_intent_is_refused_before_it_does_anything(kind: MetaKind) -> None:
    # A meta acting on an item is heard naming it: unnamed, it takes the focus item first
    # (D-193).
    named = {"todo": "1"} if kind in REF_METAS else {}
    result = executor({"x": heard(meta(kind, Risk.RED), **named)}).run("x")
    assert isinstance(result.execution, Refused)
    assert result.execution.reason is Refusal.NEEDS_CONFIRMATION


# --- wake word and profiles (M6) --------------------------------------------------------


class ScriptedControls:
    """Answers only the changes it was given results for; any other fails the test."""

    def __init__(self, *results: Failure | None) -> None:
        self._results: list[Failure | None] = list(results)
        self.calls: list[str] = []

    def set_wake_word(self, *, enabled: bool) -> Failure | None:
        return self._answer(f"wake_word={enabled}")

    def set_voice(self, *, enabled: bool) -> Failure | None:
        return self._answer(f"voice={enabled}")

    def set_sounds(self, *, enabled: bool) -> Failure | None:
        return self._answer(f"sounds={enabled}")

    def set_profile(self, name: str) -> Failure | None:
        return self._answer(f"profile={name}")

    def _answer(self, call: str) -> Failure | None:
        if not self._results:
            pytest.fail(f"unexpected {call}")
        self.calls.append(call)
        return self._results.pop(0)


WAKE_ON, WAKE_OFF = meta(MetaKind.WAKE_WORD_ON), meta(MetaKind.WAKE_WORD_OFF)
PROFILE_SET = meta(MetaKind.PROFILE_SET)


@pytest.mark.parametrize(
    ("kind", "language", "call", "toast", "detail"),
    [
        (
            MetaKind.WAKE_WORD_ON,
            "es",
            "wake_word=True",
            "Palabra de activación activada",
            "wake word on",
        ),
        (MetaKind.WAKE_WORD_OFF, "en", "wake_word=False", "Wake word off", "wake word off"),
    ],
)
def test_the_wake_word_is_switched_through_the_controls_and_toasted(
    kind: MetaKind, language: str, call: str, toast: str, detail: str
) -> None:
    intent = meta(kind)
    controls, notifier, history = ScriptedControls(None), ScriptedNotifier(None), MemoryHistory()
    found = heard(intent, language)
    run = executor({"x": found}, controls=controls, notifier=notifier, history=history)
    assert run.run("x").execution == Handled(found, detail)
    assert controls.calls == [call]
    assert notifier.calls == [("Orfeo", toast)]
    assert recorded(history).meta is kind


@pytest.mark.parametrize(
    ("kind", "language", "call", "toast", "detail"),
    [
        (MetaKind.VOICE_ON, "es", "voice=True", "Voz activada", "voice on"),
        (MetaKind.VOICE_OFF, "en", "voice=False", "Voice off", "voice off"),
        (MetaKind.SOUNDS_ON, "en", "sounds=True", "Sounds on", "sounds on"),
        (MetaKind.SOUNDS_OFF, "es", "sounds=False", "Sonidos desactivados", "sounds off"),
    ],
)
def test_the_voice_and_sounds_are_switched_through_the_controls_and_toasted(
    kind: MetaKind, language: str, call: str, toast: str, detail: str
) -> None:
    controls, notifier, history = ScriptedControls(None), ScriptedNotifier(None), MemoryHistory()
    found = heard(meta(kind), language)
    run = executor({"x": found}, controls=controls, notifier=notifier, history=history)
    assert run.run("x").execution == Handled(found, detail)
    assert controls.calls == [call]
    assert notifier.calls == [("Orfeo", toast)]
    assert recorded(history).meta is kind


@pytest.mark.parametrize("kind", [MetaKind.VOICE_ON, MetaKind.SOUNDS_OFF])
def test_a_voice_or_sounds_switch_the_controls_refuse_fails_with_their_reason(
    kind: MetaKind,
) -> None:
    found = heard(meta(kind))
    controls = ScriptedControls(Failure("no voice engine"))
    execution = executor({"x": found}, controls=controls).run("x").execution
    assert execution == Failed(found, None, Failure("no voice engine"))


def test_a_profile_is_set_by_the_name_in_its_slot() -> None:
    controls, notifier = ScriptedControls(None), ScriptedNotifier(None)
    found = heard(PROFILE_SET, "en", profile="gaming")
    run = executor({"x": found}, controls=controls, notifier=notifier)
    assert run.run("x").execution == Handled(found, "profile gaming")
    assert controls.calls == ["profile=gaming"]
    assert notifier.calls == [("Orfeo", "Profile: gaming")]


@pytest.mark.parametrize(
    "found",
    [
        heard(WAKE_ON),
        heard(WAKE_OFF),
        heard(PROFILE_SET, profile="gaming"),
        heard(meta(MetaKind.VOICE_ON)),
        heard(meta(MetaKind.SOUNDS_OFF)),
    ],
)
def test_without_the_daemon_a_switch_fails_and_says_why(found: Match) -> None:
    execution = executor({"x": found}).run("x").execution
    assert isinstance(execution, Failed)
    assert execution.failure == Failure(f"{found.intent.id} needs the daemon (orfeo daemon)")


@pytest.mark.parametrize("found", [heard(WAKE_ON), heard(PROFILE_SET, profile="office")])
def test_a_switch_the_controls_refuse_fails_without_a_toast(found: Match) -> None:
    controls = ScriptedControls(Failure("cannot save state.toml"))
    execution = executor({"x": found}, controls=controls).run("x").execution
    assert execution == Failed(found, None, Failure("cannot save state.toml"))


def test_a_profile_match_without_a_name_fails() -> None:
    found = heard(PROFILE_SET)
    execution = executor({"x": found}, controls=ScriptedControls()).run("x").execution
    assert execution == Failed(found, None, Failure("no profile was named"))


# --- questions (ask_general, D-070) -----------------------------------------------------

ASK = Intent(
    id="ask_general",
    risk=Risk.GREEN,
    action=Meta(MetaKind.ASK_GENERAL),
    examples={Language.ES: ("¿cuánto es 2 más 2?",), Language.EN: ("what's 2 plus 2?",)},
)
QUESTION = "Orfeo, ¿cuál es la capital de Australia?"


def test_a_question_is_answered_shown_and_recorded_without_the_answer() -> None:
    answers = ScriptedAnswers("La capital de Australia es Canberra.")
    notifier = ScriptedNotifier(None)
    history = MemoryHistory()
    orfeo = executor(
        {"cuál es la capital de Australia?": heard(ASK)},
        answers=answers,
        notifier=notifier,
        history=history,
    )
    result = orfeo.run(QUESTION)
    question = "cuál es la capital de Australia?"
    assert isinstance(result.execution, Answered)
    assert result.execution.exchange is not None
    exchange = Exchange(
        question, "La capital de Australia es Canberra.", result.execution.exchange.at
    )
    assert result.execution == Answered(
        heard(ASK),
        question,
        "La capital de Australia es Canberra.",
        trust=Trust.LOCAL,
        exchange=exchange,
    )
    assert answers.calls == [(question, Language.ES)]
    assert notifier.calls == [(question, "La capital de Australia es Canberra.")]
    entry = recorded(history)
    assert (entry.text, entry.outcome, entry.intent_id, entry.detail) == (
        QUESTION,
        Outcome.RAN,
        "ask_general",
        "answered",
    )
    assert "Canberra" not in repr(entry)
    shown = result.session.shown
    assert shown is not None
    assert (shown.text, shown.language) == ("La capital de Australia es Canberra.", Language.ES)
    assert result.session == Session(exchange=exchange, shown=shown)


@pytest.mark.parametrize(
    ("routed", "answered", "shown"),
    [
        (Trust.LAN, Trust.LOCAL, Trust.LAN),
        (Trust.LOCAL, Trust.CLOUD, Trust.CLOUD),
        (None, Trust.LAN, Trust.LAN),
    ],
)
def test_an_answer_carries_the_farthest_provider_the_question_reached(
    routed: Trust | None, answered: Trust, shown: Trust
) -> None:
    found = replace(heard(ASK), layer=Layer.LLM, trust=routed)
    answers = ScriptedAnswers(Answer("Canberra.", answered))
    orfeo = executor({"x": found}, answers=answers, notifier=ScriptedNotifier(None))
    execution = orfeo.run("x").execution
    assert isinstance(execution, Answered)
    assert execution.trust is shown


def test_the_answer_is_asked_for_in_the_language_the_question_was_heard_in() -> None:
    answers = ScriptedAnswers("15% of 80 is 12.")
    orfeo = executor(
        {"what's 15% of 80": heard(ASK, "en")}, answers=answers, notifier=ScriptedNotifier(None)
    )
    _ = orfeo.run("what's 15% of 80")
    assert answers.calls == [("what's 15% of 80", Language.EN)]


def test_an_answer_whose_toast_fails_still_stands() -> None:
    orfeo = executor(
        {"q": heard(ASK)},
        answers=ScriptedAnswers("sí"),
        notifier=ScriptedNotifier(Failure("no notify-send")),
    )
    result = orfeo.run("q")
    assert isinstance(result.execution, Answered)
    assert result.execution.toast_failure == Failure("no notify-send")


def test_without_an_agent_model_a_question_fails_and_says_so() -> None:
    result = executor({"q": heard(ASK)}).run("q")
    assert result.execution == Failed(
        heard(ASK), None, Failure("no agent model: set [layers.agent]")
    )


def test_an_agent_failure_is_a_failed_question_and_shows_nothing() -> None:
    timeout = Failure("ollama: no answer from qwen within 8s")
    orfeo = executor({"q": heard(ASK)}, answers=ScriptedAnswers(timeout))
    assert orfeo.run("q").execution == Failed(heard(ASK), None, timeout)


def test_the_wake_word_alone_is_no_question() -> None:
    result = executor({"": heard(ASK)}, answers=ScriptedAnswers()).run("Orfeo,")
    assert result.execution == Failed(heard(ASK), None, Failure("no question to answer"))


def test_a_question_picked_from_a_choice_answers_the_text_first_heard() -> None:
    answers = ScriptedAnswers("Son las cosas que…")
    lock = heard(meta(MetaKind.HELP))
    pick = make_intent(
        "choose_option",
        action=Meta(MetaKind.CHOOSE_OPTION),
        slots={OPTION_SLOT: ChoiceSlot(name=OPTION_SLOT, values=OPTION_VALUES)},
        templates={},
    )
    picks = RecordingPicks()
    orfeo = executor(
        {"qué hay": Choice((lock, heard(ASK))), "dos": heard(pick, option="2")},
        answers=answers,
        notifier=ScriptedNotifier(None, None),
        picks=picks,
    )
    offered = orfeo.run("qué hay")
    result = orfeo.run("dos", offered.session)
    assert isinstance(result.execution, Answered)
    assert answers.calls == [("qué hay", Language.ES)]
    assert [p.chosen.intent_id for p in picks.picks] == ["ask_general"]
