"""A plan's step takes what its own part of the request names, and never a red tool the
request does not ask for (D-245)."""

import pytest

from orfeo.application.agent import AgentPlanner, named_later, said_part
from orfeo.application.ports import Json, PlanStep, PlanUnusable
from orfeo.domain.agent import PLAN_BUDGET, UNUSABLE, AgentTools, Course
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import Handler, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from orfeo.domain.slots import DynamicSlot
from tests.factories import make_intent
from tests.fakes import FixedValues, ScriptedChat, SpelledNumbers, chain_of

APP = DynamicSlot(name="app", source="apps")
OPEN = make_intent(
    "app_open",
    action=Handler("apps:open"),
    slots={"app": APP},
    templates={Language.ES: ("abre {app}",), Language.EN: ("open {app}",)},
)
KILL = make_intent(
    "app_kill",
    risk=Risk.RED,
    action=Handler("apps:kill"),
    slots={"app": APP},
    templates={Language.ES: ("mata {app}",), Language.EN: ("kill {app}",)},
    asked_by={Language.ES: ("mata",), Language.EN: ("force quit",)},
)
ACT = make_intent("act", action=Meta(MetaKind.ACT), slots={}, templates={})
REQUEST = "Abre Netflix, luego ve al escritorio tres y abre Firefox."
FIREFOX: dict[str, Json] = {"app": "firefox.desktop"}


def turn(chat: ScriptedChat, request: str = REQUEST) -> object:
    planner = AgentPlanner(
        Catalog([OPEN, KILL, ACT]),
        lambda: chain_of(chat),
        AgentTools,
        builtin={"app_open", "app_kill", "act"},
        value_sources={
            "apps": FixedValues({"firefox": "firefox.desktop", "navegador": "firefox.desktop"})
        },
        numbers=SpelledNumbers(),
    )
    return planner.turn(Course(act=Match(ACT, {}, "es"), request=request, left=PLAN_BUDGET))


def opened(answer: object) -> dict[str, object]:
    assert isinstance(answer, PlanStep)
    return dict(answer.match.slots)


def test_an_app_a_later_part_names_never_stands_in_for_this_one() -> None:
    chat = ScriptedChat({"part": "Abre Netflix", "step": "app_open", "say": ""}, FIREFOX, FIREFOX)
    assert turn(chat) == PlanUnusable(OPEN, UNUSABLE, Trust.LOCAL)
    _, first, _ = chat.calls[1]
    _, again, _ = chat.calls[2]
    assert "This step carries out only these words of the command: «Abre Netflix»." in first
    assert "a value is named only in a later part of the command" in again


def test_the_part_that_names_the_app_opens_it() -> None:
    chat = ScriptedChat({"part": "abre Firefox", "step": "app_open", "say": ""}, FIREFOX)
    assert opened(turn(chat)) == FIREFOX


def test_a_step_without_a_usable_part_is_read_from_the_whole_request() -> None:
    chat = ScriptedChat({"part": "abre el correo", "step": "app_open", "say": ""}, FIREFOX)
    assert opened(turn(chat)) == FIREFOX
    assert "carries out only" not in chat.calls[1][1]


@pytest.mark.parametrize(
    ("part", "kept"),
    [
        ("abre netflix", "abre netflix"),
        (" Abre  Netflix, ", "Abre Netflix,"),
        (REQUEST, ""),
        ("abre Spotify", ""),
        ("", ""),
        (3, ""),
    ],
)
def test_a_part_is_words_of_the_request_but_not_all_of_them(part: Json, kept: str) -> None:
    assert said_part({"part": part}, REQUEST) == kept


def test_a_value_named_before_its_part_is_what_the_part_points_back_at() -> None:
    names = ["firefox", "navegador"]
    said = "abre el navegador, ve al tres y ábrelo ahí"
    assert not named_later(names, "ábrelo ahí", said)
    assert not named_later(names, "abre el navegador", said)
    twice = "abre Firefox, muévelo al tres y abre otro Firefox"
    assert not named_later(names, "muévelo al tres", twice)
    assert named_later(names, "ve al tres", "ve al tres y abre Firefox")
    assert not named_later(names, "", "ve al tres y abre Firefox")
    assert not named_later(["zen"], "ve al tres", "ve al tres y abre Firefox")


@pytest.mark.parametrize(
    ("request_said", "offered"),
    [
        (REQUEST, False),
        ("cierra Firefox", False),
        ("Mátame Firefox y abre Netflix", True),
        ("please force-quit Firefox", True),
        ("force it to quit", False),
    ],
)
def test_a_red_tool_is_offered_only_when_the_request_asks_for_it(
    request_said: str, *, offered: bool
) -> None:
    chat = ScriptedChat({"part": "", "step": "done", "say": ""})
    _ = turn(chat, request_said)
    assert ("app_kill" in str(chat.calls[0][2])) is offered
