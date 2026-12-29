"""A table as TOML text (D-211): our own emitter, since the stdlib only reads TOML and
the few value kinds Orfeo writes do not warrant a dependency. `tomllib.loads` of what
it writes gives the table back."""

import datetime
import math
import re
from collections.abc import Sequence

from orfeo.domain.settings_edit import Table, TomlValue

_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")


def toml_text(table: Table) -> str:
    """`table` as a TOML document: its plain keys first, then each table under a
    `[a.b]` header, an empty one included. Raises `ValueError` for what TOML cannot
    hold: a number that is not finite, a time with an offset. The message never quotes
    a value."""
    lines: list[str] = []
    _table(lines, (), table)
    return "".join(f"{line}\n" for line in lines)


def _table(lines: list[str], path: Sequence[str], table: Table) -> None:
    if path:
        if lines:
            lines.append("")
        lines.append(f"[{'.'.join(_key(part) for part in path)}]")
    nested: list[tuple[str, Table]] = []
    for key, value in table.items():
        if isinstance(value, dict):
            nested.append((key, value))
        else:
            lines.append(f"{_key(key)} = {_value(value)}")
    for key, value in nested:
        _table(lines, (*path, key), value)


def _key(key: str) -> str:
    return key if _BARE_KEY.fullmatch(key) else _string(key)


def _value(value: TomlValue) -> str:
    match value:
        case list():
            return f"[{', '.join(_value(item) for item in value)}]"
        case dict():
            pairs = ", ".join(f"{_key(key)} = {_value(item)}" for key, item in value.items())
            return f"{{ {pairs} }}" if pairs else "{}"
        case str():
            return _string(value)
        case _:
            return _scalar(value)


def _scalar(value: TomlValue) -> str:
    match value:
        case bool():
            return "true" if value else "false"
        case float() if not math.isfinite(value):
            msg = "a number that is not finite has no TOML form Orfeo writes"
            raise ValueError(msg)
        case datetime.time() if value.utcoffset() is not None:
            msg = "a time of day with an offset has no TOML form"
            raise ValueError(msg)
        case datetime.datetime() | datetime.date() | datetime.time():
            return value.isoformat()
        case _:
            # An int, or a finite float, whose repr is a TOML float ('1e+16', '-0.0').
            return repr(value)


def _string(text: str) -> str:
    """A basic string: `"` and `\\` escaped, and every control character as `\\uXXXX`,
    which TOML forbids raw in one."""
    escaped: list[str] = []
    for char in text:
        match char:
            case '"' | "\\":
                escaped.append(f"\\{char}")
            case _ if ord(char) < 0x20 or ord(char) == 0x7F:
                escaped.append(f"\\u{ord(char):04X}")
            case _:
                escaped.append(char)
    return f'"{"".join(escaped)}"'
