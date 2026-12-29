"""A link that opens in a window of its own leaves that window in focus, not the one the
browser used last (D-256); one that opens as a tab focuses that window, as D-088 has it."""

from dataclasses import replace

import pytest

from orfeo.application.desktop import NEW_WINDOW_SECONDS, NewWindows
from orfeo.application.execute import Acted, Asked, Executor, Ran
from orfeo.application.ports import Failure, IntentHandler, PlanDone, PlanStep
from orfeo.application.web import BrowserFocus, BrowserSearch, OpenLink, OpenSite
from orfeo.domain.agent import PlanEnd
from orfeo.domain.catalog import Layer, Match
from orfeo.domain.config import Config
from orfeo.domain.intent import Handler
from orfeo.domain.slots import TextSlot
from orfeo.domain.web import Web
from tests.factories import make_intent
from tests.fakes import (
    FIREFOX,
    FixedApps,
    FixedBrowser,
    FixedWindows,
    ScriptedNotifier,
    ScriptedRunner,
    Time,
    TurningWindows,
    open_windows,
)
from tests.unit.application.test_execute import executor, heard
from tests.unit.application.test_execute_act import ACT, CONFIRM, PlanWatch, ScriptedPlanner

URL = "https://www.netflix.com/"
CONFIG = Config(web=Web("https://example.org/?q={q}", {"netflix": URL}))


def web_intent(handler: str, slot: str) -> Match:
    intent = make_intent(
        handler.replace(":", "_").replace(".", "_"),
        action=Handler(handler),
        slots={slot: TextSlot(name=slot, max_length=2000)},
        templates={},
    )
    return heard(intent, **{slot: URL if slot == "url" else "netflix"})


SITE = web_intent("orfeo.web:open", "name")
LINK = web_intent("orfeo.web:link", "url")
SEARCH = web_intent("orfeo.web:search", "query")
OPENED = {
    "site": (SITE, ("xdg-open", URL)),
    "link": (LINK, ("xdg-open", URL)),
    "search": (SEARCH, ("xdg-open", "https://example.org/?q=netflix")),
}

BEFORE = open_windows("kitty", "firefox")
"""kitty is focused; Firefox's window, 0x2, is on some other workspace."""
_, _, NEW = open_windows("kitty", "firefox", "firefox")
AFTER = [NEW, *BEFORE]


def focus(address: str) -> tuple[str, ...]:
    return ("hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{address}" }})')


def running(
    match: Match, runner: ScriptedRunner, windows: TurningWindows, time: Time | None = None
) -> Executor:
    time = time or Time()
    seen = BrowserFocus(FixedBrowser(FIREFOX), FixedWindows(BEFORE))
    handlers: dict[str, IntentHandler] = {
        "orfeo.web:open": OpenSite(lambda: CONFIG, seen),
        "orfeo.web:link": OpenLink(seen, FixedApps(FIREFOX), lambda: CONFIG),
        "orfeo.web:search": BrowserSearch(lambda: CONFIG, seen),
    }
    built = executor({"x": match}, runner=runner, handlers=handlers)
    return replace(built, new_windows=NewWindows(windows, time.sleep, time.read))


@pytest.mark.parametrize("which", OPENED)
def test_a_page_that_opens_in_a_new_window_is_the_one_focused(which: str) -> None:
    """Seen live: Zen opened the link in a window of its own, then the focus went to the
    window it had used before, on another workspace."""
    match, opening = OPENED[which]
    runner = ScriptedRunner(None, None)
    windows = TurningWindows(BEFORE, BEFORE, AFTER)
    done = running(match, runner, windows).run("x").execution
    assert runner.calls == [opening, focus("0x3")]
    assert isinstance(done, Ran)
    assert (done.before, done.argv) == ((opening,), focus("0x3"))


@pytest.mark.parametrize("which", OPENED)
def test_a_page_that_opens_as_a_tab_focuses_the_window_used_last(which: str) -> None:
    match, opening = OPENED[which]
    runner, time = ScriptedRunner(None, None), Time()
    _ = running(match, runner, TurningWindows(BEFORE), time).run("x")
    assert runner.calls == [opening, focus("0x2")]
    assert NEW_WINDOW_SECONDS <= time.now < NEW_WINDOW_SECONDS + 0.2


def test_a_new_window_of_another_app_is_not_the_page() -> None:
    runner = ScriptedRunner(None, None)
    other = open_windows("x", "x", "nautilus")[2]
    _ = running(SITE, runner, TurningWindows(BEFORE, [other, *BEFORE])).run("x")
    assert runner.calls[1] == focus("0x2")


@pytest.mark.parametrize(
    "windows",
    [
        TurningWindows(Failure("hyprctl: gone")),
        TurningWindows(BEFORE, Failure("hyprctl: gone")),
    ],
)
def test_windows_that_cannot_be_listed_leave_the_window_used_last(windows: TurningWindows) -> None:
    runner, time = ScriptedRunner(None, None), Time()
    _ = running(SITE, runner, windows, time).run("x")
    assert runner.calls[1] == focus("0x2")
    assert time.now < NEW_WINDOW_SECONDS


def test_a_link_that_did_not_open_waits_for_no_window() -> None:
    runner, time = ScriptedRunner(Failure("xdg-open: exit status 3")), Time()
    windows = TurningWindows(BEFORE)
    _ = running(SITE, runner, windows, time).run("x")
    assert (len(runner.calls), windows.calls, time.now) == (1, 1, 0.0)


def test_a_held_link_focuses_the_window_it_opened_once_confirmed() -> None:
    """The windows are listed as it runs, not as it is held: one the user opened while
    the question waited is not the page's."""
    runner = ScriptedRunner(None, None)
    meanwhile = open_windows("x", "x", "x", "firefox")[3]
    waited = [meanwhile, *BEFORE]
    windows = TurningWindows(waited, waited, [NEW, *waited])
    link = replace(LINK, layer=Layer.AGENT)
    run = replace(
        running(heard(ACT), runner, windows),
        planner=ScriptedPlanner(PlanStep(link, looked=("url",)), PlanDone("")),
        plans=PlanWatch(),
        confirms=True,
        notifier=ScriptedNotifier(None, None),
    )
    asked = run.run("x")
    assert isinstance(asked.execution, Acted)
    assert isinstance(asked.execution.held, Asked)
    assert runner.calls == []
    confirmed = replace(run, matcher=executor({"confirmo": heard(CONFIRM)}).matcher)
    done = confirmed.run("confirmo", asked.session).execution
    assert isinstance(done, Acted)
    assert done.end is PlanEnd.DONE
    assert runner.calls == [("xdg-open", URL), focus("0x3")]
