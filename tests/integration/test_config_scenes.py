"""`[scenes.<name>]` in config.toml (D-112)."""

from pathlib import Path

from orfeo.adapters.config.toml_files import TomlConfig
from orfeo.domain.config import Config, resolve
from orfeo.domain.scenes import Scene, SceneStep
from tests.integration.test_config_toml import problems, write

SCENES = """
[profiles.gaming]
earcons = false

[scenes.movie]
profile = "gaming"
phrases = ["cine", "Movie"]
steps = ["dnd_on", { intent = "workspace_go", slots = { ws = 3 } }]

[scenes.focus]
steps = ["dnd_on"]
"""


def test_scenes_are_read_over_the_builtin_ones_and_shared_by_every_profile(
    tmp_path: Path,
) -> None:
    loaded = TomlConfig(write(tmp_path / "config.toml", SCENES)).load()
    assert isinstance(loaded, Config)
    movie = Scene(
        name="movie",
        profile="gaming",
        steps=(SceneStep("dnd_on"), SceneStep("workspace_go", {"ws": 3})),
        phrases=("cine", "movie"),
    )
    focus = Scene(name="focus", steps=(SceneStep("dnd_on"),))
    assert loaded.scenes == {"movie": movie, "focus": focus}
    table = loaded.scene_table
    assert table["movie"] == movie
    assert table["gaming"].profile == "gaming"
    assert table["focus"].said == ("focus",)
    assert resolve(loaded, "gaming").scenes == table


def test_every_scene_problem_is_reported_with_the_rest(tmp_path: Path) -> None:
    path = write(
        tmp_path / "config.toml",
        '[audio.outputs]\n" " = "x"\n'
        + '[scenes.movie]\nprofile = "cinema"\n'
        + '[scenes.Night]\nsteps = ["Lock"]\n'
        + "[scenes.idle]\n",
    )
    assert problems(TomlConfig(path).load()) == [
        "scenes.Night: 'Night' is not a scene name: lower-case letters, digits, '-' and '_',"
        + " starting with a letter",
        "scenes.Night: steps: 'Lock' is not an intent id",
        "scenes.idle: needs a profile, steps, or both",
        "scenes.movie.profile: no profile 'cinema' (known: default)",
        "audio.outputs: an output's spoken name must not be empty",
    ]


def test_a_scene_step_is_an_id_or_a_table_of_intent_and_slots(tmp_path: Path) -> None:
    path = write(
        tmp_path / "config.toml",
        '[scenes.movie]\nsteps = [{ intent = "workspace_go", slots = { ws = true } }, 3]\n',
    )
    found = problems(TomlConfig(path).load())
    assert any(p.startswith("scenes.movie.steps.0") for p in found), found
    assert any(p.startswith("scenes.movie.steps.1") for p in found), found


def test_a_profile_cannot_set_scenes(tmp_path: Path) -> None:
    path = write(tmp_path / "config.toml", '[profiles.gaming.scenes.movie]\nprofile = "x"\n')
    assert problems(TomlConfig(path).load()) == [
        "profiles.gaming.scenes: Extra inputs are not permitted"
    ]
