import pytest

from orfeo.domain.catalog import Match
from orfeo.domain.execution import Ask, Handle, Refusal, Refuse, Resolve, Run, plan
from orfeo.domain.intent import Handler, Meta, MetaKind, Risk
from tests.factories import make_intent

ARGV = ("hyprctl", "dispatch", "movetoworkspace", "4")


@pytest.mark.parametrize(("risk", "toast"), [(Risk.GREEN, False), (Risk.YELLOW, True)])
def test_green_and_yellow_run_the_rendered_argv(risk: Risk, toast: bool) -> None:
    assert plan(Match(make_intent(risk=risk), {"ws": 4}, "es")) == Run(argv=ARGV, toast=toast)


def test_red_is_refused_until_confirmation_exists() -> None:
    assert plan(Match(make_intent(risk=Risk.RED), {"ws": 4}, "es")) == Refuse(
        Refusal.NEEDS_CONFIRMATION
    )


@pytest.mark.parametrize(("risk", "toast"), [(Risk.GREEN, False), (Risk.YELLOW, True)])
def test_handler_is_resolved_under_the_manifest_risk(risk: Risk, toast: bool) -> None:
    intent = make_intent(risk=risk, action=Handler("orfeo.apps:open"), slots={}, templates={})
    assert plan(Match(intent, {}, "en")) == Resolve(target="orfeo.apps:open", toast=toast)


def test_red_handler_is_refused_for_its_risk() -> None:
    intent = make_intent(
        risk=Risk.RED, action=Handler("orfeo.handlers:noop"), slots={}, templates={}
    )
    assert plan(Match(intent, {}, "en")) == Refuse(Refusal.NEEDS_CONFIRMATION)


@pytest.mark.parametrize(("risk", "toast"), [(Risk.GREEN, False), (Risk.YELLOW, True)])
def test_meta_is_handed_to_the_application_under_the_manifest_risk(risk: Risk, toast: bool) -> None:
    intent = make_intent("repeat", risk=risk, action=Meta(MetaKind.REPEAT), slots={}, templates={})
    assert plan(Match(intent, {}, "es")) == Handle(kind=MetaKind.REPEAT, toast=toast)


def test_red_meta_is_refused_like_any_action() -> None:
    intent = make_intent("help", risk=Risk.RED, action=Meta(MetaKind.HELP), slots={}, templates={})
    assert plan(Match(intent, {}, "es")) == Refuse(Refusal.NEEDS_CONFIRMATION)


def test_where_someone_can_be_asked_red_is_held_with_the_argv_it_would_run() -> None:
    assert plan(Match(make_intent(risk=Risk.RED), {"ws": 4}, "es"), can_ask=True) == Ask(ARGV)


def test_a_held_handler_cannot_show_argv_before_confirmation() -> None:
    intent = make_intent(risk=Risk.RED, action=Handler("orfeo.apps:open"), slots={}, templates={})
    assert plan(Match(intent, {}, "en"), can_ask=True) == Ask(None)


@pytest.mark.parametrize("can_ask", [True, False])
def test_confirmed_red_runs_and_toasts_what_ran(can_ask: bool) -> None:
    match = Match(make_intent(risk=Risk.RED), {"ws": 4}, "es")
    assert plan(match, can_ask=can_ask, confirmed=True) == Run(argv=ARGV, toast=True)


def test_asking_changes_nothing_for_green() -> None:
    assert plan(Match(make_intent(), {"ws": 4}, "es"), can_ask=True) == Run(ARGV, toast=False)
