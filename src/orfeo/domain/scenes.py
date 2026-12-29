"""Scenes (v0.3, D-112): one phrase that switches the profile and runs a few intents,
"modo juego" / "gaming mode". A scene is data in `config.toml`, `[scenes.<name>]`, over
three built in: `work`, `gaming` and `focus`."""

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace

from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.errors import ConfigError, SlotValueError
from orfeo.domain.execution import plan
from orfeo.domain.intent import Meta, Risk
from orfeo.domain.slots import SlotValue

MAX_STEPS = 8
"""More than a handful of intents is a script, not a scene."""
_NAME = re.compile(r"[a-z][a-z0-9_-]*")
_INTENT_ID = re.compile(r"[a-z][a-z0-9]*(_[a-z0-9]+)*")


@dataclass(frozen=True, slots=True)
class SceneStep:
    """One intent a scene runs, by id, with the slot values it would have been said with."""

    intent: str
    slots: Mapping[str, SlotValue] = field(default_factory=dict[str, SlotValue])

    def __str__(self) -> str:
        if not self.slots:
            return self.intent
        values = ", ".join(f"{name}={value}" for name, value in sorted(self.slots.items()))
        return f"{self.intent}({values})"


@dataclass(frozen=True, slots=True, kw_only=True)
class Scene:
    """`[scenes.<name>]`: the profile to switch to (None keeps the one in force), then
    the intents to run, in order. `phrases` are how it is said after "modo" / before
    "mode"; none says its name."""

    name: str
    profile: str | None = None
    steps: tuple[SceneStep, ...] = ()
    phrases: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        problems: list[str] = []
        if not _NAME.fullmatch(self.name):
            problems.append(
                f"{self.name!r} is not a scene name: lower-case letters, digits, '-' and"
                + " '_', starting with a letter"
            )
        if self.profile is None and not self.steps:
            problems.append("needs a profile, steps, or both")
        if len(self.steps) > MAX_STEPS:
            problems.append(f"steps: at most {MAX_STEPS}, not {len(self.steps)}")
        problems.extend(
            f"steps: {step.intent!r} is not an intent id"
            for step in self.steps
            if not _INTENT_ID.fullmatch(step.intent)
        )
        if not all(phrase.strip() for phrase in self.phrases):
            problems.append("phrases: a phrase must not be empty")
        if problems:
            raise ConfigError(problems)
        object.__setattr__(
            self, "phrases", tuple(phrase.strip().casefold() for phrase in self.phrases)
        )

    @property
    def said(self) -> tuple[str, ...]:
        """How the scene is said: its phrases, else its name with spaces for '-' and '_'."""
        return self.phrases or (self.name.replace("_", " ").replace("-", " "),)


DEFAULT_SCENES: Mapping[str, Scene] = {
    "work": Scene(
        name="work",
        profile="default",
        steps=(SceneStep("dnd_off"),),
        phrases=("trabajo", "work"),
    ),
    "gaming": Scene(
        name="gaming",
        profile="gaming",
        steps=(SceneStep("dnd_on"),),
        phrases=("juego", "gaming", "game"),
    ),
    "focus": Scene(
        name="focus",
        steps=(SceneStep("dnd_on"),),
        phrases=("concentración", "enfoque", "focus"),
    ),
}
"""Used unless `[scenes.<name>]` replaces one. A built-in scene whose profile the config
lacks (no `[profiles.gaming]`) keeps the profile in force and runs only its steps."""


def scene_table(
    written: Mapping[str, Scene], profiles: Collection[str]
) -> tuple[dict[str, Scene], list[str]]:
    """The scenes in force, built-in ones under the written ones, and what is wrong with
    the written ones: a profile the config lacks, a phrase two of them share. A written
    scene takes a phrase from a built-in one (`[scenes.trabajo]` from `work`): the
    built-in ones come first, so `scene_phrases` gives the phrase to the written one."""
    problems: list[str] = []
    table: dict[str, Scene] = {}
    for name, built_in in DEFAULT_SCENES.items():
        if name in written:
            continue
        missing = built_in.profile is not None and built_in.profile not in profiles
        table[name] = replace(built_in, profile=None) if missing else built_in
    said: dict[str, str] = {}
    for key, scene in written.items():
        if key != scene.name:
            problems.append(f"scenes.{key}: name does not match the table, {scene.name!r}")
        if scene.profile is not None and scene.profile not in profiles:
            known = ", ".join(profiles)
            problems.append(f"scenes.{key}.profile: no profile {scene.profile!r} (known: {known})")
        for phrase in scene.said:
            if phrase in said:
                problems.append(f"scenes.{key}: {phrase!r} also says scene {said[phrase]!r}")
            said.setdefault(phrase, key)
        table[key] = scene
    return table, problems


def scene_phrases(scenes: Mapping[str, Scene]) -> dict[str, str]:
    """How each scene is said, mapped to its name: the values of the `scene` slot."""
    return {phrase: name for name, scene in scenes.items() for phrase in scene.said}


def scene_matches(scene: Scene, catalog: Catalog, language: str) -> tuple[Match, ...] | list[str]:
    """The matches a scene's steps run, or every reason it cannot run: an intent not in
    the catalog, a meta one (a scene does not switch profiles or start scenes but by its
    own `profile`), a red one (nobody said "confirmo" for it), or slot values its
    intent does not take."""
    matches: list[Match] = []
    problems: list[str] = []
    for step in scene.steps:
        if step.intent not in catalog:
            problems.append(f"{step}: no intent {step.intent!r} in the catalog")
            continue
        intent = catalog.get(step.intent)
        if unknown := sorted(step.slots.keys() - intent.slots.keys()):
            problems.append(f"{step}: {step.intent} has no slot {', '.join(unknown)}")
            continue
        if isinstance(intent.action, Meta):
            problems.append(f"{step}: a scene runs no meta intent")
            continue
        if intent.risk is Risk.RED:
            problems.append(f"{step}: a scene runs no red intent; it needs a confirmation")
            continue
        try:
            found = Match(intent, intent.bind(step.slots), language)
            _ = plan(found)  # renders the argv: a slot it needs and was not given
        except SlotValueError as error:
            problems.append(f"{step}: {error}")
            continue
        matches.append(found)
    return problems or tuple(matches)
