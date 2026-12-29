import re
from collections.abc import Callable

import pytest

from orfeo.domain.errors import ManifestError, SlotValueError
from orfeo.domain.intent import (
    OPTION_SLOT,
    Command,
    Handler,
    Intent,
    Meta,
    MetaKind,
    Risk,
    clipboard_tails,
    kinds,
    with_plugin,
)
from orfeo.domain.items import Role
from orfeo.domain.language import Language
from orfeo.domain.slots import (
    ChoiceSlot,
    DateSlot,
    DynamicSlot,
    IntSlot,
    RefSlot,
    SlotSpec,
    TextSlot,
)
from orfeo.domain.todos import TITLE_LIMIT, TODO_KIND
from tests.factories import TIMER_SLOTS, WS, make_intent


def test_valid_intent_renders_argv_with_typed_slots() -> None:
    intent = make_intent()
    assert intent.action == Command(("hyprctl", "dispatch", "movetoworkspace", "{ws}"))
    assert Command(("wpctl", "set-volume", "@SINK@", "{ws}%")).render({"ws": 4}) == (
        "wpctl",
        "set-volume",
        "@SINK@",
        "4%",
    )


@pytest.mark.parametrize(
    ("arg", "rendered"),
    [
        ("hl.dsp.focus({{ workspace = {ws} }})", "hl.dsp.focus({ workspace = 3 })"),
        ("{{ws}}", "{ws}"),
        ("{{{ws}}}", "{3}"),
        ("}}{{", "}{"),
        ("hl.dsp.window.pin()", "hl.dsp.window.pin()"),
    ],
)
def test_doubled_braces_render_as_literal_braces(arg: str, rendered: str) -> None:
    command = Command(("hyprctl", "dispatch", arg))
    assert command.render({"ws": 3}) == ("hyprctl", "dispatch", rendered)
    _ = make_intent(action=command)


def test_doubled_braces_are_not_slots() -> None:
    assert Command(("x", "{{ws}}", "{{ a = {ws} }}")).slot_names() == {"ws"}
    assert Command(("x", "{{nope}}")).slot_names() == set()


def test_render_without_a_needed_value_fails() -> None:
    with pytest.raises(SlotValueError):
        Command(("hyprctl", "{ws}")).render({})


@pytest.mark.parametrize(
    ("build", "problem"),
    [
        (lambda: make_intent("Window-Move"), "snake_case"),
        (
            lambda: make_intent(
                templates={Language.ES: ("mueve {x}",), Language.EN: ("move {ws}",)}
            ),
            "undeclared slot {x}",
        ),
        (lambda: make_intent(templates={Language.ES: ("mueve al {ws}",)}), "missing for en"),
        (lambda: make_intent(action=Command(("hyprctl", "{nope}"))), "undeclared slot {nope}"),
        (lambda: make_intent(action=Command(())), "program name"),
        (lambda: make_intent(action=Command(("{ws}",))), "program name cannot be a slot"),
        (lambda: make_intent(undo=Command(("hyprctl", "{gone}"))), "undeclared slot {gone}"),
        (lambda: make_intent(action=Handler("not a target")), "module:function"),
        (
            lambda: make_intent(slots={"ws": DynamicSlot(name="ws", source="My Apps")}),
            "source 'My Apps', which is not snake_case",
        ),
        (
            lambda: make_intent(
                slots={"ws": ChoiceSlot(name="ws", phrases={Language.ES: {"uno": "1"}})}
            ),
            "slot 'ws' has no phrases for en",
        ),
        (
            lambda: make_intent(
                action=Meta(MetaKind.REPEAT), slots={}, templates={}, undo=Command(("true",))
            ),
            "a meta intent cannot declare an undo",
        ),
        (
            lambda: make_intent(slots={"ws": DynamicSlot(name="ws", source="apps")}),
            "argv uses dynamic slot {ws}; a dynamic value needs a handler",
        ),
        (
            lambda: make_intent(
                action=Command(("true",)),
                slots={"ws": DynamicSlot(name="ws", source="apps")},
                undo=Command(("echo", "{ws}")),
            ),
            "argv uses dynamic slot {ws}",
        ),
        (
            lambda: Intent(
                id="dice",
                risk=Risk.GREEN,
                action=Handler("demo:dice"),
                this_window=True,
            ),
            "this_window is only for an intent that runs a command",
        ),
    ],
)
def test_invariant_violations_are_reported(build: Callable[[], Intent], problem: str) -> None:
    with pytest.raises(ManifestError, match=re.escape(problem)):
        build()


@pytest.mark.parametrize(
    "arg", ["{ws.__class__}", "{ws[0]}", "{ws!r}", "{ws:>10}", "{", "a}b", "{{{", "}}}", "{{ws}"]
)
def test_argv_rejects_anything_but_plain_placeholders(arg: str) -> None:
    with pytest.raises(ManifestError):
        make_intent(action=Command(("hyprctl", arg)))


def test_every_problem_is_reported_not_only_the_first() -> None:
    with pytest.raises(ManifestError) as caught:
        make_intent("Bad-Id", action=Command(("hyprctl", "{nope}")))
    assert len(caught.value.problems) == 2


DIR = ChoiceSlot(name="dir", values={"sube": "+", "baja": "-", "turbo": "!"})
STEP = Command(("wpctl", "5%{dir}"))
INVERSE = {"dir": {"+": "-", "-": "+", "!": "!"}}


def test_inverse_renders_the_mapped_value_and_leaves_other_slots_alone() -> None:
    undo = Command(("wpctl", "{ws}", "5%{dir}", "{{dir}}"), inverse={"dir": {"+": "-"}})
    assert undo.render({"dir": "+", "ws": 2}) == ("wpctl", "2", "5%-", "{dir}")
    with pytest.raises(SlotValueError, match="'-' has no inverse"):
        undo.render({"dir": "-", "ws": 2})


def test_undo_with_a_total_inverse_is_valid() -> None:
    undo = Command(("wpctl", "5%{dir}"), inverse=INVERSE)
    intent = make_intent(action=STEP, slots={"dir": DIR}, templates={}, undo=undo)
    assert isinstance(intent.undo, Command)
    assert intent.undo.render(intent.bind({"dir": "+"})) == ("wpctl", "5%-")


def test_every_inverse_problem_is_reported_together() -> None:
    undo = Command(
        ("wpctl", "5%{dir}"),
        inverse={"dir": {"+": "-", "-": "up", "x": "+"}, "ws": {"1": "2"}, "gone": {"a": "b"}},
    )
    slots = {"dir": DIR, "ws": WS}
    with pytest.raises(ManifestError) as caught:
        make_intent(action=STEP, slots=slots, templates={}, undo=undo)
    assert caught.value.problems == (
        "value '!' of slot 'dir' has no inverse",
        "inverse of 'dir' maps 'x', which is not a value of the slot",
        "inverse of 'dir' maps '-' to 'up', which is not a value of the slot",
        "inverse of 'gone' needs a declared choice slot",
        "inverse of 'ws' needs a declared choice slot",
    )


def test_an_inverse_must_be_used_by_its_argv() -> None:
    with pytest.raises(ManifestError, match="inverse of 'dir' is never used"):
        make_intent(
            action=STEP,
            slots={"dir": DIR},
            templates={},
            undo=Command(("wpctl", "mute"), inverse=INVERSE),
        )


def test_intent_without_templates_is_valid_for_llm_only_routing() -> None:
    assert make_intent(templates={}).templates == {}


def test_bind_coerces_and_drops_unknown_entities() -> None:
    assert make_intent().bind({"ws": 3.0, "stray": "x"}) == {"ws": 3}


@pytest.mark.parametrize(
    "slots",
    [
        {},
        {"profile": DynamicSlot(name="profile", source="apps")},
        {"name": DynamicSlot(name="name", source="profiles")},
    ],
)
def test_profile_set_needs_a_profile_slot_of_the_profiles_source(
    slots: dict[str, DynamicSlot],
) -> None:
    with pytest.raises(ManifestError, match="needs slot 'profile' of source 'profiles'"):
        _ = make_intent(
            "profile_set",
            risk=Risk.GREEN,
            action=Meta(MetaKind.PROFILE_SET),
            slots=slots,
            templates={},
        )


@pytest.mark.parametrize(
    "project",
    [DynamicSlot(name="project", source="scenes"), TextSlot(name="project")],
)
@pytest.mark.parametrize(
    "kind",
    [
        MetaKind.SESSION_OPEN,
        MetaKind.SESSION_SHOW,
        MetaKind.SESSION_SWITCH,
        MetaKind.SESSION_CLOSE,
        MetaKind.SESSION_SAID,
    ],
)
def test_a_session_takes_its_project_only_from_the_projects_source(
    project: SlotSpec, kind: MetaKind
) -> None:
    with pytest.raises(ManifestError, match=f"meta {kind}: slot 'project' must be of source"):
        _ = make_intent(kind.value, action=Meta(kind), slots={"project": project}, templates={})


def test_session_open_needs_no_project() -> None:
    project = DynamicSlot(name="project", source="projects")
    for slots in ({}, {"project": project}):
        _ = make_intent(
            "session_open", action=Meta(MetaKind.SESSION_OPEN), slots=slots, templates={}
        )


@pytest.mark.parametrize(
    "slots",
    [
        {},
        {"scene": DynamicSlot(name="scene", source="profiles")},
        {"name": DynamicSlot(name="name", source="scenes")},
    ],
)
def test_scene_set_needs_a_scene_slot_of_the_scenes_source(slots: dict[str, DynamicSlot]) -> None:
    with pytest.raises(ManifestError, match="needs slot 'scene' of source 'scenes'"):
        _ = make_intent("scene_set", action=Meta(MetaKind.SCENE_SET), slots=slots, templates={})


@pytest.mark.parametrize(
    "slots",
    [
        {},
        {OPTION_SLOT: ChoiceSlot(name=OPTION_SLOT, values={"uno": "1"})},
        {OPTION_SLOT: ChoiceSlot(name=OPTION_SLOT, values={"uno": "1", "dos": "2", "tres": "3"})},
        {OPTION_SLOT: ChoiceSlot(name=OPTION_SLOT, values={str(n): str(n) for n in range(1, 5)})},
        {OPTION_SLOT: ChoiceSlot(name=OPTION_SLOT, values={str(n): str(n) for n in range(1, 22)})},
        {OPTION_SLOT: IntSlot(name=OPTION_SLOT, minimum=1, maximum=2)},
    ],
)
def test_choose_option_needs_an_option_slot_of_one_to_twenty(slots: dict[str, SlotSpec]) -> None:
    with pytest.raises(ManifestError, match="needs choice slot 'option' of values 1 to 20"):
        _ = make_intent(
            "choose_option",
            action=Meta(MetaKind.CHOOSE_OPTION),
            slots=slots,
            templates={},
        )


@pytest.mark.parametrize(
    ("kind", "slots", "problem"),
    [
        (MetaKind.TIMER_SET, {}, "meta timer_set needs slots 'amount' and 'unit', or 'length'"),
        (MetaKind.REMIND, TIMER_SLOTS, "meta remind needs text slot 'note'"),
        (MetaKind.TIMER_CANCEL, {}, "meta timer_cancel needs choice slot 'which'"),
    ],
)
def test_a_timer_intent_needs_the_slots_the_executor_reads(
    kind: MetaKind, slots: dict[str, SlotSpec], problem: str
) -> None:
    with pytest.raises(ManifestError, match=re.escape(problem)):
        _ = make_intent(kind.value, action=Meta(kind), slots=slots, templates={})


TITLE = TextSlot(name="title", max_length=TITLE_LIMIT)
TODO_REF = RefSlot(name="todo", kind=TODO_KIND)
WHEN = DateSlot(name="when")
REPEATING = DateSlot(name="when", repeat=True)


def todo_meta(
    kind: MetaKind,
    slots: dict[str, SlotSpec],
    acts_on: str = "",
    role: Role | None = None,
) -> Intent:
    return make_intent(
        kind.value, action=Meta(kind), slots=slots, templates={}, acts_on=acts_on, role=role
    )


def test_the_to_do_metas_as_the_executor_reads_them() -> None:
    _ = todo_meta(MetaKind.TODO_ADD, {"title": TITLE, "when": WHEN})
    _ = todo_meta(MetaKind.TODO_ADD, {"title": TITLE, "when": REPEATING})
    _ = todo_meta(MetaKind.TODO_STOP, {"todo": TODO_REF})
    _ = todo_meta(MetaKind.TODO_LIST, {}, TODO_KIND, Role.LIST)
    _ = todo_meta(MetaKind.TODO_DONE, {"todo": TODO_REF}, TODO_KIND, Role.DONE)
    _ = todo_meta(MetaKind.TODO_LATER, {"todo": TODO_REF, "when": WHEN}, TODO_KIND, Role.LATER)
    _ = todo_meta(MetaKind.LATER, {"when": WHEN})
    _ = todo_meta(MetaKind.NOTE_ADD, {"text": TextSlot(name="text", max_length=1000)})
    _ = todo_meta(MetaKind.NOTE_SEARCH, {"query": TextSlot(name="query", max_length=100)})
    listing = todo_meta(MetaKind.TODO_LIST, {}, TODO_KIND, Role.LIST)
    assert with_plugin(listing, "orfeo").acts_on == "todo.item@orfeo"


@pytest.mark.parametrize(
    ("kind", "slots", "acts_on", "role", "problems"),
    [
        (
            MetaKind.TODO_ADD,
            {"when": TextSlot(name="when")},
            "",
            None,
            [
                "meta todo_add needs text slot 'title'",
                "meta todo_add slot 'when' must be a date of a moment, not a span",
            ],
        ),
        (
            MetaKind.TODO_ADD,
            {"title": TextSlot(name="title", max_length=TITLE_LIMIT + 1)},
            "",
            None,
            ["meta todo_add slot 'title': max_length must be at most 120"],
        ),
        (
            MetaKind.TODO_LIST,
            {},
            "",
            None,
            ["meta todo_list needs acts_on 'todo.item' and role list"],
        ),
        (
            MetaKind.TODO_LIST,
            {},
            "mail.thread",
            Role.LIST,
            ["meta todo_list needs acts_on 'todo.item' and role list"],
        ),
        (
            MetaKind.TODO_DONE,
            {"todo": TODO_REF},
            TODO_KIND,
            Role.LATER,
            ["meta todo_done needs acts_on 'todo.item' and role done"],
        ),
        (
            MetaKind.TODO_LATER,
            {"todo": TODO_REF, "when": DateSlot(name="when", span=True)},
            TODO_KIND,
            Role.DONE,
            [
                "meta todo_later needs acts_on 'todo.item' and role later",
                "meta todo_later slot 'when' must be a date of a moment, not a span",
            ],
        ),
        (
            MetaKind.TODO_LATER,
            {"todo": TODO_REF, "when": REPEATING},
            TODO_KIND,
            Role.LATER,
            ["meta todo_later slot 'when': only a new to-do repeats"],
        ),
        (
            MetaKind.TODO_STOP,
            {"todo": RefSlot(name="todo", kind="mail.thread")},
            "",
            None,
            ["meta todo_stop needs one required ref slot of kind 'todo.item'"],
        ),
        (
            MetaKind.TODO_STOP,
            {},
            "",
            None,
            ["meta todo_stop needs one required ref slot of kind 'todo.item'"],
        ),
        (MetaKind.NOTE_ADD, {}, "", None, ["meta note_add needs text slot 'text'"]),
        (
            MetaKind.NOTE_ADD,
            {"text": TextSlot(name="text", max_length=1001)},
            "",
            None,
            ["meta note_add slot 'text': max_length must be at most 1000"],
        ),
        (
            MetaKind.NOTE_SEARCH,
            {"text": TextSlot(name="text", max_length=101)},
            "",
            None,
            ["meta note_search needs text slot 'query'"],
        ),
        (
            MetaKind.NOTE_SEARCH,
            {"query": TextSlot(name="query", max_length=101)},
            "",
            None,
            ["meta note_search slot 'query': max_length must be at most 100"],
        ),
        (
            MetaKind.LATER,
            {"todo": TODO_REF, "when": IntSlot(name="when", minimum=0, maximum=59)},
            TODO_KIND,
            Role.LATER,
            [
                "meta later slot 'when' must be a date of a moment, not a span",
                "meta later acts on the focus item, whatever its kind: no acts_on",
            ],
        ),
    ],
)
def test_every_problem_with_a_to_do_meta_is_reported(
    kind: MetaKind,
    slots: dict[str, SlotSpec],
    acts_on: str,
    role: Role | None,
    problems: list[str],
) -> None:
    with pytest.raises(ManifestError) as raised:
        _ = todo_meta(kind, slots, acts_on, role)
    assert list(raised.value.problems) == problems


def test_a_built_in_listing_lists_the_kind_it_acts_on() -> None:
    listing = todo_meta(MetaKind.TODO_LIST, {}, TODO_KIND, Role.LIST)
    done = todo_meta(MetaKind.TODO_DONE, {"todo": TODO_REF}, TODO_KIND, Role.DONE)
    assert kinds(listing) == (frozenset({TODO_KIND}), frozenset())
    assert kinds(done) == (frozenset(), frozenset({TODO_KIND}))


def test_timer_slots_bind_no_other_meta_intent() -> None:
    intent = make_intent("timer_status", action=Meta(MetaKind.TIMER_STATUS), slots={}, templates={})
    assert intent.slots == {}


def test_choose_option_takes_its_phrases_in_any_language() -> None:
    option = ChoiceSlot(
        name=OPTION_SLOT,
        values={str(n): str(n) for n in range(1, 21)},
        phrases={
            Language.ES: {"uno": "1", "dos": "2", "tres": "3", "cuatro": "4"},
            Language.EN: {"one": "1", "two": "2", "three": "3", "four": "4"},
        },
    )
    intent = make_intent(
        "choose_option",
        action=Meta(MetaKind.CHOOSE_OPTION),
        slots={OPTION_SLOT: option},
        templates={},
    )
    assert intent.slots[OPTION_SLOT] == option


def ask(risk: Risk = Risk.GREEN, **examples: tuple[str, ...]) -> Intent:
    return Intent(
        id="ask_general",
        risk=risk,
        action=Meta(MetaKind.ASK_GENERAL),
        examples={Language(lang): said for lang, said in examples.items()},
    )


def test_an_intent_may_be_shown_by_examples_alone() -> None:
    intent = ask(es=("¿cuánto es 2 más 2?",), en=("what's 2 plus 2?",))
    assert intent.templates == {}
    assert intent.examples[Language.EN] == ("what's 2 plus 2?",)


def test_examples_in_one_language_need_the_other() -> None:
    with pytest.raises(ManifestError, match="examples missing for en"):
        _ = ask(es=("¿qué es un mol?",))


def test_an_example_must_say_something() -> None:
    with pytest.raises(ManifestError, match="an example must not be empty"):
        _ = ask(es=("  ",), en=("what is a mole?",))


def test_a_question_is_never_red() -> None:
    with pytest.raises(ManifestError, match="meta ask_general cannot be red"):
        _ = ask(Risk.RED)
    assert ask(Risk.YELLOW).risk is Risk.YELLOW


@pytest.mark.parametrize("kind", [MetaKind.ASK_DETAIL, MetaKind.ASK_MORE])
def test_a_long_answer_is_never_red(kind: MetaKind) -> None:
    with pytest.raises(ManifestError, match=f"meta {kind} cannot be red"):
        _ = make_intent(kind.value, risk=Risk.RED, action=Meta(kind), slots={}, templates={})


def test_a_text_slot_reaches_no_argv_and_every_use_is_reported() -> None:
    """D-081: free text is only a handler's to place, in `run` and in `undo` alike."""
    with pytest.raises(ManifestError) as raised:
        make_intent(
            action=Command(("xdg-open", "https://example.com/?q={ws}")),
            slots={"ws": TextSlot(name="ws")},
            undo=Command(("echo", "{ws}")),
        )
    assert raised.value.problems == (
        "argv uses text slot {ws}; free text needs a handler",
        "argv uses text slot {ws}; free text needs a handler",
    )


def test_a_date_slot_reaches_no_argv() -> None:
    """D-205: a date is words said, resolved only by a handler when it runs."""
    with pytest.raises(ManifestError) as raised:
        make_intent(action=Command(("date", "-d", "{ws}")), slots={"ws": DateSlot(name="ws")})
    assert raised.value.problems == ("argv uses date slot {ws}; a date needs a handler",)


def test_a_handler_may_take_a_text_slot() -> None:
    intent = make_intent(action=Handler("orfeo.web:search"), slots={"ws": TextSlot(name="ws")})
    assert intent.bind({"ws": " recetas  de pasta. "}) == {"ws": "recetas de pasta"}


def test_an_undo_may_be_a_handler_named_like_any_other() -> None:
    """D-089: a handler resolves the undo from the match that ran."""
    reopen = Handler("orfeo.browser:tab_reopen")
    assert make_intent(action=Handler("orfeo.browser:tab_close"), undo=reopen).undo == reopen
    with pytest.raises(ManifestError) as caught:
        _ = make_intent(action=Handler("bad"), undo=Handler("worse"))
    assert caught.value.problems == (
        "handler 'bad' is not 'module:function'",
        "undo handler 'worse' is not 'module:function'",
    )


# --- translate_type (D-091) -------------------------------------------------------------

TRANSLATE_SLOTS: dict[str, SlotSpec] = {
    "lang": ChoiceSlot(name="lang", values={"inglés": "en", "español": "es"}),
    "text": TextSlot(name="text", max_length=1000),
}


def translate(slots: dict[str, SlotSpec]) -> Intent:
    return make_intent(
        "translate_type", action=Meta(MetaKind.TRANSLATE_TYPE), slots=slots, templates={}
    )


@pytest.mark.parametrize(
    ("slots", "problem"),
    [
        ({"lang": TRANSLATE_SLOTS["lang"]}, "meta translate_type needs text slot 'text'"),
        ({"text": TRANSLATE_SLOTS["text"]}, "meta translate_type needs choice slot 'lang'"),
        (
            {**TRANSLATE_SLOTS, "lang": ChoiceSlot(name="lang", values={"klingon": "tlh"})},
            "slot 'lang' has values that are no language it translates into: tlh",
        ),
    ],
)
def test_translate_type_needs_the_slots_the_executor_reads(
    slots: dict[str, SlotSpec], problem: str
) -> None:
    with pytest.raises(ManifestError, match=re.escape(problem)):
        _ = translate(slots)


def edit_with(slots: dict[str, SlotSpec]) -> Intent:
    return make_intent(
        "dictate_edit", action=Meta(MetaKind.DICTATE_EDIT), slots=slots, templates={}
    )


@pytest.mark.parametrize(
    "to",
    [
        TextSlot(name="to"),
        ChoiceSlot(name="to", values={"cópialo": "clipboard", "mándalo": "mail"}),
    ],
)
def test_dictate_edits_destination_is_a_choice_of_the_clipboard_only(to: SlotSpec) -> None:
    # The executor knows one place to send a rewrite to (D-125).
    with pytest.raises(ManifestError, match="slot 'to' must be a choice of 'clipboard' only"):
        _ = edit_with({"to": to})


def test_dictate_edits_destination_is_optional_and_its_phrases_are_its_tails() -> None:
    assert clipboard_tails(edit_with({}).slots) == ()
    to = ChoiceSlot(
        name="to",
        phrases={Language.ES: {"cópialo": "clipboard"}, Language.EN: {"copy it": "clipboard"}},
    )
    assert clipboard_tails(edit_with({"to": to}).slots) == ("cópialo", "copy it")


def test_only_translate_type_keeps_its_text_private() -> None:
    assert translate(TRANSLATE_SLOTS).private_slots == {"text"}
    search = make_intent(
        "web_search",
        action=Handler("orfeo.web:search"),
        slots={"query": TextSlot(name="query")},
        templates={},
    )
    assert search.private_slots == frozenset()


@pytest.mark.parametrize("length", [0, 2001])
def test_a_text_slot_longer_than_the_limit_is_a_manifest_problem(length: int) -> None:
    with pytest.raises(ManifestError, match="max_length must be from 1 to 2000"):
        _ = make_intent(
            "web_search",
            action=Handler("orfeo.web:search"),
            slots={"query": TextSlot(name="query", max_length=length)},
            templates={},
        )


def test_a_plugin_s_handler_intent_may_declare_that_it_answers() -> None:
    """D-158: only a plugin's handler replies to a question ahead of ask_web."""
    assert make_intent(action=Handler("weather:now"), answers=True).answers
    assert not make_intent(action=Handler("weather:now")).answers


@pytest.mark.parametrize(
    "action",
    [Command(("true",)), Meta(MetaKind.ASK_WEB), Handler("orfeo.media:now_playing")],
)
def test_answers_is_a_problem_on_anything_but_a_plugin_s_handler(
    action: Command | Meta | Handler,
) -> None:
    with pytest.raises(ManifestError) as caught:
        _ = Intent(id="x", risk=Risk.GREEN, action=action, answers=True)
    assert (
        "answers is only for a plugin's handler intent, or an mcp intent that replies"
        in caught.value.problems
    )


@pytest.mark.parametrize(
    ("description", "problem"),
    [
        ("Moves it.\nThen more.", "description: one line"),
        ("x" * 161, "description: at most 160 characters"),
    ],
)
def test_a_description_is_one_short_line(description: str, problem: str) -> None:
    with pytest.raises(ManifestError, match=problem):
        _ = make_intent(description=description)


@pytest.mark.parametrize(
    ("described", "problem"),
    [
        ({"nope": "a slot"}, "slot 'nope' has a description but is not declared"),
        ({"ws": "two\nlines"}, "slot 'ws': description is one line"),
        ({"ws": "x" * 101}, "slot 'ws': description at most 100 characters"),
    ],
)
def test_a_slot_description_is_of_a_declared_slot_and_short(
    described: dict[str, str], problem: str
) -> None:
    with pytest.raises(ManifestError, match=re.escape(problem)):
        _ = make_intent(slot_descriptions=described)


def test_the_words_that_ask_for_a_red_intent_are_checked() -> None:
    with pytest.raises(ManifestError) as error:
        _ = make_intent(asked_by={Language.ES: ("a",)})
    assert error.value.problems == (
        "asked_by: only a red intent waits for its words",
        "asked_by missing for en",
        "asked_by.es: 'a' is under 3 letters",
    )
