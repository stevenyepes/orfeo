"""The Mailspring plugin (D-181): two read-only tools of the MCP server built into
Mailspring, as reviewed manifests. Each manifest fits its tool's input schema, each
phrase reaches its intent ahead of the built-in ones, and each result reads as the
server writes it. No server runs: the schemas and results below are copied from a live
`tools/list` and from results' shapes, and `orfeo mcp pin` checks the live ones."""

import json
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from orfeo.domain.catalog import Match
from orfeo.domain.intent import Risk
from orfeo.domain.items import Item, Need, Role
from orfeo.domain.language import Language
from orfeo.domain.mcp import (
    READ_WORDS,
    Json,
    McpAuth,
    NeedReader,
    TodoRead,
    ToolRead,
    ToolResult,
    read_result,
    render_args,
)
from orfeo.domain.needs import GLANCE_LIMIT, glance_text, needs_reply
from orfeo.domain.offers import offerable, offers_for
from orfeo.domain.providers import Trust
from orfeo.domain.slots import ChoiceSlot, RefSlot
from tests.contrib.mcp_manifests import PLUGINS, binding, load, mapping_problems, matcher
from tests.fakes import START

DRAFT_7 = "http://json-schema.org/draft-07/schema#"


def tool_schema(properties: dict[str, Json], required: list[Json]) -> dict[str, Json]:
    return {"$schema": DRAFT_7, "type": "object", "properties": properties, "required": required}


TEXT: Json = {"type": "string"}
SCHEMAS: dict[str, dict[str, Json]] = {
    "search_mail": tool_schema(
        {
            "query": TEXT,
            "filter": {"type": "object", "additionalProperties": {}},
            "accountId": TEXT,
            "limit": {"type": "number", "default": 150},
            "offset": {"type": "number", "default": 0},
        },
        [],
    ),
    "get_thread": tool_schema({"threadId": TEXT}, ["threadId"]),
}
IDS: Json = {"type": "array", "items": TEXT}
FLAG: Json = {"type": "boolean"}
# The tools that change the mailbox (D-206), as the live `tools/list` gives them.
WRITES: dict[str, dict[str, Json]] = {
    "archive_threads": tool_schema({"threadIds": IDS}, ["threadIds"]),
    "trash_threads": tool_schema({"threadIds": IDS}, ["threadIds"]),
    "set_unread": tool_schema({"threadIds": IDS, "unread": FLAG}, ["threadIds", "unread"]),
    "set_starred": tool_schema({"threadIds": IDS, "starred": FLAG}, ["threadIds", "starred"]),
    "set_labels": tool_schema(
        {"threadIds": IDS, "labelsToAdd": IDS, "labelsToRemove": IDS}, ["threadIds"]
    ),
    "reply_to_thread": tool_schema(
        {
            "threadId": TEXT,
            "body": TEXT,
            "type": {"default": "reply", "type": "string", "enum": ["reply", "reply-all"]},
            "attachments": {"type": "array", "items": {"type": "object"}},
            "trackOpens": FLAG,
            "trackLinks": FLAG,
        },
        ["threadId", "body"],
    ),
}
SCHEMAS.update(WRITES)
SENDING = {"send_draft", "schedule_send", "cancel_scheduled_send", "create_draft"}
"""What would send mail or write a new one to anyone: never mapped (D-206)."""

YESTERDAY = 'in:inbox since:"48 hours ago" before:"24 hours ago"'
THIS_WEEK = 'in:inbox since:"this week"'
LAST_WEEK = 'in:inbox since:"2 weeks ago" before:"1 week ago"'
SPANS = {
    'in:inbox since:"24 hours ago"',
    YESTERDAY,
    THIS_WEEK,
    LAST_WEEK,
    'in:inbox since:"7 days ago"',
}

THREAD = "mail.thread@mailspring"
STAMP = "2026-11-30T14:02:00.000Z"
MAIL = load("mailspring")
MATCHER = matcher("mailspring")


def thread(thread_id: str, subject: str | None) -> dict[str, Json]:
    """A conversation as `search_mail` lists it; one without a subject has none."""
    found: dict[str, Json] = {
        "id": thread_id,
        "unread": True,
        "starred": False,
        "lastMessageReceivedTimestamp": STAMP,
        "participantCount": 2,
        "attachmentCount": 0,
        "accountId": "a1",
        "categories": [{"id": "c1", "name": "INBOX"}],
        "messageCount": None,
    }
    if subject is not None:
        found["subject"] = subject
    return found


def as_text(value: Json) -> ToolResult:
    """What the server answers: the JSON in one text block, no structured content."""
    return ToolResult(texts=(json.dumps(value, ensure_ascii=False),))


def read(intent_id: str, result: ToolResult, language: Language = Language.ES) -> ToolRead:
    return read_result(binding(MAIL.intents[intent_id]).result, result, language)


def test_the_server_is_mailsprings_own_on_this_machine_with_a_token_from_the_config() -> None:
    # It searches the mail's own server, so the words said reach the cloud (D-242).
    server = MAIL.plugin.mcp
    assert server is not None
    assert (server.url, server.auth, server.token, server.scopes) == (
        "http://127.0.0.1:2587/mcp",
        McpAuth.BEARER,
        "token",
        (),
    )
    assert (MAIL.plugin.name, MAIL.plugin.reaches, MAIL.plugin.secrets, MAIL.plugin.command) == (
        "mailspring",
        Trust.CLOUD,
        ("token",),
        (),
    )


def test_a_call_outlasts_mailspring_s_own_waits_on_the_mail_server() -> None:
    """D-242: 15 s for a search, 20 s for a body not downloaded yet."""
    server = MAIL.plugin.mcp
    assert server is not None
    assert server.timeout_seconds > 20


def test_each_intent_s_risk_tools_and_whether_it_reads_third_party_text() -> None:
    assert {
        intent_id: (intent.risk, binding(intent).tools(), binding(intent).result.external)
        for intent_id, intent in MAIL.intents.items()
    } == {
        "mail_unread": (Risk.GREEN, ("search_mail",), True),
        "mail_search": (Risk.GREEN, ("search_mail",), True),
        "mail_recent": (Risk.GREEN, ("search_mail",), True),
        "mail_read": (Risk.GREEN, ("get_thread",), True),
        "mail_period": (Risk.GREEN, ("search_mail",), True),
        "mail_dated": (Risk.GREEN, ("search_mail",), True),
        "mail_digest": (Risk.GREEN, ("search_mail",), True),
        "mail_later": (Risk.YELLOW, ("get_thread",), True),
        "mail_archive": (Risk.YELLOW, ("archive_threads", "get_thread", "set_labels"), False),
        "mail_mark_read": (Risk.GREEN, ("set_unread", "get_thread"), False),
        "mail_star": (Risk.GREEN, ("set_starred", "get_thread"), False),
        "mail_reply_draft": (Risk.YELLOW, ("reply_to_thread",), False),
        "mail_trash": (Risk.RED, ("trash_threads",), False),
    }


def test_no_manifest_sends_mail_or_writes_a_new_one() -> None:
    # Mailspring lists send_draft and schedule_send at every access level (D-206).
    used = {tool for intent in MAIL.intents.values() for tool in binding(intent).tools()}
    assert used & SENDING == set()
    assert "type" not in binding(MAIL.intents["mail_reply_draft"]).args


@pytest.mark.parametrize(
    ("intent_id", "tool", "arguments"),
    [
        ("mail_archive", "archive_threads", {"threadIds": ["t1"]}),
        ("mail_mark_read", "set_unread", {"threadIds": ["t1"], "unread": False}),
        ("mail_star", "set_starred", {"threadIds": ["t1"], "starred": True}),
        ("mail_trash", "trash_threads", {"threadIds": ["t1"]}),
        (
            "mail_reply_draft",
            "reply_to_thread",
            {"threadId": "t1", "body": "sí, el jueves", "trackOpens": False, "trackLinks": False},
        ),
    ],
)
def test_each_write_acts_on_the_one_thread_picked(
    intent_id: str, tool: str, arguments: dict[str, Json]
) -> None:
    intent = MAIL.intents[intent_id]
    assert (intent.acts_on, binding(intent).tool) == (THREAD, tool)
    slots = {"thread": "t1", "body": "sí, el jueves"}
    rendered = binding(intent).render({k: v for k, v in slots.items() if k in intent.slots})
    assert rendered == arguments


def test_the_reply_s_words_are_private_and_never_tidied_by_a_model() -> None:
    reply = MAIL.intents["mail_reply_draft"]
    assert reply.private_slots == frozenset({"body"})
    assert reply.risk is Risk.YELLOW
    assert reply.role is Role.REPLY_DRAFT
    assert all(not intent.private_slots for i, intent in MAIL.intents.items() if i != reply.id)


@pytest.mark.parametrize(
    ("intent_id", "before", "undo"),
    [
        (
            "mail_archive",
            {"categories": [{"id": "all", "name": "Todos"}, {"id": "in", "name": "Inbox"}]},
            ("set_labels", {"threadIds": ["t1"], "labelsToAdd": ["all", "in"]}),
        ),
        ("mail_mark_read", {"unread": True}, ("set_unread", {"threadIds": ["t1"], "unread": True})),
        (
            "mail_mark_read",
            {"unread": False},
            ("set_unread", {"threadIds": ["t1"], "unread": False}),
        ),
        ("mail_star", {"starred": False}, ("set_starred", {"threadIds": ["t1"], "starred": False})),
    ],
)
def test_each_undo_puts_back_what_the_thread_had_just_before(
    intent_id: str, before: dict[str, Json], undo: tuple[str, dict[str, Json]]
) -> None:
    found = binding(MAIL.intents[intent_id]).undo
    assert found is not None
    assert found.before is not None
    assert found.before.tool == "get_thread"
    assert render_args(found.before.args, {"thread": "t1"}) == {"threadId": "t1"}
    assert (found.tool, render_args(found.args, {"thread": "t1"}, before=before)) == undo


def test_the_trash_and_the_reply_have_no_undo_and_are_never_offered() -> None:
    for intent_id in ("mail_trash", "mail_reply_draft"):
        intent = MAIL.intents[intent_id]
        assert binding(intent).undo is None
        assert not offerable(intent)
    assert MAIL.intents["mail_trash"].offer == {}


@pytest.mark.parametrize(
    ("said", "intent", "slots"),
    [
        ("archívalo", "focus_act", {"act": "archive"}),
        ("archiva ese correo", "mail_archive", {}),
        ("archive it", "focus_act", {"act": "archive"}),
        ("archive that email", "mail_archive", {}),
        ("márcalo como leído", "focus_act", {"act": "mark_read"}),
        ("marca ese correo como leído", "mail_mark_read", {}),
        ("mark it read", "focus_act", {"act": "mark_read"}),
        ("mark that email as read", "mail_mark_read", {}),
        ("destácalo", "focus_act", {"act": "star"}),
        ("márcalo con estrella", "focus_act", {"act": "star"}),
        ("marca ese correo con estrella", "mail_star", {}),
        ("star it", "focus_act", {"act": "star"}),
        ("bórralo", "mail_trash", {}),
        ("a la papelera", "mail_trash", {}),
        ("mándalo a la papelera", "mail_trash", {}),
        ("borra ese correo", "mail_trash", {}),
        ("trash it", "mail_trash", {}),
        ("delete that email", "mail_trash", {}),
        ("respóndele que sí, que el jueves", "mail_reply_draft", {"body": "sí, que el jueves"}),
        ("contéstale que no puedo ir", "mail_reply_draft", {"body": "no puedo ir"}),
        (
            "responde a ese correo diciendo que llego tarde",
            "mail_reply_draft",
            {"body": "llego tarde"},
        ),
        ("reply that I'll be there", "mail_reply_draft", {"body": "I'll be there"}),
        ("reply to that email saying yes thanks", "mail_reply_draft", {"body": "yes thanks"}),
        ("la tres archívala", "item_act", {"number": "3", "act": "archive"}),
        ("la dos márcala como leída", "item_act", {"number": "2", "act": "mark_read"}),
        ("number one star it", "item_act", {"number": "1", "act": "star"}),
        ("deshaz", "undo", {}),
    ],
)
def test_a_write_is_heard_on_the_thread_in_focus_or_a_listed_one(
    said: str, intent: str, slots: dict[str, object]
) -> None:
    found = MATCHER.match(said)
    assert isinstance(found, Match), said
    assert (found.intent.id, found.slots) == (intent, slots)


@pytest.mark.parametrize("intent_id", sorted(MAIL.intents))
def test_each_manifest_fits_its_tool_s_schema(intent_id: str) -> None:
    assert mapping_problems(MAIL.intents[intent_id], SCHEMAS) == []


def test_a_mapping_the_tool_does_not_take_is_found() -> None:
    schema = {**SCHEMAS, "search_mail": tool_schema({"query": TEXT}, ["query"])}
    assert mapping_problems(MAIL.intents["mail_unread"], schema) == [
        "mcp.args.limit: the tool takes no argument 'limit'"
    ]


def test_the_listings_are_fixed_searches_needing_no_account_or_folder() -> None:
    assert binding(MAIL.intents["mail_unread"]).render({}) == {
        "query": "in:inbox is:unread",
        "limit": 50,
    }
    assert binding(MAIL.intents["mail_recent"]).render({}) == {"query": "in:inbox", "limit": 10}


@pytest.mark.parametrize(
    ("said", "intent", "slots"),
    [
        ("tengo correos sin leer", "mail_unread", {}),
        ("¿tengo correo nuevo?", "mail_unread", {}),
        ("qué correos tengo sin leer", "mail_unread", {}),
        ("¿qué correos tengo?", "mail_unread", {}),
        ("cuáles emails hay", "mail_unread", {}),
        ("what emails do i have", "mail_unread", {}),
        ("which mail have i got", "mail_unread", {}),
        ("revisa el correo", "mail_unread", {}),
        ("muéstrame mis correos nuevos", "mail_unread", {}),
        ("do i have any unread email", "mail_unread", {}),
        ("check my mail", "mail_unread", {}),
        (
            "busca correos sobre la factura de la luz",
            "mail_search",
            {"query": "la factura de la luz"},
        ),
        ("busca correos de Ana", "mail_search", {"query": "Ana"}),
        ("búscame el correo sobre el arriendo", "mail_search", {"query": "el arriendo"}),
        (
            "search my mail for the electricity bill",
            "mail_search",
            {"query": "the electricity bill"},
        ),
        ("find my emails from Ana", "mail_search", {"query": "Ana"}),
        (
            "busca correo sobre la factura de la luz",
            "mail_search",
            {"query": "la factura de la luz"},
        ),
        ("correo sobre Blacksea", "mail_search", {"query": "Blacksea"}),
        ("cuáles correos tengo de Sura", "mail_search", {"query": "Sura"}),
        ("emails about the invoice", "mail_search", {"query": "the invoice"}),
        ("which emails do I have from Sura", "mail_search", {"query": "Sura"}),
        ("cuáles son mis últimos correos", "mail_recent", {}),
        ("qué me ha llegado al correo", "mail_recent", {}),
        ("what are my latest emails", "mail_recent", {}),
        ("show me my recent mail", "mail_recent", {}),
        ("qué correos me llegaron ayer", "mail_period", {"period": YESTERDAY}),
        ("muéstrame los correos de esta semana", "mail_period", {"period": THIS_WEEK}),
        ("what emails came in yesterday", "mail_period", {"period": YESTERDAY}),
        ("resúmeme los correos de ayer", "mail_digest", {"period": YESTERDAY}),
        ("de qué tratan los correos de esta semana", "mail_digest", {"period": THIS_WEEK}),
        ("summarize my emails from last week", "mail_digest", {"period": LAST_WEEK}),
        (
            "busca correos sobre la semana pasada",
            "mail_search",
            {"query": "la semana pasada"},
        ),
        ("léeme ese correo", "mail_read", {}),
        ("¿qué dice ese mensaje?", "mail_read", {}),
        ("read me that email", "mail_read", {}),
        ("what does that email say", "mail_read", {}),
        ("recuérdame ese correo mañana", "mail_later", {"when": "mañana"}),
        ("recuérdame ese correo", "mail_later", {}),
        (
            "recuérdame ese correo el viernes a las 10 de la mañana",
            "mail_later",
            {"when": "el viernes a las 10 de la mañana"},
        ),
        ("recuérdame ese correo en 2 horas", "mail_later", {"when": "en 2 horas"}),
        ("déjame ese correo para el lunes", "mail_later", {"when": "el lunes"}),
        ("remind me about that email tomorrow", "mail_later", {"when": "tomorrow"}),
        (
            "snooze that email until friday at 9 am",
            "mail_later",
            {"when": "friday at 9 am"},
        ),
        ("más tarde", "later", {}),
        ("recuérdamelo mañana", "later", {"when": "mañana"}),
        ("remind me later", "later", {}),
    ],
)
def test_a_phrase_reaches_its_intent_ahead_of_the_built_in_ones(
    said: str, intent: str, slots: dict[str, object]
) -> None:
    found = MATCHER.match(said)
    assert isinstance(found, Match)
    assert (found.intent.id, found.slots) == (intent, slots)


@pytest.mark.parametrize(
    ("said", "intent"),
    [("léelo", "answer_say"), ("read it", "answer_say"), ("eso no", "misroute")],
)
def test_a_bare_pronoun_stays_with_the_built_in_intent(said: str, intent: str) -> None:
    found = MATCHER.match(said)
    assert isinstance(found, Match)
    assert found.intent.id == intent


def test_a_search_sends_the_words_as_said_and_nothing_spliced_in() -> None:
    search = MAIL.intents["mail_search"]
    assert set(search.slots) == {"query"}
    assert binding(search).render({"query": "from:ana OR factura"}) == {
        "query": "from:ana OR factura",
        "limit": 20,
    }


def test_unread_conversations_are_items_by_subject_and_one_without_a_subject_is_skipped() -> None:
    result = as_text(
        [thread("t1", "Factura de octubre"), thread("t2", None), thread("t3", "Reunión\n")]
    )
    assert read("mail_unread", result) == ToolRead(
        (
            Item("t1", "Factura de octubre", THREAD, version=STAMP),
            Item("t3", "Reunión", THREAD, version=STAMP),
        ),
        "Correos sin leer: 2. Factura de octubre; Reunión",
        result.texts[0],
        skipped=1,
    )
    assert read("mail_unread", as_text([]), Language.EN).said == "You have no unread mail."


def test_recent_mail_is_one_item_per_conversation() -> None:
    result = as_text([thread("t1", "Re: Factura de octubre"), thread("t2", "Reunión")])
    found = read("mail_recent", result, Language.EN)
    assert found.items == (
        Item("t1", "Re: Factura de octubre", THREAD),
        Item("t2", "Reunión", THREAD),
    )
    assert found.said == "Your latest mail: Re: Factura de octubre; Reunión"


def message(sender: str | None, date: str, body: str) -> dict[str, Json]:
    """A message as `get_thread` gives it: `from` a list, `body` HTML."""
    found: dict[str, Json] = {"id": f"m-{date}", "date": date, "body": body, "snippet": ""}
    found["from"] = [] if sender is None else [{"name": sender, "email": "ana@example.com"}]
    return found


def test_a_conversation_is_read_out_as_its_latest_message_in_plain_text() -> None:
    read_thread = MAIL.intents["mail_read"]
    assert read_thread.slots == {"thread": RefSlot(name="thread", kind=THREAD)}
    assert all("{thread}" not in t for ts in read_thread.templates.values() for t in ts)
    assert binding(read_thread).render({"thread": "t1"}) == {"threadId": "t1"}
    assert binding(read_thread).result.aloud
    html = (
        "<html><head><style>p {color: red}</style></head><body>"
        + "<p>¿Firmas el contrato&nbsp;de diciembre?</p><p>Adjunto&#160;el PDF.</p></body></html>"
    )
    messages: list[Json] = [
        message("Ana", "2026-11-28", "<p>Primero</p>"),
        message("Ana", "2026-11-29", "<p>Segundo</p>"),
        message(None, "2026-11-29", "<p>Un borrador sin remitente</p>"),
        message("Luis", "2026-11-30", "Claro, lo reviso."),
        message("Ana", "2026-12-01", html),
    ]
    result = as_text({**thread("t1", "Contrato"), "messages": messages})
    latest = "Ana: ¿Firmas el contrato de diciembre? Adjunto el PDF."
    assert read("mail_read", result) == ToolRead(said=latest, text=latest)


def test_a_message_from_a_sender_without_a_display_name_is_read_without_one() -> None:
    nameless = message("Ana", "2026-12-01", "<p>Hola</p>")
    nameless["from"] = [{"name": None, "email": "info@example.com"}]
    result = as_text({**thread("t1", "Aviso"), "messages": [nameless]})
    assert read("mail_read", result) == ToolRead(said="Hola", text="Hola")


def test_a_message_with_none_of_its_fields_is_left_out() -> None:
    empty: dict[str, Json] = {"from": [], "date": None, "body": "<p> </p>"}
    result = as_text({**thread("t1", "Aviso"), "messages": [empty]})
    assert (
        read("mail_read", result).failure == "no entry of the result has the fields its text names"
    )


def test_a_long_message_is_shown_whole_and_its_first_words_said() -> None:
    long = "palabra " * 400
    result = as_text({**thread("t1", "Contrato"), "messages": [message("Ana", "d1", long)]})
    found = read("mail_read", result)
    assert found.text == "Ana: " + long.strip()
    assert found.said == "Ana: " + " ".join(["palabra"] * (READ_WORDS - 1)) + "…"


def test_a_conversation_the_server_cannot_find_fails_with_why() -> None:
    result = ToolResult(texts=('{"error":"Thread not found"}',))
    assert read("mail_read", result) == ToolRead(failure="the result has no list at messages[*]")


def important(thread_id: str, subject: str) -> dict[str, Json]:
    found = thread(thread_id, subject)
    found["categories"] = [{"id": "c1", "name": "INBOX"}, {"id": "c2", "name": "Importantes"}]
    return found


def test_important_mail_is_marked_and_counted_in_the_server_s_order() -> None:
    listed = [thread("t1", "Boletín"), important("t2", "Contrato"), thread("t3", "Oferta")]
    result = as_text([*listed, important("t4", "Factura")])
    unread = binding(MAIL.intents["mail_unread"]).result
    found = read_result(unread, result, Language.ES, {"important_label": "importantes"})
    assert [(item.id, item.important) for item in found.items] == [
        ("t1", False),
        ("t2", True),
        ("t3", False),
        ("t4", True),
    ]
    assert found.said == "Correos sin leer: 4; importantes: 2. Boletín; Contrato; Oferta; Factura"
    english = read_result(unread, result, Language.EN, {"important_label": "Importantes"})
    assert english.said == "Unread mail: 4; important: 2. Boletín; Contrato; Oferta; Factura"


@pytest.mark.parametrize("settings", [{}, {"important_label": " "}, {"important_label": "Starred"}])
def test_without_the_marker_named_or_found_mail_keeps_the_server_s_order_and_reply(
    settings: dict[str, Json],
) -> None:
    result = as_text([thread("t1", "Boletín"), important("t2", "Contrato")])
    unread = binding(MAIL.intents["mail_unread"]).result
    found = read_result(unread, result, Language.ES, settings)
    assert [item.id for item in found.items] == ["t1", "t2"]
    assert not any(item.important for item in found.items)
    assert found.said == "Correos sin leer: 2. Boletín; Contrato"


@pytest.mark.parametrize("intent_id", ["mail_period", "mail_digest"])
def test_a_span_is_a_whole_search_written_in_the_manifest_the_same_in_both(intent_id: str) -> None:
    intent = MAIL.intents[intent_id]
    period = intent.slots["period"]
    assert isinstance(period, ChoiceSlot)
    assert period.allowed() == SPANS
    assert all(span.startswith("in:inbox since:") for span in SPANS)
    assert binding(intent).render({"period": YESTERDAY}) == {
        "query": YESTERDAY,
        "limit": 50 if intent_id == "mail_period" else 30,
    }
    assert MAIL.intents["mail_period"].slots == MAIL.intents["mail_digest"].slots


def test_a_digest_is_answered_from_the_subjects_and_an_empty_span_says_so() -> None:
    result = as_text([thread("t1", "Factura de octubre"), thread("t2", "Reunión")])
    found = read("mail_digest", result)
    assert (found.said, found.text) == (None, "1. Factura de octubre\n2. Reunión")
    asked = binding(MAIL.intents["mail_digest"]).result.request
    assert asked[Language.ES] == "Resume en pocas palabras de qué tratan estos correos."
    assert not any(word in asked[Language.ES] for word in ("ayer", "hoy", "semana"))
    assert read("mail_digest", as_text([]), Language.EN).said == "No mail came in then."
    assert read("mail_period", as_text([])).said == "No llegaron correos en ese tiempo."


def test_unread_mail_of_unknown_need_is_offered_the_important_thread_read_first() -> None:
    result = as_text([thread("t1", "Boletín"), important("t2", "Contrato")])
    unread = binding(MAIL.intents["mail_unread"]).result
    found = read_result(unread, result, Language.ES, {"important_label": "Importantes"})
    offers = offers_for(
        "mail_unread", found.items, MAIL.intents.values(), taken={}, language=Language.ES, at=START
    )
    assert offers is not None
    # The green before the yellow, and reading before the rest (D-206).
    assert [(o.role, o.intent, o.item.id, o.position, o.text) for o in offers.offers] == [
        (Role.READ, "mail_read", "t2", 1, "Léeme «Contrato»"),
        (Role.MARK_READ, "mail_mark_read", "t2", 1, "Marcar leído «Contrato»"),
        (Role.STAR, "mail_star", "t2", 1, "Destacar «Contrato»"),
    ]


def test_mail_read_for_need_is_offered_what_suits_each_thread() -> None:
    items = (
        Item("t1", "Boletín", THREAD, need=Need.NONE),
        Item("t2", "Contrato", THREAD, need=Need.DECIDE),
    )
    offers = offers_for(
        "mail_unread", items, MAIL.intents.values(), taken={}, language=Language.ES, at=START
    )
    assert offers is not None
    # Each to the thread whose need it serves, the earlier thread first (D-194).
    assert [(o.role, o.item.id) for o in offers.offers] == [
        (Role.MARK_READ, "t1"),
        (Role.READ, "t2"),
        (Role.STAR, "t2"),
    ]


@pytest.mark.parametrize(
    "intent_id", ["mail_unread", "mail_recent", "mail_search", "mail_period", "mail_digest"]
)
def test_each_listing_lists_the_threads_it_says_it_acts_on(intent_id: str) -> None:
    intent = MAIL.intents[intent_id]
    items = binding(intent).result.items
    assert items is not None
    assert (intent.role, intent.acts_on, items.kind) == (Role.LIST, THREAD, THREAD)


def test_unread_mail_is_read_by_the_reader_keyed_by_its_newest_message() -> None:
    items = binding(MAIL.intents["mail_unread"]).result.items
    assert items is not None
    assert items.need == NeedReader(version="lastMessageReceivedTimestamp")
    found = read("mail_unread", as_text([thread("t1", "Contrato")]))
    assert [item.version for item in found.items] == [STAMP]
    read_by_reader = {
        intent_id
        for intent_id, intent in MAIL.intents.items()
        if (listed := binding(intent).result.items) is not None
        and isinstance(listed.need, NeedReader)
    }
    assert read_by_reader == {"mail_unread"}


def test_the_glance_is_how_the_latest_message_begins_as_plain_text() -> None:
    # Mailspring's snippet is empty: the glance reads the body (D-198).
    first = message("Luis", "2026-11-30", "<p>Lo reviso.</p>")
    body = "<div><p>¿Firmas el <b>contrato</b> de diciembre?</p>" + "<p>x</p>" * 400
    latest = message("Ana", "2026-12-01", body)
    result = as_text({**thread("t1", "Contrato"), "messages": [first, latest]})
    glance = glance_text(binding(MAIL.intents["mail_read"]).result, result)
    assert glance is not None
    assert glance.startswith("Ana: ¿Firmas el contrato de diciembre?")
    assert "Lo reviso" not in glance
    assert "<" not in glance
    assert len(glance) <= GLANCE_LIMIT


def test_only_the_reading_intent_glances() -> None:
    assert {
        intent_id
        for intent_id, intent in MAIL.intents.items()
        if binding(intent).result.glance is not None
    } == {"mail_read"}


def needed(thread_id: str, subject: str, need: Need) -> Item:
    return Item(thread_id, subject, THREAD, need=need)


@pytest.mark.parametrize(
    ("language", "said"),
    [
        (
            Language.ES,
            "Correos sin leer: 3. 2 te piden algo; el otro es un aviso."
            + " Te piden algo: «Contrato»; «Factura». Los últimos: «Boletín».",
        ),
        (
            Language.EN,
            "Unread mail: 3. 2 ask something of you; the other is a notice."
            + " Asking something of you: «Contrato»; «Factura». The newest: «Boletín».",
        ),
    ],
)
def test_unread_mail_read_for_need_is_told_by_what_asks(language: Language, said: str) -> None:
    items = (
        needed("t1", "Contrato", Need.RESPOND),
        needed("t2", "Boletín", Need.NONE),
        needed("t3", "Factura", Need.DO),
    )
    unread = binding(MAIL.intents["mail_unread"]).result
    assert needs_reply(unread, language, items) == said


def test_unread_mail_none_of_which_asks_still_names_the_newest() -> None:
    items = tuple(
        needed(f"t{n}", subject, Need.NONE)
        for n, subject in enumerate(("Estado", "Boletín", "Aviso", "Factura"))
    )
    unread = binding(MAIL.intents["mail_unread"]).result
    assert needs_reply(unread, Language.ES, items) == (
        "Correos sin leer: 4. Ninguno te pide nada. Los últimos: «Estado»; «Boletín»; «Aviso»."
    )


def test_unread_mail_with_an_important_thread_counts_them_and_none_says_no_count() -> None:
    unread = binding(MAIL.intents["mail_unread"]).result
    marked = (replace(needed("t1", "Estado", Need.RESPOND), important=True),)
    plain = (needed("t1", "Estado", Need.RESPOND),)
    assert needs_reply(unread, Language.ES, marked) == (
        "Correos sin leer: 1; importantes: 1. Te pide algo. Te piden algo: «Estado»."
    )
    assert needs_reply(unread, Language.ES, plain) == (
        "Correos sin leer: 1. Te pide algo. Te piden algo: «Estado»."
    )


def test_every_tool_used_is_pinned_and_none_more() -> None:
    lock: dict[str, Json] = json.loads((PLUGINS / "mailspring" / "mcp.lock.json").read_text())  # pyright: ignore[reportAny]
    used = {tool for intent in MAIL.intents.values() for tool in binding(intent).tools()}
    assert used == set(lock) == set(SCHEMAS)


GET_THREAD: dict[str, Json] = {
    "id": "t1",
    "subject": "Contrato de diciembre",
    "messages": [
        {"id": "m1", "headerMessageId": "<old@mail.example>", "body": "<p>Hola</p>"},
        {"id": "m2", "headerMessageId": "<new@mail.example>", "body": "<p>¿Firmas?</p>"},
    ],
}


def test_keeping_a_mail_reads_its_subject_and_latest_message_id_never_its_body() -> None:
    later = MAIL.intents["mail_later"]
    assert binding(later).render({"thread": "t1", "when": "mañana"}) == {"threadId": "t1"}
    found = read("mail_later", as_text(GET_THREAD))
    assert found == ToolRead(todo=TodoRead("Contrato de diciembre", "<new@mail.example>"))


def test_keeping_a_mail_is_its_role_later_offered_on_a_thread_that_asks_something() -> None:
    later = MAIL.intents["mail_later"]
    assert (later.role, later.acts_on, later.offer[Language.ES]) == (
        Role.LATER,
        THREAD,
        "Mañana: «{item}»",
    )
    asks = Item("t1", "Contrato", THREAD, need=Need.DECIDE)
    offers = offers_for(
        "mail_unread", (asks,), MAIL.intents.values(), taken={}, language=Language.ES, at=START
    )
    assert offers is not None
    assert "Mañana: «Contrato»" in [offer.text for offer in offers.offers]


def test_keeping_a_mail_reads_the_thread_and_changes_nothing_in_the_mailbox() -> None:
    assert binding(MAIL.intents["mail_later"]).tools() == ("get_thread",)


FRIDAY = datetime(2026, 12, 4, 10, 30, tzinfo=ZoneInfo("America/Bogota"))


@pytest.mark.parametrize(
    ("text", "when", "query"),
    [
        (
            "¿qué correos me llegaron desde el lunes?",
            "desde el lunes",
            'in:inbox since:"107 hours ago"',
        ),
        (
            "muéstrame los correos del 1 al 2 de diciembre",
            "del 1 al 2 de diciembre",
            'in:inbox since:"83 hours ago" before:"34 hours ago"',
        ),
        (
            "what emails came in on monday",
            "on monday",
            'in:inbox since:"107 hours ago" before:"82 hours ago"',
        ),
    ],
)
def test_days_said_are_a_search_written_from_the_days_alone(
    text: str, when: str, query: str
) -> None:
    found = MATCHER.match(text)
    assert isinstance(found, Match)
    assert (found.intent.id, found.slots) == ("mail_dated", {"when": when})
    rendered = binding(found.intent).render(found.slots, slots=found.intent.slots, now=FRIDAY)
    assert rendered == {"query": query, "limit": 50}


def test_the_fixed_spans_stay_mail_period_s() -> None:
    found = MATCHER.match("qué correos me llegaron ayer")
    assert isinstance(found, Match)
    assert found.intent.id == "mail_period"
