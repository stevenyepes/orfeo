"""The reader's prompt measured against a cases file, nothing else run.

Each case is a title, a glance and the needs that would be right; the reader's model is
asked exactly as `ItemReader` asks it (the same prompt, data framing and schema, at
temperature 0) and every answer outside its case's needs is printed. It talks to an
Ollama server directly, so it reads no config and needs no daemon:

    uv run python contrib/dev/reader_eval.py evals/reader/needs.yaml [--model gemma4]
"""

import argparse
import json
import sys
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import cast

import yaml

from orfeo.application.reader import reader_prompt
from orfeo.domain.needs import reader_schema, reader_text

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None


@dataclass(frozen=True, slots=True)
class Case:
    group: str
    title: str
    glance: str
    needs: frozenset[str]


def field(table: object, key: str) -> object:
    """`table[key]` when `table` is a mapping, else None: JSON and YAML read untyped."""
    return cast("dict[str, object]", table).get(key) if isinstance(table, dict) else None


def words(value: object) -> list[str] | None:
    if not isinstance(value, list):
        return None
    items = cast("list[object]", value)
    return [item for item in items if isinstance(item, str)] if items else None


def cases(path: Path) -> list[Case]:
    loaded: object = yaml.safe_load(path.read_text(encoding="utf-8"))  # pyright: ignore[reportAny]
    entries = field(loaded, "cases")
    if not isinstance(entries, list):
        raise SystemExit(f"{path}: no `cases` list")
    found: list[Case] = []
    for n, entry in enumerate(cast("list[object]", entries), 1):
        group, title, glance = (field(entry, key) for key in ("set", "title", "glance"))
        needs = words(field(entry, "needs"))
        if not (isinstance(group, str) and isinstance(title, str) and isinstance(glance, str)):
            raise SystemExit(f"{path}: case {n} needs set, title and glance")
        if not needs:
            raise SystemExit(f"{path}: case {n} needs a list of needs")
        found.append(Case(group, title, glance, frozenset(needs)))
    return found


def need_of(case: Case, model: str, url: str, today: date) -> str:
    body: dict[str, Json] = {
        "model": model,
        "stream": False,
        "think": False,
        "format": reader_schema(today),
        "options": {"temperature": 0},
        "messages": [
            {"role": "system", "content": reader_prompt(today)},
            {"role": "user", "content": reader_text(case.title, case.glance)},
        ],
    }
    request = urllib.request.Request(  # noqa: S310 - the user's own server, from --url
        f"{url}/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310  # pyright: ignore[reportAny]
        raw: bytes = response.read()  # pyright: ignore[reportAny]
    reply: object = json.loads(raw)  # pyright: ignore[reportAny]
    content = field(field(reply, "message"), "content")
    answer: object = json.loads(content) if isinstance(content, str) else None
    need = field(answer, "need")
    return need if isinstance(need, str) else "?"


def main() -> int:
    parser = argparse.ArgumentParser(description="The reader's prompt against a cases file.")
    parser.add_argument("cases", type=Path)
    parser.add_argument("--model", default="gemma4")
    parser.add_argument("--url", default="http://localhost:11434")
    args = parser.parse_args()
    path: Path = args.cases  # pyright: ignore[reportAny]
    model: str = args.model  # pyright: ignore[reportAny]
    url: str = args.url  # pyright: ignore[reportAny]
    today = date.today()
    totals: dict[str, list[int]] = {}
    for case in cases(path):
        got = need_of(case, model, url, today)
        right = got in case.needs
        tally = totals.setdefault(case.group, [0, 0])
        tally[0] += right
        tally[1] += 1
        if not right:
            want = ", ".join(sorted(case.needs))
            sys.stdout.write(f"{case.group}: {got} (want {want}): {case.title}\n")
    for group, (right, total) in totals.items():
        sys.stdout.write(f"{group}: {right}/{total}\n")
    return 0 if all(right == total for right, total in totals.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
