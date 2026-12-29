import datetime

import pytest

from orfeo.domain.settings_edit import (
    ClearValue,
    Operation,
    SetValue,
    Table,
    TomlValue,
    applied,
    edit_problems,
    permitted,
    sources,
)

KEY = "sk-live-0123456789abcdef"
"""A key pasted where a reference goes: no problem may say it."""


@pytest.mark.parametrize(
    "path",
    [
        "providers.homelab",
        "providers.homelab.base_url",
        "layers.slot.model",
        "layers.agent.fallback",
        "profiles.gaming.layers.slot.enabled",
        "plugins.enabled",
        "plugins.config.weather.units",
        "plugins.config.weather",
    ],
)
def test_the_app_may_change_providers_layers_and_plugins(path: str) -> None:
    assert edit_problems([SetValue(path, "x"), ClearValue(path)]) == []


@pytest.mark.parametrize(
    "path",
    [
        "privacy.max_trust.transcript",
        "privacy",
        "providers",
        "layers",
        "profiles.gaming.earcons",
        "profiles.gaming.layers",
        "profiles.gaming",
        "session.herdr",
        "audio.source",
        "wake_word.enabled",
        "plugins.config",
        "plugins.enabled.more",
        "plugins",
        "layers..model",
        "",
    ],
)
def test_anything_else_is_refused_set_or_cleared(path: str) -> None:
    problems = edit_problems([SetValue(path, "x"), ClearValue(path)])
    assert len(problems) == 2
    assert all(problem.startswith(("edit[0] ", "edit[1] ")) for problem in problems)


def test_privacy_is_named_as_refused() -> None:
    assert edit_problems([SetValue("privacy.max_trust.transcript", "cloud")]) == [
        "edit[0] privacy.max_trust.transcript: the app may not change it; only"
        + " providers.<name>.*, layers.<layer>.*, profiles.<profile>.layers.<layer>.*,"
        + " plugins.enabled, plugins.config.<plugin>.*"
    ]


@pytest.mark.parametrize(
    "operation",
    [
        SetValue("providers.openrouter.api_key", KEY),
        SetValue("providers.openrouter", {"kind": "openai", "api_key": KEY}),
        SetValue("providers.openrouter.api_key", 12345),
        SetValue("plugins.config.stocks.api_key", KEY),
        SetValue("plugins.config.stocks", {"api_key": KEY}),
    ],
)
def test_a_key_is_only_ever_a_reference_and_never_said(operation: Operation) -> None:
    problems = edit_problems([operation], {"stocks": frozenset({"api_key"})})
    assert len(problems) == 1
    assert "must be a reference" in problems[0]
    assert KEY not in problems[0]


@pytest.mark.parametrize("reference", ["secret:provider=openrouter", "env:OPENROUTER_KEY"])
def test_a_reference_is_a_key_the_app_may_write(reference: str) -> None:
    edit = [
        SetValue("providers.openrouter.api_key", reference),
        SetValue("plugins.config.stocks.api_key", reference),
    ]
    assert edit_problems(edit, {"stocks": frozenset({"api_key"})}) == []


def test_a_plugin_setting_it_does_not_declare_secret_is_plain() -> None:
    assert edit_problems([SetValue("plugins.config.weather.api_key", "plain")]) == []


@pytest.mark.parametrize(
    ("value", "problem"),
    [
        (float("nan"), "layers.slot.x: a number must be finite"),
        (float("inf"), "layers.slot.x: a number must be finite"),
        (2**63, "layers.slot.x: an integer out of TOML's 64-bit range"),
        ("\ud800", "layers.slot.x: a string must be valid Unicode"),
        (datetime.date(2026, 12, 14), "layers.slot.x: the app writes no dates or times"),
        ([1, [2]], "layers.slot.x: [1]: an array holds only plain values"),
        ([{"a": 1}], "layers.slot.x: [0]: an array holds only plain values"),
        ({"a": {"b": float("nan")}}, "layers.slot.x: a.b: a number must be finite"),
        ({"": 1}, "layers.slot.x: a key must be a non-empty, valid Unicode string"),
        ({"a": [1, float("nan")]}, "layers.slot.x: a[1]: a number must be finite"),
    ],
)
def test_a_value_toml_cannot_hold_is_refused(value: TomlValue, problem: str) -> None:
    assert edit_problems([SetValue("layers.slot.x", value)]) == [f"edit[0] {problem}"]


def test_scalars_arrays_and_tables_may_be_written() -> None:
    value: TomlValue = {
        "s": "text",
        "i": -(2**63),
        "f": 0.25,
        "b": False,
        "a": ["x", 1, 2.5, True],
        "t": {"u": []},
    }
    assert edit_problems([SetValue("layers.slot", value)]) == []


def test_every_problem_is_reported_not_the_first() -> None:
    problems = edit_problems(
        [
            SetValue("privacy.max_trust.audio", "cloud"),
            SetValue("providers.x.api_key", KEY),
            SetValue("layers.slot.timeout_seconds", float("nan")),
            ClearValue("session"),
        ]
    )
    assert [problem.split(":")[0] for problem in problems] == [
        "edit[0] privacy.max_trust.audio",
        "edit[1] providers.x.api_key",
        "edit[2] layers.slot.timeout_seconds",
        "edit[3] session",
    ]


def test_an_edit_is_made_in_order_and_leaves_the_fragment_as_it_was() -> None:
    fragment: Table = {"layers": {"slot": {"model": "a", "provider": "p"}}}
    edited = applied(
        fragment,
        [
            SetValue("layers.slot.model", "b"),
            SetValue("profiles.gaming.layers.slot.enabled", False),
            SetValue("layers.slot.model", "c"),
        ],
    )
    assert edited == {
        "layers": {"slot": {"model": "c", "provider": "p"}},
        "profiles": {"gaming": {"layers": {"slot": {"enabled": False}}}},
    }
    assert fragment == {"layers": {"slot": {"model": "a", "provider": "p"}}}


def test_a_value_set_is_copied_not_shared() -> None:
    fallback: list[TomlValue] = ["a:b"]
    edited = applied({}, [SetValue("layers.slot.fallback", fallback)])
    fallback.append("c:d")
    assert edited == {"layers": {"slot": {"fallback": ["a:b"]}}}


def test_a_set_through_a_plain_value_makes_it_a_table() -> None:
    edited = applied({"plugins": {"config": {"w": 1}}}, [SetValue("plugins.config.w.units", "m")])
    assert edited == {"plugins": {"config": {"w": {"units": "m"}}}}


def test_a_clear_takes_the_key_and_the_tables_it_leaves_empty() -> None:
    fragment: Table = {
        "layers": {"slot": {"model": "a"}, "agent": {"model": "b"}},
        "providers": {"x": {"kind": "ollama"}},
    }
    edited = applied(
        fragment,
        [
            ClearValue("layers.slot.model"),
            ClearValue("providers.x"),
            ClearValue("layers.text.model"),
            ClearValue("layers.agent.model.deeper"),
        ],
    )
    assert edited == {"layers": {"agent": {"model": "b"}}}


def test_each_leaf_comes_from_the_file_that_set_it_last() -> None:
    documents: list[tuple[str, Table]] = [
        (
            "config.toml",
            {
                "earcons": True,
                "layers": {"slot": {"provider": "ollama", "model": "a"}},
                "web": {"sites": {"wiki": "https://w"}},
                "dictation": {"paste_classes": ["a"]},
            },
        ),
        (
            "conf.d/10-mine.toml",
            {"web": "replaced", "dictation": {"paste_classes": ["b", "c"]}, "empty": {}},
        ),
        ("conf.d/90-ui.toml", {"layers": {"slot": {"model": "b"}}, "earcons": {"now": "table"}}),
    ]
    assert sources(documents) == {
        "earcons.now": "conf.d/90-ui.toml",
        "layers.slot.provider": "config.toml",
        "layers.slot.model": "conf.d/90-ui.toml",
        "web": "conf.d/10-mine.toml",
        "dictation.paste_classes": "conf.d/10-mine.toml",
        "empty": "conf.d/10-mine.toml",
    }


def test_an_empty_table_merges_and_hides_nothing_under_it() -> None:
    documents: list[tuple[str, Table]] = [
        ("config.toml", {"layers": {"slot": {"model": "a"}}, "x": 1, "y": {}}),
        ("conf.d/90-ui.toml", {"layers": {"slot": {}}, "x": {}, "y": {"z": 2}}),
    ]
    assert sources(documents) == {
        "layers.slot.model": "config.toml",
        "x": "conf.d/90-ui.toml",
        "y.z": "conf.d/90-ui.toml",
    }


def test_only_the_operations_on_permitted_paths_go_into_a_candidate() -> None:
    edit = [
        SetValue("privacy.max_trust.transcript", "cloud"),
        SetValue("layers.slot.provider", "cloud"),
        ClearValue("session"),
        ClearValue("layers.agent"),
    ]
    assert permitted(edit) == [edit[1], edit[3]]
