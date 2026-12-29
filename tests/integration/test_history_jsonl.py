import json
import stat
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orfeo.adapters.clock import SystemClock
from orfeo.adapters.history.jsonl import JsonlHistory, JsonlMisroutes, JsonlPicks
from orfeo.domain.catalog import Layer
from orfeo.domain.history import Entered, HistoryEntry, Misroute, Outcome, Pick
from orfeo.domain.intent import MetaKind
from orfeo.domain.language import Language
from orfeo.entrypoints.bootstrap import history_path, misroutes_path, picks_path

START = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


def entry(n: int) -> HistoryEntry:
    return HistoryEntry(
        at=START + timedelta(seconds=n), text=f"frase {n}", outcome=Outcome.NO_MATCH
    )


def full_entry() -> HistoryEntry:
    return HistoryEntry(
        at=START,
        text="baja el volumen",
        outcome=Outcome.FAILED,
        intent_id="volume_step",
        language=Language.ES,
        slots={"dir": "-", "step": 5},
        argv=("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%-"),
        detail="wpctl: exit status 1",
    )


def records(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_round_trip_keeps_every_field(tmp_path: Path) -> None:
    log = JsonlHistory(tmp_path / "orfeo" / "history.jsonl")
    log.append(full_entry())
    assert log.recent(5) == [full_entry()]


def test_a_typed_or_clicked_entry_keeps_how_it_came_and_a_said_one_writes_none(
    tmp_path: Path,
) -> None:
    """D-212: `via` only on an entry that was not said, so older lines read as before."""
    path = tmp_path / "history.jsonl"
    log = JsonlHistory(path)
    typed = replace(entry(1), via=Entered.TYPED)
    clicked = replace(full_entry(), via=Entered.CLICK)
    for one in (entry(0), typed, clicked):
        log.append(one)
    assert [record.get("via") for record in records(path)] == [None, "typed", "click"]
    assert "via" not in records(path)[0]
    assert log.recent(3) == [clicked, typed, entry(0)]


def test_recent_is_newest_first_and_limited(tmp_path: Path) -> None:
    log = JsonlHistory(tmp_path / "history.jsonl")
    for n in range(5):
        log.append(entry(n))
    assert log.recent(3) == [entry(4), entry(3), entry(2)]
    assert log.recent(0) == []


def test_absent_file_is_empty_history(tmp_path: Path) -> None:
    assert JsonlHistory(tmp_path / "missing" / "history.jsonl").recent(10) == []


def test_corrupt_and_inconsistent_lines_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    log = JsonlHistory(path)
    log.append(entry(0))
    with path.open("a", encoding="utf-8") as file:
        file.write("not json\n")
        naive = {"at": "2026-11-18T09:00:00", "text": "x", "outcome": "no_match"}
        file.write(json.dumps(naive) + "\n")
        file.write('{"at": "2026-11-18T09:00:01Z", "text": "trunc')
    log.append(entry(1))
    assert log.recent(10) == [entry(1), entry(0)]


def test_directory_and_file_are_private(tmp_path: Path) -> None:
    path = tmp_path / "state" / "orfeo" / "history.jsonl"
    JsonlHistory(path).append(entry(0))
    assert (mode(path.parent), mode(path)) == (0o700, 0o600)


def test_exceeding_the_cap_keeps_only_the_newest(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    log = JsonlHistory(path, max_entries=3)
    for n in range(5):
        log.append(entry(n))
    assert log.recent(10) == [entry(4), entry(3), entry(2)]
    assert len(path.read_text(encoding="utf-8").splitlines()) == 3
    assert mode(path) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["history.jsonl"]


def test_history_path_follows_xdg_state_home(tmp_path: Path) -> None:
    assert history_path({"XDG_STATE_HOME": str(tmp_path)}) == tmp_path / "orfeo" / "history.jsonl"


def test_history_path_ignores_a_relative_xdg_state_home() -> None:
    expected = Path.home() / ".local" / "state" / "orfeo" / "history.jsonl"
    assert history_path({"XDG_STATE_HOME": "relative"}) == expected
    assert history_path({}) == expected


def test_system_clock_is_utc() -> None:
    assert SystemClock().now().utcoffset() == timedelta(0)


def test_a_meta_entry_round_trips(tmp_path: Path) -> None:
    log = JsonlHistory(tmp_path / "history.jsonl")
    repeated = HistoryEntry(
        at=START,
        text="otra vez",
        outcome=Outcome.RAN,
        intent_id="repeat",
        language=Language.ES,
        argv=("playerctl", "next"),
        detail="repeat of next",
        meta=MetaKind.REPEAT,
    )
    log.append(repeated)
    assert log.recent(1) == [repeated]


def test_a_misroute_is_one_private_line_quoting_the_entry(tmp_path: Path) -> None:
    path = tmp_path / "state" / "orfeo" / "misroutes.jsonl"
    labels = JsonlMisroutes(path)
    labels.append(Misroute(at=START + timedelta(minutes=1), entry=full_entry()))
    labels.append(Misroute(at=START + timedelta(minutes=2), entry=full_entry()))
    first, second = records(path)
    assert first == {
        "at": "2026-11-18T09:01:00Z",
        "entry": {
            "at": "2026-11-18T09:00:00Z",
            "text": "baja el volumen",
            "outcome": "failed",
            "intent": "volume_step",
            "lang": "es",
            "slots": {"dir": "-", "step": 5},
            "argv": ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%-"],
            "detail": "wpctl: exit status 1",
            "meta": None,
            "layer": "template",
        },
    }
    assert second["at"] == "2026-11-18T09:02:00Z"
    assert (mode(path.parent), mode(path)) == (0o700, 0o600)


def test_a_misroute_after_a_torn_line_starts_a_new_line(tmp_path: Path) -> None:
    path = tmp_path / "misroutes.jsonl"
    path.write_text('{"at": "2026-11-18T09:00:01Z", "ent', encoding="utf-8")
    JsonlMisroutes(path).append(Misroute(at=START, entry=full_entry()))
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert lines[1].startswith('{"at":"2026-11-18T09:00:00Z","entry":{')


def test_misroutes_path_sits_beside_the_history(tmp_path: Path) -> None:
    assert misroutes_path({"XDG_STATE_HOME": str(tmp_path)}) == (
        tmp_path / "orfeo" / "misroutes.jsonl"
    )


def test_an_llm_entry_round_trips(tmp_path: Path) -> None:
    log = JsonlHistory(tmp_path / "history.jsonl")
    heard = replace(full_entry(), text="it's too loud", layer=Layer.LLM)
    log.append(heard)
    assert log.recent(1) == [heard]
    assert records(tmp_path / "history.jsonl")[0]["layer"] == "llm"


def test_an_entry_written_before_layers_was_a_template_match(tmp_path: Path) -> None:
    path = tmp_path / "history.jsonl"
    old = {"at": "2026-11-18T09:00:00Z", "text": "pausa", "outcome": "ran", "intent": "play_pause"}
    _ = path.write_text(json.dumps(old) + "\n", encoding="utf-8")
    [entry] = JsonlHistory(path).recent(1)
    assert (entry.intent_id, entry.layer) == ("play_pause", Layer.TEMPLATE)


def test_picks_append_privately_in_the_history_record_shape(tmp_path: Path) -> None:
    path = tmp_path / "state" / "orfeo" / "picks.jsonl"
    chosen = replace(full_entry(), text="bájalo", layer=Layer.LLM)
    picks = JsonlPicks(path)
    picks.append(Pick(at=START + timedelta(seconds=3), chosen=chosen, rejected="lock"))
    picks.append(Pick(at=START + timedelta(seconds=9), chosen=chosen, rejected="lock"))
    first, second = records(path)
    assert first == {
        "at": "2026-11-18T09:00:03Z",
        "chosen": {
            "at": "2026-11-18T09:00:00Z",
            "text": "bájalo",
            "outcome": "failed",
            "intent": "volume_step",
            "lang": "es",
            "slots": {"dir": "-", "step": 5},
            "argv": ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%-"],
            "detail": "wpctl: exit status 1",
            "meta": None,
            "layer": "llm",
        },
        "rejected": "lock",
    }
    assert second["at"] == "2026-11-18T09:00:09Z"
    assert (mode(path.parent), mode(path)) == (0o700, 0o600)


def test_picks_path_sits_beside_the_history(tmp_path: Path) -> None:
    assert picks_path({"XDG_STATE_HOME": str(tmp_path)}) == tmp_path / "orfeo" / "picks.jsonl"
