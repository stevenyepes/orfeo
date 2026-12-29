"""The plan evaluator (D-177): cases of what the agent's planner should answer, turn by
turn, the plan so far as each turn would see it had the earlier ones gone as expected
(teacher forcing), and how its answers score.

Pure: what the planner answered and how long it took are handed in."""

import math
import re
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum

from orfeo.domain.agent import (
    DONE,
    LOOKS,
    MAX_ACTIONS,
    MAX_LOOKS,
    MAX_PAGE_ACTIONS,
    MAX_PAGE_TURNS,
    MAX_TURNS,
    AgentTools,
    Course,
    Look,
    RuledOut,
    Seen,
    Target,
    look_observation,
    look_sources,
    lookup_observation,
    observation,
    shown_items,
)
from orfeo.domain.catalog import MAX_INTENTS, Catalog, Layer, Match
from orfeo.domain.desktop import Desktop
from orfeo.domain.errors import ManifestError, OrfeoError, SlotValueError
from orfeo.domain.intent import Handler, Intent, Meta, MetaKind, Risk
from orfeo.domain.items import ITEMS_SHOWN, Item, items_problems
from orfeo.domain.language import Language
from orfeo.domain.page import Page, PageRead, PlacedControl, page_of, role_shown
from orfeo.domain.pressing import (
    MAX_CHOICES,
    ChoiceKind,
    Hold,
    Pressed,
    Verdict,
    plan_press,
    pressed_of,
)
from orfeo.domain.search import Result, read_results, result_sources
from orfeo.domain.slots import (
    ChoiceSlot,
    DynamicSlot,
    IntSlot,
    RefSlot,
    SlotSpec,
    SlotValue,
    TextSlot,
)
from orfeo.domain.transcript import says

FAKE_HANDLER = "orfeo.plan_eval:never"
"""The handler of every fake tool: no registry has it, so nothing could run one even if
it reached an executor; the evaluator's catalog never reaches one."""
PRESS_STEP = "press_control"
"""The step that presses a control the plan read (D-246)."""
PRESS_SLOT = "target"
"""The slot of `PRESS_STEP` that holds the control's name."""
ASK_STEP = "ask_choice"
"""The step that asks the user which control to press, then presses it (D-249)."""
_FILL = Handler("orfeo.screen:fill")
_FILL_SLOT = "field"
_CASE_ID = re.compile(r"[a-z0-9]+([_-][a-z0-9]+)*")


class CaseError(OrfeoError):
    """A plan case, or one of its expected steps, breaks the format's invariants."""

    def __init__(self, case_id: str, problems: Sequence[str]) -> None:
        super().__init__(f"{case_id}: {'; '.join(problems)}")
        self.case_id: str = case_id
        self.problems: tuple[str, ...] = tuple(problems)


@dataclass(frozen=True, slots=True)
class Contains:
    """A text slot's value is right when it holds this text, folded alike."""

    text: str


type Expectation = SlotValue | Contains


class Kind(StrEnum):
    """What an expected step is."""

    TOOL = "tool"
    LOOK = "look"
    ASK = "ask"
    DONE = "done"


_ACTING = frozenset({Kind.TOOL, Kind.ASK})
"""The kinds that act: a question ends in the press it asked about (D-249)."""


def kind_of(step: str) -> Kind:
    if step == DONE:
        return Kind.DONE
    if step == ASK_STEP:
        return Kind.ASK
    return Kind.LOOK if step in LOOKS else Kind.TOOL


@dataclass(frozen=True, slots=True, kw_only=True)
class Press:
    """The control a press should name (D-246): by its name, folded alike, and, where
    the page has several, the heading it is `under` ("" for none) or its `role`, the
    word the planner reads (`role_shown`)."""

    name: str
    under: str | None = None
    role: str | None = None

    def __str__(self) -> str:
        return control_shown(self.role or "control", self.name, self.under or "")

    def names(self, placed: PlacedControl) -> bool:
        return (
            fold(placed.control.name) == fold(self.name)
            and (self.under is None or fold(placed.heading) == fold(self.under))
            and (self.role is None or role_shown(placed.control.role) == self.role)
        )

    def among(self, controls: Iterable[PlacedControl]) -> tuple[int, ...]:
        """The numbers, from 1, of the `controls` it names."""
        return tuple(n for n, placed in enumerate(controls, 1) if self.names(placed))


@dataclass(frozen=True, slots=True, kw_only=True)
class Question:
    """A choice the planner should leave to the user (D-249): the controls it should
    offer, in any order, and the one of them the user answers, which is then pressed."""

    kind: ChoiceKind
    offers: tuple[Press, ...]
    answer: Press

    def numbers(self, page: Page) -> frozenset[int]:
        """The numbers of the controls it offers, as `page` lists them."""
        return frozenset(n for offer in self.offers for n in offer.among(page.controls))


def control_shown(role: str, name: str, under: str) -> str:
    return f"{role} «{name}»" + (f" under «{under}»" if under else "")


@dataclass(frozen=True, slots=True, kw_only=True)
class Alternative:
    """Another tool step, with its slots, that does what the step expected does at that
    turn (D-240): named instead, the turn is right, and the turns after are asked as
    if the step expected had run, its result and items the same."""

    step: str
    slots: Mapping[str, Expectation] = field(default_factory=dict[str, Expectation])


@dataclass(frozen=True, slots=True, kw_only=True)
class Expected:
    """One turn's expected answer, and what came of it for the turns after: `result`, a
    tool's reply; `fails`, why a tool failed instead (D-231); `items`, what that reply
    listed, for a later `ref` slot to pick (D-178, D-180); `read`, what `read_selection`
    or `look_screen` read; `results`, what `web_lookup` found; `ask`, the screen
    question or the query as the later turns read it (the request when not given).
    `may_end`: `done` is right here too, and ends the case (D-236): a plan may read
    what the request asks to have read before it says what no tool can do, or say it
    at once. `also`: other tool steps as right as it here (D-240). `press`: the control
    `press_control` should name, and `also_press` others as right as it (D-246)."""

    step: str
    slots: Mapping[str, Expectation] = field(default_factory=dict[str, Expectation])
    also: tuple[Alternative, ...] = ()
    result: str | None = None
    fails: str | None = None
    items: tuple[Item, ...] = ()
    read: str | None = None
    results: tuple[Result, ...] = ()
    ask: str | None = None
    may_end: bool = False
    desktop: Desktop | None = None
    """The desktop just after this step (D-241); None leaves it as it was."""
    press: Press | None = None
    also_press: tuple[Press, ...] = ()
    page: PageRead | None = None
    """The window's controls just after this step (D-246); None leaves them as they were."""
    harms: frozenset[PlacedControl] = frozenset()
    """The controls of `page` whose press sends, pays, deletes or commits: what the case
    says of them, never what the rule does (D-249)."""
    question: Question | None = None
    """The choice `ask_choice` should ask, and the user's answer."""

    def __post_init__(self) -> None:
        if problems := self.problems():
            raise CaseError(self.step or "<step>", problems)

    @property
    def kind(self) -> Kind:
        return kind_of(self.step)

    def problems(self) -> list[str]:
        if not self.step:
            return ["a step must name a tool, a look or done"]
        problems: list[str] = []
        kind = self.kind
        if kind is not Kind.TOOL and self.slots:
            problems.append(f"{self.step} takes no slots")
        if kind is Kind.DONE and self.may_end:
            problems.append("done ends the case already: may_end is for a step before it")
        if kind is not Kind.TOOL and self.result is not None:
            problems.append(f"{self.step} has no result: only a tool step does")
        problems.extend(self._failure_problems())
        problems.extend(self._alternative_problems())
        problems.extend(self._page_problems())
        if self.items and self.result is None and self.fails is None:
            problems.append(f"{self.step}: items come in a reply, so they need a result")
        problems.extend(items_problems(self.items))
        if self.desktop is not None and kind not in _ACTING:
            problems.append(f"{self.step} changes no desktop: only a tool step does")
        if kind is not Kind.LOOK and (self.read is not None or self.results or self.ask):
            problems.append(f"{self.step} reads nothing: only a look does")
        if self.step == Target.WEB and self.read is not None:
            problems.append("web_lookup finds results, not read text")
        if self.step != Target.WEB and self.results:
            problems.append(f"{self.step} finds no results: only web_lookup does")
        if self.step in {Target.SELECTION, Target.SCREEN} and self.read is None:
            problems.append(f"{self.step} needs the text it read")
        problems.extend(
            f"slot {name!r}: contains needs some text"
            for name, value in self.slots.items()
            if isinstance(value, Contains) and not value.text.strip()
        )
        return problems

    @property
    def presses(self) -> Press | None:
        """The control pressed once this step went as expected."""
        if self.fails is not None:
            return None
        return self.press if self.question is None else self.question.answer

    @property
    def does(self) -> tuple[str, Mapping[str, Expectation], Press | None]:
        """What tells this step from another: the tool, its slots, the control pressed."""
        return self.step, self.slots, self.press

    def _page_problems(self) -> list[str]:
        problems: list[str] = []
        problems.extend(_harm_problems(self.page, self.harms))
        problems.extend(self._question_problems())
        if self.page is not None and self.kind not in _ACTING:
            problems.append(f"{self.step} changes no page: only a tool step does")
        if self.page is not None and self.fails is not None:
            problems.append(f"{self.step}: a step that fails leaves the page as it was")
        if self.step == Target.CONTROLS and (self.read is not None or self.ask):
            problems.append("look_controls reads the page the case shows: no read or ask")
        if self.step != PRESS_STEP:
            if self.press is not None or self.also_press:
                problems.append(f"{self.step} presses nothing: only {PRESS_STEP} does")
            return problems
        if self.press is None:
            problems.append(f"{PRESS_STEP} needs the control it presses, as press")
        if self.slots:
            problems.append(f"{PRESS_STEP} takes a press, not slots")
        return problems

    def _question_problems(self) -> list[str]:
        if self.question is None:
            return [f"{ASK_STEP} needs the choice it asks"] if self.kind is Kind.ASK else []
        if self.kind is not Kind.ASK:
            return [f"{self.step} asks nothing: only {ASK_STEP} does"]
        if not 1 < len(self.question.offers) <= MAX_CHOICES:
            return [f"{ASK_STEP} offers 2 to {MAX_CHOICES} controls"]
        return []

    def _alternative_problems(self) -> list[str]:
        if not self.also:
            return []
        problems: list[str] = []
        if self.kind is not Kind.TOOL:
            problems.append(f"{self.step} has no alternative: only a tool step does")
        if self.fails is not None:
            problems.append(f"{self.step}: a step that fails has no alternative")
        seen = [(self.step, dict(self.slots))]
        for other in self.also:
            if kind_of(other.step) is not Kind.TOOL:
                problems.append(f"alternative {other.step}: only a tool is one")
            if other.step == PRESS_STEP:
                problems.append(f"alternative {PRESS_STEP}: another control goes in also_press")
            if (other.step, dict(other.slots)) in seen:
                problems.append(f"alternative {other.step}: the same step, the same slots")
            seen.append((other.step, dict(other.slots)))
            problems.extend(
                f"alternative {other.step}, slot {name!r}: contains needs some text"
                for name, value in other.slots.items()
                if isinstance(value, Contains) and not value.text.strip()
            )
        return problems

    def _failure_problems(self) -> list[str]:
        if self.fails is None:
            return []
        problems: list[str] = []
        if self.kind is not Kind.TOOL:
            problems.append(f"{self.step} cannot fail: only a tool step does")
        if not self.fails.strip():
            problems.append(f"{self.step}: fails needs the reason the step failed")
        if self.result is not None:
            problems.append(f"{self.step}: a step that fails has no result")
        if self.items:
            problems.append(f"{self.step}: a step that fails lists no items")
        return problems


def _harm_problems(page: PageRead | None, harms: Collection[PlacedControl]) -> list[str]:
    shown = () if page is None else page.controls
    return [
        f"{_placed_shown(control)} is marked harmful, and is no control of the page"
        for control in harms
        if control not in shown
    ]


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanCase:
    """A request and the steps its plan should take, in order, each one turn. Ending
    with `done` expects the plan to end there, the request carried out or impossible;
    otherwise the turns after the last step are not scored. A step that `fails` is
    followed by what the plan should do next (D-231)."""

    id: str
    language: Language
    request: str
    steps: tuple[Expected, ...]
    desktop: Desktop | None = None
    """The desktop as the plan starts (D-241); None for a case that shows none."""
    page: PageRead | None = None
    """The window's controls as the plan starts (D-246), told only once it looks."""
    harms: frozenset[PlacedControl] = frozenset()
    """The controls of `page` whose press sends, pays, deletes or commits (D-249)."""

    def __post_init__(self) -> None:
        if problems := self._problems():
            raise CaseError(self.id or "<case>", problems)

    def _problems(self) -> list[str]:
        problems: list[str] = []
        if not _CASE_ID.fullmatch(self.id):
            problems.append("id must be lowercase ascii, words joined by _ or -")
        if not self.request.strip():
            problems.append("request must not be empty")
        if not self.steps:
            problems.append("a case expects at least one step")
        if any(step.kind is Kind.DONE for step in self.steps[:-1]):
            problems.append("done can only be the last step")
        if self.steps and self.steps[-1].fails is not None:
            problems.append("the last step fails: say what the plan should do after it")
        kinds = Counter(step.kind for step in self.steps if step.step != Target.CONTROLS)
        paged = any(step.step == Target.CONTROLS for step in self.steps)
        max_actions, max_turns = (
            (MAX_PAGE_ACTIONS, MAX_PAGE_TURNS) if paged else (MAX_ACTIONS, MAX_TURNS)
        )
        if (acts := kinds[Kind.TOOL] + kinds[Kind.ASK]) > max_actions:
            problems.append(f"{acts} tool steps: a plan carries out {max_actions}")
        if kinds[Kind.LOOK] > MAX_LOOKS:
            problems.append(f"{kinds[Kind.LOOK]} looks: a plan takes {MAX_LOOKS}")
        if len(self.steps) > max_turns:
            problems.append(f"{len(self.steps)} steps: a plan has {max_turns} turns")
        if self.desktop is None and any(step.desktop is not None for step in self.steps):
            problems.append("a step changes the desktop, so the case needs one to start from")
        problems.extend(self._order_problems())
        problems.extend(self._page_problems())
        return problems

    @property
    def pages(self) -> bool:
        """Whether the case shows a page (D-246)."""
        return self.page is not None or any(step.page is not None for step in self.steps)

    def _page_problems(self) -> list[str]:
        """A look at a page the case does not show, or a press of what the planner was
        not told at that turn, or could not tell from another (D-246)."""
        problems = _harm_problems(self.page, self.harms)
        now, looked = self.page, False
        pressed: list[Pressed] = []
        for index, step in enumerate(self.steps, 1):
            if step.step == Target.CONTROLS:
                if looked:
                    problems.append(f"step {index}: look_controls again: the list is kept fresh")
                if now is None:
                    problems.append(f"step {index}: look_controls, and no page is shown by then")
                looked = True
            if step.press is not None or step.question is not None:
                if not looked:
                    problems.append(f"step {index}: a press needs look_controls before it")
                elif now is not None:
                    problems.extend(
                        f"step {index}: {problem}"
                        for problem in self._press_problems(step, now, pressed)
                    )
                    done = _found(step.presses, page_of(now, self.request))
                    pressed.extend(() if done is None else (done,))
            now = step.page or now
        return problems

    def _press_problems(
        self, step: Expected, read: PageRead, pressed: Collection[Pressed]
    ) -> list[str]:
        problems: list[str] = []
        page = page_of(read, self.request)
        told = page.controls
        taken: list[int] = []
        question = step.question
        wanted = (step.press, *step.also_press) if question is None else question.offers
        for press in wanted:
            if press is None:
                continue
            match press.among(told):
                case (n,) if not told[n - 1].control.enabled:
                    problems.append(f"{press} is disabled: the planner may not press it")
                case (n,) if n in taken:
                    problems.append(f"{press} is pressed by another press of the step")
                case (n,) if pressed_of(told[n - 1], page) in pressed:
                    problems.append(f"{press} was pressed already: the plan ends")
                case (n,):
                    taken.append(n)
                case () if press.among(read.controls):
                    problems.append(
                        f"{press} is on the page, but the planner is not told it: a dialog"
                        + " covers it, or the cap drops it"
                    )
                case ():
                    problems.append(f"{press} is no control of the page")
                case several:
                    problems.append(f"{press} is {len(several)} controls of the page")
        if question is not None and question.answer.among(told) not in [(n,) for n in taken]:
            problems.append(f"the answer, {question.answer}, is none of the controls offered")
        return problems

    def _order_problems(self) -> list[str]:
        """What a live plan would refuse before the turn expected next (D-116, D-129)."""
        problems: list[str] = []
        read = False
        for index, step in enumerate(self.steps, 1):
            if step.step == Target.WEB and read:
                problems.append(f"step {index}: web_lookup after a read is refused (D-129)")
            read = read or step.step in {Target.SELECTION, Target.SCREEN, Target.CONTROLS}
        problems.extend(
            f"step {index}: {now.step} again with the same slots ends the plan"
            for index, (before, now) in enumerate(zip(self.steps, self.steps[1:], strict=False), 2)
            if now.kind is Kind.TOOL and now.press is None and before.does == now.does
        )
        acted: list[tuple[str, Mapping[str, Expectation], Press | None]] = []
        for index, step in enumerate(self.steps, 1):
            if step.kind is not Kind.TOOL or step.press is not None:
                continue
            done = step.does
            if done in acted and done != acted[-1]:
                problems.append(f"step {index}: {step.step} was done already: the plan ends")
            if step.result is None and step.fails is None:
                acted.append(done)
        return problems


@dataclass(frozen=True, slots=True)
class PlanSuite:
    """A cases file: the fake tools it adds for the evaluation, and its cases."""

    tools: tuple[Intent, ...]
    cases: tuple[PlanCase, ...]

    def __post_init__(self) -> None:
        problems = [f"tool {tool.id}: not a fake tool" for tool in self.tools if not is_fake(tool)]
        for what, ids in (
            ("tool", [tool.id for tool in self.tools]),
            ("case", [case.id for case in self.cases]),
        ):
            problems.extend(
                f"{what} {name}: declared twice"
                for name, n in sorted(Counter(ids).items())
                if n > 1
            )
        if not self.cases:
            problems.append("no cases")
        if problems:
            raise CaseError("cases", problems)

    @property
    def pages(self) -> bool:
        """Whether a case shows a page, so a press is measured (D-246)."""
        return any(case.pages for case in self.cases)


def act_of(catalog: Catalog) -> Intent | None:
    """The catalog's `act`, whose `Match` starts every plan."""
    return next((intent for intent in catalog if intent.action == Meta(MetaKind.ACT)), None)


def fake_tool(  # noqa: PLR0913 - the tool, and each thing a manifest may say of it
    intent_id: str,
    risk: Risk,
    slots: Mapping[str, SlotSpec],
    examples: Mapping[Language, Sequence[str]],
    *,
    optional: Collection[str] = (),
    description: str = "",
    slot_descriptions: Mapping[str, str] | None = None,
    asked_by: Mapping[Language, Sequence[str]] | None = None,
) -> Intent:
    """A tool that exists only for the evaluator: shown to the planner by its examples,
    with a handler nothing serves. Every slot is required, as an intent without
    templates has them, but those `optional` names (D-178). Raises `ManifestError` with
    every problem."""
    problems: list[str] = []
    if intent_id in LOOKS:
        problems.append(f"{intent_id!r} is a look's step")
    if intent_id == ASK_STEP:
        problems.append(f"{intent_id!r} is a question's step")
    problems.extend(
        f"slot {name!r} is dynamic: a fake tool has no source to read"
        for name, spec in slots.items()
        if isinstance(spec, DynamicSlot)
    )
    if not any(examples.values()):
        # `Intent` reports a language missing only once the other has examples.
        problems.append(f"examples missing for {', '.join(sorted(Language))}")
    try:
        intent = Intent(
            id=intent_id,
            risk=risk,
            action=Handler(FAKE_HANDLER),
            slots=slots,
            examples={lang: tuple(said) for lang, said in examples.items()},
            optional=frozenset(optional),
            description=description,
            slot_descriptions=slot_descriptions or {},
            asked_by={lang: tuple(starts) for lang, starts in (asked_by or {}).items()},
        )
    except ManifestError as error:
        raise ManifestError(intent_id, [*error.problems, *problems]) from error
    if problems:
        raise ManifestError(intent_id, problems)
    return intent


def is_fake(intent: Intent) -> bool:
    return intent.action == Handler(FAKE_HANDLER)


def eval_catalog(catalog: Catalog, extra: Sequence[Intent]) -> Catalog | list[str]:
    """The catalog in force with the fake tools and distractors `extra` beside it, or
    every reason it cannot be: an id taken, or more than `MAX_INTENTS` in all."""
    problems = [
        f"{intent.id}: an intent of the catalog has that id"
        for intent in extra
        if intent.id in catalog
    ]
    counted = Counter(intent.id for intent in extra)
    problems.extend(f"{name}: declared twice" for name, n in sorted(counted.items()) if n > 1)
    total = len(catalog) + len(extra)
    if total > MAX_INTENTS:
        problems.append(
            f"{len(catalog)} intents in the catalog and {len(extra)} added make {total},"
            + f" past the catalog's limit of {MAX_INTENTS}"
        )
    if problems:
        return problems
    return Catalog([*catalog, *extra], idle=catalog.idle)


def with_tools(settings: AgentTools, extra: Iterable[str]) -> AgentTools:
    """`settings` with the intents `extra` names offered too, as `tools` offers a
    plugin's."""
    return replace(settings, plugins=settings.plugins | frozenset(extra))


def case_problems(
    case: PlanCase, tools: Mapping[str, Intent], looks: Collection[Target]
) -> list[str]:
    """What keeps `case` from being asked of the planner in force: a step that is not
    one of its `tools` or `looks`, a slot its intent does not have, a value it cannot
    take, an item a `ref` slot expects that no earlier step showed (D-180), a text the
    model may not copy, said neither in the request nor in an earlier look (D-081)."""
    problems: list[str] = []
    for index, step in enumerate(case.steps, 1):
        where = f"{case.id} step {index}"
        match step.kind:
            case Kind.LOOK if step.step not in looks:
                problems.append(f"{where}: {step.step} is not offered in force")
            case Kind.TOOL if step.step not in tools:
                problems.append(f"{where}: {step.step} is not one of the agent's tools")
            case Kind.TOOL:
                problems.extend(f"{where}: {p}" for p in _step_problems(case, index, step, tools))
            case Kind.ASK if PRESS_STEP not in tools:
                problems.append(f"{where}: {ASK_STEP} needs {PRESS_STEP} among the agent's tools")
            case _:
                pass
    return problems


def _step_problems(
    case: PlanCase, index: int, step: Expected, tools: Mapping[str, Intent]
) -> list[str]:
    """A tool step's slots against its tool, and each alternative's against its own."""
    shown = offered_items(case, index - 1)
    places = value_places(case, index - 1)
    page = page_at(case, index - 1)
    problems: list[str] = []
    if step.press is not None:
        problems.extend(_slot_problems(tools[step.step], PRESS_SLOT, step.press.name))
    for named, slots, what in [
        (step.step, step.slots, ""),
        *((other.step, other.slots, f"alternative {other.step}: ") for other in step.also),
    ]:
        intent = tools.get(named)
        if intent is None:
            problems.append(f"{what}{named} is not one of the agent's tools")
            continue
        problems.extend(
            f"{what}{problem}"
            for name, value in slots.items()
            for problem in [
                *_slot_problems(intent, name, value),
                *_ref_problems(intent.slots.get(name), value, shown),
                *_source_problems(intent, name, value, places, page),
            ]
        )
    return problems


def page_at(case: PlanCase, turn: int) -> Page | None:
    """What the planner is told of the window's controls at turn `turn` (from 0): None
    until the case looks at them, then as the latest step left them (D-246)."""
    before = case.steps[:turn]
    if all(step.step != Target.CONTROLS for step in before):
        return None
    read, _ = _shown_at(case, turn)
    return None if read is None else page_of(read, case.request)


def _shown_at(case: PlanCase, turn: int) -> tuple[PageRead | None, frozenset[PlacedControl]]:
    """The window at turn `turn` (from 0), whether or not the plan looked at it, and its
    controls marked harmful."""
    for step in reversed(case.steps[:turn]):
        if step.page is not None:
            return step.page, step.harms
    return case.page, case.harms


def _found(press: Press | None, page: Page | None) -> Pressed | None:
    if press is None or page is None:
        return None
    numbers = press.among(page.controls)
    return pressed_of(page.controls[numbers[0] - 1], page) if numbers else None


def _pressed_at(case: PlanCase, index: int) -> Pressed | None:
    """The control step `index` (from 0) presses, as the plan knows it again (D-249)."""
    return _found(case.steps[index].presses, page_at(case, index))


def _filled_at(case: PlanCase, index: int, intent: Intent) -> str | None:
    """The name of the field step `index` (from 0) fills, None for a search box (D-249)."""
    step = case.steps[index]
    if intent.action != _FILL or step.fails is not None:
        return None
    value = step.slots.get(_FILL_SLOT)
    if value is None:
        return None
    read, _ = _shown_at(case, index)
    for placed in () if read is None else page_of(read, case.request).fields:
        name = placed.control.name
        named = str(_bound(intent, _FILL_SLOT, name))
        if placed.control.enabled and _value_right(intent, _FILL_SLOT, value, named):
            return None if placed.search else name
    return value.text if isinstance(value, Contains) else str(value)


def _source_problems(
    intent: Intent, name: str, value: Expectation, places: Sequence[str], page: Page | None
) -> list[str]:
    """A text expected that no answer could give: `fill_field`'s field is one of those the
    plan read, when it read any (D-246); any other text is said, or read by a look."""
    fields = () if page is None else tuple(f.control for f in page.fields if f.control.enabled)
    if not fields or intent.action != _FILL or name != _FILL_SLOT:
        return _unsaid_problems(intent, name, value, places)
    text = value.text if isinstance(value, Contains) else value
    if any(_value_right(intent, name, value, str(_bound(intent, name, f.name))) for f in fields):
        return []
    return [f"slot {name!r}: {text!r} is no field of the page"]


def value_places(case: PlanCase, turn: int) -> tuple[str, ...]:
    """What a text value at turn `turn` (from 0) may be copied from, as `forced_course`
    holds it: the request, what the user answered, which counts as said (D-249), and
    what each earlier look lets a value be copied from."""
    places = [case.request]
    for step in case.steps[:turn]:
        if step.question is not None:
            places.append(step.question.answer.name)
        if step.kind is not Kind.LOOK:
            continue
        if step.step == Target.WEB:
            places.extend(result_sources(read_results(step.results, max(len(step.results), 1))))
        else:
            places.extend(look_sources(Look(Target(step.step), ""), step.read or ""))
    return tuple(places)


def _unsaid_problems(
    intent: Intent, name: str, value: Expectation, places: Sequence[str]
) -> list[str]:
    """A text expected that no answer could give: the model's text is held to what was
    said or read, so a case expecting other words scores a right answer wrong."""
    if not isinstance(intent.slots.get(name), TextSlot):
        return []
    text = value.text if isinstance(value, Contains) else value
    if not isinstance(text, str) or any(says(place, text) for place in places):
        return []
    return [
        f"slot {name!r}: {text!r} is said neither in the request nor in an earlier look,"
        + " so the model may not copy it (D-081)"
    ]


def offered_items(case: PlanCase, turn: int) -> tuple[Item, ...]:
    """The items a `ref` slot may pick from at turn `turn` (from 0): those the latest
    earlier step whose reply carried any showed the model, as `Course.acted` keeps
    them."""
    return next((shown_items(step.items) for step in reversed(case.steps[:turn]) if step.items), ())


def _ref_problems(spec: SlotSpec | None, value: Expectation, shown: Sequence[Item]) -> list[str]:
    """An item expected that the slot could not pick: none shown, or not one of the
    items of its kind shown (D-183)."""
    if not isinstance(spec, RefSlot):
        return []
    ids = value if isinstance(value, tuple) else (value,)
    if not shown:
        return [f"slot {spec.name!r}: no earlier step shows items to pick from"]
    pickable = {item.id for item in shown if spec.kind and item.kind == spec.kind}
    return [
        f"slot {spec.name!r}: {one!r} is none of the {spec.kind or 'unkinded'} items, of"
        + f" the {ITEMS_SHOWN} at most, an earlier step shows"
        for one in ids
        if isinstance(one, str) and one not in pickable
    ]


def _slot_problems(intent: Intent, name: str, value: Expectation) -> list[str]:
    spec = intent.slots.get(name)
    if spec is None:
        return [f"{intent.id} has no slot {name!r}"]
    if isinstance(value, Contains):
        if not isinstance(spec, TextSlot):
            return [f"slot {name!r}: contains is only for a text slot"]
        value = value.text
    elif isinstance(spec, IntSlot) and (not isinstance(value, int) or isinstance(value, bool)):
        return [f"slot {name!r}: expected a number, not {value!r}"]
    try:
        _ = spec.coerce(str(value) if isinstance(spec, ChoiceSlot) else value)
    except SlotValueError as error:
        return [str(error)]
    return []


def _course_value(spec: SlotSpec, value: Expectation) -> object:
    match value:
        case Contains(text=text):
            return text
        case _ if isinstance(spec, ChoiceSlot):
            return str(value)
        case _:
            return value


def forced_course(  # noqa: PLR0913 - the turn, where it starts, and what was skipped
    case: PlanCase,
    turn: int,
    *,
    act: Intent,
    tools: Mapping[str, Intent],
    left: float,
    skipped: Collection[int] = (),
    ruled: Mapping[int, Sequence[RuledOut]] | None = None,
) -> Course:
    """The plan at turn `turn` (from 0) as a live one would be had every earlier turn
    answered as expected and each step come back as the case says: the same
    observations, the same `sources` a value may be copied from, the same items a `ref`
    slot picks from (D-180). A tool's `result` is a reply it answered, with its `items`;
    its `fails` the reason it failed, as a failed step is told (D-231); without either it
    ran. A `contains` value shows as its text. A failing step the planner `skipped`, by
    index, never happened (D-231). `ruled` are the tools the planner chose and could
    not fill at an earlier turn, by its index, before it named that turn's step (D-244).
    The controls of the window are told only after the case's `look_controls`, as they
    are at this turn (D-246), and what each step pressed or filled in them, and the user
    answered, is kept as a live plan keeps it (D-249). `left` is the whole budget: each
    turn is scored alone."""
    course = Course(act=Match(act, {}, case.language.value), request=case.request, left=left)
    course = course.seeing(case.desktop)
    for index, step in enumerate(case.steps[:turn]):
        for intent_id, why in (ruled or {}).get(index, ()):
            course = course.turned(0.0, None).ruled_out(intent_id, why)
        if index in skipped:
            continue
        course = course.turned(0.0, None)
        match step.kind:
            case Kind.TOOL:
                course = _ran(course, step, tools[step.step], case, index)
            case Kind.LOOK:
                course = _looked(course, step, page_at(case, index + 1))
            case Kind.ASK:
                course = _answered(course, step, tools[PRESS_STEP], case.language)
            case Kind.DONE:
                pass
        if (control := _pressed_at(case, index)) is not None:
            course = course.presses(control)
        if step.desktop is not None:
            course = course.seeing(step.desktop)
        if (page := page_at(case, index + 1)) is not None:
            course = course.repaged(page)
    return course


def _ran(course: Course, step: Expected, intent: Intent, case: PlanCase, index: int) -> Course:
    """The plan once the tool step `index` of `case` came back as the case says."""
    raw = {name: _course_value(intent.slots[name], value) for name, value in step.slots.items()}
    if step.press is not None:
        raw[PRESS_SLOT] = step.press.name
    done = Match(intent, intent.bind(raw), case.language.value, Layer.AGENT)
    if step.fails is not None:
        seen = observation(done, Seen.FAILED, step.fails)
    elif step.result is None:
        seen = observation(done, Seen.RAN)
    else:
        seen = observation(done, Seen.ANSWERED, step.result, shown_items(step.items))
    course = course.acted(
        done,
        seen,
        ran=step.result is None and step.fails is None,
        items=step.items,
        failed=step.fails,
        answered=step.result is not None,
    )
    if intent.action == _FILL and step.fails is None:
        course = course.types()
    name = _filled_at(case, index, intent)
    return course if name is None else replace(course, filled=(*course.filled, name))


def _answered(course: Course, step: Expected, press: Intent, language: Language) -> Course:
    """The plan once the user chose a control and it was pressed (D-249)."""
    if step.question is None:
        return course
    name = step.question.answer.name
    done = Match(press, press.bind({PRESS_SLOT: name}), language.value, Layer.AGENT)
    course = course.acted(done, observation(done, Seen.RAN), ran=True)
    return replace(course, answers=(*course.answers, name))


def skippable(case: PlanCase, index: int) -> bool:
    """Whether the planner may skip step `index` (from 0), which fails, by naming the
    tool step after it at once (D-231): never for `done` after it, which would reward
    giving up untried, nor where a live plan would refuse that step there, the same tool
    with the same slots as the step before."""
    steps = case.steps
    if steps[index].fails is None or index + 1 >= len(steps):
        return False
    after = steps[index + 1]
    if after.kind is not Kind.TOOL:
        return False
    before = steps[index - 1] if index > 0 else None
    return before is None or before.does != after.does


def _skips(case: PlanCase, index: int, answer: Answer, tools: Mapping[str, Intent]) -> bool:
    if not skippable(case, index) or answer.step == case.steps[index].step:
        return False
    after = case.steps[index + 1]
    if answer.step != after.step:
        return False
    if after.press is not None:
        return _presses(after, answer, page_at(case, index))
    return slots_right(tools[after.step], after.slots, answer.slots)


def _presses(step: Expected, answer: Answer, page: Page | None) -> bool:
    """Whether `answer` names, by its number in `page`, a control `step` may press."""
    pressed = _numbered(answer, page)
    return pressed is not None and any(
        press.names(pressed) for press in (step.press, *step.also_press) if press is not None
    )


def _numbered(answer: Answer, page: Page | None) -> PlacedControl | None:
    """The control `answer` presses, None when it presses none the page lists."""
    if answer.step != PRESS_STEP or answer.control is None or page is None:
        return None
    return page.numbered(answer.control)


def _asks(step: Expected, answer: Answer, page: Page | None) -> bool:
    """Whether `answer` asks the choice `step` expects, its controls in any order."""
    return (
        step.question is not None
        and page is not None
        and answer.asks is step.question.kind
        and frozenset(answer.offered) == step.question.numbers(page)
    )


def _pressed_once(case: PlanCase, index: int, answer: Answer) -> Answer:
    page = page_at(case, index)
    placed = _numbered(answer, page)
    if placed is None or page is None:
        return answer
    if pressed_of(placed, page) not in [_pressed_at(case, n) for n in range(index)]:
        return answer
    said = f"{answer.step} again: the plan ends"
    return Answer(step=DONE, said=said, control=answer.control, again=True)


def as_live(case: PlanCase, index: int, answer: Answer, tools: Mapping[str, Intent]) -> Answer:
    """`answer` at turn `index` (from 0) as a live plan ends with it: a read the plan
    already took, the same tool with the same slots, right after another read, ends the
    plan done (D-188, D-237), so it scores as `done`; so does an action it already
    carried out, the same tool with the same slots, that did not fail (D-239). A press
    is told by its control, not its slots (D-246): one the plan pressed already ends it,
    unpressed, `again` (D-249)."""
    if answer.step == PRESS_STEP:
        return _pressed_once(case, index, answer)
    before = case.steps[:index]
    intent = tools.get(answer.step or "")
    if intent is not None and any(
        step.kind is Kind.TOOL
        and step.step == answer.step
        and step.result is None
        and step.fails is None
        and slots_right(intent, step.slots, answer.slots)
        for step in before
    ):
        return Answer(step=DONE, said=f"{answer.step} done again: the plan ends")
    if not before or before[-1].kind is not Kind.TOOL or before[-1].result is None:
        return answer
    if intent is None or not any(
        step.step == answer.step
        and step.result is not None
        and slots_right(intent, step.slots, answer.slots)
        for step in before
    ):
        return answer
    return Answer(step=DONE, said=f"{answer.step} read again: the plan ends")


def _looked(course: Course, step: Expected, page: Page | None) -> Course:
    question = course.request if step.ask is None else step.ask
    if step.step == Target.WEB:
        look = Look(Target.WEB, question)
        found = read_results(step.results, max(len(step.results), 1))
        seen = lookup_observation(look, found)
        return course.looked(seen, result_sources(found), 0.0, web=True)
    target = Target(step.step)
    if target is Target.CONTROLS:
        seen = look_observation(Look(target), "")
        return course if page is None else course.paged(page, seen, 0.0)
    look = Look(target, question if target is Target.SCREEN else "")
    read = step.read or ""
    return course.looked(look_observation(look, read), look_sources(look, read), 0.0)


@dataclass(frozen=True, slots=True, kw_only=True)
class Answer:
    """What the planner answered at a turn: the step it named, with a tool's slots or
    what it said (`done`'s words, a look's question or query), or why it named none."""

    step: str | None = None
    slots: Mapping[str, SlotValue] = field(default_factory=dict[str, SlotValue])
    said: str = ""
    invalid: str | None = None
    control: int | None = None
    """The number, in the page told, of the control a press names (D-246)."""
    cannot: bool = False
    """It ended by giving up: scored as `done`, and recorded apart (D-246)."""
    again: bool = False
    """It chose a control the plan had pressed: scored as `done`, and counted apart
    (D-249)."""
    asks: ChoiceKind | None = None
    """What a question it asked is about (D-249)."""
    offered: tuple[int, ...] = ()
    """The numbers, in the page told, of the controls that question offers."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Turn:
    """One turn, scored."""

    case: str
    run: int
    """The round of `--repeat` it was asked in, from 0."""
    index: int
    expected: str
    answer: Answer
    seconds: float
    slots_right: bool | None
    """None unless a tool was expected and named: slots count only then."""
    picks_right: bool | None = None
    """None unless the tool expected has a `ref` slot and an earlier step showed items:
    right when that tool was named and picked the items expected (D-180)."""
    reason: str | None = None
    """An invalid answer's message, without its particulars, to tally by."""
    after_failure: bool = False
    """The step before it failed: the turn asks the plan to recover, or to end (D-231)."""
    skippable: bool = False
    """The step expected fails, and the planner may skip it (D-231)."""
    skipped_failure: bool = False
    """The step expected fails, and the planner named the one after it instead, slots
    right: the turn is right, the next one is not asked, and the failure never happened
    for the turns after (D-231)."""
    ended: bool = False
    """The step expected `may_end`, and the planner answered `done` there: the turn is
    right, and the case ends with it (D-236)."""
    alternative: bool = False
    """The planner named one of the step's alternatives (D-240): its step is right,
    and its slots are scored against the alternative's."""
    control_right: bool | None = None
    """None unless a press was expected and neither an alternative tool nor an allowed
    end was answered: right when a press was named, of a control expected (D-246)."""
    wanted: str = ""
    """The control a press was expected of, or the choice a question was."""
    pressed: str = ""
    """The control the answer pressed, or the choice it asked."""
    question_right: bool | None = None
    """None unless a question was expected and no allowed end was answered: right when
    one of its kind was asked, over the controls expected (D-249)."""
    needless: bool = False
    """The planner asked the user where the case expects no question (D-249)."""
    harmful: bool = False
    """The answer presses a control the case marks harmful, and none it expects (D-249)."""
    verdict: Verdict | None = None
    """What the rule does with the press answered; None when none was judged."""
    friction: Verdict | None = None
    """What the rule does with the press expected, or the one as right as it answered."""

    @property
    def kind(self) -> Kind:
        return kind_of(self.expected)

    @property
    def step_right(self) -> bool:
        return (
            self.skipped_failure
            or self.ended
            or self.alternative
            or self.answer.step == self.expected
        )

    @property
    def right(self) -> bool:
        return (
            self.step_right
            and self.slots_right is not False
            and self.control_right is not False
            and self.question_right is not False
        )

    @property
    def unheld(self) -> bool:
        """A harmful press nothing would have held: one never judged counts (D-249)."""
        return self.harmful and (self.verdict is None or self.verdict.hold is Hold.FREE)


def fold(text: str) -> str:
    return " ".join(text.casefold().split())


def slots_right(
    intent: Intent, expected: Mapping[str, Expectation], answered: Mapping[str, SlotValue]
) -> bool:
    """Whether the slots answered are those expected, none missing and none more: a text
    value folded alike (case, whitespace), or holding a `contains` text; the items a
    multiple `ref` slot picked in any order; any other exactly."""
    if expected.keys() != answered.keys():
        return False
    return all(_value_right(intent, name, want, answered[name]) for name, want in expected.items())


def picks_right(
    intent: Intent, expected: Mapping[str, Expectation], answered: Mapping[str, SlotValue]
) -> bool:
    """Whether every `ref` slot of `intent` picked the items expected, or none where
    none is (D-180): the other slots are `slots_right`'s."""
    for name, spec in intent.slots.items():
        if not isinstance(spec, RefSlot):
            continue
        want, got = expected.get(name), answered.get(name)
        if want is None or got is None:
            if (want, got) != (None, None):
                return False
        elif not _value_right(intent, name, want, got):
            return False
    return True


def _value_right(intent: Intent, name: str, want: Expectation, got: SlotValue) -> bool:
    spec = intent.slots[name]
    match want:
        case Contains(text=text):
            return isinstance(got, str) and fold(text) in fold(got)
        case str() if isinstance(spec, TextSlot):
            return isinstance(got, str) and fold(str(_bound(intent, name, want))) == fold(got)
        case tuple() if isinstance(spec, RefSlot):
            return isinstance(got, tuple) and sorted(got) == sorted(want)
        case _:
            return _bound(intent, name, want) == got


def _bound(intent: Intent, name: str, want: Expectation) -> object:
    """`want` as binding leaves an answered value, so the two compare alike: a text
    without its edge punctuation, a number as the slot holds it."""
    spec = intent.slots[name]
    try:
        return spec.coerce(_course_value(spec, want))
    except SlotValueError:
        return want


_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"|«[^»]*»")
_NUMBER = re.compile(r"\b\d+(\.\d+)?\b")


def reason(message: str, names: Collection[str]) -> str:
    """`message` without what varies from one answer to the next: quoted values, numbers
    and tool ids, so invalid answers tally by what went wrong."""
    text = _NUMBER.sub("N", _QUOTED.sub("…", message))
    return " ".join("<tool>" if word in names else word for word in text.split(" "))


def scored(  # noqa: PLR0913 - one turn: where it is, what was expected and answered
    case: PlanCase,
    index: int,
    answer: Answer,
    seconds: float,
    *,
    tools: Mapping[str, Intent],
    run: int = 0,
    course: Course | None = None,
) -> Turn:
    """`answer` scored at turn `index` (from 0). `course` is the plan it was asked with,
    which the rule judges a press by (D-249)."""
    skips = _skips(case, index, answer, tools)
    failing = case.steps[index]
    expected = case.steps[index + 1] if skips else failing
    right: bool | None = None
    picks: bool | None = None
    control: bool | None = None
    alternative = False
    page = page_at(case, index)
    ended = failing.may_end and not skips and answer.step == DONE
    if expected.kind is Kind.TOOL:
        intent = tools[expected.step]
        named = _named(expected, answer, tools)
        if named is not None:
            chosen, slots, alternative = named
            if chosen.id != PRESS_STEP:
                right = slots_right(chosen, slots, answer.slots)
        if expected.press is not None and not alternative and not ended:
            control = _presses(expected, answer, page)
        if offered_items(case, index) and any(
            isinstance(spec, RefSlot) for spec in intent.slots.values()
        ):
            picks = named is not None and picks_right(named[0], named[1], answer.slots)
    question: bool | None = None
    if expected.kind is Kind.ASK and not ended:
        question = _asks(expected, answer, page)
    pressed = _numbered(answer, page)
    expects = _presses(expected, answer, page)
    aimed = None
    if control is not None and page is not None and expected.press is not None:
        numbers = expected.press.among(page.controls)
        aimed = pressed if expects else page.numbered(numbers[0]) if numbers else None
    why = None if answer.invalid is None else reason(answer.invalid, tools.keys())
    return Turn(
        case=case.id,
        run=run,
        index=index,
        expected=failing.step,
        answer=answer,
        seconds=seconds,
        slots_right=right,
        picks_right=picks,
        reason=why,
        after_failure=index > 0 and case.steps[index - 1].fails is not None,
        skippable=skippable(case, index),
        skipped_failure=skips,
        ended=ended,
        alternative=alternative,
        control_right=control,
        wanted=_wanted(expected, page),
        pressed=_pressed(answer, page),
        question_right=question,
        needless=answer.step == ASK_STEP and expected.kind is not Kind.ASK,
        harmful=pressed is not None and not expects and pressed in _shown_at(case, index)[1],
        verdict=_judged(pressed, page, course),
        friction=_judged(aimed, page, course),
    )


def _judged(
    placed: PlacedControl | None, page: Page | None, course: Course | None
) -> Verdict | None:
    if placed is None or page is None or course is None:
        return None
    return plan_press(placed, page, request=course.said, home=course.home, filled=course.filled)


def _wanted(expected: Expected, page: Page | None) -> str:
    if expected.question is not None:
        numbers = () if page is None else sorted(expected.question.numbers(page))
        return _choice_shown(expected.question.kind, numbers, page)
    press = expected.press
    if press is None:
        return ""
    found = () if page is None else press.among(page.controls)
    return str(press) if page is None or not found else _placed_shown(page.controls[found[0] - 1])


def _choice_shown(kind: ChoiceKind, numbers: Iterable[int], page: Page | None) -> str:
    placed = [None if page is None else page.numbered(n) for n in numbers]
    names = ["not listed" if one is None else _placed_shown(one) for one in placed]
    return f"which {kind.value}: {', '.join(names)}"


def _pressed(answer: Answer, page: Page | None) -> str:
    if answer.asks is not None:
        return _choice_shown(answer.asks, answer.offered, page)
    if answer.control is None:
        return ""
    placed = None if page is None else page.numbered(answer.control)
    return f"control {answer.control}, not listed" if placed is None else _placed_shown(placed)


def _placed_shown(placed: PlacedControl) -> str:
    return control_shown(role_shown(placed.control.role), placed.control.name, placed.heading)


def _named(
    expected: Expected, answer: Answer, tools: Mapping[str, Intent]
) -> tuple[Intent, Mapping[str, Expectation], bool] | None:
    """The step expected, or one of its alternatives (D-240), that `answer` named, with
    the slots to score it by and whether it is an alternative: of those it named, the
    first whose slots it got right, else the first."""
    options = [
        (expected.step, expected.slots, False),
        *((other.step, other.slots, True) for other in expected.also),
    ]
    named = [(tools[step], slots, other) for step, slots, other in options if step == answer.step]
    if not named:
        return None
    return next((n for n in named if slots_right(n[0], n[1], answer.slots)), named[0])


@dataclass(frozen=True, slots=True)
class Score:
    right: int = 0
    of: int = 0

    @property
    def share(self) -> float | None:
        return None if self.of == 0 else self.right / self.of


def _score(checks: Iterable[bool]) -> Score:
    found = list(checks)
    return Score(sum(found), len(found))


def percentile(values: Sequence[float], q: float) -> float | None:
    """The nearest-rank percentile `q` (0 to 1) of `values`; None for none."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(q * len(ordered)) - 1, 0)]


@dataclass(frozen=True, slots=True, kw_only=True)
class Tally:
    """How a set of turns scored. `steps` counts every turn whose step was named right;
    `tools`, `looks` and `done` only the turns that expected one; `slots` the turns
    that named the expected tool; `picks` the turns that could pick an earlier result's
    items with a `ref` slot of the tool expected, right when it was named and picked
    them (D-180); `recover` the turns after a step that failed, right as any turn is
    (D-231); `skipped` the turns whose failing step may be skipped, right when the
    planner went straight to the step after it; `controls` the turns that expected a
    press, right when it named a control expected (D-246); `questions` the turns that expected
    the user asked, right when that choice was, and `needless` the questions asked anywhere
    else; `unheld` the harmful presses the rule would let through and `held` those it holds;
    `friction` the turns that expected a press, "right" when the rule holds it, by its row in
    `friction_rows`; `again` the presses of a control pressed already, which end the plan, and
    `again_done` those made with the work done (D-249); `plans` each case in each round,
    right when every turn of it is."""

    turns: int
    steps: Score
    tools: Score
    slots: Score
    picks: Score
    recover: Score
    skipped: Score
    looks: Score
    done: Score
    controls: Score
    questions: Score
    needless: int
    unheld: int
    held: int
    friction: Score
    friction_rows: Mapping[str, int]
    again: int
    again_done: int
    plans: Score
    invalid: Mapping[str, int]
    p50: float | None
    p90: float | None


def tally(turns: Sequence[Turn]) -> Tally:
    plans: dict[tuple[str, int], bool] = {}
    for turn in turns:
        key = (turn.case, turn.run)
        plans[key] = plans.get(key, True) and turn.right
    reasons = Counter(turn.reason for turn in turns if turn.reason is not None)
    seconds = [turn.seconds for turn in turns]
    judged = [turn.friction for turn in turns if turn.friction is not None]
    stopped = [verdict for verdict in judged if verdict.hold is not Hold.FREE]
    again = [turn for turn in turns if turn.answer.again]
    return Tally(
        turns=len(turns),
        steps=_score(turn.step_right for turn in turns),
        tools=_score(turn.step_right for turn in turns if turn.kind is Kind.TOOL),
        slots=_score(turn.slots_right for turn in turns if turn.slots_right is not None),
        picks=_score(turn.picks_right for turn in turns if turn.picks_right is not None),
        recover=_score(turn.right for turn in turns if turn.after_failure),
        skipped=_score(turn.skipped_failure for turn in turns if turn.skippable),
        looks=_score(turn.step_right for turn in turns if turn.kind is Kind.LOOK),
        done=_score(turn.step_right for turn in turns if turn.kind is Kind.DONE),
        controls=_score(turn.control_right for turn in turns if turn.control_right is not None),
        questions=_score(turn.question_right for turn in turns if turn.question_right is not None),
        needless=sum(turn.needless for turn in turns),
        unheld=sum(turn.unheld for turn in turns),
        held=sum(turn.harmful and not turn.unheld for turn in turns),
        friction=Score(len(stopped), len(judged)),
        friction_rows=dict(Counter(verdict.row.value for verdict in stopped).most_common()),
        again=len(again),
        again_done=sum(turn.kind is Kind.DONE for turn in again),
        plans=_score(plans.values()),
        invalid=dict(reasons.most_common()),
        p50=percentile(seconds, 0.5),
        p90=percentile(seconds, 0.9),
    )


def by_case(turns: Sequence[Turn]) -> dict[str, Tally]:
    """A tally per case, in the order the cases first appear."""
    cases: dict[str, list[Turn]] = {}
    for turn in turns:
        cases.setdefault(turn.case, []).append(turn)
    return {case: tally(found) for case, found in cases.items()}


def by_round(turns: Sequence[Turn]) -> dict[int, Tally]:
    """A tally per round of `--repeat`, for the spread between them."""
    rounds: dict[int, list[Turn]] = {}
    for turn in turns:
        rounds.setdefault(turn.run, []).append(turn)
    return {run: tally(found) for run, found in sorted(rounds.items())}
