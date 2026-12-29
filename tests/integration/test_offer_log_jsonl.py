"""The offer log (D-194): offer sets and offers taken beside the picks in picks.jsonl,
each line marked by its type, read back for the dataset, and counted by kind and role."""

import json
import stat
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orfeo.adapters.history.jsonl import JsonlPicks, JsonlRecords
from orfeo.domain.history import HistoryEntry, Outcome, Pick
from orfeo.domain.intent import Risk
from orfeo.domain.items import Need, Role
from orfeo.domain.language import Language
from orfeo.domain.offers import ItemOffered, NeedsBy, OffersMade, Taken, Via

START = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
KIND = "mail.thread@mailspring"
MADE = OffersMade(
    at=START,
    listing="mail_unread",
    language=Language.ES,
    needs=((Need.NONE, False), (None, True)),
    offers=((Role.READ, "mail_read", KIND, 1, Risk.GREEN),),
)
TAKEN = Taken(
    at=START + timedelta(seconds=5),
    offered_at=START,
    offer=1,
    via=Via.VOICE,
    role=Role.READ,
    kind=KIND,
)
PICK = Pick(
    at=START + timedelta(minutes=1),
    chosen=HistoryEntry(
        at=START,
        text="pon el diez",
        outcome=Outcome.RAN,
        intent_id="brightness_set",
        language=Language.ES,
    ),
    rejected="volume_set",
)


def records(path: Path) -> JsonlRecords:
    return JsonlRecords(path / "history.jsonl", path / "picks.jsonl", path / "misroutes.jsonl")


def test_offers_and_picks_share_the_file_and_read_back_apart(tmp_path: Path) -> None:
    log = JsonlPicks(tmp_path / "picks.jsonl")
    log.offered(MADE)
    log.append(PICK)
    log.taken(TAKEN)
    read = records(tmp_path).read()
    assert (read.picks, read.offered, read.taken, read.unreadable) == (
        (PICK,),
        (MADE,),
        (TAKEN,),
        0,
    )
    assert stat.S_IMODE((tmp_path / "picks.jsonl").stat().st_mode) == 0o600


def test_a_line_keeps_no_label_id_or_words(tmp_path: Path) -> None:
    log = JsonlPicks(tmp_path / "picks.jsonl")
    log.offered(MADE)
    log.taken(TAKEN)
    lines = [json.loads(line) for line in (tmp_path / "picks.jsonl").read_text().splitlines()]
    assert lines == [
        {
            "type": "offered",
            "at": "2026-12-02T09:00:00Z",
            "listing": "mail_unread",
            "lang": "es",
            "needs": [["none", False], [None, True]],
            "needs_by": "data",
            "offers": [
                {
                    "role": "read",
                    "intent": "mail_read",
                    "kind": KIND,
                    "position": 1,
                    "risk": "green",
                }
            ],
            "items": [],
        },
        {
            "type": "taken",
            "at": "2026-12-02T09:00:05Z",
            "offered_at": "2026-12-02T09:00:00Z",
            "offer": 1,
            "via": "voice",
            "role": "read",
            "kind": KIND,
            "position": None,
            "suggested": None,
        },
    ]


def test_a_listings_items_and_an_item_taken_by_number_are_logged_and_read_back(
    tmp_path: Path,
) -> None:
    made = replace(
        MADE,
        items=(
            ItemOffered(
                kind=KIND,
                need=Need.RESPOND,
                important=True,
                section="asks",
                roles=(Role.READ, Role.LATER),
                suggested=Role.READ,
            ),
        ),
    )
    taken = replace(TAKEN, offer=None, position=1, suggested=True, via=Via.BUTTON)
    log = JsonlPicks(tmp_path / "picks.jsonl")
    log.offered(made)
    log.taken(taken)
    lines = (tmp_path / "picks.jsonl").read_text().splitlines()
    offered: dict[str, object] = json.loads(lines[0])  # pyright: ignore[reportAny]
    took: dict[str, object] = json.loads(lines[1])  # pyright: ignore[reportAny]
    assert offered["items"] == [
        {
            "kind": KIND,
            "need": "respond",
            "important": True,
            "section": "asks",
            "roles": ["read", "later"],
            "suggested": "read",
        }
    ]
    assert (took["offer"], took["position"], took["suggested"], took["via"]) == (
        None,
        1,
        True,
        "button",
    )
    read = records(tmp_path).read()
    assert (read.offered, read.taken) == ((made,), (taken,))
    assert log.counts() == {(KIND, Role.READ): 1}


def test_lines_from_before_listings_read_back_with_no_items_or_position(tmp_path: Path) -> None:
    path = tmp_path / "picks.jsonl"
    JsonlPicks(path).offered(MADE)
    JsonlPicks(path).taken(TAKEN)
    lines = path.read_text().splitlines()
    offered: dict[str, object] = json.loads(lines[0])  # pyright: ignore[reportAny]
    took: dict[str, object] = json.loads(lines[1])  # pyright: ignore[reportAny]
    del offered["items"]
    del took["position"], took["suggested"]
    path.write_text(json.dumps(offered) + "\n" + json.dumps(took) + "\n", encoding="utf-8")
    read = records(tmp_path).read()
    assert (read.offered, read.taken, read.unreadable) == ((MADE,), (TAKEN,), 0)


def test_needs_the_reader_gave_read_back_as_the_reader_s(tmp_path: Path) -> None:
    by_reader = replace(MADE, needs=((Need.RESPOND, False), (Need.NONE, True)))
    by_reader = replace(by_reader, needs_by=NeedsBy.READER)
    JsonlPicks(tmp_path / "picks.jsonl").offered(by_reader)
    line: dict[str, object] = json.loads((tmp_path / "picks.jsonl").read_text())  # pyright: ignore[reportAny]
    assert line["needs_by"] == "reader"
    assert records(tmp_path).read().offered == (by_reader,)


def test_a_line_from_before_the_reader_reads_as_the_data_s_needs(tmp_path: Path) -> None:
    JsonlPicks(tmp_path / "picks.jsonl").offered(MADE)
    path = tmp_path / "picks.jsonl"
    line: dict[str, object] = json.loads(path.read_text())  # pyright: ignore[reportAny]
    del line["needs_by"]
    path.write_text(json.dumps(line) + "\n", encoding="utf-8")
    read = records(tmp_path).read()
    assert (read.offered, read.unreadable) == ((MADE,), 0)
    assert read.offered[0].needs_by is NeedsBy.DATA


def test_offers_taken_are_counted_from_the_file_then_as_taken(tmp_path: Path) -> None:
    path = tmp_path / "picks.jsonl"
    JsonlPicks(path).taken(TAKEN)
    JsonlPicks(path).append(PICK)
    log = JsonlPicks(path)
    assert log.counts() == {(KIND, Role.READ): 1}
    log.taken(TAKEN)
    log.taken(replace(TAKEN, role=Role.ARCHIVE))
    assert log.counts() == {(KIND, Role.READ): 2, (KIND, Role.ARCHIVE): 1}


def test_a_line_of_an_unknown_type_is_unreadable(tmp_path: Path) -> None:
    (tmp_path / "picks.jsonl").write_text('{"type": "dismissed", "at": "x"}\n', encoding="utf-8")
    read = records(tmp_path).read()
    assert (read.picks, read.offered, read.taken, read.unreadable) == ((), (), (), 1)
