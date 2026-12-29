"""Intents that call an MCP tool (D-181): loaded as their plugin's, idle while they
cannot be called (D-151), shown by `orfeo match` without a call, never run yet."""

from collections.abc import Sequence
from datetime import UTC, datetime

import pytest

from orfeo.application.catalog import CatalogLoadError, load_sources
from orfeo.application.config import plugin_lines
from orfeo.application.execute import Executor, Failed
from orfeo.application.interpret import Interpretation, interpret
from orfeo.application.plugins import (
    UNCHECKED,
    McpIntents,
    NoHandler,
    Skipped,
    idling,
    mcp_intents,
    plugin_handlers,
)
from orfeo.application.ports import Failure, IntentHandler, ManifestProblem, SourceLoad
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.dates import SpanQuery
from orfeo.domain.history import HistoryEntry, Outcome
from orfeo.domain.intent import Command, Handler, Intent, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.mcp import McpAuth, McpBinding, McpServer
from orfeo.domain.plugins import Plugin, Setting
from orfeo.domain.providers import DataKind, Privacy, Trust
from orfeo.domain.session import Session
from orfeo.domain.slots import DateSlot, RefSlot, TextSlot
from tests.factories import make_intent
from tests.fakes import (
    MemoryHistory,
    NoMisroutes,
    NoPicks,
    ScriptedNotifier,
    ScriptedRunner,
    SteppingClock,
    TableMatcher,
)

SERVER = McpServer(url="http://127.0.0.1:2525/mcp")
MAIL = Plugin("mailspring", "/plugins/mail", (), enabled=True, mcp=SERVER)
SEARCH = McpBinding(tool="search_emails", args={"query": "{query}", "limit": 10})
MAIL_SEARCH = Intent(
    id="mail_search",
    risk=Risk.GREEN,
    action=SEARCH,
    slots={"query": TextSlot(name="query")},
    templates={Language.ES: ("busca correos de {query}",), Language.EN: ("find mail {query}",)},
)
LOCK = make_intent("lock", action=Command(("loginctl", "lock-session")), slots={}, templates={})


class FixedSource:
    def __init__(
        self,
        intents: Sequence[Intent],
        plugin: Plugin | None = None,
        problems: Sequence[ManifestProblem] = (),
    ) -> None:
        self._load: SourceLoad = SourceLoad(intents, problems, plugin)

    def load(self) -> SourceLoad:
        return self._load


def test_an_mcp_intent_is_its_plugin_s() -> None:
    loaded = load_sources([FixedSource([LOCK]), FixedSource([MAIL_SEARCH], MAIL)])
    assert loaded.mcp_intents == {"mail_search": MAIL}
    assert loaded.plugin_handlers == {}


def test_an_mcp_intent_from_a_source_without_a_plugin_is_a_problem() -> None:
    with pytest.raises(CatalogLoadError) as caught:
        _ = load_sources([FixedSource([MAIL_SEARCH])])
    assert caught.value.problems == (
        ManifestProblem(
            "mail_search", "an mcp intent is a plugin's: its directory needs a plugin.toml"
        ),
    )


def split(
    plugin: Plugin, privacy: Privacy | None = None, **settings: dict[str, Setting]
) -> McpIntents:
    catalog = Catalog([LOCK, MAIL_SEARCH])
    return mcp_intents(catalog, {"mail_search": plugin}, privacy or Privacy(), settings)


def test_an_enabled_allowed_plugin_s_intent_is_callable_but_idle_until_checked() -> None:
    found = split(MAIL)
    assert found.callable == {"mail_search": MAIL}
    assert found.skipped == []
    assert found.unchecked == [
        Skipped("mcp mailspring:search_emails", MAIL, UNCHECKED, "mail_search")
    ]
    catalog = idling(Catalog([LOCK, MAIL_SEARCH]), found.unchecked)
    assert catalog.idle == {"mail_search"}
    assert [intent.id for intent in catalog.runnable()] == ["lock"]


def skipped_reason(
    plugin: Plugin, privacy: Privacy | None = None, **settings: dict[str, Setting]
) -> str:
    found = split(plugin, privacy, **settings)
    assert (found.callable, found.unchecked) == ({}, [])
    (skip,) = found.skipped
    assert (skip.target, skip.intent, skip.shown) == (
        "mcp mailspring:search_emails",
        "mail_search",
        "mail_search (mcp mailspring:search_emails)",
    )
    assert idling(Catalog([LOCK, MAIL_SEARCH]), found.skipped).idle == {"mail_search"}
    return skip.reason


def test_an_intent_of_a_plugin_not_enabled_is_skipped_as_a_handler_is() -> None:
    plugin = Plugin("mailspring", "/plugins/mail", (), mcp=SERVER)
    assert skipped_reason(plugin) == "/plugins/mail is not in [plugins] enabled"


def test_an_intent_of_a_plugin_without_a_server_is_skipped() -> None:
    plugin = Plugin("mailspring", "/plugins/mail", ("python3", "h.py"), enabled=True)
    assert skipped_reason(plugin) == "plugin 'mailspring' has no [mcp] server"


def test_a_server_past_max_trust_plugin_is_refused_as_a_handler_is() -> None:
    lan = McpServer(url="http://192.168.1.5:2525/mcp")
    plugin = Plugin("mailspring", "/p", (), enabled=True, reaches=Trust.LAN, mcp=lan)
    assert skipped_reason(plugin) == (
        "plugin 'mailspring' reaches lan, but privacy.max_trust.plugin is local"
    )
    allowed = split(plugin, Privacy({DataKind.PLUGIN: Trust.LAN}))
    assert allowed.callable == {"mail_search": plugin}


def test_a_plugin_given_a_secret_it_does_not_declare_is_refused_too() -> None:
    reason = skipped_reason(MAIL, mailspring={"key": "env:MAIL_KEY"})
    assert reason.startswith("plugins.config.mailspring.key: a plugin is given a secret only")


def test_a_handler_of_a_plugin_with_only_a_server_fails_without_a_process() -> None:
    def spawn(plugin: Plugin, target: str, settings: object) -> IntentHandler:
        pytest.fail(f"spawned {target} of {plugin.name} with {settings}")

    found = plugin_handlers({"mailspring:x": MAIL}, spawn, Privacy())
    assert found.handlers == {"mailspring:x": NoHandler(MAIL, "mailspring:x")}
    assert found.skipped == [Skipped("mailspring:x", MAIL, "plugin 'mailspring' has no [handler]")]
    assert found.reaches == {}
    intent = make_intent("x", action=Handler("mailspring:x"), slots={}, templates={})
    assert found.handlers["mailspring:x"].resolve(Match(intent, {}, "es")) == Failure(
        "handler not run: plugin 'mailspring' has no [handler] command"
    )


def test_match_shows_the_call_and_never_makes_it() -> None:
    found = Match(MAIL_SEARCH, {"query": "Ana"}, "es")
    result = interpret("x", TableMatcher({"x": found}))
    assert result == Interpretation(found, None, call='search_emails {"query": "Ana", "limit": 10}')


def test_match_shows_a_ref_slot_left_to_the_focus_item_and_calls_without_it() -> None:
    read = Intent(
        id="mail_read",
        risk=Risk.GREEN,
        action=McpBinding(tool="get_thread", args={"id": "{thread}"}),
        slots={"thread": RefSlot(name="thread", kind="mail.thread@mailspring")},
        templates={},
    )
    found = Match(read, {}, "es")
    result = interpret("x", TableMatcher({"x": found}))
    assert result == Interpretation(
        found,
        None,
        note="thread: the mail.thread last read or picked (D-193)",
        call="get_thread {}",
    )


def executor(found: Match, history: MemoryHistory | None = None) -> Executor:
    return Executor(
        catalog=Catalog(
            [MAIL_SEARCH, found.intent] if found.intent != MAIL_SEARCH else [MAIL_SEARCH]
        ),
        matcher=TableMatcher({"x": found}),
        runner=ScriptedRunner(),
        notifier=ScriptedNotifier(),
        history=history or MemoryHistory(),
        misroutes=NoMisroutes(),
        picks=NoPicks(),
        clock=SteppingClock(),
    )


def test_an_mcp_intent_heard_fails_without_running_anything() -> None:
    found = Match(MAIL_SEARCH, {"query": "Ana"}, "es")
    done = executor(found).run("x", Session()).execution
    assert done == Failed(found, None, Failure("mcp search_emails: no MCP client"))


def test_an_mcp_intent_repeated_fails_the_same_way() -> None:
    repeat = Intent(
        id="repeat",
        risk=Risk.GREEN,
        action=Meta(MetaKind.REPEAT),
        templates={Language.ES: ("otra vez",), Language.EN: ("again",)},
    )
    entry = HistoryEntry(
        at=datetime(2026, 11, 30, 9, 0, tzinfo=UTC),
        text="busca correos de Ana",
        outcome=Outcome.RAN,
        intent_id="mail_search",
        language=Language.ES,
        slots={"query": "Ana"},
    )
    said = Match(repeat, {}, "es")
    done = executor(said, MemoryHistory(entry)).run("x", Session()).execution
    assert isinstance(done, Failed)
    assert (done.match.intent, done.failure) == (
        MAIL_SEARCH,
        Failure("mcp search_emails: no MCP client"),
    )
    assert done.via == said


def test_config_check_shows_where_a_plugin_s_server_is_and_never_its_token() -> None:
    server = McpServer(
        url="http://127.0.0.1:8765/mcp", auth=McpAuth.OAUTH, scopes=("read", "spend")
    )
    keyed = McpServer(url="http://127.0.0.1:2525/mcp", auth=McpAuth.BEARER, token="api_token")  # noqa: S106
    mail = Plugin("mail", "/p/mail", (), enabled=True, secrets=("api_token",), mcp=keyed)
    declared = [
        ("/p/demeteo", Plugin("demeteo", "/p/demeteo", (), enabled=True, mcp=server)),
        ("/p/mail", mail),
    ]
    lines, problems = plugin_lines(declared, Privacy(), {"mail": {"api_token": "env:TOKEN"}})
    assert ("plugins.demeteo.mcp", '"http://127.0.0.1:8765/mcp" (oauth ["read", "spend"])') in lines
    assert (
        "plugins.mail.mcp",
        '"http://127.0.0.1:2525/mcp" (bearer: plugins.config.mail.api_token)',
    ) in lines
    assert ("plugins.mail.config.api_token", '"env:TOKEN" (secret)') in lines
    assert problems == []
    _, unset = plugin_lines(declared, Privacy())
    assert unset == [
        "plugins.config.mail.api_token: auth 'bearer' needs the token's reference here,"
        + " 'env:VAR' or 'secret:attribute=value'; its tools will not be called"
    ]


KEYED = Plugin(
    "mailspring",
    "/plugins/mail",
    (),
    enabled=True,
    secrets=("api_token",),
    mcp=McpServer(url="http://127.0.0.1:2525/mcp", auth=McpAuth.BEARER, token="api_token"),  # noqa: S106
)


def test_a_bearer_server_s_intent_is_callable_only_once_config_toml_gives_its_reference() -> None:
    assert skipped_reason(KEYED) == (
        "plugins.config.mailspring.api_token: auth 'bearer' needs the token's reference here,"
        + " 'env:VAR' or 'secret:attribute=value'"
    )
    given = split(KEYED, mailspring={"api_token": "secret:service=mail"})
    assert given.callable == {"mail_search": KEYED}
    written = skipped_reason(KEYED, mailspring={"api_token": "sk-live-123"})
    assert written.startswith("plugins.config.mailspring.api_token: holds a secret")
    assert "sk-live" not in written


def test_a_server_only_plugin_s_handler_target_reaches_nowhere() -> None:
    lan = McpServer(url="http://192.168.1.5:2525/mcp")
    plugin = Plugin("mailspring", "/p", (), enabled=True, reaches=Trust.LAN, mcp=lan)

    def spawn(plugin: Plugin, target: str, settings: object) -> IntentHandler:
        pytest.fail(f"spawned {target} of {plugin.name} with {settings}")

    found = plugin_handlers({"mailspring:x": plugin}, spawn, Privacy({DataKind.PLUGIN: Trust.LAN}))
    assert found.handlers == {"mailspring:x": NoHandler(plugin, "mailspring:x")}
    assert found.reaches == {}


DATED = Intent(
    id="mail_dated",
    risk=Risk.GREEN,
    action=McpBinding(tool="search_emails", args={"query": "{when}"}),
    slots={
        "when": DateSlot(
            name="when",
            span=True,
            query=SpanQuery(
                since='since:"{hours} hours ago"', before=' before:"{hours} hours ago"'
            ),
        )
    },
    templates={},
)
FRIDAY = datetime(2026, 12, 4, 10, 30, tzinfo=UTC)


def test_match_shows_a_span_written_from_its_dates_now() -> None:
    found = Match(DATED, {"when": "ayer"}, "es")
    result = interpret("x", TableMatcher({"x": found}), now=FRIDAY)
    assert result == Interpretation(
        found,
        None,
        call='search_emails {"query": "since:\\"35 hours ago\\" before:\\"10 hours ago\\""}',
    )


def test_match_shows_why_a_span_cannot_be_written() -> None:
    found = Match(DATED, {"when": "mañana"}, "es")
    result = interpret("x", TableMatcher({"x": found}), now=FRIDAY)
    assert result == Interpretation(found, None, Failure("when: that span has not begun yet"))
