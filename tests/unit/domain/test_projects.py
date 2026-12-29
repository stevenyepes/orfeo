import pytest

from orfeo.domain.errors import ConfigError
from orfeo.domain.projects import TERMINAL, WINDOW_CLASS, Project, SessionSettings

DEMETEO = Project(name="demeteo", path="/home/u/demeteo", say=(" Dimitrio ", "demeteo"))
ORFEO = Project(name="orfeo", path="/home/u/orfeo")


def test_a_project_is_said_by_its_name_then_its_phrases_once_each() -> None:
    assert DEMETEO.said == ("demeteo", "dimitrio")
    assert ORFEO.said == ("orfeo",)
    assert Project(name="my_app-2", path="/a").said == ("my app 2",)


def test_a_project_reports_every_problem() -> None:
    with pytest.raises(ConfigError) as raised:
        _ = Project(name="Demeteo", path="~/demeteo", say=("ok", " "))
    assert raised.value.problems == (
        "'Demeteo' is not a project name: lower-case letters, digits, '-' and '_',"
        + " starting with a letter",
        "path: '~/demeteo' is not absolute",
        "say: a phrase must not be empty",
    )


def test_session_settings_map_each_phrase_and_name_to_the_project() -> None:
    session = SessionSettings("/home/u", (DEMETEO, ORFEO))
    assert session.phrases() == {"demeteo": "demeteo", "dimitrio": "demeteo", "orfeo": "orfeo"}
    assert session.paths == {"demeteo": "/home/u/demeteo", "orfeo": "/home/u/orfeo"}


def test_without_a_directory_a_session_starts_in_the_home() -> None:
    assert SessionSettings().directory is None
    assert SessionSettings().phrases() == {}


def test_session_settings_report_every_problem() -> None:
    other = Project(name="orfeo", path="/elsewhere")
    taken = Project(name="dimitri", path="/d", say=("dimitrio", "orfeo"))
    with pytest.raises(ConfigError) as raised:
        _ = SessionSettings("relative", (DEMETEO, ORFEO, other, taken))
    assert raised.value.problems == (
        "directory: 'relative' is not absolute",
        "projects.orfeo: named twice",
        "projects.dimitri: 'dimitrio' also says project 'demeteo'",
        "projects.dimitri: 'orfeo' also says project 'orfeo'",
    )


def test_the_session_window_is_kitty_by_default_and_never_shown_unasked() -> None:
    session = SessionSettings()
    assert session.terminal == TERMINAL
    assert session.terminal[0] == "kitty"
    assert session.terminal[3:5] == ("--class", WINDOW_CLASS)
    assert session.window_class == WINDOW_CLASS
    assert session.show_window is False


def test_session_window_settings_report_every_problem() -> None:
    with pytest.raises(ConfigError) as raised:
        _ = SessionSettings(terminal=("bin/kitty", "-e"), window_class=" orfeo")
    assert raised.value.problems == (
        "terminal: 'bin/kitty' is neither a program name nor absolute",
        "window_class: ' orfeo' is not a window class",
    )
    with pytest.raises(ConfigError) as raised:
        _ = SessionSettings(terminal=(), window_class="")
    assert raised.value.problems == (
        "terminal: '' is neither a program name nor absolute",
        "window_class: '' is not a window class",
    )


def test_a_project_is_shown_with_its_icon_else_the_pet_its_name_picks() -> None:
    owl = Project(name="demeteo", path="/d", icon="🦉")
    assert (owl.pet, ORFEO.pet) == ("🦉", "🐙")
    assert SessionSettings("/home/u", (owl, ORFEO)).pets == {"demeteo": "🦉", "orfeo": "🐙"}


@pytest.mark.parametrize("icon", ["", "a cat", "x" * 17])
def test_an_icon_is_one_emoji_not_a_phrase(icon: str) -> None:
    with pytest.raises(ConfigError) as raised:
        _ = Project(name="demeteo", path="/d", icon=icon)
    assert raised.value.problems == (f"icon: {icon!r} is not an emoji",)
