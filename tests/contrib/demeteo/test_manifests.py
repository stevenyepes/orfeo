"""The Demeteo plugin (D-181): its `read` tools as green intents, three `spend` tools as
red ones confirmed aloud, and no `configure` tool. Each manifest fits its tool's input
schema as Demeteo builds it, each phrase reaches its intent ahead of the built-in ones,
and each result reads as Demeteo writes it. No server runs: the schemas (schemars 1,
2020-12) and results are rebuilt from Demeteo's source (`adapters/mcp/mcp_handler.rs`,
`domain/oauth/tools.rs`), and `orfeo mcp pin` checks the live ones."""

import pytest

from orfeo.domain.catalog import Match
from orfeo.domain.intent import Risk, ask_text
from orfeo.domain.items import Item, Need, Role
from orfeo.domain.language import Language
from orfeo.domain.mcp import Json, McpAuth, ToolRead, ToolResult, call_text, read_result
from orfeo.domain.offers import offers_for
from orfeo.domain.providers import Trust
from orfeo.domain.slots import ChoiceSlot, RefSlot, TextSlot
from tests.contrib.mcp_manifests import binding, load, mapping_problems, matcher
from tests.fakes import START as NOW

READ = {
    "list_projects",
    "list_features",
    "get_feature",
    "refresh_run",
    "list_step_attempts",
    "get_failure_verdict",
    "list_pending_gates",
    "list_discoveries",
    "get_discovery_board",
    "refresh_discovery_prs",
    "list_machines",
    "run_events_since",
}
SPEND = {"start_feature", "start_ticket", "retry_step", "set_step_assignment", "rework_from_critic"}
"""Demeteo's scopes by tool, as `required_scope` has them; `configure` is never used."""

DRAFT = "https://json-schema.org/draft/2020-12/schema"
TEXT: Json = {"type": "string"}
MAYBE_TEXT: Json = {"type": ["string", "null"], "default": None}
PAGE: dict[str, Json] = {
    "limit": {"type": ["integer", "null"], "format": "uint32", "minimum": 0, "default": None},
    "cursor": MAYBE_TEXT,
}


def args_schema(
    title: str, properties: dict[str, Json], required: list[Json] | None = None
) -> dict[str, Json]:
    schema: dict[str, Json] = {
        "$schema": DRAFT,
        "title": title,
        "type": "object",
        "properties": properties,
    }
    if required:
        schema["required"] = required
    return schema


NO_ARGS = args_schema("NoArgs", PAGE)
OPTIONAL_PROJECT = args_schema("OptionalProjectArgs", {"project_id": MAYBE_TEXT, **PAGE})
FEATURE = args_schema("GetFeatureArgs", {"feature_id": TEXT}, ["feature_id"])
STEP = args_schema("StepExecutionArgs", {"step_execution_id": TEXT}, ["step_execution_id"])
START = args_schema(
    "StartFeatureArgs",
    {
        "project_id": TEXT,
        "workflow_id": TEXT,
        "title": TEXT,
        "description": TEXT,
        "attachments": {"type": "array", "items": {"$ref": "#/$defs/AttachmentArg"}, "default": []},
        "machine_id": MAYBE_TEXT,
        "target_repo_id": MAYBE_TEXT,
        "unattended": {"type": ["boolean", "null"], "default": None},
        "max_cost_usd": {"type": ["number", "null"], "format": "double", "default": None},
        "max_wall_clock_secs": {
            "type": ["integer", "null"],
            "format": "uint64",
            "minimum": 0,
            "default": None,
        },
    },
    ["project_id", "workflow_id", "title", "description"],
)
START["$defs"] = {
    "AttachmentArg": {
        "type": "object",
        "properties": {
            "path": MAYBE_TEXT,
            "content_base64": MAYBE_TEXT,
            "mime": MAYBE_TEXT,
            "filename": MAYBE_TEXT,
        },
    }
}
SCHEMAS: dict[str, dict[str, Json]] = {
    "list_projects": NO_ARGS,
    "list_features": OPTIONAL_PROJECT,
    "list_pending_gates": OPTIONAL_PROJECT,
    "get_feature": FEATURE,
    "refresh_run": FEATURE,
    "get_failure_verdict": STEP,
    "start_feature": START,
    "retry_step": STEP,
    "rework_from_critic": STEP,
}

PROJECT_KIND = "demeteo.project@demeteo"
FEATURE_KIND = "demeteo.feature@demeteo"
STEP_KIND = "demeteo.step@demeteo"
GATE_KIND = "demeteo.gate@demeteo"
DEMETEO = load("demeteo")
MATCHER = matcher("demeteo")


def structured(value: dict[str, Json]) -> ToolResult:
    """What Demeteo answers: the value as `structuredContent`, and as text too."""
    return ToolResult(structured=value, texts=(str(value),))


def read(intent_id: str, result: ToolResult, language: Language = Language.ES) -> ToolRead:
    return read_result(binding(DEMETEO.intents[intent_id]).result, result, language)


def feature(feature_id: str, title: str, status: str) -> dict[str, Json]:
    return {
        "id": feature_id,
        "project_id": "p1",
        "workflow_id": "wf-starter-standard",
        "title": title,
        "description": "",
        "status": status,
        "total_cost": 1.234567,
        "duration": "4m",
        "created_at": 1764500000000,
    }


def step(step_id: str, name: str, status: str) -> dict[str, Json]:
    return {
        "id": step_id,
        "feature_id": "f1",
        "step_id": name,
        "step_index": 0,
        "step_kind": "agent",
        "status": status,
        "cost_usd": None,
        "wall_clock_secs": None,
        "error_message": None,
        "created_at": 1,
        "updated_at": 2,
    }


def page(*items: dict[str, Json]) -> dict[str, Json]:
    return {"items": list(items), "truncated": False, "next_cursor": None}


def test_the_server_is_this_machine_s_signed_in_for_read_and_spend_alone() -> None:
    server = DEMETEO.plugin.mcp
    assert server is not None
    assert (server.url, server.auth, server.scopes, server.timeout_seconds) == (
        "http://127.0.0.1:8765/mcp",
        McpAuth.OAUTH,
        ("read", "spend"),
        30,
    )
    assert (DEMETEO.plugin.name, DEMETEO.plugin.reaches, DEMETEO.plugin.command) == (
        "demeteo",
        Trust.LOCAL,
        (),
    )


def test_a_read_tool_is_green_a_spend_tool_red_and_no_other_is_called() -> None:
    risks = {binding(intent).tool: intent.risk for intent in DEMETEO.intents.values()}
    assert {tool for tool, risk in risks.items() if risk is Risk.RED} == {
        tool for tool in risks if tool in SPEND
    }
    assert set(risks) <= READ | SPEND
    assert {tool for tool, risk in risks.items() if risk is Risk.GREEN} <= READ
    assert sorted(intent_id for intent_id, i in DEMETEO.intents.items() if i.risk is Risk.RED) == [
        "demeteo_retry",
        "demeteo_rework",
        "demeteo_start",
    ]


def test_every_result_is_read_as_third_party_text() -> None:
    assert all(binding(intent).result.external for intent in DEMETEO.intents.values())


@pytest.mark.parametrize("intent_id", sorted(DEMETEO.intents))
def test_each_manifest_fits_its_tool_s_schema(intent_id: str) -> None:
    assert mapping_problems(DEMETEO.intents[intent_id], SCHEMAS) == []


def test_a_start_that_left_out_a_required_argument_is_found() -> None:
    required: list[Json] = ["project_id", "workflow_id", "title", "description", "budget"]
    narrowed = {**SCHEMAS, "start_feature": {**START, "required": required}}
    assert mapping_problems(DEMETEO.intents["demeteo_start"], narrowed) == [
        "mcp.args: the tool requires 'budget', which no argument gives"
    ]


@pytest.mark.parametrize(
    ("said", "intent"),
    [
        ("qué proyectos hay en Demeteo", "demeteo_projects"),
        ("lístame los proyectos de demeteo", "demeteo_projects"),
        ("which projects are in demeteo", "demeteo_projects"),
        ("show me my demeteo projects", "demeteo_projects"),
        ("qué features están corriendo en demeteo", "demeteo_features"),
        ("cómo van las features de demeteo", "demeteo_features"),
        ("qué está corriendo en deméteo", "demeteo_features"),
        ("what's running in demeteo", "demeteo_features"),
        ("how are my demeteo features doing", "demeteo_features"),
        ("qué está esperando mi aprobación en demeteo", "demeteo_gates"),
        ("hay aprobaciones pendientes en demeteo", "demeteo_gates"),
        ("do i have any pending gates in demeteo", "demeteo_gates"),
        ("what's waiting for my approval in demeteo", "demeteo_gates"),
        ("¿cómo va esa feature?", "demeteo_feature"),
        ("en qué paso va esa feature", "demeteo_feature"),
        ("how is that feature going", "demeteo_feature"),
        ("which step is that feature on", "demeteo_feature"),
        ("¿por qué falló ese paso?", "demeteo_failure"),
        ("qué pasó con ese paso", "demeteo_failure"),
        ("why did that step fail", "demeteo_failure"),
        ("what went wrong with that step", "demeteo_failure"),
    ],
)
def test_a_phrase_reaches_its_intent_ahead_of_the_built_in_ones(said: str, intent: str) -> None:
    found = MATCHER.match(said)
    assert isinstance(found, Match)
    assert (found.intent.id, found.slots) == (intent, {})


def test_an_intent_on_one_feature_step_or_gate_is_reached_by_a_pick_or_the_focus() -> None:
    picked = {
        intent_id: intent.slots
        for intent_id, intent in DEMETEO.intents.items()
        if any(isinstance(slot, RefSlot) for slot in intent.slots.values()) and not intent.optional
    }
    assert sorted(picked) == [
        "demeteo_failure",
        "demeteo_feature",
        "demeteo_refresh",
        "demeteo_retry",
        "demeteo_rework",
        "demeteo_start",
    ]
    pointed = sorted(intent_id for intent_id in picked if DEMETEO.intents[intent_id].templates)
    assert pointed == ["demeteo_failure", "demeteo_feature"]


def test_a_project_left_out_lists_every_project_s() -> None:
    features = DEMETEO.intents["demeteo_features"]
    assert binding(features).render({}, optional=features.optional) == {"limit": 50}
    assert binding(features).render({"project": "p1"}, optional=features.optional) == {
        "project_id": "p1",
        "limit": 50,
    }


def test_projects_and_features_are_items() -> None:
    projects = read(
        "demeteo_projects",
        structured(page({"id": "p1", "name": "Orfeo"}, {"id": "p2", "name": "Demeteo"})),
    )
    assert (projects.items, projects.said) == (
        (Item("p1", "Orfeo", PROJECT_KIND), Item("p2", "Demeteo", PROJECT_KIND)),
        "Proyectos en Demeteo: 2. Orfeo; Demeteo",
    )
    features = read(
        "demeteo_features",
        structured(page(feature("f1", "Exportar CSV", "running"))),
        Language.EN,
    )
    assert (features.items, features.said) == (
        (Item("f1", "Exportar CSV (running)", FEATURE_KIND),),
        "Active features: 1. Exportar CSV (running)",
    )
    assert (
        read("demeteo_features", structured(page())).said == "No hay features activas en Demeteo."
    )


def test_a_gate_is_picked_by_its_step_and_named_by_its_feature() -> None:
    gate: dict[str, Json] = {
        "project_id": "p1",
        "feature_id": "f1",
        "feature_title": "Exportar CSV",
        "decision": {
            "id": "g1",
            "step_execution_id": "s9",
            "decision": None,
            "feedback": None,
            "created_at": 1,
        },
    }
    found = read("demeteo_gates", structured(page(gate)))
    assert (found.items, found.said) == (
        (Item("s9", "Exportar CSV", GATE_KIND, need=Need.DECIDE),),
        "Esperando tu decisión: 1. Exportar CSV",
    )


def test_a_feature_s_steps_are_items_for_a_retry_or_a_verdict() -> None:
    run: dict[str, Json] = {
        "feature": feature("f1", "Exportar CSV", "failed"),
        "steps": [
            step("s1", "research", "completed"),
            step("s2", "validate", "failed"),
            step("s3", "review", "interrupted"),
            step("s4", "gate", "awaiting_gate"),
        ],
    }
    for intent_id in ("demeteo_feature", "demeteo_refresh"):
        found = read(intent_id, structured(run))
        assert (found.items, found.said) == (
            (
                Item("s1", "research: completed", STEP_KIND, need=Need.NONE),
                Item("s2", "validate: failed", STEP_KIND, need=Need.DO),
                Item("s3", "review: interrupted", STEP_KIND, need=Need.DO),
                Item("s4", "gate: awaiting_gate", STEP_KIND, need=Need.DECIDE),
            ),
            "Exportar CSV: failed; 4 pasos.",
        )


def test_why_a_step_failed_is_the_agent_s_to_answer() -> None:
    verdict: dict[str, Json] = {
        "verdict": {"error_class": "test_failure", "repeated_failure": True},
        "log_tail": {"text": "assert 1 == 2"},
    }
    failure = DEMETEO.intents["demeteo_failure"]
    assert binding(failure).result.answer
    assert binding(failure).render({"step": "s2"}) == {"step_execution_id": "s2"}
    assert read("demeteo_failure", structured(verdict)) == ToolRead(text=str(verdict))


def test_a_start_names_the_project_workflow_title_and_description_in_its_confirmation() -> None:
    start = DEMETEO.intents["demeteo_start"]
    assert isinstance(start.slots["title"], TextSlot)
    workflow = start.slots["workflow"]
    assert isinstance(workflow, ChoiceSlot)
    assert workflow.allowed() == {
        "wf-starter-standard",
        "wf-starter-bugfix",
        "wf-starter-refactor",
        "wf-starter-docs-update",
    }
    arguments = binding(start).render(
        {
            "project": "p1",
            "workflow": "wf-starter-standard",
            "title": "Exportar CSV",
            "description": "exportar el historial a CSV",
        }
    )
    assert call_text("demeteo", "start_feature", arguments) == (
        "demeteo start_feature: project_id «p1», workflow_id «wf-starter-standard», title"
        + " «Exportar CSV», description «exportar el historial a CSV»"
    )
    launched = {**feature("f2", "Exportar CSV", "bootstrapping"), "mirror_unrecorded": "x"}
    assert (
        read("demeteo_start", structured(launched)).said == "Arrancó «Exportar CSV»: bootstrapping."
    )


def test_a_retry_and_a_rework_say_what_demeteo_accepted() -> None:
    retried = read("demeteo_retry", structured(step("s2", "validate", "pending")), Language.EN)
    assert retried.said == "Retrying validate: pending."
    reworked: dict[str, Json] = {
        "feature_id": "f1",
        "verdict": "FAIL",
        "reworks_used": 1,
        "reworks_remaining": 1,
    }
    assert read("demeteo_rework", structured(reworked)).said == (
        "Devuelta a corrección (FAIL); quedan 1 reenvíos."
    )


def test_a_refusal_is_said_as_the_tool_s_failure() -> None:
    refused = ToolResult(texts=("step s2 is completed; only a failed step retries",), is_error=True)
    assert read("demeteo_retry", refused).failure == (
        "the tool failed: step s2 is completed; only a failed step retries"
    )


def test_a_failed_step_is_offered_why_it_failed_and_never_a_retry() -> None:
    run: dict[str, Json] = {
        "feature": feature("f1", "Exportar CSV", "failed"),
        "steps": [step("s1", "research", "completed"), step("s2", "validate", "failed")],
    }
    items = read("demeteo_feature", structured(run)).items
    offers = offers_for(
        "demeteo_feature",
        items,
        DEMETEO.intents.values(),
        taken={},
        language=Language.ES,
        at=NOW,
    )
    assert offers is not None
    assert [(o.role, o.intent, o.item.id, o.text) for o in offers.offers] == [
        (Role.EXPLAIN, "demeteo_failure", "s2", "¿Por qué falló «validate: failed»?")
    ]


def test_steps_that_all_went_well_are_offered_nothing() -> None:
    run: dict[str, Json] = {
        "feature": feature("f1", "Exportar CSV", "completed"),
        "steps": [step("s1", "research", "completed")],
    }
    items = read("demeteo_refresh", structured(run)).items
    offers = offers_for(
        "demeteo_refresh",
        items,
        DEMETEO.intents.values(),
        taken={},
        language=Language.ES,
        at=NOW,
    )
    assert offers is None


def test_a_feature_is_offered_a_look_and_a_refresh_and_a_gate_nothing() -> None:
    features = read("demeteo_features", structured(page(feature("f1", "Exportar CSV", "running"))))
    offers = offers_for(
        "demeteo_features",
        features.items,
        DEMETEO.intents.values(),
        taken={},
        language=Language.EN,
        at=NOW,
    )
    assert offers is not None
    assert [(o.role, o.text) for o in offers.offers] == [
        (Role.READ, "How is «Exportar CSV (running)» going?"),
        (Role.REFRESH, "Refresh «Exportar CSV (running)»"),
    ]
    gate: dict[str, Json] = {
        "feature_title": "Exportar CSV",
        "decision": {"step_execution_id": "s9"},
    }
    gates = read("demeteo_gates", structured(page(gate))).items
    rework = {"demeteo_rework": DEMETEO.intents["demeteo_rework"]}
    assert (
        offers_for("demeteo_gates", gates, rework.values(), taken={}, language=Language.ES, at=NOW)
        is None
    )


@pytest.mark.parametrize(
    ("intent_id", "values", "item", "question"),
    [
        (
            "demeteo_retry",
            {"step": "s1"},
            Item("s1", "validation: failed", STEP_KIND),
            "Retry step «validation: failed»?",
        ),
        (
            "demeteo_rework",
            {"gate": "g1"},
            Item("g1", "Exportar el historial", GATE_KIND),
            "Send «Exportar el historial» back to fix what the critic found?",
        ),
        (
            "demeteo_start",
            {"project": "p1", "workflow": "wf-starter-bugfix", "title": "CSV", "description": "x"},
            Item("p1", "Orfeo", PROJECT_KIND),
            "Start «CSV» in «Orfeo»?",
        ),
    ],
)
def test_each_spend_tool_asks_in_words_naming_what_it_spends_on(
    intent_id: str, values: dict[str, str], item: Item, question: str
) -> None:
    asked = ask_text(DEMETEO.intents[intent_id], Language.EN, values, (item,))
    assert asked == question
