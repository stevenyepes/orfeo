from pathlib import Path
from textwrap import dedent

import pytest

from orfeo.adapters.manifests.yaml_directory import YamlManifestDirectory
from orfeo.domain.intent import Command, Handler, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.slots import ChoiceSlot, DynamicSlot, TextSlot
from orfeo.entrypoints.bootstrap import manifest_sources

VALID = """\
    id: volume_set
    risk: green
    slots:
      pct: {type: int, range: [0, 100]}
    templates:
      es: ["volumen al {pct}"]
      en: ["volume to {pct}"]
    run: [wpctl, set-volume, "@DEFAULT_AUDIO_SINK@", "{pct}%"]
"""


def write(root: Path, name: str, body: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(body), encoding="utf-8")
    return path


def test_loads_a_valid_manifest_from_nested_dirs(tmp_path: Path) -> None:
    write(tmp_path, "media/volume_set.yaml", VALID)
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.problems == []
    (intent,) = loaded.intents
    assert intent.risk is Risk.GREEN
    assert intent.action == Command(("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "{pct}%"))
    assert intent.templates[Language.ES] == ("volumen al {pct}",)


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (VALID + "    shell: true\n", "shell: Extra inputs are not permitted"),
        (VALID.replace("risk: green", "risk: purple"), "risk"),
        (
            VALID.replace("    run:", "    handler: x:y\n    run:"),
            "exactly one of 'run', 'handler', 'meta' or 'mcp'",
        ),
        (VALID.replace("{pct}%", "{level}%"), "undeclared slot {level}"),
        (VALID + f"    description: {'x' * 161}\n", "description: at most 160 characters"),
        ("    id: [unclosed\n", "unreadable"),
    ],
)
def test_reports_problems_with_their_file(tmp_path: Path, body: str, problem: str) -> None:
    path = write(tmp_path, "volume_set.yaml", body)
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.intents == []
    assert any(p.location == str(path) and problem in p.message for p in loaded.problems), (
        loaded.problems
    )


def test_file_name_must_be_the_intent_id(tmp_path: Path) -> None:
    write(tmp_path, "volume.yaml", VALID)
    (problem,) = YamlManifestDirectory(tmp_path).load().problems
    assert "must match the file name" in problem.message


def test_loads_a_dynamic_slot_and_a_handler(tmp_path: Path) -> None:
    write(
        tmp_path,
        "app_open.yaml",
        """\
        id: app_open
        risk: green
        slots:
          app: {type: dynamic, source: apps}
        templates: {es: ["abre {app}"], en: ["open {app}"]}
        handler: orfeo.apps:open
        """,
    )
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.problems == []
    (intent,) = loaded.intents
    assert intent.slots == {"app": DynamicSlot(name="app", source="apps")}
    assert intent.action == Handler("orfeo.apps:open")


SEARCH = """\
    id: web_search
    risk: green
    slots:
      query: {type: text}
    templates: {es: ["busca {query}"], en: ["search for {query}"]}
"""


def test_loads_a_text_slot_for_a_handler(tmp_path: Path) -> None:
    write(tmp_path, "web_search.yaml", SEARCH + "    handler: orfeo.web:search\n")
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.problems == []
    (intent,) = loaded.intents
    assert intent.slots == {"query": TextSlot(name="query")}


def test_a_text_slot_may_hold_more_than_a_search(tmp_path: Path) -> None:
    body = SEARCH.replace("{type: text}", "{type: text, max_length: 1000}")
    write(tmp_path, "web_search.yaml", body + "    handler: orfeo.web:search\n")
    (intent,) = YamlManifestDirectory(tmp_path).load().intents
    assert intent.slots == {"query": TextSlot(name="query", max_length=1000)}


def test_a_text_slot_past_the_limit_is_a_problem_of_the_file(tmp_path: Path) -> None:
    body = SEARCH.replace("{type: text}", "{type: text, max_length: 5000}")
    write(tmp_path, "web_search.yaml", body + "    handler: orfeo.web:search\n")
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.intents == []
    assert any("max_length must be from 1 to 2000" in p.message for p in loaded.problems)


def test_a_text_slot_in_run_is_a_problem_of_the_file(tmp_path: Path) -> None:
    path = write(
        tmp_path, "web_search.yaml", SEARCH + '    run: [xdg-open, "https://x.example/{query}"]\n'
    )
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.intents == []
    assert [(p.location, p.message) for p in loaded.problems] == [
        (str(path), "argv uses text slot {query}; free text needs a handler")
    ]


def test_missing_directory_is_a_problem_not_a_crash(tmp_path: Path) -> None:
    (problem,) = YamlManifestDirectory(tmp_path / "nope").load().problems
    assert problem.message == "not a directory"


def test_loads_a_meta_intent(tmp_path: Path) -> None:
    write(
        tmp_path,
        "repeat.yaml",
        """\
        id: repeat
        risk: green
        templates: {es: ["otra vez"], en: ["again"]}
        meta: repeat
        """,
    )
    (intent,) = YamlManifestDirectory(tmp_path).load().intents
    assert intent.action == Meta(MetaKind.REPEAT)


DIRECTION = """\
    id: volume_step
    risk: green
    slots:
      dir:
        type: choice
        {choice}
    templates: {{es: ["{{dir}} el volumen"], en: ["volume {{dir}}"]}}
    run: [wpctl, "5%{{dir}}"]
"""


def test_loads_per_language_choice_phrases(tmp_path: Path) -> None:
    choice = 'phrases: {es: {sube: "+"}, en: {up: "+"}}\n        values: [turbo]'
    write(tmp_path, "volume_step.yaml", DIRECTION.format(choice=choice))
    (intent,) = YamlManifestDirectory(tmp_path).load().intents
    assert intent.slots["dir"] == ChoiceSlot(
        name="dir",
        values={"turbo": "turbo"},
        phrases={Language.ES: {"sube": "+"}, Language.EN: {"up": "+"}},
    )


@pytest.mark.parametrize(
    ("body", "problem"),
    [
        (
            VALID.replace("    run:", "    meta: repeat\n    run:"),
            "exactly one of 'run', 'handler', 'meta' or 'mcp'",
        ),
        (
            VALID.replace('    run: [wpctl, set-volume, "@DEFAULT_AUDIO_SINK@", "{pct}%"]\n', ""),
            "exactly one of 'run', 'handler', 'meta' or 'mcp'",
        ),
        (
            VALID.replace(
                '    run: [wpctl, set-volume, "@DEFAULT_AUDIO_SINK@", "{pct}%"]',
                "    meta: launch_missiles",
            ),
            "meta: Input should be 'repeat', 'misroute', 'help', 'confirm', 'cancel', 'undo',"
            + " 'wake_word_on', 'wake_word_off', 'voice_on', 'voice_off', 'sounds_on',"
            + " 'sounds_off', 'profile_set', 'choose_option',"
            + " 'ask_general', 'timer_set', 'remind', 'timer_cancel', 'timer_status'"
            + ", 'translate_type', 'dictate_edit', 'ask_detail', 'ask_more', 'answer_close',"
            + " 'dictate_start', 'press_enter', 'ask_selection', 'ask_screen', 'scene_set',"
            + " 'act', 'ask_web', 'session_open', 'session_end', 'session_resume',"
            + " 'session_show', 'session_hide', 'session_auto_on', 'session_auto_off',"
            + " 'session_switch', 'session_close', 'session_list', 'session_said',"
            + " 'answer_say', 'answer_say_panel', 'answer_sources', 'todo_add', 'todo_list',"
            + " 'todo_done', 'todo_later', 'todo_stop', 'later', 'note_add', 'note_search',"
            + " 'item_act',"
            + " 'focus_act', 'list_panel', 'focus_read', 'form_filled' or 'form_submit'",
        ),
        (DIRECTION.format(choice=""), "at least one of 'values' or 'phrases'"),
        (DIRECTION.format(choice='phrases: {fr: {monte: "+"}}'), "phrases.fr"),
        (DIRECTION.format(choice='phrases: {es: {sube: "+"}, en: {}}'), "phrases.en"),
        (DIRECTION.format(choice='phrases: {es: {sube: "+"}}'), "no phrases for en"),
        (
            DIRECTION.format(choice='phrases: {es: {sube: "+", baja: "-"}, en: {up: "+"}}'),
            "value '-' has no en phrase",
        ),
    ],
)
def test_reports_meta_and_choice_problems(tmp_path: Path, body: str, problem: str) -> None:
    write(tmp_path, "volume_step.yaml", body.replace("id: volume_set", "id: volume_step"))
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.intents == []
    assert any(problem in p.message for p in loaded.problems), loaded.problems


STEP = DIRECTION.format(choice='phrases: {es: {sube: "+", baja: "-"}, en: {up: "+", down: "-"}}')


def test_loads_an_undo_that_inverts_a_choice_slot(tmp_path: Path) -> None:
    undo = '    undo: {argv: [wpctl, "5%{dir}"], inverse: {dir: {"+": "-", "-": "+"}}}\n'
    write(tmp_path, "volume_step.yaml", STEP + undo)
    (intent,) = YamlManifestDirectory(tmp_path).load().intents
    undo = Command(("wpctl", "5%{dir}"), inverse={"dir": {"+": "-", "-": "+"}})
    assert intent.undo == undo
    assert undo.render({"dir": "+"}) == ("wpctl", "5%-")


def test_loads_an_undo_a_handler_resolves(tmp_path: Path) -> None:
    write(
        tmp_path,
        "tab_close.yaml",
        "id: tab_close\nrisk: yellow\nhandler: orfeo.browser:tab_close\n"
        + "undo: {handler: orfeo.browser:tab_reopen}\n",
    )
    (intent,) = YamlManifestDirectory(tmp_path).load().intents
    assert intent.undo == Handler("orfeo.browser:tab_reopen")


@pytest.mark.parametrize(
    ("undo", "problem"),
    [
        ('{argv: [wpctl, "5%{dir}"]}', "undo.UndoDoc.inverse"),
        ('{argv: [wpctl, "5%{dir}"], inverse: {}}', "undo.UndoDoc.inverse"),
        ('{argv: [wpctl, "5%{dir}"], inverse: {dir: {}}}', "undo.UndoDoc.inverse.dir"),
        ('{argv: [x], inverse: {dir: {"+": "-"}}, shell: true}', "Extra inputs"),
        ('{argv: [wpctl, "5%{dir}"], inverse: {dir: {"+": "-"}}}', "'-' of slot 'dir' has no"),
    ],
)
def test_reports_undo_inverse_problems(tmp_path: Path, undo: str, problem: str) -> None:
    write(tmp_path, "volume_step.yaml", f"{STEP}    undo: {undo}\n")
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.intents == []
    assert any(problem in p.message for p in loaded.problems), loaded.problems


DICE = """\
    id: demo_dice
    risk: green
    templates: {es: ["tira un dado"], en: ["roll a die"]}
"""


def test_loads_a_plugin_s_handler_that_answers(tmp_path: Path) -> None:
    write(tmp_path, "demo_dice.yaml", DICE + "    handler: demo:dice\n    answers: true\n")
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.problems == []
    (intent,) = loaded.intents
    assert intent.answers


@pytest.mark.parametrize(
    ("tail", "problem"),
    [
        ('    run: ["true"]\n    answers: true\n', "answers is only for a plugin's handler intent"),
        ("    handler: demo:dice\n    answers: 'yes'\n", "answers"),
    ],
)
def test_reports_an_answers_that_cannot_hold(tmp_path: Path, tail: str, problem: str) -> None:
    write(tmp_path, "demo_dice.yaml", DICE + tail)
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.intents == []
    assert any(problem in p.message for p in loaded.problems)


def test_loads_an_intent_on_this_window(tmp_path: Path) -> None:
    write(tmp_path, "demo_dice.yaml", DICE + '    run: ["true"]\n    this_window: true\n')
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.problems == []
    (intent,) = loaded.intents
    assert intent.this_window


def test_every_problem_of_this_window_is_reported(tmp_path: Path) -> None:
    write(tmp_path, "demo_dice.yaml", DICE + "    handler: demo:dice\n    this_window: true\n")
    write(tmp_path, "volume_set.yaml", VALID + "    this_window: 'yes'\n")
    loaded = YamlManifestDirectory(tmp_path).load()
    assert loaded.intents == []
    messages = [p.message for p in loaded.problems]
    assert any("this_window is only for an intent that runs a command" in m for m in messages)
    assert any("this_window" in m and "boolean" in m for m in messages), messages


def test_built_in_manifests_say_so_and_a_plugin_s_do_not(tmp_path: Path) -> None:
    _ = write(tmp_path, "volume_set.yaml", VALID)
    assert YamlManifestDirectory(tmp_path, builtin=True).load().builtin
    assert not YamlManifestDirectory(tmp_path).load().builtin
    assert YamlManifestDirectory(tmp_path / "nope", builtin=True).load().builtin
    builtin, plugin = manifest_sources([tmp_path])
    assert builtin.load().builtin
    assert not plugin.load().builtin


def test_a_manifest_s_description_reaches_its_intent(tmp_path: Path) -> None:
    """D-238: written by the manifest's author, for the planner's tool line."""
    write(tmp_path, "volume_set.yaml", VALID + "    description: Sets the output volume.\n")
    (intent,) = YamlManifestDirectory(tmp_path).load().intents
    assert intent.description == "Sets the output volume."


def test_a_slot_s_description_reaches_its_intent(tmp_path: Path) -> None:
    """D-239: what goes in a slot, for the model that fills it."""
    body = VALID.replace(
        "pct: {type: int, range: [0, 100]}",
        "pct: {type: int, range: [0, 100], description: the percent alone}",
    )
    write(tmp_path, "volume_set.yaml", body)
    (intent,) = YamlManifestDirectory(tmp_path).load().intents
    assert intent.slot_descriptions == {"pct": "the percent alone"}
