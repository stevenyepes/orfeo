"""What the MCP plugins' tests share (D-181): a plugin directory loaded as the daemon
loads it, its intents in the whole catalog for matching, and each manifest's mapping
checked against a tool's input schema by the validator `orfeo mcp pin` uses."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from orfeo.adapters.mcp.schema import JsonSchemaCheck
from orfeo.adapters.plugins.directory import PluginDirectory
from orfeo.application.catalog import load_sources
from orfeo.application.mcp import check_mapping
from orfeo.application.ports import IntentMatcher
from orfeo.domain.intent import Intent
from orfeo.domain.mcp import Json, McpBinding
from orfeo.domain.plugins import Plugin
from orfeo.entrypoints.bootstrap import build_assembly, build_matcher
from tests.integration.test_cli_run import BUILTINS

PLUGINS = Path(__file__).parents[2] / "contrib" / "plugins"


@dataclass(frozen=True, slots=True)
class Loaded:
    plugin: Plugin
    intents: dict[str, Intent]


def load(name: str) -> Loaded:
    """The plugin in `contrib/plugins/<name>`, failing the test on any problem, its
    intents as the catalog holds them: their kinds of item qualified (D-182)."""
    root = PLUGINS / name
    found = PluginDirectory(root).load()
    assert [str(problem) for problem in found.problems] == []
    assert found.plugin is not None
    catalog = load_sources([PluginDirectory(root)]).catalog
    return Loaded(found.plugin, {intent.id: intent for intent in catalog})


def matcher(name: str) -> IntentMatcher:
    """The built-in catalog with the plugin's manifests, matched by templates: a
    phrase must reach the plugin's intent ahead of every built-in one."""
    assembly = build_assembly([PLUGINS / name], BUILTINS, enabled=[])
    return build_matcher(assembly.catalog, BUILTINS)


def binding(intent: Intent) -> McpBinding:
    assert isinstance(intent.action, McpBinding)
    return intent.action


def mapping_problems(intent: Intent, schemas: Mapping[str, Mapping[str, Json]]) -> list[str]:
    return check_mapping(intent, schemas, JsonSchemaCheck())
