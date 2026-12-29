"""`contrib/dev/fake_events.py`: the fake orfeod the DMS plugin is tried against by hand.
Its listings must be what the daemon sends, and its replies to a button what the plugin
expects, or a try by hand shows a UI the real daemon never would."""

import asyncio
import json
from pathlib import Path
from typing import cast

import pytest

from fake_events import Fake, Json, Message, Server, main, orfeod_socket
from orfeo.adapters.ipc.protocol import (
    TodoAddRequest,
    TodoUndoRequest,
    TranscriptRequest,
    parse_request,
)

# The keys `listing_body` and `_listed` in orfeo.entrypoints.daemon write.
LISTING_KEYS = {"id", "intent", "lang", "count", "seconds", "panel", "sections", "items"}
ITEM_KEYS = {
    *("n", "label", "kind", "section", "need", "important", "due", "from", "origin", "repeat"),
    *("glance", "acted", "pick", "actions"),
}


def listing_of(events: list[Message]) -> Message:
    found = [e for e in events if e["event"] in ("answered", "listing")]
    assert found, events
    return cast("Message", found[-1]["listing"])


def items_of(listing: Message) -> list[Message]:
    return cast("list[Message]", listing["items"])


def test_the_to_dos_are_twelve_in_every_section_shaped_as_the_daemons() -> None:
    listing = listing_of(Fake().play("todos"))

    assert set(listing) == LISTING_KEYS
    items = items_of(listing)
    assert len(items) == 12
    assert all(set(item) == ITEM_KEYS for item in items)
    keys = [cast("Message", s)["key"] for s in cast("list[Json]", listing["sections"])]
    assert keys == ["over", "today", "tomorrow", "week", "later", "none"]
    assert [item["n"] for item in items] == list(range(1, 13))
    assert max(len(cast("str", item["label"])) for item in items) > 70


def test_each_phrase_a_press_sends_is_a_valid_transcript() -> None:
    listing = listing_of(Fake().play("mail"))
    phrases = [listing["panel"]]
    for item in items_of(listing):
        phrases.append(item["pick"])
        phrases.extend(cast("Message", a)["take"] for a in cast("list[Json]", item["actions"]))

    for phrase in phrases:
        line = json.dumps({"cmd": "transcript", "text": phrase, "button": True, "listing": 1})
        assert isinstance(parse_request(line.encode()), TranscriptRequest)


def test_mail_has_glances_and_important_threads() -> None:
    items = items_of(listing_of(Fake().play("mail")))

    assert sum(1 for i in items if i["important"]) == 2
    assert any(i["glance"] for i in items)
    assert {str(i["section"]) for i in items} == {"asks", "read", "notice"}


def test_an_empty_answer_carries_no_listing() -> None:
    events = Fake().play("empty")

    assert events[-1]["event"] == "answered"
    assert "listing" not in events[-1]


def test_a_rows_pick_focuses_it() -> None:
    fake = Fake()
    fake.play("todos")

    reply, events, note = fake.respond({"cmd": "transcript", "text": "la tres", "listing": 1})

    assert reply == {"ok": True}
    assert [e["event"] for e in events] == ["heard", "handled", "focused"]
    assert events[-1] == {"event": "focused", "listing": 1, "n": 3}
    assert note.startswith("pick 3")


def test_a_to_do_done_lists_the_rest_again_under_a_new_id() -> None:
    fake = Fake()
    fake.play("todos")

    _, events, note = fake.respond({"cmd": "transcript", "text": "la dos hecha", "listing": 1})

    assert note.startswith("take done on 2")
    assert events[1]["event"] == "ran"
    relisted = listing_of(events)
    assert relisted["id"] == 2
    assert [i["label"] for i in items_of(relisted)][1] != "Llamar a la notaría"
    assert len(items_of(relisted)) == 11


def test_a_mail_action_marks_the_item_in_place() -> None:
    fake = Fake()
    fake.play("mail")

    _, events, _ = fake.respond({"cmd": "transcript", "text": "la uno ábrela", "listing": 1})

    listing = listing_of(events)
    assert listing["id"] == 1
    assert items_of(listing)[0]["acted"] == "read"
    assert events[-1] == {"event": "focused", "listing": 1, "n": 1}


def test_a_press_on_a_listing_no_longer_shown_is_refused() -> None:
    fake = Fake()
    fake.play("todos")
    fake.play("mail")

    _, events, note = fake.respond({"cmd": "transcript", "text": "la uno", "listing": 1})

    assert events[-1]["event"] == "refused"
    assert note.startswith("stale")


def test_the_panel_phrase_opens_the_list_panel() -> None:
    fake = Fake()
    fake.play("todos")

    _, events, _ = fake.respond({"cmd": "transcript", "text": "muéstralos todos"})

    assert events[-1]["intent"] == "list_panel"
    assert cast("Message", events[-1]["panel"])["kind"] == "list"


def test_a_typed_to_do_is_listed_again_last() -> None:
    fake = Fake()
    fake.play("todos")
    request: Message = {"cmd": "todo_add", "title": " pagar la luz ", "lang": "es", "listing": 1}
    assert isinstance(parse_request(json.dumps(request).encode()), TodoAddRequest)

    reply, events, _ = fake.respond(request)

    assert reply == {"ok": True, "todo": 1, "title": "pagar la luz", "undo_seconds": 60}
    items = items_of(listing_of(events))
    assert items[-1]["label"] == "pagar la luz"
    assert items[-1]["section"] == "none"


def test_the_typed_to_do_undone_leaves_the_listing_and_only_once() -> None:
    fake = Fake()
    fake.play("todos")
    _ = fake.respond({"cmd": "todo_add", "title": "pagar la luz", "listing": 1})
    request: Message = {"cmd": "todo_undo", "todo": 1, "listing": 2}
    assert isinstance(parse_request(json.dumps(request).encode()), TodoUndoRequest)

    reply, events, _ = fake.respond(request)
    again, _, _ = fake.respond(request)

    assert reply == {"ok": True, "todo": 1}
    assert "pagar la luz" not in [item["label"] for item in items_of(listing_of(events))]
    assert again["ok"] is False


@pytest.mark.parametrize("title", ["   ", "x" * 121])
def test_a_typed_to_do_refused_says_why(title: str) -> None:
    reply, events, _ = Fake().respond({"cmd": "todo_add", "title": title})

    assert reply["ok"] is False
    assert cast("str", reply["error"]).startswith("title:")
    assert events == []


def test_a_focus_before_any_listing_is_refused_by_name() -> None:
    with pytest.raises(ValueError, match="no listing yet"):
        Fake().play("focus 2")
    fake = Fake()
    fake.play("todos")
    with pytest.raises(ValueError, match="1 to 12"):
        fake.play("focus 13")


def test_it_never_takes_orfeods_socket(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    real = orfeod_socket()
    assert real is not None

    with pytest.raises(SystemExit, match="orfeod's socket"):
        main(["--socket", str(real)])

    assert not real.parent.exists()


def test_a_subscriber_gets_the_events_a_scenario_plays(tmp_path: Path) -> None:
    path = tmp_path / "fake.sock"

    async def scenario() -> tuple[Message, Message, Message]:
        server = Server(Fake())
        listening = await asyncio.start_unix_server(server.connection, path=str(path))
        try:
            reader, writer = await asyncio.open_unix_connection(str(path))
            writer.write(b'{"cmd":"subscribe","ui":true,"id":7}\n')
            subscribed = cast("Message", json.loads(await reader.readline()))
            await server.subscribed.wait()
            server.play("focus 1")
            server.play("todos")
            heard = cast("Message", json.loads(await reader.readline()))
            answered = cast("Message", json.loads(await reader.readline()))
            writer.close()
            return subscribed, heard, answered
        finally:
            listening.close()

    subscribed, heard, answered = asyncio.run(scenario())

    assert subscribed == {"ok": True, "subscribed": True, "id": 7}
    assert heard["event"] == "heard"
    assert answered["event"] == "answered"
    assert listing_of([answered])["id"] == 1
