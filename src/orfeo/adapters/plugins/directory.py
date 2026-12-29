import tomllib
from pathlib import Path

from pydantic import ValidationError

from orfeo.adapters.manifests.yaml_directory import YamlManifestDirectory
from orfeo.adapters.plugins.schema import McpServerDoc, PluginDoc
from orfeo.application.ports import ManifestProblem, SourceLoad
from orfeo.domain.errors import PluginError
from orfeo.domain.language import Language
from orfeo.domain.mcp import McpAuth, McpRefusal, McpServer
from orfeo.domain.plugins import DEFAULT_TIMEOUT, Plugin
from orfeo.domain.providers import DataKind, Trust

PLUGIN_FILE = "plugin.toml"


class PluginDirectory:
    """A third-party plugin: its manifests, and, when it has a `plugin.toml`, the command
    that runs its handlers (D-119). `enabled` says the user allowed that code to run."""

    def __init__(self, root: Path, *, enabled: bool = False) -> None:
        self._root: Path = root
        self._enabled: bool = enabled

    def load(self) -> SourceLoad:
        loaded = YamlManifestDirectory(self._root).load()
        path = self._root / PLUGIN_FILE
        if not path.is_file():
            return loaded
        match self._plugin(path):
            case Plugin() as plugin:
                return SourceLoad(loaded.intents, loaded.problems, plugin)
            case problems:
                return SourceLoad(loaded.intents, [*loaded.problems, *problems])

    def declared(self) -> Plugin | list[ManifestProblem] | None:
        """Its `plugin.toml` alone, for `orfeo config check` to say where its data goes
        (D-134); None without one."""
        path = self._root / PLUGIN_FILE
        return self._plugin(path) if path.is_file() else None

    def _plugin(self, path: Path) -> Plugin | list[ManifestProblem]:
        where = str(path)
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            return [ManifestProblem(where, f"unreadable: {error}")]
        try:
            doc = PluginDoc.model_validate(raw)
        except ValidationError as error:
            return [
                ManifestProblem(where, f"{'.'.join(map(str, e['loc'])) or '<root>'}: {e['msg']}")
                for e in error.errors()
            ]
        handler = doc.handler
        try:
            return Plugin(
                doc.name,
                str(self._root),
                () if handler is None else tuple(handler.command),
                DEFAULT_TIMEOUT if handler is None else handler.timeout_seconds,
                enabled=self._enabled,
                reaches=Trust(doc.network.reaches),
                sends=tuple(DataKind(kind) for kind in doc.network.sends),
                secrets=tuple(doc.settings.secrets),
                mcp=None if doc.mcp is None else _server(doc.mcp),
            )
        except PluginError as error:
            return [ManifestProblem(where, problem) for problem in error.problems]


def _server(doc: McpServerDoc) -> McpServer:
    refused = doc.refused
    return McpServer(
        url=doc.url,
        auth=McpAuth(doc.auth),
        token=doc.token,
        scopes=tuple(doc.scopes),
        timeout_seconds=doc.timeout_seconds,
        refused=None
        if refused is None
        else McpRefusal(
            contains=refused.contains, said={Language.ES: refused.es, Language.EN: refused.en}
        ),
    )
