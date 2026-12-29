import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

from orfeo.adapters.history.dataset import JsonlDataset
from orfeo.adapters.history.jsonl import JsonlHistory, JsonlMisroutes, JsonlPicks, JsonlRecords
from orfeo.domain.catalog import Layer
from orfeo.domain.dataset import NONE, Example, Mode, Recorded, Source
from orfeo.domain.history import HistoryEntry, Misroute, Outcome, Pick
from orfeo.domain.language import Language

START = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
RAN = HistoryEntry(
    at=START,
    text="sube el volumen",
    outcome=Outcome.RAN,
    intent_id="volume_step",
    language=Language.ES,
    slots={"dir": "+"},
    argv=("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%+"),
)
CHOSEN = HistoryEntry(
    at=START + timedelta(minutes=1),
    text="pon el diez",
    outcome=Outcome.RAN,
    intent_id="brightness_set",
    language=Language.ES,
    layer=Layer.LLM,
)


def records(tmp_path: Path) -> JsonlRecords:
    return JsonlRecords(
        tmp_path / "history.jsonl", tmp_path / "picks.jsonl", tmp_path / "misroutes.jsonl"
    )


def test_reads_back_what_the_logs_wrote_oldest_first(tmp_path: Path) -> None:
    later = HistoryEntry(at=START + timedelta(minutes=2), text="hola", outcome=Outcome.NO_MATCH)
    history = JsonlHistory(tmp_path / "history.jsonl")
    history.append(RAN)
    history.append(later)
    pick = Pick(at=START + timedelta(minutes=2), chosen=CHOSEN, rejected="volume_set")
    JsonlPicks(tmp_path / "picks.jsonl").append(pick)
    misroute = Misroute(at=START + timedelta(minutes=3), entry=RAN)
    JsonlMisroutes(tmp_path / "misroutes.jsonl").append(misroute)
    assert records(tmp_path).read() == Recorded(
        history=(RAN, later), picks=(pick,), misroutes=(misroute,)
    )


def test_absent_logs_are_empty(tmp_path: Path) -> None:
    assert records(tmp_path / "missing").read() == Recorded()


def test_bad_lines_are_counted_and_skipped(tmp_path: Path) -> None:
    JsonlHistory(tmp_path / "history.jsonl").append(RAN)
    with (tmp_path / "history.jsonl").open("a", encoding="utf-8") as file:
        file.write('{"at": "2026-11-18T09:00:00Z", "text": "x", "outcome": "ran"}\n\n{"at"\n')
    # Chosen and rejected the same: shaped right, inconsistent.
    pick = {"at": START.isoformat(), "chosen": _record(CHOSEN), "rejected": "brightness_set"}
    (tmp_path / "picks.jsonl").write_text(json.dumps(pick) + "\nnot json\n", encoding="utf-8")
    (tmp_path / "misroutes.jsonl").write_text("{}\n", encoding="utf-8")
    read = records(tmp_path).read()
    assert (read.history, read.picks, read.unreadable) == ((RAN,), (), 5)


def _record(entry: HistoryEntry) -> dict[str, str | None]:
    return {
        "at": entry.at.isoformat(),
        "text": entry.text,
        "outcome": entry.outcome.value,
        "intent": entry.intent_id,
        "lang": entry.language,
        "layer": entry.layer.value,
    }


def test_the_dataset_is_one_private_line_per_example(tmp_path: Path) -> None:
    path = tmp_path / "dataset.jsonl"
    path.write_text("old\n", encoding="utf-8")
    JsonlDataset(path).write(
        [
            Example(
                text="pon el diez",
                language=Language.ES,
                label="brightness_set",
                mode=Mode.COMMAND,
                source=Source.PICK,
                rejected="volume_set",
            ),
            Example(text="hola", language=None, label=NONE, mode=None, source=Source.NO_MATCH),
        ]
    )
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert lines == [
        {
            "text": "pon el diez",
            "lang": "es",
            "label": "brightness_set",
            "mode": "command",
            "source": "pick",
            "rejected": "volume_set",
        },
        {
            "text": "hola",
            "lang": None,
            "label": "none",
            "mode": None,
            "source": "no_match",
            "rejected": None,
        },
    ]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == ["dataset.jsonl"]


def test_an_empty_dataset_is_an_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "dataset.jsonl"
    JsonlDataset(path).write([])
    assert path.read_text(encoding="utf-8") == ""
