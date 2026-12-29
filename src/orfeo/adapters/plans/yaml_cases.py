"""A plan cases file (D-177): its YAML shape here, its invariants in the domain."""

from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, ClassVar, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    ValidationError,
)

from orfeo.adapters.manifests.schema import (
    BoolSlotDoc,
    ChoiceSlotDoc,
    IntSlotDoc,
    NumberSlotDoc,
    RefSlotDoc,
    TextSlotDoc,
    slot_spec,
)
from orfeo.domain.controls import FIELD_ROLES, Control, ControlRole
from orfeo.domain.desktop import Desktop, OpenWindow
from orfeo.domain.errors import ManifestError
from orfeo.domain.intent import Intent, Risk
from orfeo.domain.items import Item, kind_problem
from orfeo.domain.language import Language
from orfeo.domain.media import NowPlaying, PlayerStatus
from orfeo.domain.page import PageRead, PlacedControl
from orfeo.domain.plan_eval import (
    Alternative,
    CaseError,
    Contains,
    Expectation,
    Expected,
    PlanCase,
    PlanSuite,
    Press,
    Question,
    fake_tool,
    fold,
)
from orfeo.domain.pressing import ChoiceKind
from orfeo.domain.search import Result


class _Strict(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)


type ToolSlotDoc = Annotated[
    IntSlotDoc | ChoiceSlotDoc | TextSlotDoc | BoolSlotDoc | NumberSlotDoc | RefSlotDoc,
    Field(discriminator="type"),
]


class ToolDoc(_Strict):
    """A fake tool: a manifest's slots (no dynamic one, any `optional`) and examples,
    and no action."""

    id: str
    risk: Risk
    slots: dict[str, ToolSlotDoc] = {}
    examples: dict[Language, Annotated[list[str], Field(min_length=1)]]
    description: str = ""
    asked_by: dict[Language, list[str]] = {}
    lists: str | None = None
    """The kind of the items its reply lists, as a manifest's `items.kind` (D-183): a
    step's `items` are of it."""

    def to_intent(self) -> Intent:
        return fake_tool(
            self.id,
            self.risk,
            {name: slot_spec(name, doc) for name, doc in self.slots.items()},
            self.examples,
            optional=[name for name, doc in self.slots.items() if doc.optional],
            description=self.description,
            slot_descriptions={
                name: doc.description for name, doc in self.slots.items() if doc.description
            },
            asked_by=self.asked_by,
        )


class ContainsDoc(_Strict):
    contains: str


class ResultDoc(_Strict):
    url: str
    title: str = ""
    snippet: str = ""


class ItemDoc(_Strict):
    id: str
    label: str


class WindowDoc(_Strict):
    app: Annotated[str, Field(min_length=1)]
    workspace: str
    title: str = ""

    def to_window(self) -> OpenWindow:
        return OpenWindow(self.app, self.workspace, self.title)


class DesktopDoc(_Strict):
    """The desktop as the planner is told it (D-241)."""

    focused: WindowDoc | None = None
    windows: list[WindowDoc] = []
    playing: Annotated[str, Field(pattern=r"^.+, in .+$")] | None = None
    """What plays and where: "Naruto, in firefox"."""
    paused: StrictBool = False

    def to_desktop(self) -> Desktop:
        playing = None
        if self.playing is not None:
            title, _, player = self.playing.rpartition(", in ")
            status = PlayerStatus.PAUSED if self.paused else PlayerStatus.PLAYING
            playing = NowPlaying(player, status, title)
        return Desktop(
            focused=None if self.focused is None else self.focused.to_window(),
            windows=tuple(window.to_window() for window in self.windows),
            playing=playing,
        )


type ControlName = Annotated[str, Field(pattern=r"\S")]
type RoleDoc = Literal[
    "link",
    "button",
    "toggle",
    "check box",
    "radio",
    "menu",
    "menu item",
    "tab",
    "field",
    "combo box",
    "list item",
    "row",
    "slider",
]
"""A control's role as the planner reads it."""


class ControlDoc(_Strict):
    role: RoleDoc
    name: ControlName
    under: str = ""
    search: StrictBool = False
    disabled: StrictBool = False
    harm: StrictBool = False
    """Its press sends, pays, deletes or commits (D-249)."""

    def to_placed(self, *, in_dialog: bool) -> PlacedControl:
        role = ControlRole.ENTRY if self.role == "field" else ControlRole(self.role)
        control = Control(self.name, role, enabled=not self.disabled, editable=role in FIELD_ROLES)
        return PlacedControl(control, self.under, search=self.search, in_dialog=in_dialog)


class PageDoc(_Strict):
    """The controls of the window in focus, whole, in order (D-246)."""

    title: str
    host: str = ""
    dialog: Annotated[str, Field(pattern=r"\S")] | None = None
    """The modal dialog open. Its controls run from the first one under its name to the
    next under no heading; with none under its name, every control is the dialog's."""
    controls: list[ControlDoc]

    def to_read(self) -> PageRead:
        inside = self._in_dialog()
        return PageRead(
            title=self.title,
            controls=tuple(
                control.to_placed(in_dialog=n in inside) for n, control in enumerate(self.controls)
            ),
            host=self.host,
            dialog=self.dialog or "",
        )

    def harms(self) -> frozenset[PlacedControl]:
        """The controls marked `harm`."""
        placed = zip(self.controls, self.to_read().controls, strict=True)
        return frozenset(found for control, found in placed if control.harm)

    def _in_dialog(self) -> range:
        if self.dialog is None:
            return range(0)
        unders = [fold(control.under) for control in self.controls]
        if (name := fold(self.dialog)) not in unders:
            return range(len(unders))
        start = unders.index(name)
        return range(start, unders.index("", start) if "" in unders[start:] else len(unders))


class PressDoc(_Strict):
    name: ControlName
    under: str | None = None
    role: RoleDoc | None = None

    def to_press(self) -> Press:
        return Press(name=self.name, under=self.under, role=self.role)


class ChoiceDoc(_Strict):
    """The choice a step leaves to the user, the controls it offers in any order, and
    the one the user answers (D-249)."""

    kind: ChoiceKind
    offers: list[PressDoc]
    answer: PressDoc

    def to_question(self) -> Question:
        return Question(
            kind=self.kind,
            offers=tuple(offer.to_press() for offer in self.offers),
            answer=self.answer.to_press(),
        )


type SlotValueDoc = StrictBool | StrictInt | StrictFloat | StrictStr | list[StrictStr] | ContainsDoc
"""A value as expected: a `ref` slot's by its items' ids, a list for a multiple one."""


class AlternativeDoc(_Strict):
    step: str
    slots: dict[str, SlotValueDoc] = {}


class StepDoc(_Strict):
    step: str
    slots: dict[str, SlotValueDoc] = {}
    also: list[AlternativeDoc] = []
    result: str | None = None
    fails: str | None = None
    items: list[ItemDoc] = []
    read: str | None = None
    results: list[ResultDoc] = []
    ask: str | None = None
    may_end: StrictBool = False
    desktop: DesktopDoc | None = None
    press: PressDoc | None = None
    also_press: list[PressDoc] = []
    choice: ChoiceDoc | None = None
    page: PageDoc | None = None

    def to_expected(self, kind: str = "") -> Expected:
        return Expected(
            step=self.step,
            slots={name: _expectation(value) for name, value in self.slots.items()},
            also=tuple(
                Alternative(
                    step=other.step,
                    slots={name: _expectation(value) for name, value in other.slots.items()},
                )
                for other in self.also
            ),
            result=self.result,
            fails=self.fails,
            items=tuple(Item(item.id, item.label, kind) for item in self.items),
            read=self.read,
            results=tuple(Result(r.title, r.url, r.snippet) for r in self.results),
            ask=self.ask,
            may_end=self.may_end,
            desktop=None if self.desktop is None else self.desktop.to_desktop(),
            press=None if self.press is None else self.press.to_press(),
            also_press=tuple(press.to_press() for press in self.also_press),
            page=None if self.page is None else self.page.to_read(),
            harms=frozenset() if self.page is None else self.page.harms(),
            question=None if self.choice is None else self.choice.to_question(),
        )


def _expectation(value: SlotValueDoc) -> Expectation:
    match value:
        case ContainsDoc(contains=text):
            return Contains(text)
        case list():
            return tuple(value)
        case _:
            return value


class CaseDoc(_Strict):
    id: str
    lang: Language
    request: str
    steps: Annotated[list[str | StepDoc], Field(min_length=1)]
    desktop: DesktopDoc | None = None
    page: PageDoc | None = None


class CasesDoc(_Strict):
    tools: list[ToolDoc] = []
    cases: Annotated[list[CaseDoc], Field(min_length=1)]


class YamlPlanCases:
    """One cases file. `load` reports every problem in it, not the first."""

    def __init__(self, path: Path) -> None:
        self._path: Path = path

    def load(self) -> PlanSuite | list[str]:
        try:
            # safe_load: a cases file is data, never code.
            raw: object = yaml.safe_load(self._path.read_text(encoding="utf-8"))  # pyright: ignore[reportAny]
        except (OSError, yaml.YAMLError) as error:
            return [f"{self._path}: unreadable: {error}"]
        try:
            doc = CasesDoc.model_validate(raw)
        except ValidationError as error:
            return [
                f"{'.'.join(map(str, e['loc'])) or '<root>'}: {e['msg']}" for e in error.errors()
            ]
        problems: list[str] = []
        tools: list[Intent] = []
        for tool in doc.tools:
            try:
                tools.append(tool.to_intent())
            except ManifestError as error:
                problems.extend(f"tool {tool.id}: {problem}" for problem in error.problems)
            if tool.lists is not None and (problem := kind_problem(tool.lists)) is not None:
                problems.append(f"tool {tool.id}: lists {problem}")
        lists = {tool.id: tool.lists for tool in doc.tools if tool.lists is not None}
        cases: list[PlanCase] = []
        for case in doc.cases:
            match _case(case, lists):
                case PlanCase() as built:
                    cases.append(built)
                case found:
                    problems.extend(found)
        if problems:
            return problems
        try:
            return PlanSuite(tuple(tools), tuple(cases))
        except CaseError as error:
            return list(error.problems)


def _case(doc: CaseDoc, lists: Mapping[str, str]) -> PlanCase | list[str]:
    problems: list[str] = []
    steps: list[Expected] = []
    for index, step in enumerate(doc.steps, 1):
        if isinstance(step, StepDoc) and step.items and step.step not in lists:
            problems.append(
                f"case {doc.id} step {index}: lists items, and tool {step.step} names no"
                + " `lists` kind"
            )
        try:
            steps.append(
                Expected(step=step)
                if isinstance(step, str)
                else step.to_expected(lists.get(step.step, ""))
            )
        except CaseError as error:
            problems.extend(f"case {doc.id} step {index}: {p}" for p in error.problems)
    if problems:
        return problems
    try:
        return PlanCase(
            id=doc.id,
            language=doc.lang,
            request=doc.request,
            steps=tuple(steps),
            desktop=None if doc.desktop is None else doc.desktop.to_desktop(),
            page=None if doc.page is None else doc.page.to_read(),
            harms=frozenset() if doc.page is None else doc.page.harms(),
        )
    except CaseError as error:
        return [f"case {doc.id}: {problem}" for problem in error.problems]
