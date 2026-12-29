"""Our own TOML emitter (D-211): whatever it writes, `tomllib` reads back as it was."""

import datetime
import random
import tomllib

import pytest

from orfeo.adapters.config.toml_text import toml_text
from orfeo.domain.settings_edit import Table, TomlValue

ALPHABET = "aZ09_- .\"\\'\t\n\r\x00\x01\x1f\x7féñ中\U0001f600=[]{}#,"
"""Characters a key or a string may hold, the awkward ones above all."""


def text(rng: random.Random, most: int = 8) -> str:
    return "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, most)))


def key(rng: random.Random) -> str:
    if rng.random() < 0.5:
        return "".join(rng.choice("abcxyz_-019") for _ in range(rng.randint(1, 6)))
    return text(rng)


def finite(rng: random.Random) -> float:
    return rng.choice(
        [
            0.0,
            -0.0,
            1e16,
            -1.5e-7,
            5e-324,
            1.7976931348623157e308,
            rng.uniform(-1e6, 1e6),
            float(rng.randint(-1000, 1000)),
        ]
    )


def moment(rng: random.Random) -> TomlValue:
    stamp = datetime.datetime(2026, 12, 14, 9, 30, 5, rng.choice([0, 123456]))
    offset = datetime.timezone(datetime.timedelta(minutes=rng.choice([-300, 0, 330])))
    return rng.choice(
        [stamp, stamp.replace(tzinfo=offset), stamp.date(), stamp.time(), datetime.time(23, 59)]
    )


def scalar(rng: random.Random) -> TomlValue:
    match rng.randrange(6):
        case 0:
            return text(rng, 16)
        case 1:
            return rng.choice([0, -1, 2**63 - 1, -(2**63), rng.randint(-(10**9), 10**9)])
        case 2:
            return finite(rng)
        case 3:
            return rng.random() < 0.5
        case 4:
            return moment(rng)
        case _:
            return ""


def value(rng: random.Random, depth: int) -> TomlValue:
    roll = rng.random()
    if depth > 0 and roll < 0.15:
        return table(rng, depth - 1)
    if depth > 0 and roll < 0.3:
        return [value(rng, depth - 1) for _ in range(rng.randint(0, 4))]
    return scalar(rng)


def table(rng: random.Random, depth: int) -> Table:
    return {key(rng): value(rng, depth) for _ in range(rng.randint(0, 5))}


@pytest.mark.parametrize("seed", range(400))
def test_a_generated_table_reads_back_as_it_was(seed: int) -> None:
    generated = table(random.Random(seed), 4)  # noqa: S311 - seeded on purpose, so a failure repeats
    assert tomllib.loads(toml_text(generated)) == generated


EDGES: list[Table] = [
    {},
    {"a": {}},
    {"a": {"b": {"c": {}}}},
    {"a": [], "b": [[]], "c": [{}]},
    {"": "empty key", "a.b": "dotted key", "a b": "spaced"},
    {"s": '"\\\b\f\n\r\t\x00\x1f\x7f'},
    {"x": 1, "t": {"y": 2}, "z": 3},
    {"list": [{"a": 1, "b": [1, 2]}, {}], "mixed": [1, "a", 2.5, True]},
    {"nested": {"inline": [{"t": {"u": "v"}}]}},
]


@pytest.mark.parametrize("case", EDGES)
def test_edge_tables_read_back_as_they_were(case: Table) -> None:
    assert tomllib.loads(toml_text(case)) == case


def test_keys_are_bare_when_they_can_be_and_tables_get_headers() -> None:
    written = toml_text({"model": "x", "a b": 1, "layers": {"slot": {"model": 'q"3'}}})
    assert written == ('model = "x"\n"a b" = 1\n\n[layers]\n\n[layers.slot]\nmodel = "q\\"3"\n')


def test_a_control_character_is_escaped_never_written_raw() -> None:
    written = toml_text({"s": "a\nb\x00c\x7f"})
    assert written == 's = "a\\u000Ab\\u0000c\\u007F"\n'


@pytest.mark.parametrize(
    "unwritable",
    [
        {"f": float("nan")},
        {"f": [float("inf")]},
        {"t": datetime.time(9, 30, tzinfo=datetime.UTC)},
    ],
)
def test_what_toml_cannot_hold_is_refused_without_saying_it(unwritable: Table) -> None:
    with pytest.raises(ValueError, match="no TOML form"):
        _ = toml_text(unwritable)
