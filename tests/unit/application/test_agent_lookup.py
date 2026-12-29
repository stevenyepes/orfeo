"""The planner's web lookups (D-127): `web_lookup` only while `[search]` names an engine,
its query written by the agent, and a link copied whole from one result a looked value."""

from collections.abc import Mapping

from orfeo.application.agent import AgentPlanner, query_text
from orfeo.application.chain import ModelChain
from orfeo.application.ports import Failure, Json, PlanLook, PlanStep, PlanUnusable
from orfeo.domain.agent import PLAN_BUDGET, AgentTools, Course, Look, Target
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.intent import Handler, Meta, MetaKind
from orfeo.domain.language import Language
from orfeo.domain.providers import Trust
from orfeo.domain.search import Result, SearchSettings, result_sources
from orfeo.domain.slots import TextSlot
from tests.factories import make_intent
from tests.fakes import FixedValues, ManualSeconds, ScriptedChat, SpelledNumbers, chain_of

LINK = make_intent(
    "open_link",
    action=Handler("orfeo.web:link"),
    slots={"url": TextSlot(name="url")},
    templates={Language.ES: ("abre el enlace {url}",), Language.EN: ("open the link {url}",)},
)
ACT = make_intent("act", action=Meta(MetaKind.ACT), slots={}, templates={})
CATALOG = Catalog([LINK, ACT])
REQUEST = "busca la web oficial de Hyprland y ábrela"
SEARCH = SearchSettings(timeout_seconds=4.0)
HYPRLAND = Result("Hyprland", "https://hyprland.org", "Hyprland is a dynamic tiling compositor")
WIKI = Result("Hyprland - ArchWiki", "https://wiki.archlinux.org/title/Hyprland", "")


def planner(chain: ModelChain | None, search: SearchSettings | None = SEARCH) -> AgentPlanner:
    return AgentPlanner(
        CATALOG,
        lambda: chain,
        AgentTools,
        builtin=frozenset({"open_link", "act"}),
        value_sources={"apps": FixedValues({})},
        numbers=SpelledNumbers(),
        search=lambda: search,
        clock=ManualSeconds(),
    )


def course(language: str = "es", sources: tuple[str, ...] = ()) -> Course:
    plain = Course(act=Match(ACT, {}, language), request=REQUEST, left=PLAN_BUDGET)
    return plain.looked("web_lookup …", sources, 0.0, web=True) if sources else plain


def steps(schema: Mapping[str, Json]) -> Json:
    properties = schema["properties"]
    assert isinstance(properties, dict)
    step = properties["step"]
    assert isinstance(step, dict)
    return step["enum"]


def test_web_lookup_is_offered_only_while_search_names_an_engine() -> None:
    offline = ScriptedChat({"step": "done", "say": ""})
    _ = planner(chain_of(offline), None).turn(course())
    system, _, schema = offline.calls[0]
    assert steps(schema) == ["open_link", "read_selection", "done", "cannot"]
    assert "web_lookup" not in system
    online = ScriptedChat({"step": "done", "say": ""})
    _ = planner(chain_of(online)).turn(course())
    system, _, schema = online.calls[0]
    assert steps(schema) == ["open_link", "read_selection", "web_lookup", "done", "cannot"]
    assert "- web_lookup: searches the web" in system
    assert "or a result's title, link or snippet" in system
    assert "then run web_search with the text it read as its query" in system


def test_web_lookup_is_no_step_without_search() -> None:
    chat = ScriptedChat({"step": "web_lookup", "say": ""})
    assert planner(chain_of(chat), None).turn(course()) == Failure(
        "the model answered a step that is not a tool: 'web_lookup'"
    )


def test_a_plan_that_may_look_up_has_the_engine_s_time_too() -> None:
    agent = chain_of(ScriptedChat(), budget=8.0)
    assert planner(agent, None).budget() == PLAN_BUDGET
    assert planner(agent).budget() == PLAN_BUDGET + 4.0


def test_a_lookup_asks_the_agent_for_its_query() -> None:
    chat = ScriptedChat({"step": "web_lookup", "say": ""}, {"query": "  Hyprland\n official site "})
    turn = planner(chain_of(chat, trusts=(Trust.LAN,))).turn(course())
    assert turn == PlanLook(Look(Target.WEB, "Hyprland official site"), Trust.LAN)
    _, text, schema = chat.calls[1]
    assert text == f"Request, said in Spanish: {REQUEST}"
    assert text == query_text(REQUEST, Language.ES)
    assert schema["required"] == ["query"]


MARKER = "zx-marker-7f3q"


def test_a_lookup_after_steps_is_written_from_the_request_alone() -> None:
    """D-129: the query writer is shown what the user said and nothing the plan holds:
    no step's result, and no earlier lookup's results either."""
    ran = (
        course("en")
        .acted(Match(LINK, {"url": "https://example.org"}, "en"), f"ran open_link: «{MARKER}»")
        .looked(f"web_lookup for 'x' found:\n<<<\n1. {MARKER}\n>>>", (MARKER,), 0.0, web=True)
    )
    chat = ScriptedChat({"step": "web_lookup", "say": ""}, {"query": "Hyprland"})
    turn = planner(chain_of(chat)).turn(ran)
    assert turn == PlanLook(Look(Target.WEB, "Hyprland"), Trust.LOCAL)
    assert MARKER in chat.calls[0][1]
    system, text, schema = chat.calls[1]
    assert text == f"Request, said in English: {REQUEST}"
    assert MARKER not in f"{system}{text}{schema}"


def test_a_lookup_without_a_query_is_no_lookup() -> None:
    chat = ScriptedChat({"step": "web_lookup", "say": ""}, {"query": " "})
    assert planner(chain_of(chat)).turn(course()) == Failure(
        "the model looked up the web without a query"
    )


def test_a_link_copied_from_one_result_is_a_looked_step() -> None:
    chat = ScriptedChat({"step": "open_link", "say": ""}, {"url": "https://hyprland.org"})
    turn = planner(chain_of(chat)).turn(course(sources=result_sources((HYPRLAND, WIKI))))
    assert isinstance(turn, PlanStep)
    assert (dict(turn.match.slots), turn.looked) == ({"url": "https://hyprland.org"}, ("url",))


def test_a_link_stitched_from_two_results_is_no_step() -> None:
    stitched: Json = {"url": "https://hyprland.org/title/Hyprland"}
    chat = ScriptedChat({"step": "open_link", "say": ""}, stitched, stitched)
    turn = planner(chain_of(chat)).turn(course(sources=result_sources((HYPRLAND, WIKI))))
    assert isinstance(turn, PlanUnusable)
    assert turn.intent.id == "open_link"


def test_a_link_that_is_only_a_name_is_no_step_and_the_model_is_told_why() -> None:
    """D-233: "Hyprland" was said, so the text may be copied, but it is no link at all;
    a site said by name is open_url's, which the model is told before the tool is out."""
    name: Json = {"url": "Hyprland"}
    chat = ScriptedChat({"step": "open_link", "say": ""}, name, name)
    turn = planner(chain_of(chat)).turn(course())
    assert isinstance(turn, PlanUnusable)
    assert "no link: a site said by name is open_url's" in chat.calls[2][1]
