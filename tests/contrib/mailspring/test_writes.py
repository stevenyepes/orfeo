"""Mailspring's writes carried out (D-206), the shipped manifests against a scripted
server: each acts on the thread in focus, reads the thread first for its undo, and is
never made when that undo cannot be; "deshaz" makes the undo kept; the trash is asked
first, naming the thread; a reply's words stay out of the history; and Mailspring at
Read Only refusing a write is told in the user's words, as the live server words it."""

import json
from collections.abc import Mapping
from dataclasses import replace

import pytest

from orfeo.adapters.mcp.schema import JsonSchemaCheck
from orfeo.application.execute import Answered, Asked, Executor, Failed, Handled
from orfeo.application.mcp import McpServers
from orfeo.application.ports import McpClient, McpPins
from orfeo.domain.catalog import Match
from orfeo.domain.history import VIA_FOCUS
from orfeo.domain.intent import Intent, Meta, MetaKind
from orfeo.domain.items import Item
from orfeo.domain.mcp import Json, ToolResult, ToolSpec, schema_hash
from orfeo.domain.plugins import Setting
from orfeo.domain.session import Reverse, Session
from orfeo.entrypoints.bootstrap import build_assembly
from tests.contrib.mailspring.test_manifests import MAIL, SCHEMAS, THREAD
from tests.contrib.mcp_manifests import PLUGINS
from tests.factories import make_focus_item
from tests.fakes import (
    FixedPins,
    ManualClock,
    MemoryHistory,
    ScriptedNotifier,
    ScriptedServer,
)
from tests.integration.test_cli_run import BUILTINS
from tests.unit.application.test_execute import executor

CATALOG = build_assembly([PLUGINS / "mailspring"], BUILTINS, enabled=[]).catalog
LIVE = [ToolSpec(name, schema) for name, schema in SCHEMAS.items()]
PINS = {name: schema_hash(schema) for name, schema in SCHEMAS.items()}
CONTRATO = Item("t1", "Contrato de diciembre", THREAD)
READ_ONLY = (
    "{\"error\":\"Access denied: 'write' operations require the 'Organize & Draft' access level,"
    + " but the current level is 'Read Only'. The user can change it in Mailspring's"
    + ' Preferences."}'
)


def by_meta(kind: MetaKind) -> Intent:
    return next(intent for intent in CATALOG if intent.action == Meta(kind))


UNDO, CONFIRM, FOCUS_ACT = (
    by_meta(k) for k in (MetaKind.UNDO, MetaKind.CONFIRM, MetaKind.FOCUS_ACT)
)


def answer(value: Json) -> ToolResult:
    """What Mailspring answers: the JSON in one text block."""
    return ToolResult(texts=(json.dumps(value),))


def thread(**fields: Json) -> ToolResult:
    """`get_thread`'s answer, as much of it as an undo reads."""
    found: dict[str, Json] = {
        "id": "t1",
        "subject": "Contrato de diciembre",
        "unread": True,
        "starred": False,
        "categories": [{"id": "all", "name": "Todos"}, {"id": "in", "name": "Inbox"}],
        "messages": [],
    }
    return answer({**found, **fields})


REFUSED = ToolResult(texts=(READ_ONLY,), is_error=True)


def servers(server: ScriptedServer) -> McpServers:
    def connect(plugin: object, table: Mapping[str, Setting]) -> tuple[McpClient, McpPins]:
        del plugin, table
        return server, FixedPins(PINS)

    built = McpServers(connect, JsonSchemaCheck())
    built.assemble(dict.fromkeys(MAIL.intents, MAIL.plugin), {}, CATALOG)
    return built


def writing(
    server: ScriptedServer,
    table: Mapping[str, Match],
    *,
    notifier: ScriptedNotifier | None = None,
    history: MemoryHistory | None = None,
) -> Executor:
    built = executor(
        table,
        catalog=CATALOG,
        notifier=notifier or ScriptedNotifier(None, None, None),
        history=history or MemoryHistory(),
    )
    return replace(built, clock=ManualClock(), mcp=servers(server), confirms=True)


def in_focus(item: Item = CONTRATO) -> Session:
    return Session().focused_on(make_focus_item(item))


def act(role: str, language: str = "es") -> Match:
    return Match(FOCUS_ACT, {"act": role}, language)


def said(intent_id: str, language: str = "es", **slots: str) -> Match:
    return Match(CATALOG.get(intent_id), slots, language)


ARCHIVED = answer({"archived": 1})
TO_INBOX: dict[str, Json] = {"threadIds": ["t1"], "labelsToAdd": ["all", "in"]}


def test_archivalo_reads_the_thread_archives_it_and_keeps_its_labels_for_deshaz() -> None:
    server = ScriptedServer(LIVE, answers=[thread(), ARCHIVED, answer({"updated": 1})])
    notifier, history = ScriptedNotifier(None, None), MemoryHistory()
    table = {"archívalo": act("archive"), "deshaz": Match(UNDO, {}, "es")}
    orfeo = writing(server, table, notifier=notifier, history=history)
    report = orfeo.run("archívalo", in_focus())
    done = report.execution
    assert isinstance(done, Handled)
    assert done.match.intent.id == "mail_archive"
    assert (done.said, done.on, done.reached) == ("Archivado.", CONTRATO, VIA_FOCUS)
    assert done.kept == Reverse("mailspring", "set_labels", TO_INBOX)
    assert server.calls == [
        ("get_thread", {"threadId": "t1"}),
        ("archive_threads", {"threadIds": ["t1"]}),
    ]
    assert notifier.calls == [("Orfeo", "«Contrato de diciembre». Archivado.")]
    assert (
        history.entries[-1].detail
        == f"{VIA_FOCUS}; via mail_archive; called mcp mailspring:archive_threads"
    )
    assert report.session.undoable == done.match
    undone = orfeo.run("deshaz", report.session)
    back = undone.execution
    assert isinstance(back, Handled)
    assert back.detail == "undo of mail_archive: called mcp mailspring:set_labels"
    assert back.told == "Deshecho"
    assert server.calls[-1] == ("set_labels", TO_INBOX)
    assert undone.session.undoable is None


def test_a_thread_that_cannot_be_read_first_is_not_touched() -> None:
    # No categories to put back: the archive is never called, and the server would fail
    # the test if it were.
    server = ScriptedServer(LIVE, answers=[thread(categories=[])])
    orfeo = writing(server, {"archívalo": act("archive")})
    done = orfeo.run("archívalo", in_focus()).execution
    assert isinstance(done, Failed)
    assert str(done.failure) == (
        "mcp mailspring:set_labels: no undo, so nothing was done:"
        + " before: nothing at categories[*].id in what was read before"
    )
    assert server.calls == [("get_thread", {"threadId": "t1"})]


@pytest.mark.parametrize(
    ("language", "told"),
    [
        ("es", "Mailspring no permite cambios: pon su acceso en Organize & Draft."),
        ("en", "Mailspring doesn't allow changes: set its access to Organize & Draft."),
    ],
)
def test_read_only_refusing_a_write_is_told_how_to_allow_it(language: str, told: str) -> None:
    server = ScriptedServer(LIVE, answers=[thread(), REFUSED])
    orfeo = writing(server, {"star it": act("star", language)})
    report = orfeo.run("star it", in_focus())
    done = report.execution
    assert isinstance(done, Failed)
    assert done.match.intent.id == "mail_star"
    assert done.shown == told
    assert str(done.failure).startswith("mcp mailspring:set_starred: the tool failed: ")
    assert report.session.undoable is None


def test_another_failure_of_the_server_is_not_told_as_read_only() -> None:
    failed = ToolResult(texts=('{"error":"Thread \'t1\' not found"}',), is_error=True)
    server = ScriptedServer(LIVE, answers=[thread(), failed])
    orfeo = writing(server, {"x": act("archive")})
    done = orfeo.run("x", in_focus()).execution
    assert isinstance(done, Failed)
    assert done.shown == "Mailspring no pudo hacerlo."


def test_marking_read_puts_back_whether_it_was_unread() -> None:
    server = ScriptedServer(
        LIVE, answers=[thread(unread=False), answer({"updated": 1}), answer({"updated": 1})]
    )
    table = {"márcalo como leído": act("mark_read"), "deshaz": Match(UNDO, {}, "es")}
    orfeo = writing(server, table)
    report = orfeo.run("márcalo como leído", in_focus())
    assert isinstance(report.execution, Handled)
    _ = orfeo.run("deshaz", report.session)
    assert server.calls[1:] == [
        ("set_unread", {"threadIds": ["t1"], "unread": False}),
        ("set_unread", {"threadIds": ["t1"], "unread": False}),
    ]


def test_deshaz_is_not_made_once_its_tool_changed_on_the_server() -> None:
    changed: dict[str, Json] = {**SCHEMAS["set_labels"], "required": ["threadIds", "labelsToAdd"]}
    later = [*(s for s in LIVE if s.name != "set_labels"), ToolSpec("set_labels", changed)]
    server = ScriptedServer(LIVE, later, answers=[thread(), ARCHIVED])
    table = {"archívalo": act("archive"), "deshaz": Match(UNDO, {}, "es")}
    orfeo = writing(server, table)
    report = orfeo.run("archívalo", in_focus())
    assert isinstance(report.execution, Handled)
    undone = orfeo.run("deshaz", report.session).execution
    assert isinstance(undone, Failed)
    assert "tool set_labels changed since pinned" in str(undone.failure)
    assert [name for name, _ in server.calls] == ["get_thread", "archive_threads"]


def test_the_trash_is_asked_first_naming_the_thread_and_made_once_confirmed() -> None:
    server = ScriptedServer(LIVE, answers=[answer({"trashed": 1})])
    notifier = ScriptedNotifier(None, None)
    table = {"bórralo": said("mail_trash"), "confirmo": Match(CONFIRM, {}, "es")}
    orfeo = writing(server, table, notifier=notifier)
    asked = orfeo.run("bórralo", in_focus())
    held = asked.execution
    assert isinstance(held, Asked)
    assert held.summary == 'mailspring trash_threads: threadIds ["t1"]'
    assert "Contrato de diciembre" in notifier.calls[0][1]
    assert server.calls == []
    confirmed = orfeo.run("confirmo", asked.session).execution
    assert isinstance(confirmed, Answered)
    assert server.calls == [("trash_threads", {"threadIds": ["t1"]})]


@pytest.mark.parametrize(
    ("said_", "language", "question"),
    [
        ("bórralo", "es", "¿Mandar «Contrato de diciembre» a la papelera?"),
        ("trash it", "en", "Move «Contrato de diciembre» to the trash?"),
    ],
)
def test_the_trash_asks_in_words_by_the_subject_and_still_states_the_call(
    said_: str, language: str, question: str
) -> None:
    notifier = ScriptedNotifier(None, None)
    orfeo = writing(ScriptedServer(LIVE), {said_: said("mail_trash", language)}, notifier=notifier)
    held = orfeo.run(said_, in_focus()).execution
    assert isinstance(held, Asked)
    assert held.ask == question
    summary, body = notifier.calls[0]
    assert summary == question
    assert 'mailspring trash_threads: threadIds ["t1"]' in body


def test_a_reply_is_a_draft_whose_words_stay_out_of_the_history() -> None:
    words = "sí, que el jueves"
    text = f"respóndele que {words}"
    server = ScriptedServer(LIVE, answers=[answer({"headerMessageId": "<d@x>", "threadId": "t1"})])
    history = MemoryHistory()
    orfeo = writing(server, {text: said("mail_reply_draft", body=words)}, history=history)
    done = orfeo.run(text, in_focus()).execution
    assert isinstance(done, Answered)
    untracked: dict[str, Json] = {"trackOpens": False, "trackLinks": False}
    assert server.calls == [("reply_to_thread", {"threadId": "t1", "body": words, **untracked})]
    entry = history.entries[-1]
    assert entry.intent_id == "mail_reply_draft"
    assert words not in entry.text
    assert "body" not in entry.slots
    assert words not in (entry.detail or "")
    assert words not in done.answer
