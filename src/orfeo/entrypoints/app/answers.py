"""The daemon's answers, read without trusting their shape: JSON comes in as `object`,
and each reader narrows what it needs, a missing or odd value read as absent."""

from collections.abc import Mapping
from typing import cast

from orfeo.application.ports import Failure

type Answer = dict[str, object]


def table(value: object) -> dict[str, object]:
    """`value` as a JSON object, or an empty one."""
    if not isinstance(value, dict):
        return {}
    raw = cast("dict[object, object]", value)
    return {key: item for key, item in raw.items() if isinstance(key, str)}


def items(value: object) -> list[object]:
    """`value` as a JSON array, or an empty one."""
    return list(cast("list[object]", value)) if isinstance(value, list) else []


def text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def texts(value: object) -> list[str]:
    """The strings of a JSON array; anything else in it is left out."""
    return [item for item in items(value) if isinstance(item, str)]


def flag(value: object) -> bool:
    return value is True


def checked(answer: Answer | Failure) -> Answer | Failure:
    """The answer when the daemon said `ok`, else its error as a failure."""
    if isinstance(answer, Failure):
        return answer
    if answer.get("ok") is True:
        return answer
    return Failure(text(answer.get("error")) or "the daemon refused the request")


def problems(answer: Mapping[str, object]) -> list[str]:
    return texts(answer.get("problems"))


def warnings(answer: Mapping[str, object]) -> list[str]:
    return texts(answer.get("warnings"))
