import json
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from orfeo.adapters.config.toml_files import TomlConfig
from orfeo.adapters.history.jsonl import JsonlHistory, JsonlMisroutes, JsonlPicks
from orfeo.application.config import LiveSettings, ProfileNames
from orfeo.application.llm_matcher import LayerChoice, LayerModels
from orfeo.application.ports import Json
from orfeo.domain.catalog import Layer
from orfeo.domain.history import KEPT_OUT, HistoryEntry, Misroute, Outcome, Pick
from orfeo.domain.intent import MetaKind
from orfeo.domain.language import Language
from orfeo.domain.providers import LayerSettings
from orfeo.entrypoints import cli
from orfeo.entrypoints.bootstrap import build_builtins
from tests.factories import OLLAMA
from tests.fakes import FIREFOX, FixedApps, FixedBrowser, NoWindows, ScriptedChat, returning

START = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
# Built at import, before any fixture hides the user's config.toml: never read it.
BUILTINS = build_builtins(
    FixedApps(FIREFOX),
    NoWindows(),
    ProfileNames(TomlConfig(Path("/nonexistent/orfeo/config.toml"))),
    browser=FixedBrowser(None),
)


def at(minutes: int) -> datetime:
    return START + timedelta(minutes=minutes)


def ran(
    minutes: int,
    text: str,
    intent: str,
    *,
    layer: Layer = Layer.TEMPLATE,
    meta: MetaKind | None = None,
    outcome: Outcome = Outcome.RAN,
    detail: str | None = None,
) -> HistoryEntry:
    return HistoryEntry(
        at=at(minutes),
        text=text,
        outcome=outcome,
        intent_id=intent,
        language=Language.ES,
        layer=layer,
        meta=meta,
        detail=detail,
    )


DICTATED = "mi contraseña es pez espada"


@pytest.fixture
def logs(private_state: Path) -> Path:
    """A synthetic history: template and LLM hits, a choice and its pick, a misroute,
    a no match and translations, one still holding its dictated words."""
    state = private_state / "orfeo"
    history = JsonlHistory(state / "history.jsonl")
    wrong = ran(4, "súbele", "brightness_step", layer=Layer.LLM)
    entries = [
        ran(0, "sube el volumen", "volume_step"),
        ran(1, "súbele un poco al sonido", "volume_step", layer=Layer.LLM),
        ran(
            2,
            "pon el diez",
            "volume_set",
            layer=Layer.LLM,
            outcome=Outcome.PENDING,
            detail="offered volume_set / brightness_set",
        ),
        ran(3, "dos", "choose_option", meta=MetaKind.CHOOSE_OPTION),
        wrong,
        ran(5, "eso no", "misroute", meta=MetaKind.MISROUTE),
        HistoryEntry(at=at(6), text="abre la puerta", outcome=Outcome.NO_MATCH),
        ran(7, f"traduce al inglés {KEPT_OUT}", "translate_type", meta=MetaKind.TRANSLATE_TYPE),
        ran(8, f"traduce al inglés {DICTATED}", "translate_type", meta=MetaKind.TRANSLATE_TYPE),
    ]
    for entry in entries:
        history.append(entry)
    chosen = ran(2, "pon el diez", "brightness_set", layer=Layer.LLM)
    JsonlPicks(state / "picks.jsonl").append(Pick(at=at(2), chosen=chosen, rejected="volume_set"))
    JsonlMisroutes(state / "misroutes.jsonl").append(Misroute(at=at(5), entry=wrong))
    return state


def test_export_writes_labelled_examples_and_counts_them(logs: Path, tmp_path: Path) -> None:
    out = tmp_path / "dataset.jsonl"
    result = CliRunner().invoke(cli.app, ["dataset", "export", str(out)])
    assert result.exit_code == 0
    assert result.stdout == (
        f"8 examples in {out}\n"
        "  template  4\n"
        "  llm       1\n"
        "  pick      1\n"
        "  misroute  1\n"
        "  no_match  1\n"
        "withheld  1: may hold dictated words\n"
        "offered   1: two readings; a pick labels them\n"
    )
    lines: list[dict[str, object]] = [
        json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()
    ]
    assert [(r["text"], r["label"], r["source"], r["rejected"]) for r in lines] == [
        ("sube el volumen", "volume_step", "template", None),
        ("súbele un poco al sonido", "volume_step", "llm", None),
        ("pon el diez", "brightness_set", "pick", "volume_set"),
        ("dos", "choose_option", "template", None),
        ("súbele", None, "misroute", "brightness_step"),
        ("eso no", "misroute", "template", None),
        ("abre la puerta", "none", "no_match", None),
        (f"traduce al inglés {KEPT_OUT}", "translate_type", "template", None),
    ]
    assert DICTATED not in out.read_text(encoding="utf-8")
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    del logs


def test_export_with_no_history_writes_an_empty_dataset(tmp_path: Path) -> None:
    out = tmp_path / "dataset.jsonl"
    result = CliRunner().invoke(cli.app, ["dataset", "export", str(out)])
    assert result.exit_code == 0
    assert result.stdout.splitlines()[0] == f"0 examples in {out}"
    assert out.read_text(encoding="utf-8") == ""


def test_export_where_it_cannot_write_exits_one(logs: Path, tmp_path: Path) -> None:
    result = CliRunner().invoke(cli.app, ["dataset", "export", str(tmp_path / "no" / "x.jsonl")])
    assert result.exit_code == 1
    assert result.stderr.startswith("cannot export the dataset: ")
    del logs


def test_export_warns_of_unreadable_lines(logs: Path, tmp_path: Path) -> None:
    with (logs / "history.jsonl").open("a", encoding="utf-8") as file:
        file.write("{not json\n")
    result = CliRunner().invoke(cli.app, ["dataset", "export", str(tmp_path / "d.jsonl")])
    assert result.exit_code == 0
    assert result.stderr == "warning: 1 unreadable lines skipped\n"


def dataset_eval(*args: str) -> list[str]:
    result = CliRunner().invoke(cli.app, ["dataset", "eval", *args])
    assert result.exit_code == 0, result.output
    return result.output.splitlines()


def test_eval_replays_the_examples_through_the_templates(
    logs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    lines = dataset_eval()
    assert lines[:8] == [
        "router    templates",
        "overall   5/7  71%",
        "  template  3/3  100%",
        "  llm       0/1  0%",
        "  pick      0/1  0%",
        "  misroute  1/1  100%",
        "  no_match  1/1  100%",
        "per label",
    ]
    assert "  brightness_set       0/1  0%" in lines
    assert "  not brightness_step  1/1  100%" in lines
    assert lines[-4:] == [
        "kept out  1: dictated words gone, not replayed",
        "disagreements (label -> router)",
        "    1  volume_step -> none",
        "    1  brightness_set -> none",
    ]
    del logs


def scripted_slot(monkeypatch: pytest.MonkeyPatch, chat: ScriptedChat, *, on: bool) -> None:
    choice = LayerChoice(LayerSettings("ollama", "gemma4"), OLLAMA)
    off = LayerChoice(LayerSettings(), None)

    def models(_settings: LiveSettings | None) -> cli.Models:
        never = LayerModels(lambda: off, lambda _p, _m: chat)
        return cli.Models(
            LayerModels(lambda: choice if on else off, lambda _p, _m: chat),
            never,
            never,
            never,
            never,
        )

    monkeypatch.setattr(cli, "_models", models)
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))


def test_eval_with_the_slot_llm_asks_it_what_the_templates_miss(
    logs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    none: Json = {"intent": "none", "alternative": "none", "language": "es"}
    brightness: Json = {"intent": "brightness_set", "alternative": "none", "language": "es"}
    chat = ScriptedChat(
        {"intent": "volume_step", "alternative": "none", "language": "es"},
        {"dir": "+", "step": "none"},
        brightness,
        {"pct": 10},
        none,
        none,
    )
    scripted_slot(monkeypatch, chat, on=True)
    lines = dataset_eval("--llm")
    assert lines[:2] == ["router    templates + slot LLM", "overall   7/7  100%"]
    assert [text for _, text, _ in chat.calls] == [
        "súbele un poco al sonido",
        "súbele un poco al sonido",
        "pon el diez",
        "pon el diez",
        "súbele",
        "abre la puerta",
    ]
    del logs


def test_eval_with_the_slot_llm_off_says_so_and_uses_the_templates(
    logs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scripted_slot(monkeypatch, ScriptedChat(), on=False)
    result = CliRunner().invoke(cli.app, ["dataset", "eval", "--llm"])
    assert result.exit_code == 0
    assert result.stderr == "warning: the slot LLM is off; templates only\n"
    assert result.stdout.startswith("router    templates\n")
    del logs


def test_eval_with_no_history_says_so() -> None:
    assert dataset_eval() == ["No labelled examples yet: nothing has been heard."]


def test_eval_with_nothing_replayable_says_what_was_kept_out(
    private_state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "build_builtins", returning(BUILTINS))
    JsonlHistory(private_state / "orfeo" / "history.jsonl").append(
        ran(0, f"traduce al inglés {KEPT_OUT}", "translate_type", meta=MetaKind.TRANSLATE_TYPE)
    )
    assert dataset_eval() == [
        "router    templates",
        "overall   0/0  0%",
        "kept out  1: dictated words gone, not replayed",
    ]


def test_eval_with_a_bad_catalog_exits_one(tmp_path: Path) -> None:
    (tmp_path / "broken.yaml").write_text("id: broken\n", encoding="utf-8")
    result = CliRunner().invoke(cli.app, ["dataset", "eval", "--plugin", str(tmp_path)])
    assert result.exit_code == 1
