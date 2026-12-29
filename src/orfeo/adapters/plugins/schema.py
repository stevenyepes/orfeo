"""The shapes a plugin gives Orfeo: its `plugin.toml`, and its handler's answer (D-119)."""

from typing import ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, model_validator

from orfeo.application.ports import Failure, Reply, Steps
from orfeo.domain.items import Item, items_problems, kind_problem, qualified
from orfeo.domain.mcp import CALL_TIMEOUT
from orfeo.domain.plugins import DEFAULT_TIMEOUT
from orfeo.domain.search import Source
from orfeo.domain.trouble import PluginFault, PluginTrouble
from orfeo.domain.web import link_problems

REPLY_LIMIT = 2000
"""A reply is shown in the OSD or a toast, like a built-in handler's (D-073)."""
ERROR_LIMIT = 120
"""A plugin's own reason for failing reaches the OSD; only its start is shown."""
SOURCES_LIMIT = 10
"""As many sources as a web answer may name (D-127's results, at most 10; D-154)."""
SOURCE_URL_LIMIT = 2000
"""A source opens as `open_link`, whose link is at most this long (D-127)."""
SOURCE_TITLE_LIMIT = 300
"""A title past this is no title; the panel shows its first 120 characters (D-144)."""


class _Strict(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, strict=True)


class HandlerDoc(_Strict):
    command: list[str]
    timeout_seconds: float = DEFAULT_TIMEOUT


class RefusedDoc(_Strict):
    """`[mcp.refused]` (D-206): a refusal of the server's own, by what its error says,
    and what the user is told of it."""

    contains: str
    es: str
    en: str


class McpServerDoc(_Strict):
    """`[mcp]` (D-181): the server whose tools the plugin's `mcp:` manifests call."""

    url: str
    auth: Literal["none", "oauth", "bearer"] = "none"
    token: str | None = None
    scopes: list[str] = []
    timeout_seconds: float = CALL_TIMEOUT
    refused: RefusedDoc | None = None


type TrustName = Literal["local", "lan", "cloud"]
type KindName = Literal[
    "audio", "screenshot", "transcript", "clipboard", "desktop", "search", "plugin", "session"
]


class NetworkDoc(_Strict):
    """`[network]` (D-134): how far the handlers send data, and any kind they read on
    their own beyond the match. Left out, nothing leaves the machine."""

    reaches: TrustName = "local"
    sends: list[KindName] = []


class SettingsDoc(_Strict):
    """`[settings]` (D-161): the top-level keys of `[plugins.config.<name>]` that hold a
    secret, each written there only as a reference."""

    secrets: list[str] = []


class PluginDoc(_Strict):
    """`plugin.toml`."""

    name: str
    handler: HandlerDoc | None = None
    mcp: McpServerDoc | None = None
    network: NetworkDoc = NetworkDoc()
    settings: SettingsDoc = SettingsDoc()


class SourceDoc(_Strict):
    """Where a reply came from (D-154): an http or https link, and its title."""

    url: str
    title: str = ""


class ItemDoc(_Strict):
    """A thing a reply lists for a plan's later step to act on (D-178): its id, which
    only a handler sees again, and its label, which the model and the user see; its
    kind, bare, which the plugin's name qualifies (D-182). One without a kind is shown
    but never picked."""

    id: str
    label: str
    kind: str | None = None


class AnswerDoc(_Strict):
    """What a plugin's handler prints on stdout: exactly one of `argv`, `steps`,
    `reply` or `error`. Nothing in it can name a risk: that is the manifest's alone."""

    argv: list[str] | None = None
    steps: list[list[str]] | None = None
    summary: str | None = None
    reply: str | None = None
    toast: str | None = None
    sources: list[SourceDoc] | None = None
    items: list[ItemDoc] | None = None
    error: str | None = None

    @model_validator(mode="after")
    def _one_answer(self) -> Self:
        problems: list[str] = []
        given = [k for k in ("argv", "steps", "reply", "error") if getattr(self, k) is not None]
        if len(given) != 1:
            problems.append(f"exactly one of argv, steps, reply, error; got {given or 'none'}")
        if self.summary is not None and self.steps is None:
            problems.append("summary: only with steps")
        if self.toast is not None and self.reply is None:
            problems.append("toast: only with reply")
        if self.sources is not None and self.reply is None:
            problems.append("sources: only with reply")
        if self.items is not None and self.reply is None:
            problems.append("items: only with reply")
        if self.items is not None and self.toast is not None:
            # A private reply is kept from the model, and its items with it (D-178).
            problems.append("items: not with toast")
        problems.extend(_sources_problems(self.sources or []))
        problems.extend(items_problems(self._items("plugin")))
        problems.extend(
            f"items.{n}.kind: {problem}"
            for n, item in enumerate(self.items or ())
            if item.kind is not None and (problem := kind_problem(item.kind)) is not None
        )
        argvs = [("argv", self.argv)] if self.argv is not None else []
        argvs.extend((f"steps.{n}", argv) for n, argv in enumerate(self.steps or ()))
        if self.steps == []:
            problems.append("steps: must not be empty")
        for where, argv in argvs:
            problems.extend(f"{where}: {problem}" for problem in _argv_problems(argv))
        for where, text in (("reply", self.reply), ("toast", self.toast)):
            if text is not None and not text.strip():
                problems.append(f"{where}: must not be empty")
            elif text is not None and len(text) > REPLY_LIMIT:
                problems.append(f"{where}: longer than {REPLY_LIMIT} characters")
        if problems:
            raise ValueError("; ".join(problems))
        return self

    def to_answer(self, plugin: str) -> tuple[str, ...] | Steps | Reply | Failure:
        if self.argv is not None:
            return tuple(self.argv)
        if self.steps is not None:
            return Steps(tuple(tuple(argv) for argv in self.steps), self.summary)
        if self.reply is not None:
            sources = tuple(Source(s.url, s.title) for s in self.sources or ())
            return Reply(self.reply, self.toast, sources, self._items(plugin))
        said = " ".join((self.error or "").split())
        if len(said) > ERROR_LIMIT:
            said = f"{said[: ERROR_LIMIT - 1]}…"
        # An error is written for the user, in their language (plugin_kit's `error`).
        return Failure(
            f"plugin {plugin}: {said or 'failed'}",
            said=said,
            told=PluginTrouble(plugin, PluginFault.FAILED),
        )

    def _items(self, plugin: str) -> tuple[Item, ...]:
        return tuple(
            Item(item.id, item.label, "" if item.kind is None else qualified(item.kind, plugin))
            for item in self.items or ()
        )


def _sources_problems(sources: list[SourceDoc]) -> list[str]:
    problems: list[str] = []
    if len(sources) > SOURCES_LIMIT:
        problems.append(f"sources: more than {SOURCES_LIMIT}")
    for n, source in enumerate(sources):
        if len(source.url) > SOURCE_URL_LIMIT:
            problems.append(f"sources.{n}.url: longer than {SOURCE_URL_LIMIT} characters")
        else:
            problems.extend(f"sources.{n}.url: {problem}" for problem in link_problems(source.url))
        if len(source.title) > SOURCE_TITLE_LIMIT:
            problems.append(f"sources.{n}.title: longer than {SOURCE_TITLE_LIMIT} characters")
    return problems


def _argv_problems(argv: list[str]) -> list[str]:
    problems: list[str] = []
    if not argv or not argv[0]:
        problems.append("must start with a program")
    if any("\0" in part for part in argv):
        problems.append("must not contain NUL")
    return problems
