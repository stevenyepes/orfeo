"""The router measured against hand-labelled phrases, nothing run.

Each phrase goes through the templates and then the slot LLM the config in force names,
as `orfeo match` sends it, and every answer outside its `want` is printed. `acted` counts
noise that became a command: the mistake that costs the most.

    uv run python contrib/dev/route_eval.py evals/routing/core.yaml [--repeat N]
"""

import argparse
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from orfeo.application.config import ConfigLoadError, load_settings
from orfeo.application.dataset import predicted
from orfeo.domain.dataset import NONE
from orfeo.entrypoints.bootstrap import (
    build_assembly,
    build_builtins,
    build_config_source,
    build_matcher,
    build_slot_models,
    build_state_store,
)

SETS = ("tuned", "held_out")


@dataclass(frozen=True, slots=True)
class Phrase:
    group: str
    kind: str
    say: str
    want: frozenset[str]


@dataclass(frozen=True, slots=True)
class Heard:
    phrase: Phrase
    got: str

    @property
    def right(self) -> bool:
        return self.got in self.phrase.want

    @property
    def acted(self) -> bool:
        return self.phrase.want == frozenset({NONE}) and self.got != NONE


def phrases(document: object, known: Iterable[str]) -> list[Phrase] | list[str]:
    """The phrases of a cases file, or every problem with them."""
    entries = _field(document, "cases")
    if not isinstance(entries, list) or not entries:
        return ["no `cases` list"]
    ids = {*known, NONE}
    found: list[Phrase] = []
    problems: list[str] = []
    for n, entry in enumerate(cast("list[object]", entries), 1):
        group, kind, say = (_field(entry, key) for key in ("set", "kind", "say"))
        want = _field(entry, "want")
        wanted = cast("list[object]", want) if isinstance(want, list) else []
        names = [name for name in wanted if isinstance(name, str)]
        if not (isinstance(group, str) and isinstance(kind, str) and isinstance(say, str)):
            problems.append(f"case {n}: needs set, kind and say")
            continue
        if group not in SETS:
            problems.append(f"case {n}: set {group!r} is not one of {', '.join(SETS)}")
        if not names or len(names) != len(wanted):
            problems.append(f"case {n}: needs a list of intents in want")
        problems.extend(f"case {n}: no intent {name!r}" for name in names if name not in ids)
        found.append(Phrase(group, kind, say, frozenset(names)))
    return problems or found


def _field(table: object, key: str) -> object:
    """`table[key]` when `table` is a mapping, else None: YAML reads untyped."""
    return cast("dict[str, object]", table).get(key) if isinstance(table, dict) else None


def report(heard: Sequence[Heard]) -> list[str]:
    """Per set and kind, how many were right; then per set, with the noise acted on."""
    lines: list[str] = []
    for group in SETS:
        of_group = [h for h in heard if h.phrase.group == group]
        if not of_group:
            continue
        for kind in dict.fromkeys(h.phrase.kind for h in of_group):
            of_kind = [h for h in of_group if h.phrase.kind == kind]
            lines.append(f"  {kind:<9} {sum(h.right for h in of_kind)}/{len(of_kind)}")
        right, acted = sum(h.right for h in of_group), sum(h.acted for h in of_group)
        lines.append(f"{group}: {right}/{len(of_group)}, noise acted on: {acted}")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="The router against hand-labelled phrases.")
    _ = parser.add_argument("cases", type=Path)
    _ = parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    path: Path = args.cases  # pyright: ignore[reportAny]
    repeat: int = args.repeat  # pyright: ignore[reportAny]
    builtins = build_builtins()
    catalog = build_assembly((), builtins).catalog
    loaded: object = yaml.safe_load(path.read_text(encoding="utf-8"))  # pyright: ignore[reportAny]
    found = phrases(loaded, (intent.id for intent in catalog))
    try:
        effective = load_settings(build_config_source(), build_state_store())
    except ConfigLoadError as error:
        raise SystemExit("\n".join(str(problem) for problem in error.problems)) from error
    slot = build_slot_models(lambda: effective)
    if slot.current() is None:
        raise SystemExit("the slot LLM is off: nothing to measure")
    matcher = build_matcher(catalog, builtins, slot)
    cases = [phrase for phrase in found if isinstance(phrase, Phrase)]
    if len(cases) != len(found):
        raise SystemExit("\n".join(str(problem) for problem in found))
    heard: list[Heard] = []
    for _round in range(repeat):
        for phrase in cases:
            one = Heard(phrase, predicted(phrase.say, matcher))
            heard.append(one)
            if not one.right:
                want = ", ".join(sorted(phrase.want))
                line = f"{phrase.group}/{phrase.kind}: {one.got} (want {want}): {phrase.say}"
                sys.stdout.write(line + "\n")
    sys.stdout.write("\n".join(report(heard)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
