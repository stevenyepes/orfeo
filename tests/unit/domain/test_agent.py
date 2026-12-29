"""The agent's tools and the limits of a plan (D-116)."""

from dataclasses import replace

import pytest

from orfeo.domain.agent import (
    AFTER_A_READ,
    CLIPBOARD_HANDLER,
    IDLE_NOTE_LIMIT,
    MAX_ACTIONS,
    MAX_PAGE_ACTIONS,
    MAX_PAGE_TURNS,
    MAX_TURNS,
    OBSERVATION_LIMIT,
    PAGE_SECONDS,
    PAGE_SEEN,
    PLAN_BUDGET,
    UNUSABLE,
    AgentTools,
    Course,
    EpisodeStep,
    Look,
    PlanEnd,
    Seen,
    StepKind,
    StepOutcome,
    Target,
    already_pressed_words,
    focus_lost_words,
    idle_note,
    look_observation,
    look_sources,
    lookup_refused,
    moves_focus,
    must_choose_words,
    needs_voice,
    never_a_tool,
    observation,
    option_named,
    page_change,
    plan_budget,
    plan_context,
    pointer_refusal,
    pointer_refused,
    stuck_words,
    tools,
    unasked,
    which_question,
)
from orfeo.domain.catalog import Catalog, Match
from orfeo.domain.controls import Control, ControlRole
from orfeo.domain.errors import ManifestError
from orfeo.domain.intent import Command, Handler, Intent, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.page import Page, PlacedControl
from orfeo.domain.providers import Trust
from orfeo.domain.slots import ChoiceSlot, TextSlot
from tests.factories import TIMER_SLOTS, make_intent
from tests.unit.application.test_execute import meta

MOVE = make_intent()
PLAY = make_intent("play", action=Command(("playerctl", "play")), slots={}, templates={})
CLIP = make_intent("clipboard_read", action=Handler(CLIPBOARD_HANDLER), slots={}, templates={})
UNDO = make_intent("undo", action=Meta(MetaKind.UNDO), slots={}, templates={})
TIMER = make_intent(
    "timer_set", action=Meta(MetaKind.TIMER_SET), slots=dict(TIMER_SLOTS), templates={}
)
ACT = make_intent("act", action=Meta(MetaKind.ACT), slots={}, templates={})
TODO = make_intent("todo_add", action=Command(("todo", "add")), slots={}, templates={})
CATALOG = Catalog([MOVE, PLAY, CLIP, UNDO, TIMER, ACT, TODO])
BUILTIN = frozenset({"window_move_ws", "play", "clipboard_read", "undo", "timer_set", "act"})


def ids(intents: tuple[Intent, ...]) -> list[str]:
    return [intent.id for intent in intents]


def test_built_in_intents_are_tools_but_metas_other_than_timers_and_the_clipboard() -> None:
    chosen = tools(CATALOG, AgentTools(), BUILTIN)
    assert ids(chosen.intents) == ["play", "timer_set", "window_move_ws"]
    assert chosen.problems == ()


def test_deny_removes_a_built_in_tool() -> None:
    chosen = tools(CATALOG, AgentTools(deny=frozenset({"play"})), BUILTIN)
    assert "play" not in chosen
    assert "window_move_ws" in chosen


def test_a_plugin_intent_is_a_tool_only_when_named() -> None:
    assert "todo_add" not in tools(CATALOG, AgentTools(), BUILTIN)
    assert "todo_add" in tools(CATALOG, AgentTools(plugins=frozenset({"todo_add"})), BUILTIN)


def test_an_idle_tool_is_no_tool_but_is_named_with_why() -> None:
    idle = Catalog(CATALOG, idle={"todo_add": "mcp todo: cannot reach", "undo": "x"})
    chosen = tools(idle, AgentTools(plugins=frozenset({"todo_add"})), BUILTIN)
    assert "todo_add" not in chosen
    assert chosen.idle == ((TODO, "mcp todo: cannot reach"),)


def test_an_idle_intent_no_setting_makes_a_tool_is_not_named() -> None:
    idle = Catalog(CATALOG, idle={"todo_add": "off"})
    denied = AgentTools(deny=frozenset({"play"}))
    assert tools(idle, denied, BUILTIN).idle == ()
    assert tools(Catalog(CATALOG, idle={"play": "off"}), denied, BUILTIN).idle == ()


def test_an_idle_note_leaves_out_links_and_paths_and_is_short() -> None:
    assert idle_note("mcp mail: cannot reach http://127.0.0.1:2587/mcp") == (
        "mcp mail: cannot reach …"
    )
    assert idle_note("/home/me/plugins/x is not in [plugins] enabled") == (
        "… is not in [plugins] enabled"
    )
    assert idle_note("read and/or write") == "read and/or write"
    assert idle_note("  ") == "not available now"
    long = idle_note("why " * 40)
    assert len(long) == IDLE_NOTE_LIMIT
    assert long.endswith("…")


def test_every_problem_with_deny_and_tools_is_reported() -> None:
    settings = AgentTools(
        deny=frozenset({"nope", "todo_add"}),
        plugins=frozenset({"play", "undo", "todo_add", "gone"}),
    )
    chosen = tools(CATALOG, settings, BUILTIN - {"undo"})
    assert chosen.problems == (
        "layers.agent.tools: no intent 'gone' in the catalog",
        "layers.agent.deny: no intent 'nope' in the catalog",
        "layers.agent: 'todo_add' is in both deny and tools",
        "layers.agent.tools: 'play' is built in; it is a tool unless denied",
        "layers.agent.tools: 'undo' can never be a tool: it is meta undo",
    )
    assert "todo_add" not in chosen
    assert "undo" not in chosen


@pytest.mark.parametrize("kind", list(MetaKind))
def test_only_the_timer_metas_can_be_tools(kind: MetaKind) -> None:
    timer = kind in {
        MetaKind.TIMER_SET,
        MetaKind.REMIND,
        MetaKind.TIMER_CANCEL,
        MetaKind.TIMER_STATUS,
    }
    assert (never_a_tool(meta(kind)) is None) == timer


@pytest.mark.parametrize(
    ("intent_id", "target"), [("point_at", "point"), ("press_control", "press")]
)
def test_a_control_on_screen_is_never_a_tool(intent_id: str, target: str) -> None:
    on_screen = make_intent(
        intent_id, action=Handler(f"orfeo.screen:{target}"), slots={}, templates={}
    )
    assert never_a_tool(on_screen) == "it names controls on screen, which the planner has not seen"


def test_act_cannot_be_red() -> None:
    with pytest.raises(ManifestError, match="meta act cannot be red"):
        _ = make_intent("act", risk=Risk.RED, action=Meta(MetaKind.ACT), slots={}, templates={})


@pytest.mark.parametrize(
    ("risk", "hands_free", "asks"),
    [
        (Risk.GREEN, False, False),
        (Risk.GREEN, True, False),
        (Risk.YELLOW, False, False),
        (Risk.YELLOW, True, True),
        (Risk.RED, False, True),
        (Risk.RED, True, True),
    ],
)
def test_red_steps_always_wait_and_yellow_ones_when_hands_free(
    risk: Risk, *, hands_free: bool, asks: bool
) -> None:
    assert needs_voice(risk, hands_free=hands_free) is asks


def test_an_observation_names_the_step_and_its_slots() -> None:
    step = Match(MOVE, {"ws": 3}, "es")
    assert observation(step, Seen.RAN) == "ran window_move_ws ws=3: ok"
    assert (
        observation(step, Seen.FAILED, "hyprctl:\n  no")
        == "window_move_ws ws=3 failed: «hyprctl: no»"
    )
    assert (
        observation(step, Seen.REFUSED, "needs voice") == "window_move_ws ws=3 refused: needs voice"
    )


def test_a_reply_is_read_back_as_quoted_data_and_a_private_one_not_at_all() -> None:
    step = Match(PLAY, {}, "es")
    assert observation(step, Seen.ANSWERED, "Nothing playing") == "play answered: «Nothing playing»"
    assert observation(step, Seen.KEPT, "secret") == "play answered (kept from the model)"


def test_a_long_reply_is_clipped() -> None:
    told = observation(Match(PLAY, {}, "es"), Seen.ANSWERED, "a" * 1000)
    assert len(told) < OBSERVATION_LIMIT + 30
    assert told.endswith("…»")


def test_dictated_slots_never_reach_an_observation() -> None:
    translate = make_intent(
        "translate_type",
        action=Meta(MetaKind.TRANSLATE_TYPE),
        slots={
            "text": TextSlot(name="text"),
            "lang": ChoiceSlot(name="lang", values={"inglés": "en"}),
        },
        templates={},
    )
    step = Match(translate, {"text": "my password", "lang": "en"}, "es")
    assert "password" not in observation(step, Seen.RAN)


def course() -> Course:
    return Course(
        act=Match(ACT, {}, "es"), request="pon música y sube el volumen", left=PLAN_BUDGET
    )


def test_a_plan_has_one_budget_the_longer_of_its_own_and_the_layer_s() -> None:
    assert plan_budget(8.0) == PLAN_BUDGET
    assert plan_budget(45.0) == 45.0


def test_each_turn_spends_the_budget_and_keeps_the_farthest_trust() -> None:
    later = course().turned(4.0, Trust.LAN).turned(3.0, Trust.LOCAL)
    assert (later.turns, later.left, later.trust) == (2, PLAN_BUDGET - 7.0, Trust.LAN)


def test_a_plan_stops_turning_at_its_turn_limit_or_when_its_time_is_out() -> None:
    assert course().spent() is None
    assert replace(course(), turns=MAX_TURNS).spent() is PlanEnd.LIMIT
    assert replace(course(), left=0.2).spent() is PlanEnd.BUDGET


def test_a_plan_refuses_a_fifth_action_and_the_same_step_twice() -> None:
    first = Match(MOVE, {"ws": 3}, "es")
    done = course().acted(first, "ran window_move_ws ws=3: ok")
    assert done.actions == 1
    assert done.refuses(Match(MOVE, {"ws": 3}, "es")) is PlanEnd.LIMIT
    assert done.refuses(Match(MOVE, {"ws": 4}, "es")) is None
    full = replace(course(), done=("play",) * MAX_ACTIONS)
    assert full.refuses(Match(PLAY, {}, "es")) is PlanEnd.LIMIT


def test_a_held_step_says_which_plan_it_belongs_to() -> None:
    assert plan_context(course()) == "Paso 1 de un plan"
    done = course().acted(Match(PLAY, {}, "es"), "ran play: ok")
    assert plan_context(done) == "Paso 2 de un plan; ya hecho: play"
    english = Course(act=Match(ACT, {}, "en"), request="x", left=1.0, done=("play", "next"))
    assert plan_context(english) == "Step 3 of a plan; already done: play, next"


# --- failures read by the model (D-232) ---------------------------------------------------

MOVE_3 = Match(MOVE, {"ws": 3}, "es")


def failed(start: Course, step: Match, why: str) -> Course:
    return start.acted(step, observation(step, Seen.FAILED, why), failed=why)


def test_a_failed_step_is_kept_with_why_and_counts_as_an_action() -> None:
    after = failed(course(), MOVE_3, "hyprctl: no")
    assert after.actions == 1
    assert [(f.step, f.why, f.index) for f in after.failures] == [(MOVE_3, "hyprctl: no", 0)]
    assert after.seen == ("window_move_ws ws=3 failed: «hyprctl: no»",)


def test_the_step_that_just_failed_asked_again_is_stuck_not_a_limit() -> None:
    after = failed(course(), MOVE_3, "hyprctl: no")
    assert after.refuses(Match(MOVE, {"ws": 3}, "es")) is PlanEnd.STUCK
    assert after.refuses(Match(MOVE, {"ws": 4}, "es")) is None


def test_the_same_step_failing_twice_is_stuck_even_with_a_step_between() -> None:
    after = failed(course(), MOVE_3, "hyprctl: no").acted(Match(PLAY, {}, "es"), "ran play: ok")
    assert after.refuses(MOVE_3) is None
    assert after.stuck(MOVE_3, "something else") is True
    assert after.stuck(Match(MOVE, {"ws": 4}, "es"), "something else") is False


def test_two_tools_failing_alike_are_stuck_one_tool_with_other_slots_is_not() -> None:
    after = failed(course(), MOVE_3, "Bus  down")
    assert after.stuck(Match(PLAY, {}, "es"), "bus down") is True
    assert after.stuck(Match(PLAY, {}, "es"), "no player") is False
    assert after.stuck(Match(MOVE, {"ws": 4}, "es"), "bus down") is False


def test_a_tool_ruled_out_is_named_with_why_and_takes_no_action() -> None:
    ruled = course().ruled_out("window_move_ws")
    assert (ruled.out, ruled.unusable, ruled.actions) == (
        frozenset({"window_move_ws"}),
        (("window_move_ws", UNUSABLE),),
        0,
    )


def test_a_tool_ruled_out_is_back_once_a_step_does_its_part() -> None:
    """D-244: "abre Netflix … y abre ahí Firefox": no app for the one, one for the other."""
    ruled = course().ruled_out("window_move_ws")
    after = failed(ruled, Match(PLAY, {}, "es"), "no player")
    assert after.out == {"window_move_ws"}
    assert ruled.looked("read_selection: «x»", ("x",), 0.0).out == {"window_move_ws"}
    assert after.acted(Match(CLIP, {}, "es"), "ran clipboard_read: ok").out == frozenset()


def test_a_held_step_s_plan_names_only_the_steps_that_did_their_part() -> None:
    after = failed(course(), MOVE_3, "hyprctl: no").acted(Match(PLAY, {}, "es"), "ran play: ok")
    assert plan_context(after) == "Paso 3 de un plan; ya hecho: play"


def test_a_stuck_plan_says_what_it_tried_why_what_it_did_and_that_the_rest_is_left() -> None:
    assert stuck_words(Language.ES, ["abre netflix", "abre netflix"], "No hay ese sitio.", []) == (
        "No pude terminarlo: probé «abre netflix» y falló: No hay ese sitio."
        + " Lo demás quedó sin hacer."
    )
    assert stuck_words(Language.EN, ["a", "b", "c"], None, ["play"]) == (
        "I couldn't finish it: I tried «a», «b» and «c» and it failed."
        + " I did «play». The rest is not done."
    )


def test_a_lookup_may_follow_a_step_or_a_lookup_but_never_a_read() -> None:
    """D-129: the query is written from the request alone, so a step ran or a lookup
    taken before is no reason to refuse; a read is, since the request wants it."""
    assert course().refuses_lookup() is None
    ran = course().acted(Match(PLAY, {}, "es"), "ran play: ok")
    assert ran.refuses_lookup() is None
    searched = course().looked("web_lookup …", (), 0.0, web=True)
    assert searched.refuses_lookup() is None
    selected = ran.looked("read_selection: «hunter2»", ("hunter2",), 0.0)
    assert selected.refuses_lookup() == AFTER_A_READ
    screen = course().looked("look_screen …", (), 0.0)
    assert screen.refuses_lookup() == AFTER_A_READ


def test_a_refused_lookup_is_told_and_takes_no_look() -> None:
    """D-132: the model reads the refusal, which is never clipped, and is marked as told
    so that asking again ends the plan; nothing was read or sent, so no look counts."""
    selected = course().looked("read_selection: «hunter2»", ("hunter2",), 0.0)
    seen = look_observation(Look(Target.WEB, "q"), None, AFTER_A_READ)
    assert seen == f"web_lookup refused: {AFTER_A_READ}"
    told = selected.refused_lookup(seen)
    assert (told.told, told.looks, told.lookups) == (True, 1, 0)
    assert told.seen[-1] == seen
    assert told.refuses_lookup() == AFTER_A_READ
    assert not selected.told


def test_a_refused_lookup_is_said_in_the_request_s_language() -> None:
    assert lookup_refused(Language.ES).startswith("No busco en internet lo que leí")
    assert lookup_refused(Language.EN).startswith("I don't look up on the web what I read")


def test_a_step_that_only_points_is_told_and_counts_no_action() -> None:
    """D-136: nothing ran, so the plan counts no action, and the model is told once."""
    seen = f"web_search text=esto refused: {pointer_refusal(read=False)}"
    told = course().refused_pointer(seen)
    assert (told.pointed, told.actions, told.seen) == (True, 0, (seen,))
    assert not course().pointed


def test_a_pointer_refusal_says_to_read_first_or_to_copy_what_was_read() -> None:
    assert "run read_selection or look_screen first" in pointer_refusal(read=False)
    assert "copy the text read" in pointer_refusal(read=True)
    assert len(pointer_refusal(read=False)) < OBSERVATION_LIMIT - 60


def test_a_pointer_refused_is_said_in_the_request_s_language_with_its_words() -> None:
    assert pointer_refused(Language.ES, "lo  seleccionado").startswith(
        "No uso «lo seleccionado» como valor"
    )
    assert pointer_refused(Language.EN, "what I selected").startswith(
        "I don't use “what I selected” as a value"
    )


def test_the_plan_has_read_once_it_read_the_selection_or_the_screen_not_the_web() -> None:
    assert not course().read
    assert not course().looked("web_lookup …", (), 0.0, web=True).read
    assert course().looked("read_selection: «x»", ("x",), 0.0).read


def test_the_language_is_the_act_utterance_s() -> None:
    assert course().language is Language.ES


def test_a_red_tool_without_the_words_that_ask_for_it_is_in_no_plan() -> None:
    red = make_intent("wipe", risk=Risk.RED, action=Command(("wipe",)), slots={}, templates={})
    assert unasked([red, PLAY], "wipe it") == {"wipe"}
    chosen = tools(Catalog([red, PLAY]), AgentTools(plugins=frozenset({"wipe"})), {"play"})
    assert chosen.problems == (
        "layers.agent.tools: 'wipe' is red without asked_by: no plan takes it",
    )


# --- the controls of the window in focus (D-246) ------------------------------------------

PAGE = Page(
    "SECRET-title",
    "secret.test",
    "",
    (PlacedControl(Control("SECRET-name", ControlRole.LINK), "SECRET-heading"),),
)
CONTROLS = Look(Target.CONTROLS)
PRESS = make_intent("press_control", action=Handler("orfeo.screen:press"), slots={}, templates={})
POINT = make_intent("point_at", action=Handler("orfeo.screen:point"), slots={}, templates={})


def test_a_look_at_the_controls_is_neither_a_look_nor_an_action() -> None:
    after = course().paged(PAGE, PAGE_SEEN, 2.0)
    assert after.page is PAGE
    assert (after.looks, after.actions, after.turns) == (0, 0, 0)
    assert after.left == PLAN_BUDGET - 2.0 + PAGE_SECONDS
    assert after.seen == (PAGE_SEEN,)
    assert after.refuses_look() is None


def test_a_plan_that_looked_at_a_page_has_more_actions_turns_and_time() -> None:
    looked = course().paged(PAGE, PAGE_SEEN, 0.0)
    assert looked.left == PLAN_BUDGET + PAGE_SECONDS
    assert looked.paged(PAGE, PAGE_SEEN, 0.0).left == looked.left
    assert replace(looked, turns=MAX_PAGE_TURNS - 1).spent() is None
    assert replace(looked, turns=MAX_PAGE_TURNS).spent() is PlanEnd.LIMIT
    play = Match(PLAY, {}, "es")
    busy = replace(looked, done=("move",) * (MAX_PAGE_ACTIONS - 1))
    assert busy.refuses(play) is None
    assert replace(looked, done=("move",) * MAX_PAGE_ACTIONS).refuses(play) is PlanEnd.LIMIT


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("Bruno", 1),
        ("bruno.", 1),
        ("el perfil de Bruno", 1),
        ("los niños", 2),
        ("niños", 2),
        ("the kids profile", 3),
        ("García", None),
        ("Ana", 4),
        ("no, Bruno no", None),
        ("el perfil", None),
        ("", None),
    ],
)
def test_an_option_is_named_only_by_its_name(text: str, number: int | None) -> None:
    names = ("Bruno", "Los niños", "Kids", "Ana García", "Luis García")
    assert option_named(text, names) == number


def test_words_that_only_go_around_a_name_name_no_option_made_of_them() -> None:
    assert option_named("la cuenta", ("Perfil", "Ana")) is None
    assert option_named("perfil", ("Perfil", "Ana")) == 1


def test_a_name_shared_by_two_options_names_neither() -> None:
    assert option_named("Ana", ("Ana", "ana")) is None


def test_what_a_page_did_tells_a_dialog_from_a_change_of_its_controls() -> None:
    dialog = replace(PAGE, dialog="", modal=True)
    assert page_change(PAGE, dialog) == "a dialog opened"
    assert page_change(dialog, PAGE) == "the dialog closed"
    assert page_change(PAGE, replace(PAGE, left_out=3)) == "the controls of the page changed"
    assert page_change(PAGE, PAGE) == "nothing changed on the page"


def test_a_control_moved_but_the_same_is_no_change() -> None:
    one = PlacedControl(Control("Ver", ControlRole.LINK, path=(1,)))
    there = replace(one, control=replace(one.control, path=(2,)))
    page = replace(PAGE, controls=(one,))
    assert page_change(page, replace(page, controls=(there,))) == "nothing changed on the page"


def test_a_step_may_move_the_focus_only_by_launching_or_asking_the_compositor() -> None:
    play = Match(PLAY, {}, "es")
    assert not moves_focus(play, [("playerctl", "play")])
    assert moves_focus(play, [("hyprctl", "dispatch", "x")])


def test_the_words_of_a_plan_that_stopped_or_asks_are_said_in_its_language() -> None:
    names = ("Ana", "Luis")
    assert which_question(Language.EN, names) == "Which one: 1 Ana, 2 Luis?"
    assert must_choose_words(Language.EN, names).endswith("I can't ask you here: 1 Ana, 2 Luis.")
    assert focus_lost_words(Language.EN, ()) == "I stopped: another window took the focus."
    assert "that control" in already_pressed_words(Language.EN, None)
    assert "«Ver»" in already_pressed_words(Language.ES, "Ver")


def test_the_results_and_the_sources_hold_nothing_of_the_page() -> None:
    assert look_observation(CONTROLS, "1. link «SECRET-name»") == PAGE_SEEN
    assert look_sources(CONTROLS, 'link "SECRET-name"') == ()
    assert look_observation(CONTROLS, None, "no\n window") == "look_controls refused: no window"


def test_no_repr_of_a_course_shows_its_page() -> None:
    after = course().paged(PAGE, PAGE_SEEN, 0.0)
    assert "secret" not in repr(after).casefold()
    assert " page=" not in repr(after)


def test_the_controls_read_again_take_the_place_of_the_last() -> None:
    looked = course().paged(PAGE, PAGE_SEEN, 0.0)
    fresh = replace(PAGE, title="x")
    after = looked.repaged(fresh)
    assert (after.page, after.seen, after.left) == (fresh, looked.seen, looked.left)
    assert after.repaged(None).page is None


def test_controls_that_could_not_be_read_are_out_until_a_step_acts() -> None:
    told = course().paged(PAGE, PAGE_SEEN, 0.0).unpaged("look_controls refused: x", 2.0)
    assert (told.page, told.page_told, told.left) == (
        None,
        True,
        PLAN_BUDGET - 2.0 + PAGE_SECONDS,
    )
    assert told.seen[-1] == "look_controls refused: x"
    assert not told.acted(Match(PLAY, {}, "es"), "ran play: ok").page_told


def test_a_lookup_never_follows_a_look_at_the_controls() -> None:
    looked = course().paged(PAGE, PAGE_SEEN, 0.0)
    assert looked.refuses_lookup() == AFTER_A_READ
    assert looked.repaged(None).refuses_lookup() == AFTER_A_READ
    assert course().repaged(PAGE).repaged(None).read
    assert not course().unpaged("look_controls refused: x", 0.0).read


def test_only_with_presses_is_press_control_a_tool_and_point_at_never() -> None:
    catalog = Catalog([PRESS, POINT, PLAY])
    builtin = {"press_control", "point_at", "play"}
    assert ids(tools(catalog, AgentTools(), builtin).intents) == ["play"]
    assert ids(tools(catalog, AgentTools(), builtin, presses=True).intents) == [
        "play",
        "press_control",
    ]
    denied = AgentTools(deny=frozenset({"press_control"}))
    assert "press_control" not in tools(catalog, denied, builtin, presses=True)


def test_an_episode_keeps_a_look_at_the_controls_as_a_look() -> None:
    step = EpisodeStep(StepKind.LOOK, Target.CONTROLS.value, StepOutcome.LOOKED, read=3)
    assert step.name == "look_controls"
    assert Target.CONTROLS.shown == "controls"
