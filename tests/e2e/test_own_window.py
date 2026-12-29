"""Orfeo's own window by voice (D-256): `press_control` finds a section of its sidebar by
the name it shows, in the app's language, and opens it."""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.e2e.conftest import Rig, screen_rigged
from tests.e2e.fakes import FakeOllama
from tests.e2e.screen import SHELL, START_SECONDS, Screen, missing

pytestmark = pytest.mark.filterwarnings(
    "ignore:'asyncio.get_event_loop_policy' is deprecated:DeprecationWarning"
)


@pytest.fixture
def own_window(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Screen]:
    if (why := missing()) is not None:
        pytest.skip(why)
    locale: object = request.param  # pyright: ignore[reportAny]
    assert isinstance(locale, str)
    rig = Screen(tmp_path / "screen", SHELL, locale)
    rig.start()
    yield rig
    rig.stop()


@pytest.fixture
def own_rig(
    tmp_path: Path, private_runtime: Path, ollama: FakeOllama, own_window: Screen
) -> Iterator[Rig]:
    yield from screen_rigged(tmp_path, private_runtime, ollama, own_window)


def shows(screen: Screen, section: str) -> bool:
    """Whether `section`'s page is the one shown: its page is a group of that name."""
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline:
        if (section, "grouping") in {(one["name"], one["role"]) for one in screen.controls()}:
            return True
        time.sleep(0.1)
    return False


@pytest.mark.parametrize(
    ("own_window", "line", "section"),
    [
        ("es_ES.UTF-8", "pulsa Modelos", "Modelos"),
        ("es_ES.UTF-8", "haz clic en Bandeja", "Bandeja"),
        ("en_US.UTF-8", "Click Models", "Models"),
        ("en_US.UTF-8", "Click Plugins", "Plugins"),
    ],
    indirect=["own_window"],
)
def test_a_section_of_the_sidebar_is_opened_by_its_name(
    own_rig: Rig, own_window: Screen, line: str, section: str
) -> None:
    app = own_rig.app
    _ = app.ask({"cmd": "transcript", "text": line, "typed": True})
    assert shows(own_window, section), app.observer.events
