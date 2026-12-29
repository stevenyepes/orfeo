from orfeo.application.apps import FocusApp, KillApp, OpenApp, OpenAppOn
from orfeo.application.ports import Failure, Steps
from orfeo.domain.apps import Window
from orfeo.domain.catalog import Match
from orfeo.domain.intent import Handler
from orfeo.domain.slots import SlotValue
from tests.factories import make_intent
from tests.fakes import FIREFOX, FixedApps, FixedWindows, NoWindows, open_windows

APPS = FixedApps(FIREFOX)
INTENT = make_intent("app_open", action=Handler("orfeo.apps:open"), slots={}, templates={})
LAUNCH = ("gtk-launch", "firefox.desktop")
FOCUS = ("hyprctl", "dispatch", 'hl.dsp.focus({ window = "address:0x2" })')


def match(**slots: SlotValue) -> Match:
    return Match(INTENT, slots, "es")


def test_open_focuses_a_running_app() -> None:
    windows = FixedWindows(open_windows("kitty", "firefox"))
    assert OpenApp(APPS, windows).resolve(match(app="firefox.desktop")) == FOCUS
    assert windows.calls == 1


def test_open_launches_an_app_without_a_window() -> None:
    windows = FixedWindows(open_windows("kitty"))
    assert OpenApp(APPS, windows).resolve(match(app="firefox.desktop")) == LAUNCH


def test_open_new_window_launches_without_listing_windows() -> None:
    resolved = OpenApp(APPS, NoWindows()).resolve(match(app="firefox.desktop", new="new"))
    assert resolved == LAUNCH


def test_open_reports_an_unlistable_window_set() -> None:
    failure = Failure("hyprctl: program not found")
    assert OpenApp(APPS, FixedWindows(failure)).resolve(match(app="firefox.desktop")) == failure


def test_focus_focuses_a_running_app() -> None:
    windows = FixedWindows(open_windows("kitty", "Firefox"))
    assert FocusApp(APPS, windows).resolve(match(app="firefox.desktop")) == FOCUS


def test_focus_fails_instead_of_launching() -> None:
    windows = FixedWindows(open_windows("kitty"))
    resolved = FocusApp(APPS, windows).resolve(match(app="firefox.desktop"))
    assert resolved == Failure("Firefox is not running")


def test_focus_reports_an_unlistable_window_set() -> None:
    failure = Failure("hyprctl: exit status 1")
    assert FocusApp(APPS, FixedWindows(failure)).resolve(match(app="firefox.desktop")) == failure


def test_missing_or_unknown_app_fails_before_listing_windows() -> None:
    apps = FixedApps(FIREFOX, phrases={})
    assert OpenApp(apps, NoWindows()).resolve(match()) == Failure("app_open: no app slot")
    assert FocusApp(FixedApps(), NoWindows()).resolve(match(app="firefox.desktop")) == Failure(
        "firefox.desktop: no such app"
    )


ON = make_intent("app_open_on", action=Handler("orfeo.apps:open_on"), slots={}, templates={})
SWITCH = ("hyprctl", "dispatch", "hl.dsp.focus({ workspace = 3 })")


def on(**slots: SlotValue) -> Match:
    return Match(ON, slots, "es")


def test_open_on_switches_to_the_workspace_then_launches() -> None:
    windows = FixedWindows(open_windows("kitty"))
    resolved = OpenAppOn(APPS, windows).resolve(on(app="firefox.desktop", ws=3))
    assert resolved == Steps((SWITCH, LAUNCH))


def test_open_on_focuses_a_running_app_where_it_is() -> None:
    windows = FixedWindows(open_windows("kitty", "firefox"))
    resolved = OpenAppOn(APPS, windows).resolve(on(app="firefox.desktop", ws=3))
    assert resolved == Steps((FOCUS,))


def test_open_on_a_new_window_launches_without_listing_windows() -> None:
    resolved = OpenAppOn(APPS, NoWindows()).resolve(on(app="firefox.desktop", ws=3, new="new"))
    assert resolved == Steps((SWITCH, LAUNCH))


def test_open_on_reports_what_it_cannot_resolve() -> None:
    failure = Failure("hyprctl: program not found")
    assert OpenAppOn(APPS, FixedWindows(failure)).resolve(on(app="firefox.desktop", ws=3)) == (
        failure
    )
    assert OpenAppOn(APPS, NoWindows()).resolve(on(app="firefox.desktop")) == Failure(
        "app_open_on: no ws slot"
    )
    assert OpenAppOn(APPS, NoWindows()).resolve(on(app="firefox.desktop", ws=0, new="new")) == (
        Failure("0 is not a workspace number")
    )
    assert OpenAppOn(FixedApps(), NoWindows()).resolve(on(app="firefox.desktop", ws=3)) == (
        Failure("firefox.desktop: no such app")
    )


KILL = make_intent("app_kill", action=Handler("orfeo.apps:kill"), slots={}, templates={})


def killing(language: str = "es", **slots: SlotValue) -> Match:
    return Match(KILL, slots, language)


def test_kill_steps_kill_each_process_of_the_app_and_say_so() -> None:
    windows = FixedWindows(
        [
            Window(window_class="kitty", address="0x1", pid=10),
            Window(window_class="firefox", address="0x2", pid=20),
            Window(window_class="firefox", address="0x3", pid=20),
        ]
    )
    resolved = KillApp(APPS, windows).resolve(killing("en", app="firefox.desktop"))
    assert resolved == Steps(
        (("hyprctl", "dispatch", 'hl.dsp.window.kill({ window = "address:0x2" })'),),
        "Firefox: kills 1 process (pid 20) with 2 windows, without waiting: unsaved work is lost",
    )


def test_kill_of_an_app_that_is_not_running_fails() -> None:
    windows = FixedWindows(open_windows("kitty"))
    resolved = KillApp(APPS, windows).resolve(killing(app="firefox.desktop"))
    assert resolved == Failure("Firefox is not running")


def test_kill_of_windows_whose_process_is_unknown_fails() -> None:
    windows = FixedWindows(open_windows("firefox"))
    resolved = KillApp(APPS, windows).resolve(killing(app="firefox.desktop"))
    assert resolved == Failure("no window of Firefox names its process")


def test_kill_reports_an_unlistable_window_set_or_an_unknown_app() -> None:
    failure = Failure("hyprctl: exit status 1")
    assert KillApp(APPS, FixedWindows(failure)).resolve(killing(app="firefox.desktop")) == failure
    assert KillApp(FixedApps(), NoWindows()).resolve(killing(app="firefox.desktop")) == Failure(
        "firefox.desktop: no such app"
    )
