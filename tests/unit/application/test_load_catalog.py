from collections.abc import Sequence

import pytest

from orfeo.application.catalog import CatalogLoadError, load_catalog, load_sources
from orfeo.application.ports import ManifestProblem, SourceLoad
from orfeo.domain.intent import Handler, Intent
from orfeo.domain.plugins import Plugin
from orfeo.domain.slots import DynamicSlot
from tests.factories import make_intent


class FixedSource:
    def __init__(
        self,
        intents: Sequence[Intent],
        problems: Sequence[ManifestProblem] = (),
        plugin: Plugin | None = None,
    ) -> None:
        self._load: SourceLoad = SourceLoad(intents, problems, plugin)

    def load(self) -> SourceLoad:
        return self._load


def test_merges_every_source() -> None:
    catalog = load_catalog([FixedSource([make_intent("a")]), FixedSource([make_intent("b")])])
    assert sorted(i.id for i in catalog) == ["a", "b"]


def test_reports_problems_from_all_sources_together() -> None:
    sources = [
        FixedSource([], [ManifestProblem("x.yaml", "bad")]),
        FixedSource([make_intent("a")], [ManifestProblem("y.yaml", "worse")]),
    ]
    with pytest.raises(CatalogLoadError) as caught:
        load_catalog(sources)
    assert [p.location for p in caught.value.problems] == ["x.yaml", "y.yaml"]


def test_cross_source_duplicates_become_a_load_error() -> None:
    with pytest.raises(CatalogLoadError, match="duplicate"):
        load_catalog([FixedSource([make_intent("a")]), FixedSource([make_intent("a")])])


def test_unknown_handlers_and_value_sources_are_all_reported() -> None:
    intents = [
        make_intent("open", action=Handler("orfeo.apps:open"), slots={}, templates={}),
        make_intent("nope", action=Handler("plugin.mod:fn"), slots={}, templates={}),
        make_intent(
            "pick",
            action=Handler("orfeo.apps:open"),
            slots={"x": DynamicSlot(name="x", source="fonts")},
            templates={},
        ),
    ]
    with pytest.raises(CatalogLoadError) as caught:
        load_catalog([FixedSource(intents)], handlers={"orfeo.apps:open"}, value_sources={"apps"})
    assert [str(p) for p in caught.value.problems] == [
        "nope: handler 'plugin.mod:fn' is not built in",
        "pick: slot 'x': unknown value source 'fonts'",
    ]


def test_the_agents_look_steps_are_reserved_ids() -> None:
    intents = [make_intent("read_selection"), make_intent("look_screen"), make_intent("lookup")]
    with pytest.raises(CatalogLoadError) as caught:
        load_catalog([FixedSource(intents)])
    assert [str(p) for p in caught.value.problems] == [
        "read_selection: this id is reserved for the agent's looks",
        "look_screen: this id is reserved for the agent's looks",
    ]


def test_an_undo_handler_must_be_built_in_too() -> None:
    intent = make_intent(
        "close",
        action=Handler("orfeo.apps:open"),
        undo=Handler("plugin.mod:undo"),
        slots={},
        templates={},
    )
    with pytest.raises(CatalogLoadError) as caught:
        load_catalog([FixedSource([intent])], handlers={"orfeo.apps:open"})
    assert [str(p) for p in caught.value.problems] == [
        "close: undo handler 'plugin.mod:undo' is not built in"
    ]


def test_known_handlers_and_value_sources_load() -> None:
    intent = make_intent(
        "open",
        action=Handler("orfeo.apps:open"),
        slots={"app": DynamicSlot(name="app", source="apps")},
        templates={},
    )
    catalog = load_catalog(
        [FixedSource([intent])], handlers={"orfeo.apps:open"}, value_sources={"apps"}
    )
    assert "open" in catalog


DEMO = Plugin("demo", "/plugins/demo", ("python3", "handler.py"))


def handled(intent_id: str, target: str, undo: str | None = None) -> Intent:
    return make_intent(
        intent_id,
        action=Handler(target),
        undo=None if undo is None else Handler(undo),
        slots={},
        templates={},
    )


def test_a_plugin_serves_its_own_handlers_and_may_name_built_in_ones() -> None:
    """D-119: a target under the plugin's name is its own; a built-in one stays built in."""
    intents = [
        handled("note", "demo:note", undo="demo.undo:note"),
        handled("open", "orfeo.apps:open"),
    ]
    loaded = load_sources([FixedSource(intents, plugin=DEMO)], handlers={"orfeo.apps:open"})
    assert sorted(i.id for i in loaded.catalog) == ["note", "open"]
    assert loaded.plugin_handlers == {"demo:note": DEMO, "demo.undo:note": DEMO}


def test_a_plugin_cannot_name_another_plugin_s_handler() -> None:
    other = Plugin("other", "/plugins/other", ("python3",))
    sources = [
        FixedSource([handled("theirs", "other:x")], plugin=other),
        FixedSource([handled("mine", "demo:x"), handled("borrowed", "other:x")], plugin=DEMO),
        FixedSource([handled("bare", "demo:x")]),
    ]
    with pytest.raises(CatalogLoadError) as caught:
        load_sources(sources)
    assert [str(p) for p in caught.value.problems] == [
        "borrowed: handler 'other:x' is not built in, nor plugin 'demo''s",
        "bare: handler 'demo:x' is not built in",
    ]


def test_two_plugins_cannot_share_a_name() -> None:
    twin = Plugin("demo", "/elsewhere/demo", ("python3",))
    sources = [FixedSource([], plugin=DEMO), FixedSource([], plugin=twin)]
    with pytest.raises(CatalogLoadError) as caught:
        load_sources(sources)
    assert [str(p) for p in caught.value.problems] == [
        "/elsewhere/demo: plugin name 'demo' is /plugins/demo's too"
    ]
