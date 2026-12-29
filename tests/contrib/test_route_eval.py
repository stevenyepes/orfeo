"""The router's hand-labelled phrases (D-228): the shipped file names real intents, a
broken one reports every problem, and noise that became a command is counted apart."""

from pathlib import Path

import yaml

import route_eval
from orfeo.entrypoints.bootstrap import build_assembly, build_builtins
from route_eval import Heard, Phrase

CASES = Path(__file__).parents[2] / "evals" / "routing" / "core.yaml"
NOISE = Phrase("held_out", "noise", "Is.", frozenset({"none"}))
LOUDER = Phrase("tuned", "wish", "it's too quiet", frozenset({"volume_step"}))


def entry(**changed: object) -> dict[str, object]:
    return {"set": "tuned", "kind": "wish", "say": "más luz", "want": ["play"], **changed}


def test_every_intent_the_shipped_phrases_want_is_in_the_shipped_catalog() -> None:
    document: object = yaml.safe_load(CASES.read_text(encoding="utf-8"))  # pyright: ignore[reportAny]
    plugins = {"mail_unread", "weather_forecast", "weather_rain"}
    known = {intent.id for intent in build_assembly((), build_builtins()).catalog} | plugins
    found = route_eval.phrases(document, known)
    assert [problem for problem in found if isinstance(problem, str)] == []
    said = [phrase.say for phrase in found if isinstance(phrase, Phrase)]
    assert len(said) == len(set(said)) == 82


def test_a_broken_file_reports_every_problem() -> None:
    document = {
        "cases": [
            entry(set="other"),
            entry(want=["nope"]),
            entry(want=[]),
            entry(say=3),
            entry(want=["none"]),
        ]
    }
    assert route_eval.phrases(document, ["play"]) == [
        "case 1: set 'other' is not one of tuned, held_out",
        "case 2: no intent 'nope'",
        "case 3: needs a list of intents in want",
        "case 4: needs set, kind and say",
    ]
    assert route_eval.phrases({}, ["play"]) == ["no `cases` list"]


def test_noise_that_became_a_command_is_counted_apart_from_a_miss() -> None:
    heard = [Heard(LOUDER, "none"), Heard(LOUDER, "volume_step"), Heard(NOISE, "play")]
    assert route_eval.report(heard) == [
        "  wish      1/2",
        "tuned: 1/2, noise acted on: 0",
        "  noise     0/1",
        "held_out: 0/1, noise acted on: 1",
    ]
