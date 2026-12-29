from datetime import UTC, datetime, timedelta

import pytest

from orfeo.domain.catalog import Layer
from orfeo.domain.dataset import (
    NONE,
    Example,
    ExampleError,
    Mode,
    Recorded,
    Source,
    Tally,
    agrees,
    evaluate,
    labelled,
    mode_of,
)
from orfeo.domain.history import KEPT_OUT, HistoryEntry, Misroute, Outcome, Pick, was_offered
from orfeo.domain.intent import MetaKind
from orfeo.domain.language import Language

START = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


def heard(
    n: int,
    text: str,
    intent: str | None = None,
    *,
    outcome: Outcome = Outcome.RAN,
    layer: Layer = Layer.TEMPLATE,
    meta: MetaKind | None = None,
    detail: str | None = None,
    language: Language = Language.ES,
) -> HistoryEntry:
    if intent is None:
        return HistoryEntry(at=START + timedelta(minutes=n), text=text, outcome=Outcome.NO_MATCH)
    return HistoryEntry(
        at=START + timedelta(minutes=n),
        text=text,
        outcome=outcome,
        intent_id=intent,
        language=language,
        layer=layer,
        meta=meta,
        detail=detail,
        slots={"ws": 3},
        argv=("hyprctl", "dispatch", "workspace", "3"),
    )


def labels(recorded: Recorded) -> list[tuple[str, str | None, Source, str | None]]:
    return [(e.text, e.label, e.source, e.rejected) for e in labelled(recorded).examples]


def test_a_template_hit_and_an_llm_hit_are_labelled_by_their_layer() -> None:
    recorded = Recorded(
        history=(
            heard(0, "ve al workspace 3", "workspace_go"),
            heard(1, "llévame al tres", "workspace_go", layer=Layer.LLM),
        )
    )
    assert labelled(recorded).examples == (
        Example(
            text="ve al workspace 3",
            language=Language.ES,
            label="workspace_go",
            mode=Mode.COMMAND,
            source=Source.TEMPLATE,
        ),
        Example(
            text="llévame al tres",
            language=Language.ES,
            label="workspace_go",
            mode=Mode.COMMAND,
            source=Source.LLM,
        ),
    )


def test_no_match_is_labelled_none_with_no_language_or_mode() -> None:
    (example,) = labelled(Recorded(history=(heard(0, "abre la puerta"),))).examples
    assert (example.label, example.language, example.mode, example.source) == (
        NONE,
        None,
        None,
        Source.NO_MATCH,
    )


def test_every_outcome_that_routed_is_a_label() -> None:
    recorded = Recorded(
        history=(
            heard(0, "apaga", "poweroff", outcome=Outcome.PENDING, detail="awaiting confirmation"),
            heard(1, "siguiente canción", "next", outcome=Outcome.FAILED),
            heard(2, "apágalo", "poweroff", outcome=Outcome.REFUSED),
        )
    )
    assert [e.label for e in labelled(recorded).examples] == ["poweroff", "next", "poweroff"]


def test_a_question_is_in_ask_general_mode() -> None:
    entry = heard(0, "qué es un eclipse", "ask_general", meta=MetaKind.ASK_GENERAL)
    (example,) = labelled(Recorded(history=(entry,))).examples
    assert example.mode is Mode.ASK_GENERAL


@pytest.mark.parametrize(
    ("meta", "mode"),
    [
        (None, Mode.COMMAND),
        (MetaKind.UNDO, Mode.COMMAND),
        (MetaKind.ASK_DETAIL, Mode.ASK_GENERAL),
        (MetaKind.ASK_MORE, Mode.ASK_GENERAL),
    ],
)
def test_mode_of_a_meta_kind(meta: MetaKind | None, mode: Mode) -> None:
    assert mode_of(meta) is mode


def test_a_misrouted_hit_is_no_positive_label_but_a_negative_one() -> None:
    wrong = heard(0, "sube", "volume_step", layer=Layer.LLM)
    recorded = Recorded(
        history=(wrong, heard(1, "eso no", "misroute", meta=MetaKind.MISROUTE)),
        misroutes=(Misroute(at=START + timedelta(minutes=1), entry=wrong),),
    )
    assert labels(recorded) == [
        ("sube", None, Source.MISROUTE, "volume_step"),
        ("eso no", "misroute", Source.TEMPLATE, None),
    ]


def test_a_misroute_says_nothing_of_another_utterance_with_the_same_text() -> None:
    wrong = heard(0, "sube", "volume_step")
    recorded = Recorded(
        history=(wrong, heard(5, "sube", "volume_step")),
        misroutes=(Misroute(at=START + timedelta(minutes=1), entry=wrong),),
    )
    assert labels(recorded) == [
        ("sube", None, Source.MISROUTE, "volume_step"),
        ("sube", "volume_step", Source.TEMPLATE, None),
    ]


def test_an_offered_utterance_is_labelled_only_by_its_pick() -> None:
    offer = heard(
        0,
        "pon el diez",
        "volume_set",
        outcome=Outcome.PENDING,
        layer=Layer.LLM,
        detail="offered volume_set / brightness_set",
    )
    chosen = heard(0, "pon el diez", "brightness_set", layer=Layer.LLM)
    recorded = Recorded(
        history=(offer, heard(1, "dos", "choose_option", meta=MetaKind.CHOOSE_OPTION)),
        picks=(Pick(at=START + timedelta(minutes=1), chosen=chosen, rejected="volume_set"),),
    )
    found = labelled(recorded)
    assert labels(recorded) == [
        ("pon el diez", "brightness_set", Source.PICK, "volume_set"),
        ("dos", "choose_option", Source.TEMPLATE, None),
    ]
    assert found.offered == 1


def test_was_offered_needs_the_offer_detail_on_a_pending_entry() -> None:
    offer = "offered volume_set / brightness_set"
    assert was_offered(heard(0, "x", "volume_set", outcome=Outcome.PENDING, detail=offer))
    assert not was_offered(
        heard(0, "x", "poweroff", outcome=Outcome.PENDING, detail="awaiting confirmation")
    )
    assert not was_offered(heard(0, "x", "volume_set", detail=offer))


def test_examples_are_in_the_order_they_were_heard() -> None:
    late = heard(9, "sube", "volume_step")
    chosen = heard(5, "pon el diez", "brightness_set", layer=Layer.LLM)
    recorded = Recorded(
        history=(heard(0, "uno", "workspace_go"), heard(7, "dos", "workspace_go"), late),
        picks=(Pick(at=START + timedelta(minutes=6), chosen=chosen, rejected="volume_set"),),
        misroutes=(Misroute(at=START + timedelta(minutes=10), entry=late),),
    )
    assert [e.text for e in labelled(recorded).examples] == ["uno", "pon el diez", "dos", "sube"]


def test_a_translation_keeps_only_the_words_that_were_not_dictated() -> None:
    entry = heard(
        0, f"traduce al inglés {KEPT_OUT}", "translate_type", meta=MetaKind.TRANSLATE_TYPE
    )
    (example,) = labelled(Recorded(history=(entry,))).examples
    assert example.text == f"traduce al inglés {KEPT_OUT}"


def test_a_translation_that_still_holds_its_words_is_withheld() -> None:
    entry = heard(0, "traduce al inglés hola amor", "translate_type", meta=MetaKind.TRANSLATE_TYPE)
    chosen = heard(1, "traduce hola", "translate_type", meta=MetaKind.TRANSLATE_TYPE)
    found = labelled(
        Recorded(
            history=(entry,),
            picks=(Pick(at=START + timedelta(minutes=2), chosen=chosen, rejected="web_search"),),
        )
    )
    assert (found.examples, found.withheld) == ((), 2)


def test_a_text_that_is_all_dictation_is_withheld() -> None:
    wrong = heard(0, KEPT_OUT, "web_search")
    found = labelled(
        Recorded(
            history=(heard(1, f" {KEPT_OUT} ", "translate_type", meta=MetaKind.TRANSLATE_TYPE),),
            misroutes=(Misroute(at=START + timedelta(minutes=1), entry=wrong),),
        )
    )
    assert (found.examples, found.withheld) == ((), 2)


def test_a_command_that_dictated_words_before_d104_is_withheld() -> None:
    wrong = heard(2, "type my pin is four", "web_search", layer=Layer.LLM, language=Language.EN)
    found = labelled(
        Recorded(
            history=(
                heard(0, "escribe mi contraseña es pez espada"),
                heard(1, "Orfeo, dicta hola amor", "dictate_edit", layer=Layer.LLM),
                heard(3, "escribe", "dictate_start"),
            ),
            misroutes=(Misroute(at=START + timedelta(minutes=3), entry=wrong),),
        )
    )
    assert [e.text for e in found.examples] == ["escribe"]
    assert found.withheld == 3


def test_unreadable_lines_are_counted_through() -> None:
    assert labelled(Recorded(unreadable=3)).unreadable == 3


def test_count_by_source_names_every_source() -> None:
    found = labelled(Recorded(history=(heard(0, "abre la puerta"),)))
    assert found.by_source() == {
        Source.TEMPLATE: 0,
        Source.LLM: 0,
        Source.PICK: 0,
        Source.MISROUTE: 0,
        Source.NO_MATCH: 1,
    }


@pytest.mark.parametrize(
    ("label", "source", "rejected", "problem"),
    [
        ("next", Source.PICK, None, "a pick example names the intent rejected"),
        (None, Source.MISROUTE, None, "a misroute example names the intent rejected"),
        ("next", Source.TEMPLATE, "prev", "a template example rejects nothing"),
        ("next", Source.MISROUTE, "prev", "only a misroute leaves the label unknown"),
        (None, Source.LLM, None, "only a misroute leaves the label unknown"),
        ("next", Source.NO_MATCH, None, "only a no_match example is labelled none"),
        (NONE, Source.TEMPLATE, None, "only a no_match example is labelled none"),
        ("next", Source.PICK, "next", "next cannot be both the label and rejected"),
    ],
)
def test_an_inconsistent_example_is_refused(
    label: str | None, source: Source, rejected: str | None, problem: str
) -> None:
    with pytest.raises(ExampleError, match=problem):
        Example(
            text="x",
            language=Language.ES,
            label=label,
            mode=Mode.COMMAND,
            source=source,
            rejected=rejected,
        )


def example(
    label: str | None, source: Source = Source.TEMPLATE, rejected: str | None = None
) -> Example:
    return Example(
        text="x",
        language=Language.ES,
        label=label,
        mode=None,
        source=source,
        rejected=rejected,
    )


def test_agreement_is_the_label_or_for_a_misroute_anything_but_the_rejected() -> None:
    assert agrees(example("next"), "next")
    assert not agrees(example("next"), NONE)
    assert agrees(example(None, Source.MISROUTE, "next"), NONE)
    assert not agrees(example(None, Source.MISROUTE, "next"), "next")
    assert agrees(example("prev", Source.PICK, "next"), "prev")
    assert not agrees(example("prev", Source.PICK, "next"), "next")


def test_evaluation_tallies_overall_per_source_and_per_label() -> None:
    answers = [
        (example("next"), "next"),
        (example("next"), NONE),
        (example("next", Source.LLM), NONE),
        (example(NONE, Source.NO_MATCH), NONE),
        (example(None, Source.MISROUTE, "prev"), "prev"),
    ]
    result = evaluate(answers)
    assert result.overall == Tally(5, 2)
    assert result.by_source == {
        Source.TEMPLATE: Tally(2, 1),
        Source.LLM: Tally(1, 0),
        Source.MISROUTE: Tally(1, 0),
        Source.NO_MATCH: Tally(1, 1),
    }
    assert result.by_label == {"next": Tally(3, 1), "none": Tally(1, 1), "not prev": Tally(1, 0)}
    assert result.confusions == (("next", NONE, 2), ("not prev", "prev", 1))


def test_confusions_are_capped() -> None:
    answers = [(example(f"i{n}"), NONE) for n in range(5)]
    assert len(evaluate(answers, confusions=3).confusions) == 3


def test_an_empty_tally_shares_nothing() -> None:
    assert Tally().share == 0.0
    assert Tally(4, 3).share == 0.75


def test_the_steps_of_a_plan_are_no_labels_but_the_act_utterance_is() -> None:
    """D-116: no router heard a step; the request that asked for the plan is a label."""
    recorded = Recorded(
        history=(
            heard(0, "pon música y sube el volumen", "play", layer=Layer.AGENT),
            heard(1, "pon música y sube el volumen", "act", layer=Layer.LLM, meta=MetaKind.ACT),
        )
    )
    assert labels(recorded) == [("pon música y sube el volumen", "act", Source.LLM, None)]
