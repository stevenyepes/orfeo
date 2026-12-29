from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from orfeo.application.ports import ManifestProblem, ManifestSource
from orfeo.domain.agent import LOOKS
from orfeo.domain.catalog import Catalog
from orfeo.domain.errors import CatalogError, OrfeoError
from orfeo.domain.intent import Handler, Intent, glances, kinds, qualified_problems, with_plugin
from orfeo.domain.mcp import McpBinding, NeedReader
from orfeo.domain.plugins import Plugin
from orfeo.domain.slots import DynamicSlot
from orfeo.domain.todos import BUILTIN


class CatalogLoadError(OrfeoError):
    def __init__(self, problems: Sequence[ManifestProblem]) -> None:
        super().__init__("\n".join(str(p) for p in problems))
        self.problems: tuple[ManifestProblem, ...] = tuple(problems)


@dataclass(frozen=True, slots=True)
class Loaded:
    catalog: Catalog
    plugin_handlers: Mapping[str, Plugin]
    """Each `handler:` target a plugin serves itself, and that plugin (D-119)."""
    mcp_intents: Mapping[str, Plugin] = field(default_factory=dict[str, Plugin])
    """Each intent that calls an MCP tool, by id, and the plugin whose server has it
    (D-181)."""


def load_catalog(
    sources: Iterable[ManifestSource],
    *,
    handlers: Collection[str] = (),
    value_sources: Collection[str] = (),
) -> Catalog:
    """`load_sources`, for its catalog alone."""
    return load_sources(sources, handlers=handlers, value_sources=value_sources).catalog


def load_sources(
    sources: Iterable[ManifestSource],
    *,
    handlers: Collection[str] = (),
    value_sources: Collection[str] = (),
) -> Loaded:
    """Build the catalog from every source, reporting all problems together.

    One bad third-party manifest fails the whole load: a catalog with a silently
    missing intent would route its phrases somewhere else. `handlers` and
    `value_sources` name what is built in; an intent needing anything else is a
    problem too (D-037, D-038), unless the handler is its own plugin's (D-119). An
    `mcp:` intent is its plugin's, and one from a source with no plugin is a problem
    (D-181). A plugin's intents have their kinds of item qualified with its name, the
    built-in ones' with `orfeo` (D-200), and a ref slot whose kind none of the same
    source's intents lists is a problem (D-182).
    """
    intents: list[Intent] = []
    problems: list[ManifestProblem] = []
    plugins: dict[str, Plugin] = {}
    served: dict[str, Plugin] = {}
    mcp: dict[str, Plugin] = {}
    for source in sources:
        loaded = source.load()
        problems.extend(loaded.problems)
        plugin = loaded.plugin
        owner = plugin.name if plugin is not None else BUILTIN if loaded.builtin else None
        own = _own(loaded.intents, owner)
        problems.extend(ManifestProblem(where, problem) for where, problem in own.problems)
        intents.extend(own.intents)
        if plugin is not None and (other := plugins.setdefault(plugin.name, plugin)) is not plugin:
            problems.append(
                ManifestProblem(plugin.root, f"plugin name {plugin.name!r} is {other.root}'s too")
            )
        for intent in loaded.intents:
            problems.extend(_unbound(intent, handlers, value_sources, plugin))
            served.update(
                (target, plugin)
                for target in _targets(intent)
                if plugin is not None and target not in handlers and plugin.owns(target)
            )
            if isinstance(intent.action, McpBinding) and plugin is not None:
                mcp[intent.id] = plugin
    if problems:
        raise CatalogLoadError(problems)
    try:
        return Loaded(Catalog(intents), served, mcp)
    except CatalogError as error:
        raise CatalogLoadError([ManifestProblem("catalog", str(error))]) from error


@dataclass(frozen=True, slots=True)
class _Own:
    intents: tuple[Intent, ...]
    problems: tuple[tuple[str, str], ...]


def _own(intents: Sequence[Intent], plugin: str | None) -> _Own:
    """A source's intents with their kinds qualified by its plugin, or `orfeo`, if it
    has one, and
    every problem with them: a kind a manifest qualified itself, a ref slot's kind that
    no intent of the same source lists."""
    problems: list[tuple[str, str]] = []
    listed = frozenset[str]().union(*(kinds(intent)[0] for intent in intents))
    for intent in intents:
        problems.extend((intent.id, problem) for problem in qualified_problems(intent))
        problems.extend(
            (intent.id, f"picks kind {kind!r}, which no intent of its plugin lists")
            for kind in sorted(kinds(intent)[1] - listed)
        )
        problems.extend((intent.id, problem) for problem in _unread(intent, intents))
    if plugin is None or problems:
        return _Own(tuple(intents), tuple(problems))
    return _Own(tuple(with_plugin(intent, plugin) for intent in intents), tuple(problems))


def _unread(intent: Intent, intents: Sequence[Intent]) -> list[str]:
    """A listing whose needs the reader reads with no intent of its own source to
    glance at its items through (D-196): its needs could never be read."""
    binding = intent.action
    items = binding.result.items if isinstance(binding, McpBinding) else None
    if items is None or not isinstance(items.need, NeedReader):
        return []
    if any(glances(other, items.kind) for other in intents):
        return []
    return [
        f"its needs are the reader's, but no intent of its plugin reads a {items.kind!r} with"
        + " a glance"
    ]


def _targets(intent: Intent) -> list[str]:
    return [h.target for h in (intent.action, intent.undo) if isinstance(h, Handler)]


def _unbound(
    intent: Intent,
    handlers: Collection[str],
    value_sources: Collection[str],
    plugin: Plugin | None,
) -> list[ManifestProblem]:
    problems: list[ManifestProblem] = []
    if intent.id in LOOKS:
        # The agent names a look by this word, beside the tool ids (D-123).
        problems.append(ManifestProblem(intent.id, "this id is reserved for the agent's looks"))
    whose = "" if plugin is None else f", nor plugin {plugin.name!r}'s"
    problems.extend(
        ManifestProblem(intent.id, f"{what}handler {handler.target!r} is not built in{whose}")
        for what, handler in (("", intent.action), ("undo ", intent.undo))
        if isinstance(handler, Handler)
        and handler.target not in handlers
        and not (plugin is not None and plugin.owns(handler.target))
    )
    if isinstance(intent.action, McpBinding) and plugin is None:
        problems.append(
            ManifestProblem(
                intent.id, "an mcp intent is a plugin's: its directory needs a plugin.toml"
            )
        )
    problems.extend(
        ManifestProblem(intent.id, f"slot {spec.name!r}: unknown value source {spec.source!r}")
        for spec in intent.slots.values()
        if isinstance(spec, DynamicSlot) and spec.source not in value_sources
    )
    return problems
