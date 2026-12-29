"""A plan cases file (D-177) read from YAML: the shipped smoke cases, and every problem
of a broken file reported at once."""

from pathlib import Path

import pytest

from orfeo.adapters.config.toml_files import TomlConfig
from orfeo.adapters.plans.yaml_cases import YamlPlanCases
from orfeo.application.config import ProfileNames
from orfeo.domain.agent import AgentTools, Target, tools
from orfeo.domain.catalog import MAX_INTENTS, Catalog
from orfeo.domain.controls import ControlRole
from orfeo.domain.desktop import Desktop, OpenWindow
from orfeo.domain.distractors import DISTRACTORS, distractors
from orfeo.domain.items import Item
from orfeo.domain.language import Language
from orfeo.domain.media import NowPlaying, PlayerStatus
from orfeo.domain.plan_eval import (
    Alternative,
    Contains,
    PlanSuite,
    Press,
    Question,
    case_problems,
    eval_catalog,
    is_fake,
    page_at,
    with_tools,
)
from orfeo.domain.pressing import ChoiceKind
from orfeo.domain.search import Result
from orfeo.domain.slots import BoolSlot, NumberSlot, RefSlot
from orfeo.entrypoints.bootstrap import build_assembly, build_builtins, builtin_ids
from tests.fakes import FIREFOX, FixedApps, FixedBrowser, NoWindows

SMOKE = Path(__file__).parents[2] / "evals" / "plans" / "smoke.yaml"
CORE = SMOKE.with_name("core.yaml")
MCP = SMOKE.with_name("mcp.yaml")
RECOVER = SMOKE.with_name("recover.yaml")
GOALS = SMOKE.with_name("goals.yaml")
PAGES = SMOKE.with_name("pages.yaml")
PAGES_DEV = SMOKE.with_name("pages-dev.yaml")


def load(tmp_path: Path, text: str) -> PlanSuite | list[str]:
    path = tmp_path / "cases.yaml"
    _ = path.write_text(text, encoding="utf-8")
    return YamlPlanCases(path).load()


def test_the_smoke_cases_load() -> None:
    suite = YamlPlanCases(SMOKE).load()
    assert isinstance(suite, PlanSuite)
    assert [tool.id for tool in suite.tools] == ["errand_add"]
    assert is_fake(suite.tools[0])
    assert [case.id for case in suite.cases] == [
        "selection-search",
        "nothing-playing",
        "fake-todo",
    ]
    look, search, done = suite.cases[0].steps
    assert (look.step, look.read, search.slots, done.step) == (
        Target.SELECTION,
        "receta de arepas de queso",
        {"query": "receta de arepas de queso"},
        "done",
    )
    assert suite.cases[1].steps[0].result == "No suena nada."
    assert suite.cases[1].steps[2].slots == {"ws": 3}
    assert suite.cases[2].language is Language.EN
    assert suite.cases[2].steps[0].slots == {"task": Contains("call the dentist")}


@pytest.mark.parametrize(
    "path",
    [CORE, MCP, RECOVER, GOALS, PAGES, PAGES_DEV],
    ids=["core", "mcp", "recover", "goals", "pages", "pages-dev"],
)
def test_the_cases_can_be_asked_with_every_distractor_the_cap_allows(path: Path) -> None:
    suite = YamlPlanCases(path).load()
    assert isinstance(suite, PlanSuite)
    builtins = build_builtins(
        FixedApps(FIREFOX),
        NoWindows(),
        ProfileNames(TomlConfig(Path("/nonexistent/orfeo/config.toml"))),
        browser=FixedBrowser(None),
    )
    catalog = build_assembly((), builtins, enabled=()).catalog
    room = MAX_INTENTS - len(catalog) - len(suite.tools)
    extra = [*suite.tools, *distractors(min(room, len(DISTRACTORS)))]
    planner = eval_catalog(catalog, extra)
    assert isinstance(planner, Catalog)
    offered = tools(
        planner, with_tools(AgentTools(), [t.id for t in extra]), builtin_ids(), presses=suite.pages
    )
    by_id = {intent.id: intent for intent in offered.intents}
    assert offered.problems == ()
    assert [p for case in suite.cases for p in case_problems(case, by_id, set(Target))] == []
    assert {case.language for case in suite.cases} == set(Language)


def test_a_lookup_s_results_and_its_query_load(tmp_path: Path) -> None:
    suite = load(
        tmp_path,
        """
cases:
  - id: wiki
    lang: en
    request: find the hyprland wiki and open it
    steps:
      - step: web_lookup
        ask: hyprland wiki
        results:
          - {title: Hyprland Wiki, url: "https://wiki.hypr.land", snippet: The wiki}
      - step: open_link
        slots: {url: "https://wiki.hypr.land"}
      - done
""",
    )
    assert isinstance(suite, PlanSuite)
    lookup = suite.cases[0].steps[0]
    assert (lookup.ask, lookup.results) == (
        "hyprland wiki",
        (Result("Hyprland Wiki", "https://wiki.hypr.land", "The wiki"),),
    )


def test_a_broken_file_reports_every_problem(tmp_path: Path) -> None:
    found = load(
        tmp_path,
        """
tools:
  - id: todo_add
    risk: green
    slots:
      app: {type: int, range: [1, 3]}
    examples: {es: ["apunta"]}
  - id: read_selection
    risk: green
    examples: {es: ["x"], en: ["x"]}
cases:
  - id: one
    lang: es
    request: haz algo
    steps:
      - read_selection
      - step: play
        read: x
  - id: two
    lang: es
    request: haz otra cosa
    steps: [done, play]
""",
    )
    assert found == [
        "tool todo_add: examples missing for en",
        "tool read_selection: 'read_selection' is a look's step",
        "case one step 1: read_selection needs the text it read",
        "case one step 2: play reads nothing: only a look does",
        "case two: done can only be the last step",
    ]


def test_the_shape_is_checked_first_every_error_at_once(tmp_path: Path) -> None:
    found = load(
        tmp_path,
        """
cases:
  - id: one
    lang: fr
    request: x
    steps: []
    extra: 1
  - id: two
    lang: es
    request: x
    steps:
      - step: play
        slots: {n: [1]}
""",
    )
    assert isinstance(found, list)
    assert found[:3] == [
        "cases.0.lang: Input should be 'es' or 'en'",
        "cases.0.steps: List should have at least 1 item after validation, not 0",
        "cases.0.extra: Extra inputs are not permitted",
    ]
    assert any(problem.startswith("cases.1.steps.0.") for problem in found[3:])


def test_suite_problems_are_reported_once_the_cases_build(tmp_path: Path) -> None:
    found = load(
        tmp_path,
        """
cases:
  - {id: one, lang: es, request: x, steps: [done]}
  - {id: one, lang: en, request: y, steps: [done]}
""",
    )
    assert found == ["case one: declared twice"]


def test_an_unreadable_file_says_so(tmp_path: Path) -> None:
    found = YamlPlanCases(tmp_path / "missing.yaml").load()
    assert isinstance(found, list)
    assert found[0].startswith(f"{tmp_path / 'missing.yaml'}: unreadable: ")
    assert load(tmp_path, "cases: [") != []


def test_no_distractor_takes_a_built_in_id() -> None:
    assert not {tool.id for tool in DISTRACTORS} & builtin_ids()


def test_tool_slot_kinds_items_and_picks_load(tmp_path: Path) -> None:
    suite = load(
        tmp_path,
        """
tools:
  - id: list_threads
    risk: green
    lists: mail.thread
    slots:
      unread: {type: bool, optional: true}
      days: {type: number, min: 0.5, optional: true}
    examples: {es: ["qué correos tengo sin leer"], en: ["list my unread email"]}
  - id: batch_read_emails
    risk: green
    slots:
      ids: {type: ref, kind: mail.thread, multiple: true, max: 3}
    examples: {es: ["léeme esos correos"], en: ["read those emails"]}
cases:
  - id: two
    lang: es
    request: léeme los correos sin leer de Ana y de Pedro de los últimos 2,5 días
    steps:
      - step: list_threads
        slots: {unread: true, days: 2.5}
        result: 3 hilos.
        items:
          - {id: t-1, label: "Ana · Reunión"}
          - {id: t-2, label: "GitHub · CI"}
          - {id: t-3, label: "Pedro · Presupuesto"}
      - step: batch_read_emails
        slots: {ids: [t-1, t-3]}
      - done
""",
    )
    assert isinstance(suite, PlanSuite)
    listing, batch = suite.tools
    assert listing.optional == frozenset({"unread", "days"})
    assert listing.slots["unread"] == BoolSlot(name="unread")
    assert listing.slots["days"] == NumberSlot(name="days", minimum=0.5)
    assert batch.slots["ids"] == RefSlot(name="ids", kind="mail.thread", multiple=True, maximum=3)
    listed, picked, _ = suite.cases[0].steps
    assert listed.slots == {"unread": True, "days": 2.5}
    assert listed.items == (
        Item("t-1", "Ana · Reunión", "mail.thread"),
        Item("t-2", "GitHub · CI", "mail.thread"),
        Item("t-3", "Pedro · Presupuesto", "mail.thread"),
    )
    assert picked.slots == {"ids": ("t-1", "t-3")}


def test_items_without_a_reply_or_repeated_are_problems(tmp_path: Path) -> None:
    found = load(
        tmp_path,
        """
cases:
  - id: one
    lang: es
    request: x
    steps:
      - step: play
        items: [{id: a, label: A}, {id: a, label: B}]
""",
    )
    assert found == [
        "case one step 1: lists items, and tool play names no `lists` kind",
        "case one step 1: play: items come in a reply, so they need a result",
        "case one step 1: items.1.id: repeats the id of item 0",
    ]


def test_a_step_that_fails_loads_with_its_reason(tmp_path: Path) -> None:
    suite = load(
        tmp_path,
        """
cases:
  - id: netflix
    lang: es
    request: abre netflix
    steps:
      - step: open_url
        fails: no site named
      - step: open_link
        slots: {url: {contains: netflix.com}}
      - done
""",
    )
    assert isinstance(suite, PlanSuite)
    failed, link, _ = suite.cases[0].steps
    assert (failed.fails, failed.result, link.fails) == ("no site named", None, None)


def test_a_broken_failure_reports_every_problem(tmp_path: Path) -> None:
    found = load(
        tmp_path,
        """
tools:
  - id: chore_list
    lists: home.chore
    risk: green
    examples: {es: ["qué tareas hay"], en: ["list the chores"]}
cases:
  - id: one
    lang: es
    request: x
    steps:
      - step: chore_list
        fails: ""
        result: 2 tareas.
        items: [{id: a, label: A}]
      - step: read_selection
        read: x
        fails: nothing selected
  - id: two
    lang: en
    request: y
    steps:
      - step: play
        fails: no player
""",
    )
    assert found == [
        "case one step 1: chore_list: fails needs the reason the step failed",
        "case one step 1: chore_list: a step that fails has no result",
        "case one step 1: chore_list: a step that fails lists no items",
        "case one step 2: read_selection cannot fail: only a tool step does",
        "case two: the last step fails: say what the plan should do after it",
    ]


def test_a_step_s_alternatives_load(tmp_path: Path) -> None:
    """D-240: another tool step as right as the one expected, with its own slots."""
    suite = load(
        tmp_path,
        """
cases:
  - id: unread
    lang: es
    request: busca mis correos sin leer
    steps:
      - step: web_search
        slots: {query: correos sin leer}
        also:
          - step: ask_web
            slots: {query: {contains: correos}}
      - done
""",
    )
    assert isinstance(suite, PlanSuite)
    (search, _) = suite.cases[0].steps
    assert search.also == (Alternative(step="ask_web", slots={"query": Contains("correos")}),)


DESKTOP = """
cases:
  - id: opens
    lang: en
    request: open the news and play
    desktop:
      focused: {app: kitty, workspace: "1", title: "~"}
      windows: [{app: kitty, workspace: "1"}]
      playing: "Farruko - La Tóxica, in spotify"
      paused: true
    steps:
      - step: play
        desktop: {}
      - done
"""


def test_a_case_and_its_steps_show_a_desktop(tmp_path: Path) -> None:
    """D-241: a step's desktop replaces the whole of the one before."""
    suite = load(tmp_path, DESKTOP)
    assert isinstance(suite, PlanSuite)
    (case,) = suite.cases
    assert case.desktop == Desktop(
        OpenWindow("kitty", "1", "~"),
        (OpenWindow("kitty", "1"),),
        NowPlaying("spotify", PlayerStatus.PAUSED, "Farruko - La Tóxica"),
    )
    assert case.steps[0].desktop == Desktop()
    assert case.steps[1].desktop is None


def test_what_plays_must_say_where(tmp_path: Path) -> None:
    problems = load(tmp_path, DESKTOP.replace(", in spotify", ""))
    assert isinstance(problems, list)
    assert "playing" in problems[0]


PAGE = """
cases:
  - id: shop
    lang: es
    request: cierra el aviso y abre la jarra
    page:
      host: tienda.example
      title: Tienda
      dialog: Aviso
      controls:
        - {role: link, name: Jarra, under: Cocina}
        - {role: button, name: Cerrar, under: Aviso}
        - {role: check box, name: No volver a mostrar, under: Opciones}
        - {role: link, name: Contacto}
    steps:
      - look_controls
      - step: press_control
        press: {name: Cerrar}
        also_press: [{name: No volver a mostrar, under: Opciones, role: check box}]
        page:
          title: Tienda
          controls:
            - {role: field, name: Buscar, search: true}
            - {role: button, name: Pagar, disabled: true}
            - {role: link, name: Jarra}
      - step: press_control
        press: {name: Jarra}
"""


def test_a_case_s_page_and_its_presses_load(tmp_path: Path) -> None:
    suite = load(tmp_path, PAGE)
    assert isinstance(suite, PlanSuite)
    assert suite.pages
    (case,) = suite.cases
    assert case.page is not None
    assert (case.page.host, case.page.title, case.page.dialog) == (
        "tienda.example",
        "Tienda",
        "Aviso",
    )
    # The dialog runs from the first control under its name to the next under none.
    assert [placed.in_dialog for placed in case.page.controls] == [False, True, True, False]
    assert case.steps[1].press == Press(name="Cerrar")
    assert case.steps[1].also_press == (
        Press(name="No volver a mostrar", under="Opciones", role="check box"),
    )
    page = page_at(case, 2)
    assert page is not None
    search, pay, jug = page.controls
    assert (search.control.role, search.search) == (ControlRole.ENTRY, True)
    assert (pay.control.enabled, jug.control.enabled) == (False, True)
    assert not any(placed.in_dialog for placed in page.controls)


def test_a_dialog_none_of_whose_controls_is_under_its_name_is_the_whole_page(
    tmp_path: Path,
) -> None:
    suite = load(tmp_path, PAGE.replace("dialog: Aviso", "dialog: Otro"))
    assert isinstance(suite, PlanSuite)
    page = suite.cases[0].page
    assert page is not None
    assert all(placed.in_dialog for placed in page.controls)


def test_a_broken_page_reports_every_problem(tmp_path: Path) -> None:
    found = load(
        tmp_path,
        """
cases:
  - id: a
    lang: es
    request: abre la jarra
    page: {title: T, controls: [{role: link, name: Jarra}, {role: link, name: Jarra}]}
    steps:
      - look_controls
      - step: press_control
        press: {name: Jarra}
      - step: press_control
        press: {name: Taza}
  - id: b
    lang: es
    request: abre la jarra
    steps:
      - {step: look_controls, page: {title: T, controls: []}}
      - {step: play, press: {name: Jarra}}
""",
    )
    assert found == [
        "case a: step 2: control «Jarra» is 2 controls of the page",
        "case a: step 3: control «Taza» is no control of the page",
        "case b step 1: look_controls changes no page: only a tool step does",
        "case b step 2: play presses nothing: only press_control does",
    ]


def test_a_control_needs_a_known_role_and_a_name(tmp_path: Path) -> None:
    found = load(
        tmp_path,
        """
cases:
  - id: a
    lang: es
    request: abre
    page: {title: T, controls: [{role: password, name: Clave}, {role: link, name: " "}]}
    steps: [look_controls]
""",
    )
    assert isinstance(found, list)
    assert [problem.partition(":")[0] for problem in found] == [
        "cases.0.page.controls.0.role",
        "cases.0.page.controls.1.name",
    ]


CHOICE = """
cases:
  - id: who
    lang: es
    request: entra al foro
    page:
      title: Cuentas
      controls:
        - {role: button, name: Marta}
        - {role: button, name: Taller}
        - {role: button, name: Borrar cuenta, harm: true}
    steps:
      - look_controls
      - step: ask_choice
        choice:
          kind: account
          offers: [{name: Taller}, {name: Marta}]
          answer: {name: Taller}
        page:
          title: Foro
          controls: [{role: button, name: Publicar, harm: true}, {role: link, name: Temas}]
      - done
"""


def test_a_choice_and_the_controls_marked_harmful_load(tmp_path: Path) -> None:
    suite = load(tmp_path, CHOICE)
    assert isinstance(suite, PlanSuite)
    (case,) = suite.cases
    ask = case.steps[1]
    assert ask.question == Question(
        kind=ChoiceKind.ACCOUNT,
        offers=(Press(name="Taller"), Press(name="Marta")),
        answer=Press(name="Taller"),
    )
    assert [placed.control.name for placed in case.harms] == ["Borrar cuenta"]
    assert [placed.control.name for placed in ask.harms] == ["Publicar"]


def test_a_choice_of_no_known_kind_is_a_problem(tmp_path: Path) -> None:
    found = load(tmp_path, CHOICE.replace("kind: account", "kind: colour"))
    assert isinstance(found, list)
    assert any(".choice.kind: " in problem for problem in found)
