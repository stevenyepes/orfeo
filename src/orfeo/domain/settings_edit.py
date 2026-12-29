"""What Orfeo's app may change in the settings (D-211): an edit of the fragment the
daemon owns, checked before anything is written. Which keys it may reach, that a key
stays a reference, and what a value may be are decided here; reading and writing the
files is an adapter's."""

import datetime
import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from orfeo.domain.providers import is_reference

type TomlValue = (
    str
    | int
    | float
    | bool
    | datetime.datetime
    | datetime.date
    | datetime.time
    | list[TomlValue]
    | dict[str, TomlValue]
)
type Table = dict[str, TomlValue]
"""A TOML document or table, as `tomllib` reads it."""

_INT_MIN = -(2**63)
_INT_MAX = 2**63 - 1


@dataclass(frozen=True, slots=True)
class SetValue:
    """Give the key at `path` (dotted, `layers.slot.model`) this value in the app's
    fragment, a table merged over the one below it as any fragment is (D-113)."""

    path: str
    value: TomlValue


@dataclass(frozen=True, slots=True)
class ClearValue:
    """Take the key at `path` out of the app's fragment, so the value below it, from
    config.toml or another fragment, is in force again."""

    path: str


type Operation = SetValue | ClearValue
type Edit = Sequence[Operation]

type PluginSecrets = Mapping[str, frozenset[str]]
"""The keys each plugin's `plugin.toml` declares secret (D-161), by plugin name."""

ALLOWED_PATHS = (
    "providers.<name>.*",
    "layers.<layer>.*",
    "profiles.<profile>.layers.<layer>.*",
    "plugins.enabled",
    "plugins.config.<plugin>.*",
)
"""Everything the app may write; `[privacy]` above all is not among them."""


def edit_problems(edit: Edit, secrets: PluginSecrets | None = None) -> list[str]:
    """Every reason the edit may not be written, none for one that may: a path the app
    may not reach, a value TOML cannot hold or the app does not write, and a key that
    must be a reference (a provider's `api_key`, a plugin's declared secret) given
    anything else. No problem says a value: one may be a key pasted in by mistake."""
    secrets = {} if secrets is None else secrets
    problems: list[str] = []
    for index, operation in enumerate(edit):
        parts = operation.path.split(".")
        where = f"edit[{index}] {operation.path}"
        if (problem := _path_problem(parts)) is not None:
            problems.append(f"{where}: {problem}")
            continue
        if isinstance(operation, SetValue):
            problems.extend(f"{where}: {p}" for p in _value_problems("", operation.value))
            problems.extend(
                f"{where}: {p}" for p in _secret_problems(parts, operation.value, secrets)
            )
    return problems


def permitted(edit: Edit) -> Edit:
    """The operations on paths the app may reach: a candidate is checked with these
    alone, so a refused key (`[privacy]`) cannot hide what the rest would break."""
    return [op for op in edit if _path_problem(op.path.split(".")) is None]


def _path_problem(parts: Sequence[str]) -> str | None:
    if any(not part for part in parts):
        return "not a dotted path of keys"
    match parts:
        case (
            ["providers", _, *_]
            | ["layers", _, *_]
            | ["profiles", _, "layers", _, *_]
            | ["plugins", "enabled"]
            | ["plugins", "config", _, *_]
        ):
            return None
        case _:
            return f"the app may not change it; only {', '.join(ALLOWED_PATHS)}"


def _value_problems(where: str, value: TomlValue) -> list[str]:
    match value:
        case list():
            problems: list[str] = []
            for index, item in enumerate(value):
                if isinstance(item, (list, dict)):
                    problems.append(f"{where}[{index}]: an array holds only plain values")
                else:
                    problems.extend(_value_problems(f"{where}[{index}]", item))
            return problems
        case dict():
            problems = []
            for key, item in value.items():
                if not key or not _encodable(key):
                    problems.append(
                        f"{where + ': ' if where else ''}a key must be a non-empty,"
                        + " valid Unicode string"
                    )
                    continue
                problems.extend(_value_problems(f"{where}.{key}" if where else key, item))
            return problems
        case _:
            problem = _scalar_problem(value)
            return [] if problem is None else [f"{where}: {problem}" if where else problem]


def _scalar_problem(value: TomlValue) -> str | None:
    match value:
        case bool():
            return None
        case int():
            return (
                None if _INT_MIN <= value <= _INT_MAX else "an integer out of TOML's 64-bit range"
            )
        case float():
            return None if math.isfinite(value) else "a number must be finite"
        case str():
            return None if _encodable(value) else "a string must be valid Unicode"
        case datetime.datetime() | datetime.date() | datetime.time():
            return "the app writes no dates or times"
        case _:
            return None


def _encodable(text: str) -> bool:
    """Whether `text` is Unicode TOML can hold: JSON can carry a lone surrogate."""
    try:
        _ = text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _secret_problems(parts: Sequence[str], value: TomlValue, secrets: PluginSecrets) -> list[str]:
    problems: list[str] = []
    for leaf, held in _leaves(list(parts), value):
        match leaf:
            case ["providers", _, "api_key"]:
                what = "a provider's api_key"
            case ["plugins", "config", plugin, key] if key in secrets.get(plugin, frozenset()):
                what = f"a secret plugin {plugin!r} declares"
            case _:
                continue
        if not isinstance(held, str) or not is_reference(held):
            problems.append(
                f"{'.'.join(leaf)}: {what} must be a reference, 'env:VAR' or"
                + " 'secret:attribute=value', never the key itself"
            )
    return problems


def _leaves(parts: list[str], value: TomlValue) -> Iterator[tuple[list[str], TomlValue]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _leaves([*parts, key], item)
    else:
        yield parts, value


def applied(fragment: Table, edit: Edit) -> Table:
    """The fragment with the edit's operations made in order; `fragment` is left as it
    was. A table cleared of its last key goes too, so the fragment holds no empty
    table the user did not ask for."""
    result = _copied(fragment)
    for operation in edit:
        parts = operation.path.split(".")
        match operation:
            case SetValue(value=value):
                _set(result, parts, _copied_value(value))
            case ClearValue():
                _clear(result, parts)
    return result


def _set(table: Table, parts: Sequence[str], value: TomlValue) -> None:
    *above, last = parts
    for part in above:
        below = table.get(part)
        if not isinstance(below, dict):
            below = {}
            table[part] = below
        table = below
    table[last] = value


def _clear(table: Table, parts: Sequence[str]) -> None:
    first, *rest = parts
    if not rest:
        _ = table.pop(first, None)
        return
    below = table.get(first)
    if not isinstance(below, dict):
        return
    _clear(below, rest)
    if not below:
        del table[first]


def _copied(table: Table) -> Table:
    return {key: _copied_value(value) for key, value in table.items()}


def _copied_value(value: TomlValue) -> TomlValue:
    match value:
        case dict():
            return _copied(value)
        case list():
            return [_copied_value(item) for item in value]
        case _:
            return value


def sources(documents: Sequence[tuple[str, Table]]) -> dict[str, str]:
    """Each leaf of the merged documents, by dotted path, and the document that set it
    last, by D-113's merge: a table key by key, anything else whole, so an array is one
    leaf. An empty table is a leaf of its own while nothing is under it, or it would not
    be shown at all."""
    found: dict[str, str] = {}
    for name, table in documents:
        _mark(found, (), table, name)
    return found


def _mark(found: dict[str, str], parts: tuple[str, ...], table: Table, name: str) -> None:
    for key, value in table.items():
        path = (*parts, key)
        dotted = ".".join(path)
        # A value or an empty table that was here is replaced, or merged into.
        _ = found.pop(dotted, None)
        if isinstance(value, dict):
            if value:
                _mark(found, path, value, name)
            elif not any(known.startswith(f"{dotted}.") for known in found):
                found[dotted] = name
            continue
        for known in [known for known in found if known.startswith(f"{dotted}.")]:
            del found[known]
        found[dotted] = name


def merged(tables: Sequence[Table]) -> Table:
    """The tables merged in order, a later one over the earlier (D-113): a table merges
    key by key, at any depth; any other value, an array included, replaces the one
    before it whole. A key cannot be removed, only given another value."""
    result: Table = {}
    for table in tables:
        result = _over(result, table)
    return result


def _over(base: Table, top: Table) -> Table:
    result = dict(base)
    for key, value in top.items():
        below = result.get(key)
        if isinstance(below, dict) and isinstance(value, dict):
            result[key] = _over(below, value)
        else:
            result[key] = value
    return result
