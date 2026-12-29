"""What the app's window shows and does, without a widget (D-213): the settings read
from the daemon, the changes not yet applied, the verdict on the last apply, the
plugins, the daemon's state and profile, and each provider's models. Every request
goes through the socket; the widgets only draw this and call it."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Protocol

from orfeo.adapters.ipc.async_client import Connected, Disconnected, Event, StreamItem
from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.entrypoints.app.answers import Answer, checked, problems, text, texts, warnings
from orfeo.entrypoints.app.inbox_model import Inbox
from orfeo.entrypoints.app.plugins_model import PluginInfo, plugins_of
from orfeo.entrypoints.app.providers_model import (
    PROBE_MODEL,
    Allowance,
    NewProvider,
    allowance,
    layer_probe,
)
from orfeo.entrypoints.app.settings_model import LAYERS, Draft, Snapshot
from orfeo.entrypoints.app.shell_model import DaemonState, Profiles, daemon_state, profiles_of
from orfeo.entrypoints.app.strings import Strings

MODELS_WITHIN = 8.0
"""`provider_models` gives a provider 5 s; the answer comes a little after."""


class Asker(Protocol):
    async def ask(
        self, request: dict[str, Json], *, within: float | None = None
    ) -> dict[str, object] | Failure: ...


class Changed(StrEnum):
    SETTINGS = "settings"
    DRAFT = "draft"
    VERDICT = "verdict"
    PLUGINS = "plugins"
    STATUS = "status"
    MODELS = "models"
    INBOX = "inbox"


type Listener = Callable[[Changed], None]
type Watcher = Callable[[StreamItem], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Verdict:
    """The daemon's word on the last change tried: its problems, which stop it, and its
    warnings, which do not; `applied` once written."""

    problems: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    applied: bool = False
    error: str | None = None
    """Why there is no verdict: the daemon did not answer, or refused the request."""


@dataclass(frozen=True, slots=True)
class Tested:
    """A new provider tried: its key's reference once in the keyring, its models or
    why not, and the layers the privacy policy lets it serve."""

    provider: NewProvider
    models: list[str] | Failure
    allowance: Allowance | None = None
    problems: tuple[str, ...] = ()


class Desk:
    def __init__(self, client: Asker, strings: Strings) -> None:
        self.client: Asker = client
        self.strings: Strings = strings
        self.snapshot: Snapshot | None = None
        self.settings_error: str | None = None
        self.draft: Draft = Draft()
        self.verdict: Verdict = Verdict()
        self.plugins: list[PluginInfo] = []
        self.plugins_error: str | None = None
        self.state: DaemonState = DaemonState(up=False, line=strings.get("status.connecting"))
        self.profiles: Profiles = Profiles(None, ())
        self.models: dict[str, list[str] | Failure] = {}
        self._listeners: list[Listener] = []
        self.inbox: Inbox = Inbox(client, lambda: self._tell(Changed.INBOX))
        """*Bandeja* (D-216): kept from the event stream, asked again when it reconnects."""
        self._watchers: list[Watcher] = []

    def listen(self, listener: Listener) -> Callable[[], None]:
        """Call `listener` on each change; the returned function stops it."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def watch(self, watcher: Watcher) -> None:
        """Hand each item of the event stream to `watcher` too, once the desk has taken
        it: another page's model (D-214) follows the same stream."""
        self._watchers.append(watcher)

    def _tell(self, changed: Changed) -> None:
        for listener in list(self._listeners):
            listener(changed)

    # --- reading -----------------------------------------------------------------

    async def refresh(self) -> None:
        """Everything again: settings, plugins, the daemon's state. Pending changes are
        kept; the models listed are asked for again when next shown."""
        await asyncio.gather(self.refresh_settings(), self.refresh_plugins(), self.refresh_status())

    async def refresh_settings(self) -> None:
        answer = await self.client.ask({"cmd": "config_get"})
        snapshot = answer if isinstance(answer, Failure) else Snapshot.of(answer)
        if isinstance(snapshot, Failure):
            self.settings_error = snapshot.message
        else:
            self.snapshot, self.settings_error = snapshot, None
            self.models.clear()
        self._tell(Changed.SETTINGS)

    async def refresh_plugins(self) -> None:
        answer = await self.client.ask({"cmd": "plugins"})
        found = answer if isinstance(answer, Failure) else plugins_of(answer)
        if isinstance(found, Failure):
            self.plugins_error = found.message
        else:
            self.plugins, self.plugins_error = found, None
        self._tell(Changed.PLUGINS)

    async def refresh_status(self) -> None:
        status = await self.client.ask({"cmd": "status"})
        self.state = daemon_state(status, self.strings)
        profiles = profiles_of(await self.client.ask({"cmd": "profile"}))
        if not isinstance(profiles, Failure):
            self.profiles = profiles
        self._tell(Changed.STATUS)

    async def switch_profile(self, name: str) -> Failure | None:
        profiles = profiles_of(await self.client.ask({"cmd": "profile", "name": name}))
        if isinstance(profiles, Failure):
            return profiles
        self.profiles = profiles
        self._tell(Changed.STATUS)
        return None

    async def provider_models(self, name: str, *, again: bool = False) -> list[str] | Failure:
        """A provider's models, kept until asked `again` or the settings change."""
        if not again and name in self.models:
            return self.models[name]
        answer = checked(
            await self.client.ask(
                {"cmd": "provider_models", "provider": name}, within=MODELS_WITHIN
            )
        )
        found = answer if isinstance(answer, Failure) else _models(answer)
        self.models[name] = found
        self._tell(Changed.MODELS)
        return found

    # --- changing ----------------------------------------------------------------

    def set(self, path: str, value: Json) -> None:
        if self.snapshot is not None:
            self.draft.set(self.snapshot, path, value)
            self._tell(Changed.DRAFT)

    def clear(self, path: str) -> None:
        if self.snapshot is not None:
            self.draft.clear(self.snapshot, path)
            self._tell(Changed.DRAFT)

    def drop(self, path: str) -> None:
        self.draft.drop(path)
        self._tell(Changed.DRAFT)

    def discard(self) -> None:
        self.draft.discard()
        self.verdict = Verdict()
        self._tell(Changed.DRAFT)
        self._tell(Changed.VERDICT)

    async def apply(self) -> Verdict:
        """«Validar y aplicar»: the pending changes checked, then written if the daemon
        finds no problem; the settings read again once written."""
        verdict = await self._change(self.draft.edit())
        if verdict.applied:
            self.draft.discard()
            self._tell(Changed.DRAFT)
            await self.refresh_settings()
            await self.refresh_plugins()
        return verdict

    async def _change(self, edit: list[Json]) -> Verdict:
        found = checked(await self.client.ask({"cmd": "config_check", "edit": edit}))
        if isinstance(found, Failure):
            return self._judged(Verdict(error=found.message))
        if found.get("valid") is not True:
            return self._judged(Verdict(tuple(problems(found)), tuple(warnings(found))))
        written = await self.client.ask({"cmd": "config_set", "edit": edit})
        if isinstance(written, Failure):
            return self._judged(Verdict(error=written.message))
        if written.get("ok") is not True:
            reasons = tuple(problems(written))
            error = None if reasons else text(written.get("error")) or "not applied"
            return self._judged(Verdict(reasons, tuple(warnings(written)), error=error))
        return self._judged(Verdict(warnings=tuple(warnings(written)), applied=True))

    def _judged(self, verdict: Verdict) -> Verdict:
        self.verdict = verdict
        self._tell(Changed.VERDICT)
        return verdict

    # --- a new provider ----------------------------------------------------------

    async def keep_key(self, provider: NewProvider, key: str) -> NewProvider | Failure:
        """The key into the keyring under the provider's name, and the provider with
        its reference. Nothing here keeps the key: the caller has already let go of it."""
        answer = checked(
            await self.client.ask(
                {"cmd": "secret_store", "name": provider.name.strip(), "value": key}
            )
        )
        if isinstance(answer, Failure):
            return answer
        reference = text(answer.get("reference"))
        if reference is None:
            return Failure("the daemon kept the key but gave no reference")
        return replace(provider, reference=reference)

    async def test_provider(self, provider: NewProvider) -> Tested:
        """«Probar»: its models, listed by the daemon, then each layer checked with it,
        so the privacy policy's word on it is the daemon's."""
        answer = await self.client.ask(
            {"cmd": "provider_models", "candidate": provider.candidate()}, within=MODELS_WITHIN
        )
        if isinstance(answer, Failure):
            return Tested(provider, answer)
        if answer.get("ok") is not True:
            reason = Failure(text(answer.get("error")) or "the provider cannot be tried")
            return Tested(provider, reason, problems=tuple(problems(answer)))
        models = _models(answer)
        probe = models[0] if models else PROBE_MODEL
        baseline = await self._problems(provider.edit())
        if isinstance(baseline, Failure):
            return Tested(provider, models)
        layers = await asyncio.gather(
            *(self._problems(layer_probe(provider, layer, probe)) for layer in LAYERS)
        )
        probes = {
            layer: found
            for layer, found in zip(LAYERS, layers, strict=True)
            if not isinstance(found, Failure)
        }
        return Tested(provider, models, allowance(baseline, probes), tuple(baseline))

    async def save_provider(self, provider: NewProvider) -> Verdict:
        verdict = await self._change(provider.edit())
        if verdict.applied:
            await self.refresh_settings()
        return verdict

    async def _problems(self, edit: list[Json]) -> list[str] | Failure:
        found = checked(await self.client.ask({"cmd": "config_check", "edit": edit}))
        return found if isinstance(found, Failure) else problems(found)

    # --- the event stream --------------------------------------------------------

    async def heard(self, item: StreamItem) -> None:
        """What the event stream brought: the daemon back (everything asked again), gone,
        or a change made elsewhere (an edit of config.toml, a profile said aloud)."""
        await self.inbox.heard(item)
        match item:
            case Connected():
                await self.refresh()
            case Disconnected(reason=reason):
                self.state = DaemonState(
                    up=False, line=self.strings.get("status.down"), detail=reason
                )
                self._tell(Changed.STATUS)
            case Event(name="reloaded"):
                await self.refresh()
            case Event(name="profile" | "wake_word"):
                await self.refresh_status()
            case Event(name="sign_in_needed"):
                await self.refresh_plugins()
            case Event():
                pass
        for watcher in list(self._watchers):
            await watcher(item)


def _models(answer: Answer) -> list[str]:
    return texts(answer.get("models"))
