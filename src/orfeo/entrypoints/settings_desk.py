"""The daemon's side of Orfeo's app's settings requests (D-211): `config_get`,
`config_check`, `config_set` (all but the reload, which the daemon runs as for any
edit), `provider_models` and `secret_store`; and `plugins`, what the app's plugins page
shows (D-213). The work is in threads: files, HTTP and `secret-tool` all block."""

import asyncio
import datetime
from collections.abc import Callable, Collection, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field

from orfeo.adapters.ipc.protocol import (
    CandidateProvider,
    ClearOperation,
    ConfigCheckRequest,
    ConfigGetRequest,
    Json,
    ProviderModelsRequest,
    SecretStoreRequest,
    SetOperation,
)
from orfeo.application.app_settings import (
    AppSettings,
    Checked,
    PluginShelf,
    PluginView,
    candidate_provider,
    no_plugins,
    plugin_views,
)
from orfeo.application.ports import Failure, ModelLister, SecretKeeper
from orfeo.domain.providers import Privacy, Provider, provider_name_problem
from orfeo.domain.settings_edit import ClearValue, Edit, SetValue, TomlValue

MODELS_TIMEOUT = 5.0
"""How long a provider has to list its models: the app waits on it."""


@dataclass(frozen=True, slots=True)
class SettingsPorts:
    """What the daemon needs to change its settings for the app."""

    settings: AppSettings
    models: ModelLister
    secrets: SecretKeeper
    plugins: PluginShelf = field(default=no_plugins)
    """The plugin directories, for the `plugins` request (D-213)."""


class SettingsDesk:
    """Answers the settings requests but the reload. `providers` are the ones in force,
    which `provider_models` names."""

    def __init__(
        self, ports: SettingsPorts, providers: Callable[[], Mapping[str, Provider]]
    ) -> None:
        self._ports: SettingsPorts = ports
        self._providers: Callable[[], Mapping[str, Provider]] = providers
        self.lock: asyncio.Lock = asyncio.Lock()
        """One change at a time: a check, a write and its reload are one step."""

    def answer(
        self,
        request: ConfigGetRequest | ConfigCheckRequest | ProviderModelsRequest | SecretStoreRequest,
    ) -> Coroutine[None, None, dict[str, Json]]:
        match request:
            case ConfigGetRequest():
                return self.get()
            case ConfigCheckRequest(edit=edit):
                return self.check(edit)
            case ProviderModelsRequest(provider=name, candidate=candidate):
                return self.models(name, candidate)
            case SecretStoreRequest(name=name, value=value):
                return self.store(name, value)

    async def get(self) -> dict[str, Json]:
        view = await asyncio.to_thread(self._ports.settings.view)
        if isinstance(view, list):
            return {"ok": False, "error": "the config files cannot be read", "problems": [*view]}
        return {
            "ok": True,
            "settings": _json_table(view.settings),
            "profiles": [*view.profiles],
            "files": [*view.files],
            "sources": dict[str, Json](view.sources),
            "fragment": view.fragment,
            "app": _json_table(view.app),
        }

    async def check(self, operations: Sequence[SetOperation | ClearOperation]) -> dict[str, Json]:
        checked = await asyncio.to_thread(self._ports.settings.check, edit_of(operations))
        return {"ok": True, "valid": not checked.problems, **_findings(checked)}

    async def write(self, operations: Sequence[SetOperation | ClearOperation]) -> Checked:
        """Check the edit and write it unless it has a problem; the caller reloads."""
        return await asyncio.to_thread(self._ports.settings.write, edit_of(operations))

    async def models(
        self, name: str | None, candidate: CandidateProvider | None
    ) -> dict[str, Json]:
        provider = self._provider(name, candidate)
        if isinstance(provider, dict):
            return provider
        found = await asyncio.to_thread(self._ports.models.models, provider, timeout=MODELS_TIMEOUT)
        if isinstance(found, Failure):
            return {"ok": False, "error": found.message}
        return {"ok": True, "provider": provider.name, "models": [*found]}

    def _provider(
        self, name: str | None, candidate: CandidateProvider | None
    ) -> Provider | dict[str, Json]:
        if candidate is not None:
            built = candidate_provider(
                candidate.kind, candidate.base_url, candidate.trust, candidate.api_key
            )
            if isinstance(built, list):
                return {"ok": False, "error": "the provider has problems", "problems": [*built]}
            return built
        provider = self._providers().get(name or "")
        if provider is None:
            return {"ok": False, "error": f"no provider {name!r} in the settings in force"}
        return provider

    async def store(self, name: str, value: str) -> dict[str, Json]:
        """A provider's key into the keyring; only providers have keys there. Neither the
        answer nor anything logged holds `value`."""
        if (problem := provider_name_problem(name)) is not None:
            return {"ok": False, "error": problem}
        reference = await asyncio.to_thread(self._ports.secrets.store, name, value)
        if isinstance(reference, Failure):
            return {"ok": False, "error": reference.message}
        return {"ok": True, "reference": reference}

    async def plugins(
        self,
        enabled: Sequence[str],
        privacy: Privacy,
        idle: Mapping[str, str],
        signed_out: Collection[str],
    ) -> dict[str, Json]:
        """Each plugin directory the daemon knows, as the app's plugins page shows it:
        `enabled` as the config in force resolves `[plugins] enabled`."""
        shelved = await asyncio.to_thread(self._ports.plugins, enabled)
        view = await asyncio.to_thread(self._ports.settings.view)
        written = _written(view.settings) if not isinstance(view, list) else []
        # The files' list and the config's are one list, read and resolved in order.
        by_entry = dict(zip(enabled, written, strict=True)) if len(written) == len(enabled) else {}
        views = plugin_views(shelved, privacy, idle, signed_out, by_entry)
        return {"ok": True, "plugins": [_plugin_json(view) for view in views]}


def _written(settings: Mapping[str, TomlValue]) -> list[str]:
    plugins = settings.get("plugins")
    enabled = plugins.get("enabled") if isinstance(plugins, dict) else None
    if not isinstance(enabled, list):
        return []
    return [entry for entry in enabled if isinstance(entry, str)]


def _plugin_json(view: PluginView) -> dict[str, Json]:
    return {
        "name": view.name,
        "root": view.root,
        "enabled": view.enabled,
        "entry": view.entry,
        "declared": view.declared,
        "handler": view.handler,
        "reaches": None if view.reaches is None else view.reaches.value,
        "sends": [*view.sends],
        "refused": [*view.refusals],
        "secrets": [*view.secrets],
        "mcp": None
        if view.mcp_url is None
        else {"url": view.mcp_url, "auth": view.mcp_auth, "sign_in": view.sign_in},
        "intents": [
            {
                "id": intent.id,
                "risk": intent.risk,
                "phrases": {lang.value: phrase for lang, phrase in intent.phrases.items()},
                "idle": intent.idle,
            }
            for intent in view.intents
        ],
        "problems": [*view.problems],
    }


def edit_of(operations: Sequence[SetOperation | ClearOperation]) -> Edit:
    return [
        SetValue(operation.path, operation.value)
        if isinstance(operation, SetOperation)
        else ClearValue(operation.path)
        for operation in operations
    ]


def refused(checked: Checked) -> dict[str, Json]:
    """`config_set`'s answer when nothing was written."""
    return {
        "ok": False,
        "error": "the settings have problems; nothing written",
        **_findings(checked),
    }


def _findings(checked: Checked) -> dict[str, Json]:
    return {"problems": [*checked.problems], "warnings": [*checked.warnings]}


def _json_table(table: Mapping[str, TomlValue]) -> dict[str, Json]:
    return {key: _json(value) for key, value in table.items()}


def _json(value: TomlValue) -> Json:
    match value:
        case dict():
            return _json_table(value)
        case list():
            return [_json(item) for item in value]
        case datetime.datetime() | datetime.date() | datetime.time():
            return value.isoformat()
        case _:
            return value
