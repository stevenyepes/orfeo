import pytest

from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.config import DEFAULT_PROFILE, Patch, config_from
from orfeo.domain.errors import ConfigError
from orfeo.domain.intent import Command, Meta, MetaKind, Risk
from orfeo.domain.scenes import (
    DEFAULT_SCENES,
    MAX_STEPS,
    Scene,
    SceneStep,
    scene_matches,
    scene_phrases,
    scene_table,
)
from tests.factories import make_intent

DND = make_intent(
    "dnd_on", action=Command(("dms", "ipc", "call", "dnd", "on")), slots={}, templates={}
)
MOVE = make_intent()
LOCK = make_intent(
    "lock", risk=Risk.YELLOW, action=Command(("loginctl", "lock-session")), slots={}, templates={}
)
REBOOT = make_intent(
    "reboot", risk=Risk.RED, action=Command(("systemctl", "reboot")), slots={}, templates={}
)
HELP = make_intent("help", action=Meta(MetaKind.HELP), slots={}, templates={})
CATALOG = Catalog([DND, MOVE, LOCK, REBOOT, HELP])


def problems(error: pytest.ExceptionInfo[ConfigError]) -> list[str]:
    return list(error.value.problems)


def test_a_scene_reports_every_problem() -> None:
    with pytest.raises(ConfigError) as error:
        _ = Scene(
            name="Cine",
            steps=(*(SceneStep("dnd_on") for _ in range(MAX_STEPS + 1)), SceneStep("Bad")),
            phrases=("cine", " "),
        )
    assert problems(error) == [
        "'Cine' is not a scene name: lower-case letters, digits, '-' and '_', starting with"
        + " a letter",
        f"steps: at most {MAX_STEPS}, not {MAX_STEPS + 2}",
        "steps: 'Bad' is not an intent id",
        "phrases: a phrase must not be empty",
    ]


def test_a_scene_that_does_nothing_is_refused() -> None:
    with pytest.raises(ConfigError) as error:
        _ = Scene(name="idle")
    assert problems(error) == ["needs a profile, steps, or both"]


def test_a_scene_is_said_by_its_phrases_folded_or_else_by_its_name() -> None:
    assert Scene(name="cine", profile="default", phrases=(" Cine ", "MOVIE")).said == (
        "cine",
        "movie",
    )
    assert Scene(name="late_night", profile="default").said == ("late night",)


def test_the_built_in_scenes_keep_the_profile_in_force_when_the_config_lacks_theirs() -> None:
    table, found = scene_table({}, (DEFAULT_PROFILE,))
    assert found == []
    assert table["work"] == DEFAULT_SCENES["work"]
    assert table["gaming"].profile is None
    assert table["gaming"].steps == (SceneStep("dnd_on"),)
    with_gaming, _ = scene_table({}, (DEFAULT_PROFILE, "gaming"))
    assert with_gaming["gaming"].profile == "gaming"


def test_a_written_scene_replaces_a_built_in_one_and_adds_to_them() -> None:
    gaming = Scene(name="gaming", profile="default", phrases=("juego",))
    movie = Scene(name="movie", steps=(SceneStep("dnd_on"),), phrases=("cine", "movie"))
    table, found = scene_table({"gaming": gaming, "movie": movie}, (DEFAULT_PROFILE,))
    assert found == []
    assert table["gaming"] == gaming
    assert set(table) == {"work", "gaming", "focus", "movie"}
    assert scene_phrases(table)["cine"] == "movie"
    assert scene_phrases(table)["juego"] == "gaming"
    assert "game" not in scene_phrases(table)


def test_a_written_scene_must_name_a_profile_of_the_config_and_a_phrase_of_its_own() -> None:
    written = {
        "movie": Scene(name="movie", profile="cinema", phrases=("cine",)),
        "night": Scene(name="other", profile="default"),
        "cinema": Scene(name="cinema", profile="default", phrases=("cine",)),
    }
    _, found = scene_table(written, (DEFAULT_PROFILE, "gaming"))
    assert found == [
        "scenes.movie.profile: no profile 'cinema' (known: default, gaming)",
        "scenes.night: name does not match the table, 'other'",
        "scenes.cinema: 'cine' also says scene 'movie'",
    ]


def test_a_written_scene_takes_a_phrase_from_a_built_in_one() -> None:
    """`[scenes.trabajo]` says "trabajo", which the built-in `work` says too."""
    trabajo = Scene(name="trabajo", profile=DEFAULT_PROFILE)
    table, found = scene_table({"trabajo": trabajo}, (DEFAULT_PROFILE,))
    assert found == []
    assert scene_phrases(table)["trabajo"] == "trabajo"
    assert scene_phrases(table)["work"] == "work"


def test_a_config_reports_its_scene_problems_with_the_others() -> None:
    with pytest.raises(ConfigError) as error:
        _ = config_from(
            Patch(),
            {},
            scenes={"movie": Scene(name="movie", profile="cinema")},
        )
    assert problems(error) == ["scenes.movie.profile: no profile 'cinema' (known: default)"]


def test_a_scene_resolves_its_steps_against_the_catalog() -> None:
    scene = Scene(name="desk", steps=(SceneStep("dnd_on"), SceneStep("window_move_ws", {"ws": 3})))
    assert scene_matches(scene, CATALOG, "es") == (
        Match(DND, {}, "es"),
        Match(MOVE, {"ws": 3}, "es"),
    )


def test_a_yellow_step_runs_with_its_own_risk() -> None:
    scene = Scene(name="away", steps=(SceneStep("lock"),))
    assert scene_matches(scene, CATALOG, "en") == (Match(LOCK, {}, "en"),)


def test_every_step_a_scene_cannot_run_is_reported() -> None:
    scene = Scene(
        name="bad",
        steps=(
            SceneStep("dnd_off"),
            SceneStep("help"),
            SceneStep("reboot"),
            SceneStep("window_move_ws"),
            SceneStep("window_move_ws", {"ws": 99}),
            SceneStep("dnd_on", {"mode": "x"}),
        ),
    )
    assert scene_matches(scene, CATALOG, "es") == [
        "dnd_off: no intent 'dnd_off' in the catalog",
        "help: a scene runs no meta intent",
        "reboot: a scene runs no red intent; it needs a confirmation",
        "window_move_ws: ws: no value for a slot the command needs",
        "window_move_ws(ws=99): ws: 99 is outside [1, 10]",
        "dnd_on(mode=x): dnd_on has no slot mode",
    ]
