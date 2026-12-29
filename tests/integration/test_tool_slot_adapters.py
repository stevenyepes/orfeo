"""The slot kinds for tools at the adapters (D-178): `bool`, `number`, `ref` and
`optional` in a manifest, a plugin reply's `items` checked strictly, the new values
through the history file, and the Hassil grammar without them."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from orfeo.adapters.history.jsonl import JsonlHistory
from orfeo.adapters.manifests.yaml_directory import YamlManifestDirectory
from orfeo.adapters.matching.hassil_matcher import HassilMatcher
from orfeo.adapters.plugins.schema import AnswerDoc
from orfeo.application.ports import Reply
from orfeo.domain.catalog import Catalog, Layer, Match
from orfeo.domain.history import HistoryEntry, Outcome
from orfeo.domain.intent import Handler, Intent, Risk
from orfeo.domain.items import ITEMS_LIMIT, Item
from orfeo.domain.language import Language
from orfeo.domain.slots import BoolSlot, NumberSlot, RefSlot, TextSlot
from tests.integration.test_plugins import BAD, MATCH, answering
from tests.integration.test_yaml_manifests import write

TOOL = """\
    id: mail_archive
    risk: yellow
    slots:
      thread: {type: ref, kind: mail.thread}
      labels: {type: ref, kind: mail.label, multiple: true, max: 3}
      notify: {type: bool, optional: true}
      level: {type: number, min: 0.5, max: 2}
      any: {type: number}
      note: {type: text, optional: true}
    examples: {es: ["archiva el correo"], en: ["archive the mail"]}
    handler: mail:archive
"""


def test_loads_the_slot_kinds_for_tools_and_which_are_optional(tmp_path: Path) -> None:
    write(tmp_path, "mail_archive.yaml", TOOL)
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.problems == []
    (intent,) = loaded.intents
    assert intent.slots == {
        "thread": RefSlot(name="thread", kind="mail.thread"),
        "labels": RefSlot(name="labels", kind="mail.label", multiple=True, maximum=3),
        "notify": BoolSlot(name="notify"),
        "level": NumberSlot(name="level", minimum=0.5, maximum=2.0),
        "any": NumberSlot(name="any"),
        "note": TextSlot(name="note"),
    }
    assert intent.optional == frozenset({"notify", "note"})


def test_a_multiple_ref_slot_without_max_picks_up_to_the_items_limit(tmp_path: Path) -> None:
    write(tmp_path, "mail_archive.yaml", TOOL.replace("multiple: true, max: 3", "multiple: true"))
    (intent,) = YamlManifestDirectory(tmp_path).load().intents
    assert intent.slots["labels"] == RefSlot(
        name="labels", kind="mail.label", multiple=True, maximum=ITEMS_LIMIT
    )


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        (
            "{type: ref, kind: mail.thread}",
            "{type: ref, kind: mail.thread, max: 2}",
            "slot 'thread': max is only for a multiple ref",
        ),
        ("kind: mail.thread}", "kind: Mail Thread}", "kind 'Mail Thread' is not a kind"),
        ("{type: ref, kind: mail.thread}", "{type: ref}", "kind: Field required"),
        ("max: 3}", "max: 80}", "slot 'labels': max must be from 1 to 50, not 80"),
        ("min: 0.5, max: 2", "min: 3, max: 2", "slot 'level': min 3 is more than max 2"),
        ("min: 0.5", 'min: "0.5"', "min.float: Input should be a valid number"),
        ("{type: bool, optional: true}", "{type: bool, optional: 1}", "optional: Input should"),
        ("multiple: true", "multiple: yes please", "multiple: Input should be a valid boolean"),
        ("handler: mail:archive", 'run: [mail, "{thread}"]', "argv uses ref slot {thread}"),
        (
            'examples: {es: ["archiva el correo"]',
            'templates: {es: ["archiva {notify}"], en: ["archive {notify}"]}\n'
            + '    examples: {es: ["archiva el correo"]',
            "template 'archiva {notify}' uses bool slot {notify}, which only a model fills",
        ),
    ],
)
def test_reports_each_problem_of_the_slot_kinds_for_tools(
    tmp_path: Path, old: str, new: str, problem: str
) -> None:
    write(tmp_path, "mail_archive.yaml", TOOL.replace(old, new))
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.intents == []
    assert any(problem in p.message for p in loaded.problems), loaded.problems


def test_a_template_beside_a_slot_only_a_model_fills_still_matches() -> None:
    intent = Intent(
        id="mail_archive",
        risk=Risk.GREEN,
        action=Handler("mail:archive"),
        slots={"thread": RefSlot(name="thread")},
        templates={Language.ES: ("archiva el correo",), Language.EN: ("archive the mail",)},
    )
    matcher = HassilMatcher(Catalog([intent]))
    assert matcher.match("archiva el correo") == Match(intent, {}, "es", Layer.TEMPLATE)


ITEMS = [{"id": "t-81c2", "label": "Factura de marzo"}, {"id": "t-90aa", "label": "Reunión"}]


def test_a_reply_carries_its_items(tmp_path: Path) -> None:
    answer = {"reply": "2 correos sin leer", "items": ITEMS}
    assert answering(tmp_path, answer).resolve(MATCH) == Reply(
        "2 correos sin leer",
        items=(Item("t-81c2", "Factura de marzo"), Item("t-90aa", "Reunión")),
    )


@pytest.mark.parametrize(
    ("answer", "problems"),
    [
        ({"argv": ["true"], "items": ITEMS}, ["items: only with reply"]),
        ({"reply": "x", "toast": "y", "items": ITEMS}, ["items: not with toast"]),
        (
            {"reply": "x", "items": [{"id": "a", "label": "a"}] * 2},
            ["items.1.id: repeats the id of item 0"],
        ),
        (
            {"reply": "x", "items": [{"id": str(n), "label": "x"} for n in range(51)]},
            [f"items: more than {ITEMS_LIMIT}"],
        ),
        (
            {"reply": "x", "items": [{"id": "", "label": "x" * 121}]},
            ["items.0.id: must not be empty", "items.0.label: longer than 120 characters"],
        ),
        (
            {"reply": "x", "items": [{"id": 7, "label": "x", "url": "y"}]},
            [
                "items.0.id: Input should be a valid string",
                "items.0.url: Extra inputs are not permitted",
            ],
        ),
        ({"reply": "x", "items": [{"id": "a"}]}, ["items.0.label: Field required"]),
        (
            {"reply": "x", "items": [{"id": "a", "label": "a", "kind": "quote@demo"}]},
            ["items.0.kind: 'quote@demo' is not a kind"],
        ),
    ],
)
def test_bad_items_make_no_answer_and_every_problem_is_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, answer: object, problems: list[str]
) -> None:
    assert answering(tmp_path, answer).resolve(MATCH) == BAD
    for problem in problems:
        assert problem in caplog.text


def test_an_item_s_kind_is_qualified_with_the_plugin_that_answered() -> None:
    kinded = [{**ITEMS[0], "kind": "stock.quote"}, ITEMS[1]]
    doc = AnswerDoc.model_validate({"reply": "x", "items": kinded})
    assert doc.to_answer("stocks") == Reply(
        "x",
        items=(
            Item("t-81c2", "Factura de marzo", "stock.quote@stocks"),
            Item("t-90aa", "Reunión"),
        ),
    )


def test_items_are_checked_by_the_answer_s_shape() -> None:
    doc = AnswerDoc.model_validate({"reply": "x", "items": ITEMS})
    assert doc.to_answer("demo") == Reply(
        "x", items=(Item("t-81c2", "Factura de marzo"), Item("t-90aa", "Reunión"))
    )


def test_the_history_keeps_a_bool_a_number_and_a_list_of_ids(tmp_path: Path) -> None:
    log = JsonlHistory(tmp_path / "history.jsonl")
    kept = HistoryEntry(
        at=datetime(2026, 11, 30, 9, 0, tzinfo=UTC),
        text="archiva los correos",
        outcome=Outcome.RAN,
        intent_id="mail_archive",
        language=Language.ES,
        slots={"notify": False, "level": 1.5, "labels": ("t-1", "t-2"), "n": 3, "q": "x"},
        detail="via agent, picked",
    )
    log.append(kept)
    assert log.recent(1) == [kept]
    (back,) = log.recent(1)
    assert [type(v) for v in back.slots.values()] == [bool, float, tuple, int, str]
