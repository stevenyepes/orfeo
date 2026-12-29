"""A link a plan opens goes to the browser an earlier step of the plan opened or
focused (D-133); said alone, or after any other app, to the default browser."""

from dataclasses import replace

import pytest

from orfeo.application.execute import Acted, Asked, Executor, Failed
from orfeo.application.ports import PlanDone, PlanStep
from orfeo.application.web import BrowserFocus, OpenLink
from orfeo.domain.agent import PlanEnd
from orfeo.domain.apps import App
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.config import Config
from orfeo.domain.intent import Handler
from orfeo.domain.slots import DynamicSlot, IntSlot, TextSlot
from tests.factories import make_intent
from tests.fakes import (
    FIREFOX,
    KITTY,
    FixedApps,
    FixedBrowser,
    FixedWindows,
    MemoryHistory,
    ScriptedHandler,
    ScriptedNotifier,
    ScriptedRunner,
    open_windows,
)
from tests.unit.application.test_execute import executor, heard
from tests.unit.application.test_execute_act import ACT, CONFIRM, PlanWatch, ScriptedPlanner

CHROME = App(desktop_id="google-chrome.desktop", name="Chrome")
"""The default browser here: not the one the plan opens."""
LINK = make_intent(
    "open_link",
    action=Handler("orfeo.web:link"),
    slots={
        "url": TextSlot(name="url", max_length=2000),
        "workspace": IntSlot(name="workspace", minimum=1, maximum=10),
    },
    templates={},
)
APP = {"app": DynamicSlot(name="app", source="apps")}
OPEN = make_intent("app_open", action=Handler("orfeo.apps:open"), slots=APP, templates={})
FOCUS = make_intent("window_focus_app", action=Handler("orfeo.apps:focus"), slots=APP, templates={})
REQUEST = "abre Firefox y abre el enlace https://hypr.land/"
URL = "https://hypr.land/"
WINDOWS = open_windows("google-chrome", "kitty", "firefox")
FOCUS_CHROME = ("hyprctl", "dispatch", 'hl.dsp.focus({ window = "address:0x1" })')
FOCUS_FIREFOX = ("hyprctl", "dispatch", 'hl.dsp.focus({ window = "address:0x3" })')


class NoDefaultBrowser:
    """For a plan that opened a browser: the default one is never asked for."""

    def browser(self) -> App | None:
        pytest.fail("unexpected look for the default browser")


def opens(app: App) -> PlanStep:
    return PlanStep(Match(OPEN, {"app": app.desktop_id}, "es", Layer.AGENT))


def link(url: str = URL) -> PlanStep:
    return PlanStep(Match(LINK, {"url": url}, "es", Layer.AGENT))


def planning(
    planner: ScriptedPlanner,
    runner: ScriptedRunner,
    *,
    default: FixedBrowser | NoDefaultBrowser,
    app: ScriptedHandler | None = None,
    notifier: ScriptedNotifier | None = None,
    apps: FixedApps | None = None,
    history: MemoryHistory | None = None,
) -> Executor:
    focus = BrowserFocus(default, FixedWindows(WINDOWS))
    opener = OpenLink(focus, apps or FixedApps(FIREFOX, KITTY, CHROME), Config)
    table = {REQUEST: heard(ACT), "confirmo": heard(CONFIRM)}
    built = executor(
        table,
        catalog=(LINK, OPEN, FOCUS),
        runner=runner,
        notifier=notifier or ScriptedNotifier(None),
        history=history,
        handlers={
            "orfeo.web:link": opener,
            "orfeo.apps:open": app or ScriptedHandler(),
            "orfeo.apps:focus": app or ScriptedHandler(),
        },
    )
    return replace(
        built,
        plan_handlers={"orfeo.web:link": opener},
        planner=planner,
        plans=PlanWatch(),
        confirms=True,
    )


def test_after_a_plan_opened_a_browser_the_link_opens_in_it_and_it_is_focused() -> None:
    runner = ScriptedRunner(None, None, None)
    planner = ScriptedPlanner(opens(FIREFOX), link(), PlanDone(""))
    run = planning(
        planner,
        runner,
        default=NoDefaultBrowser(),
        app=ScriptedHandler(("gtk-launch", "firefox.desktop")),
    )
    acted = run.run(REQUEST).execution
    assert isinstance(acted, Acted)
    assert acted.end is PlanEnd.DONE
    assert runner.calls == [
        ("gtk-launch", "firefox.desktop"),
        ("gtk-launch", "firefox.desktop", URL),
        FOCUS_FIREFOX,
    ]


def test_a_focused_browser_counts_as_one_the_plan_opened() -> None:
    runner = ScriptedRunner(None, None, None)
    focused = PlanStep(Match(FOCUS, {"app": "firefox.desktop"}, "es", Layer.AGENT))
    planner = ScriptedPlanner(focused, link(), PlanDone(""))
    run = planning(planner, runner, default=NoDefaultBrowser(), app=ScriptedHandler(FOCUS_FIREFOX))
    _ = run.run(REQUEST)
    assert runner.calls[1:] == [("gtk-launch", "firefox.desktop", URL), FOCUS_FIREFOX]


def test_a_held_link_names_the_browser_it_opens_in() -> None:
    """The live case: a link read in a lookup is held for "confirmo", and the question
    states the argv that will run."""
    runner, notifier = ScriptedRunner(None), ScriptedNotifier(None, None)
    held = PlanStep(Match(LINK, {"url": URL}, "es", Layer.AGENT), looked=("url",))
    planner = ScriptedPlanner(opens(FIREFOX), held)
    run = planning(
        planner,
        runner,
        default=NoDefaultBrowser(),
        app=ScriptedHandler(("gtk-launch", "firefox.desktop")),
        notifier=notifier,
    )
    acted = run.run(REQUEST).execution
    assert isinstance(acted, Acted)
    assert isinstance(acted.held, Asked)
    assert acted.held.steps == (("gtk-launch", "firefox.desktop", URL), FOCUS_FIREFOX)


def test_after_an_app_that_is_no_browser_the_link_goes_to_the_default_one() -> None:
    runner = ScriptedRunner(None, None, None)
    planner = ScriptedPlanner(opens(KITTY), link(), PlanDone(""))
    run = planning(
        planner,
        runner,
        default=FixedBrowser(CHROME),
        app=ScriptedHandler(("gtk-launch", "kitty.desktop")),
    )
    _ = run.run(REQUEST)
    assert runner.calls[1:] == [("xdg-open", URL), FOCUS_CHROME]


def test_a_link_as_a_plan_s_first_step_goes_to_the_default_browser() -> None:
    runner = ScriptedRunner(None, None)
    run = planning(ScriptedPlanner(link(), PlanDone("")), runner, default=FixedBrowser(CHROME))
    _ = run.run(REQUEST)
    assert runner.calls == [("xdg-open", URL), FOCUS_CHROME]


def test_a_link_that_is_not_http_is_refused_even_in_the_plan_s_browser() -> None:
    runner = ScriptedRunner(None)
    planner = ScriptedPlanner(opens(FIREFOX), link("file:///etc/passwd"), PlanDone(""))
    run = planning(
        planner,
        runner,
        default=NoDefaultBrowser(),
        app=ScriptedHandler(("gtk-launch", "firefox.desktop")),
    )
    acted = run.run(REQUEST).execution
    assert isinstance(acted, Acted)
    assert isinstance(acted.steps[1], Failed)
    assert runner.calls == [("gtk-launch", "firefox.desktop")]


# --- on a workspace, in a new window (D-135) ---------------------------------------------

FIREFOX_BIN = App(desktop_id="firefox.desktop", name="Firefox", program="/usr/lib/firefox/firefox")
ON_TWO = PlanStep(Match(LINK, {"url": URL, "workspace": 2}, "es", Layer.AGENT))
SWITCH_TO_TWO = ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 2 })")


def test_a_plan_s_link_on_a_workspace_opens_in_a_new_window_of_the_plan_s_browser() -> None:
    """The live case, "busca la web oficial de Hyprland y ábrela en el tres", once the
    link is found: switch, then a new window of the browser, which maps there."""
    runner = ScriptedRunner(None, None, None)
    planner = ScriptedPlanner(opens(FIREFOX_BIN), ON_TWO, PlanDone(""))
    run = planning(
        planner,
        runner,
        default=NoDefaultBrowser(),
        app=ScriptedHandler(("gtk-launch", "firefox.desktop")),
        apps=FixedApps(FIREFOX_BIN, KITTY, CHROME),
    )
    acted = run.run(REQUEST).execution
    assert isinstance(acted, Acted)
    assert acted.end is PlanEnd.DONE
    assert runner.calls[1:] == [SWITCH_TO_TWO, ("/usr/lib/firefox/firefox", "--new-window", URL)]


def test_a_link_that_could_not_go_to_the_workspace_tells_the_model_and_the_history() -> None:
    """Chrome here has no program its entry runs alone: the link opens as with no
    workspace, and the note reaches the plan's model and the step's history entry."""
    runner, history = ScriptedRunner(None, None), MemoryHistory()
    planner = ScriptedPlanner(ON_TWO, PlanDone(""))
    run = planning(planner, runner, default=FixedBrowser(CHROME), history=history)
    _ = run.run(REQUEST)
    assert runner.calls == [("xdg-open", URL), FOCUS_CHROME]
    note = "Chrome cannot open a new window on workspace 2, so the link opened in its open window"
    assert planner.courses[-1].seen[-1] == (f"ran open_link url={URL} workspace=2: ok, but {note}")
    step = next(entry for entry in history.entries if entry.intent_id == "open_link")
    assert step.detail is not None
    assert note in step.detail
