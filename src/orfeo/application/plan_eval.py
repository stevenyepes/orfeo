"""The plan evaluator (D-177): the planner in force asked every turn of every case,
each turn alone, from the plan as it would stand had the earlier turns gone as the case
expects. It only asks: nothing a turn names is run, read, looked up or captured."""

import time
from collections.abc import Callable, Mapping, Sequence

from orfeo.application.ports import (
    Failure,
    PlanAsk,
    PlanDone,
    PlanLook,
    Planner,
    PlanStep,
    PlanTurn,
    PlanUnusable,
)
from orfeo.domain.agent import DONE, Course, RuledOut
from orfeo.domain.intent import Intent
from orfeo.domain.plan_eval import (
    ASK_STEP,
    Answer,
    PlanCase,
    Turn,
    as_live,
    forced_course,
    scored,
)


def _ignore(_turn: Turn) -> None:
    return None


def answer_of(turn: PlanTurn) -> Answer:
    """What a planner's turn named, as the evaluator scores it. A tool it could not fill
    is scored only when the plan had no turn left to choose again (`asked`)."""
    match turn:
        case Failure() as failure:
            return Answer(invalid=str(failure))
        case PlanUnusable(intent=intent):
            return Answer(invalid=f"the model chose {intent.id} without the slots it needs")
        case PlanStep(match=found, control=control):
            return Answer(step=found.intent.id, slots=dict(found.slots), control=control)
        case PlanLook(look=look):
            return Answer(step=look.target.value, said=look.question)
        case PlanAsk(kind=kind, controls=controls):
            return Answer(step=ASK_STEP, asks=kind, offered=controls)
        case PlanDone(say=say, cannot=cannot):
            return Answer(step=DONE, said=say, cannot=cannot)


def evaluate_plans(  # noqa: PLR0913 - the planner, the cases, and how to run them
    planner: Planner,
    cases: Sequence[PlanCase],
    *,
    act: Intent,
    tools: Mapping[str, Intent],
    rounds: int = 1,
    clock: Callable[[], float] = time.monotonic,
    each: Callable[[Turn], None] = _ignore,
) -> list[Turn] | Failure:
    """Every turn of `cases`, `rounds` times over, scored, but the turn after a failing
    step the planner skipped, which it already took (D-231), and the turns after one it
    ended where the case allows (D-236); `each` hears each turn as it
    is scored. `tools` are the planner's, by id; `act` the intent a plan starts from.
    Each turn gets the plan's whole budget. A planner with no model fails the run."""
    turns: list[Turn] = []
    for run in range(rounds):
        for case in cases:
            skipped: list[int] = []
            ruled: dict[int, tuple[RuledOut, ...]] = {}
            index = 0
            while index < len(case.steps):
                budget = planner.budget()
                if budget is None:
                    return Failure("no agent model: [layers.agent] is off or has no provider")
                course = forced_course(
                    case,
                    index,
                    act=act,
                    tools=tools,
                    left=budget,
                    skipped=skipped,
                    ruled=ruled,
                )
                start = clock()
                answered, out = asked(planner, course)
                seconds = clock() - start
                answer = as_live(case, index, answer_of(answered), tools)
                turn = scored(case, index, answer, seconds, tools=tools, run=run, course=course)
                each(turn)
                turns.append(turn)
                if turn.right:
                    ruled[index] = out
                if turn.ended:
                    break
                if turn.skipped_failure:
                    skipped.append(index)
                    index += 1
                index += 1
    return turns


def asked(planner: Planner, course: Course) -> tuple[PlanTurn, tuple[RuledOut, ...]]:
    """The planner's answer at `course`, as a live plan comes to it: a tool it chose and
    could not fill is ruled out and the turn asked again (D-232), within the plan's
    turns. With it, each tool ruled out on the way, which the turns after start from
    (D-244)."""
    out: tuple[RuledOut, ...] = ()
    answered = planner.turn(course)
    while isinstance(answered, PlanUnusable) and course.turns + 1 < course.max_turns:
        out = (*out, (answered.intent.id, answered.why))
        course = course.turned(0.0, answered.trust).ruled_out(answered.intent.id, answered.why)
        answered = planner.turn(course)
    return answered, out
