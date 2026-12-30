from dataclasses import replace

import pytest

from orfeo.application.chain import ModelReply
from orfeo.application.llm_matcher import (
    NONE,
    Chosen,
    LayerChoice,
    Layered,
    LayerModels,
    LlmMatcher,
    build_offer,
    offered,
    read_slots,
)
from orfeo.application.ports import ChatModel, Failure, Json
from orfeo.domain.catalog import Catalog, Choice, Layer, Match
from orfeo.domain.dates import DATE_MAX_LENGTH
from orfeo.domain.intent import OPTION_SLOT, Command, Handler, Intent, Meta, MetaKind, Risk
from orfeo.domain.language import Language
from orfeo.domain.providers import Fallback, LayerSettings, Provider, ProviderKind, Trust
from orfeo.domain.slots import ChoiceSlot, DateSlot, DynamicSlot, IntSlot, TextSlot
from tests.factories import OLLAMA, OPTION_VALUES, make_intent
from tests.fakes import (
    FixedValues,
    ManualSeconds,
    ScriptedChat,
    SpelledNumbers,
    TableMatcher,
    chain_of,
)

MOVE = make_intent()
STEP = make_intent(
    "volume_step",
    action=Command(("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%{dir}")),
    slots={
        "dir": ChoiceSlot(
            name="dir",
            phrases={
                Language.ES: {"sube": "+", "baja": "-"},
                Language.EN: {"up": "+", "down": "-"},
            },
        )
    },
    templates={Language.ES: ("{dir} el volumen",), Language.EN: ("volume {dir}",)},
)
OPEN = make_intent(
    "app_open",
    action=Handler("orfeo.apps:open"),
    slots={
        "app": DynamicSlot(name="app", source="apps"),
        "new": ChoiceSlot(name="new", values={"nueva ventana": "new", "new window": "new"}),
    },
    templates={
        Language.ES: ("abre {app}", "abre {app} en {new}"),
        Language.EN: ("open {app}", "open {app} in a {new}"),
    },
)
LOCK = make_intent(
    "lock",
    action=Command(("loginctl", "lock-session")),
    slots={},
    templates={Language.ES: ("bloquea",), Language.EN: ("lock",)},
)
CONFIRM = make_intent(
    "confirm",
    action=Meta(MetaKind.CONFIRM),
    slots={},
    templates={Language.ES: ("confirmo",), Language.EN: ("confirm",)},
)
CHOOSE = make_intent(
    "choose_option",
    action=Meta(MetaKind.CHOOSE_OPTION),
    slots={OPTION_SLOT: ChoiceSlot(name=OPTION_SLOT, values=OPTION_VALUES)},
    templates={Language.ES: ("{option}",), Language.EN: ("{option}",)},
)
UNREACHABLE = make_intent("hidden", action=Command(("true",)), slots={}, templates={})
CATALOG = Catalog([MOVE, STEP, OPEN, LOCK, CONFIRM, CHOOSE, UNREACHABLE])
SOURCES = {"apps": FixedValues({"firefox": "firefox.desktop", "kitty": "kitty.desktop"})}
NUMBERS = SpelledNumbers({2: ("dos", "two", "segunda", "second")})


def matcher(chat: ChatModel | None, logged: list[str] | None = None) -> LlmMatcher:
    logged = [] if logged is None else logged
    chain = None if chat is None else chain_of(chat)
    return LlmMatcher(
        CATALOG, lambda: chain, value_sources=SOURCES, numbers=NUMBERS, log=logged.append
    )


def test_confirmation_choice_and_unreachable_intents_are_never_offered() -> None:
    assert [i.id for i in offered(CATALOG)] == ["app_open", "lock", "volume_step", "window_move_ws"]
    schema = build_offer(CATALOG, SOURCES).schema
    intents: Json = {"enum": ["app_open", "lock", "volume_step", "window_move_ws", NONE]}
    assert schema["properties"] == {
        "intent": intents,
        "alternative": intents,
        "language": {"enum": ["es", "en"]},
    }
    assert schema["required"] == ["intent", "alternative", "language"]


def test_the_intent_prompt_shows_examples_but_no_slot_values() -> None:
    offer = build_offer(CATALOG, SOURCES)
    assert '- volume_step: "sube el volumen"; "volume up"' in offer.system
    assert "firefox" not in offer.system
    assert "kitty.desktop" in offer.slots["app_open"].system


def test_an_intent_without_slots_is_one_question() -> None:
    chat = ScriptedChat({"intent": "lock", "language": "es"})
    assert matcher(chat).match("bloquea el ordenador") == Match(LOCK, {}, "es", Layer.LLM)
    assert len(chat.calls) == 1


def test_slots_are_a_second_question_with_only_that_intents_values() -> None:
    chat = ScriptedChat({"intent": "volume_step", "language": "en"}, {"dir": "-"})
    assert matcher(chat).match("it's too loud") == Match(STEP, {"dir": "-"}, "en", Layer.LLM)
    _, text, schema = chat.calls[1]
    assert text == "it's too loud"
    assert schema["properties"] == {"dir": {"enum": ["+", "-", NONE]}}


def test_none_is_no_match() -> None:
    assert matcher(ScriptedChat({"intent": NONE})).match("hola qué tal") is None


@pytest.mark.parametrize(
    ("answer", "logged"),
    [
        ("lock", "slot LLM: the model's answer is not a JSON object"),
        ({"intent": "rm_rf"}, "slot LLM: the model answered an intent not in the catalog: 'rm_rf'"),
        (
            {"intent": "confirm", "language": "es"},
            "slot LLM: the model answered confirm, which only a template may reach",
        ),
        (
            {"intent": "hidden", "language": "es"},
            "slot LLM: the model answered hidden, which only a template may reach",
        ),
        (
            {"intent": "lock", "language": "fr"},
            "slot LLM: the model answered no known language: 'fr'",
        ),
    ],
)
def test_an_intent_outside_the_offer_is_no_match_and_logged(answer: Json, logged: str) -> None:
    log: list[str] = []
    assert matcher(ScriptedChat(answer), log).match("anything") is None
    assert log == [logged]


@pytest.mark.parametrize(
    ("slots", "logged"),
    [
        (["ws"], "slot LLM: the model's slots are not a JSON object"),
        ({"ws": 11}, "slot LLM: the model's slots do not fit window_move_ws: ws: 11 is outside"),
        ({"ws": 2, "rm": 1}, "slot LLM: the model answered slots window_move_ws does not have"),
    ],
)
def test_slots_outside_their_types_are_no_match_and_logged(slots: Json, logged: str) -> None:
    log: list[str] = []
    chat = ScriptedChat({"intent": "window_move_ws", "language": "en"}, slots)
    assert matcher(chat, log).match("to desktop eleven") is None
    assert len(log) == 1
    assert log[0].startswith(logged)


def test_a_dynamic_value_its_source_never_offered_is_refused() -> None:
    log: list[str] = []
    chat = ScriptedChat({"intent": "app_open", "language": "es"}, {"app": "/bin/sh"})
    assert matcher(chat, log).match("abre una shell") is None
    assert log == ["slot LLM: the model answered app='/bin/sh', which is not offered"]


def test_none_for_a_required_slot_is_no_match() -> None:
    chat = ScriptedChat({"intent": "app_open", "language": "es"}, {"app": NONE})
    assert matcher(chat).match("abre el navegador de windows") is None


def test_none_for_an_optional_slot_leaves_it_unset() -> None:
    chat = ScriptedChat(
        {"intent": "app_open", "language": "es"}, {"app": "kitty.desktop", "new": NONE}
    )
    found = matcher(chat).match("lanza la terminal kitty")
    assert found == Match(OPEN, {"app": "kitty.desktop"}, "es", Layer.LLM)


def test_a_failing_model_is_no_match_and_logged() -> None:
    log: list[str] = []
    chat = ScriptedChat(Failure("ollama: no answer from gemma4 within 3s"))
    assert matcher(chat, log).match("bloquea") is None
    assert log == ["slot LLM: ollama: no answer from gemma4 within 3s"]


def test_a_failing_second_question_is_no_match() -> None:
    log: list[str] = []
    chat = ScriptedChat({"intent": "volume_step", "language": "es"}, Failure("ollama: HTTP 500"))
    assert matcher(chat, log).match("más alto") is None
    assert log == ["slot LLM: ollama: HTTP 500"]


# --- an alternative: two readings for the user to choose from (D-069) -------------------


def test_an_alternative_is_a_choice_with_each_options_slots() -> None:
    chat = ScriptedChat(
        {"intent": "lock", "alternative": "volume_step", "language": "es"}, {"dir": "-"}
    )
    found = matcher(chat).match("bájalo")
    assert found == Choice(
        (Match(LOCK, {}, "es", Layer.LLM), Match(STEP, {"dir": "-"}, "es", Layer.LLM))
    )
    assert len(chat.calls) == 2


def test_each_option_gets_its_own_slot_question() -> None:
    chat = ScriptedChat(
        {"intent": "volume_step", "alternative": "window_move_ws", "language": "en"},
        {"dir": "-"},
        {"ws": 2},
    )
    found = matcher(chat).match("down two")
    assert found == Choice(
        (
            Match(STEP, {"dir": "-"}, "en", Layer.LLM),
            Match(MOVE, {"ws": 2}, "en", Layer.LLM),
        )
    )
    assert [schema["properties"] for _, _, schema in chat.calls[1:]] == [
        {"dir": {"enum": ["+", "-", NONE]}},
        {"ws": {"type": "integer"}},
    ]


def test_the_same_intent_twice_is_one_reading() -> None:
    chat = ScriptedChat({"intent": "lock", "alternative": "lock", "language": "es"})
    assert matcher(chat).match("bloquea ya") == Match(LOCK, {}, "es", Layer.LLM)


@pytest.mark.parametrize(
    ("alternative", "logged"),
    [
        ("rm_rf", "slot LLM: alternative: the model answered an intent not in the catalog"),
        ("confirm", "slot LLM: alternative: the model answered confirm, which only a template"),
        ("choose_option", "slot LLM: alternative: the model answered choose_option, which only"),
    ],
)
def test_an_alternative_outside_the_offer_is_no_match(alternative: str, logged: str) -> None:
    log: list[str] = []
    chat = ScriptedChat({"intent": "lock", "alternative": alternative, "language": "es"})
    assert matcher(chat, log).match("vale") is None
    assert len(log) == 1
    assert log[0].startswith(logged)


def test_an_alternative_without_its_required_slot_leaves_the_first_reading() -> None:
    log: list[str] = []
    chat = ScriptedChat(
        {"intent": "lock", "alternative": "app_open", "language": "es"}, {"app": NONE}
    )
    assert matcher(chat, log).match("ciérralo") == Match(LOCK, {}, "es", Layer.LLM)
    assert log == []


def test_a_failing_alternative_leaves_the_first_reading_and_is_logged() -> None:
    log: list[str] = []
    chat = ScriptedChat(
        {"intent": "lock", "alternative": "volume_step", "language": "es"},
        Failure("ollama: HTTP 500"),
    )
    assert matcher(chat, log).match("bájalo") == Match(LOCK, {}, "es", Layer.LLM)
    assert log == ["slot LLM: alternative volume_step: ollama: HTTP 500"]


def test_a_first_reading_without_its_required_slot_leaves_the_alternative() -> None:
    chat = ScriptedChat(
        {"intent": "app_open", "alternative": "lock", "language": "es"}, {"app": NONE}
    )
    assert matcher(chat).match("ciérralo") == Match(LOCK, {}, "es", Layer.LLM)


def test_a_failing_first_reading_is_no_match_whatever_the_alternative() -> None:
    log: list[str] = []
    chat = ScriptedChat(
        {"intent": "volume_step", "alternative": "lock", "language": "es"},
        Failure("ollama: HTTP 500"),
    )
    assert matcher(chat, log).match("bájalo") is None
    assert log == ["slot LLM: ollama: HTTP 500"]


# --- an app that is not installed, read as a site (D-250) --------------------------------

NAMED_SITE = make_intent(
    "open_url",
    action=Handler("orfeo.web:open"),
    slots={
        "bare_site": DynamicSlot(name="bare_site", source="sites"),
        "name": TextSlot(name="name", max_length=60),
    },
    templates={
        Language.ES: ("abre {bare_site}", "abre la página de {name}"),
        Language.EN: ("open {bare_site}", "open the {name} site"),
    },
)


def site_matcher(chat: ChatModel, logged: list[str] | None = None) -> LlmMatcher:
    log = [] if logged is None else logged
    return LlmMatcher(
        Catalog([OPEN, LOCK, STEP, NAMED_SITE]),
        lambda: chain_of(chat),
        value_sources={**SOURCES, "sites": FixedValues({"github": "github"})},
        numbers=NUMBERS,
        log=log.append,
    )


@pytest.mark.parametrize("alternative", [NONE, "open_url"])
def test_an_app_that_is_not_installed_is_read_as_a_site(alternative: str) -> None:
    chat = ScriptedChat(
        {"intent": "app_open", "alternative": alternative, "language": "es"},
        {"app": NONE},
        {"name": "Netflix"},
    )
    found = site_matcher(chat).match("Abre Netflix.")
    assert found == Match(NAMED_SITE, {"name": "Netflix"}, "es", Layer.LLM)
    _, _, schema = chat.calls[-1]
    assert schema["properties"] == {"name": {"type": "string", "maxLength": 60}}
    assert schema["required"] == ["name"]


def test_an_installed_app_is_never_asked_as_a_site() -> None:
    chat = ScriptedChat({"intent": "app_open", "language": "es"}, {"app": "kitty.desktop"})
    found = site_matcher(chat).match("ábreme la kitty")
    assert found == Match(OPEN, {"app": "kitty.desktop"}, "es", Layer.LLM)
    assert len(chat.calls) == 2


def test_only_an_app_that_was_not_found_is_read_as_a_site() -> None:
    chat = ScriptedChat({"intent": "volume_step", "language": "es"}, {"dir": NONE})
    assert site_matcher(chat).match("el volumen") is None
    assert len(chat.calls) == 2


def test_the_models_own_second_reading_goes_before_the_site() -> None:
    chat = ScriptedChat(
        {"intent": "app_open", "alternative": "lock", "language": "es"}, {"app": NONE}
    )
    found = site_matcher(chat).match("abre el candado")
    assert found == Match(LOCK, {}, "es", Layer.LLM)
    assert len(chat.calls) == 2


def test_no_site_named_either_is_no_match() -> None:
    chat = ScriptedChat({"intent": "app_open", "language": "es"}, {"app": NONE}, {"name": NONE})
    assert site_matcher(chat).match("abre eso") is None


def test_a_site_name_that_was_not_said_is_no_match_and_logged() -> None:
    log: list[str] = []
    chat = ScriptedChat(
        {"intent": "app_open", "language": "es"}, {"app": NONE}, {"name": "Netflix"}
    )
    assert site_matcher(chat, log).match("abre la de las series") is None
    assert len(log) == 1
    assert log[0].startswith("slot LLM: open_url by name: ")


def test_layers_pass_a_choice_through() -> None:
    choice = Choice((Match(LOCK, {}, "es"), Match(STEP, {"dir": "+"}, "es")))
    assert Layered([TableMatcher({"x": choice})]).match("x") is choice


def test_the_model_is_not_asked_while_the_layer_is_off_or_for_nothing() -> None:
    assert matcher(None).match("bloquea") is None
    assert matcher(ScriptedChat()).match("  ") is None


def test_layers_stop_at_the_first_match() -> None:
    template = Match(LOCK, {}, "es")
    layered = Layered((TableMatcher({"bloquea": template}), matcher(ScriptedChat())))
    assert layered.match("bloquea") is template


def test_layers_fall_through_to_the_llm() -> None:
    chat = ScriptedChat({"intent": "lock", "language": "es"})
    layered = Layered((TableMatcher({}), matcher(chat)))
    assert layered.match("bloquea el ordenador") == Match(LOCK, {}, "es", Layer.LLM)


def test_a_match_carries_the_trust_of_the_provider_that_resolved_it() -> None:
    down = ScriptedChat(Failure("p0: ConnectError at http://127.0.0.1:11434/api/chat"))
    lan = ScriptedChat({"intent": "lock", "language": "es"})
    chain = chain_of(down, lan, trusts=(Trust.LOCAL, Trust.LAN))
    found = LlmMatcher(CATALOG, lambda: chain, value_sources=SOURCES, numbers=NUMBERS).match(
        "echa el cierre"
    )
    assert isinstance(found, Match)
    assert found.trust is Trust.LAN
    local = matcher(ScriptedChat({"intent": "lock", "language": "es"})).match("echa el cierre")
    assert isinstance(local, Match)
    assert local.trust is Trust.LOCAL


def test_intent_and_slots_from_two_providers_carry_the_farther_one() -> None:
    clock = ManualSeconds()
    local = ScriptedChat(
        {"intent": "volume_step", "alternative": "lock", "language": "es"},
        Failure("p0: HTTP 503: overloaded"),
    )
    lan = ScriptedChat({"dir": "-"})
    chain = chain_of(local, lan, trusts=(Trust.LOCAL, Trust.LAN), clock=clock)
    found = LlmMatcher(CATALOG, lambda: chain, value_sources=SOURCES, numbers=NUMBERS).match(
        "bájalo"
    )
    assert isinstance(found, Choice)
    assert [option.trust for option in found.options] == [Trust.LAN, Trust.LAN]


def test_a_nearer_provider_answering_last_does_not_hide_a_farther_one() -> None:
    local = ScriptedChat(Failure("p0: HTTP 503: overloaded"), {"dir": "-"})
    lan = ScriptedChat({"intent": "volume_step", "language": "es"}, Failure("p1: HTTP 500"))
    chain = chain_of(local, lan, trusts=(Trust.LOCAL, Trust.LAN))
    found = LlmMatcher(CATALOG, lambda: chain, value_sources=SOURCES, numbers=NUMBERS).match(
        "bájalo"
    )
    assert found == Match(STEP, {"dir": "-"}, "es", Layer.LLM)
    assert isinstance(found, Match)
    assert found.trust is Trust.LAN


class Choices:
    def __init__(self, choice: LayerChoice) -> None:
        self.choice: LayerChoice = choice

    def __call__(self) -> LayerChoice:
        return self.choice


def test_layer_models_build_once_per_choice_and_follow_switches() -> None:
    built: list[str] = []
    gemma = LayerChoice(LayerSettings("ollama", "gemma4"), OLLAMA)
    qwen = LayerChoice(LayerSettings("ollama", "qwen3:4b"), OLLAMA)
    models = {"gemma4": ScriptedChat(), "qwen3:4b": ScriptedChat()}

    def build(provider: Provider, model: str) -> ChatModel | Failure:
        built.append(f"{provider.name}:{model}")
        return models[model]

    choices = Choices(gemma)
    layer = LayerModels(choices, build)
    first = layer.current()
    assert first is not None
    assert layer.current() is first
    assert first.warm_up() is None
    choices.choice = qwen
    second = layer.current()
    assert second is not None
    assert second is not first
    assert second.warm_up() is None
    choices.choice = gemma
    assert layer.current() is first
    assert first.warm_up() is None
    assert built == ["ollama:gemma4", "ollama:qwen3:4b"]
    assert (models["gemma4"].warmed, models["qwen3:4b"].warmed) == (2, 1)


def test_a_reload_that_moves_a_provider_leaves_a_call_in_flight_on_the_old_one() -> None:
    moved = replace(OLLAMA, base_url="http://10.0.0.5:11434", trust=Trust.LAN)
    settings = LayerSettings("ollama", "gemma4")
    old, new = ScriptedChat({"n": 1}), ScriptedChat({"n": 2})

    def build(provider: Provider, _model: str) -> ChatModel | Failure:
        return new if provider == moved else old

    choices = Choices(LayerChoice(settings, OLLAMA))
    layer = LayerModels(choices, build)
    in_flight = layer.current()
    assert in_flight is not None
    choices.choice = LayerChoice(settings, moved)
    after = layer.current()
    assert after is not None
    assert after is not in_flight
    first, second = in_flight.ask("s", "t", {}), after.ask("s", "t", {})
    assert isinstance(first, ModelReply)
    assert isinstance(second, ModelReply)
    assert (first.content, second.content) == ({"n": 1}, {"n": 2})
    choices.choice = LayerChoice(LayerSettings("ollama", "gemma4", timeout_seconds=9), moved)
    assert layer.current() is not after


def test_layer_models_are_none_while_the_layer_is_off() -> None:
    def build(provider: Provider, model: str) -> ChatModel | Failure:
        pytest.fail(f"built {provider.name}:{model}")

    off = LayerChoice(LayerSettings("ollama", "gemma4", enabled=False), OLLAMA)
    layer = LayerModels(Choices(off), build)
    assert layer.current() is None
    assert layer.warm_up() is None


def test_a_model_that_cannot_be_built_is_logged_once_and_fails_each_ask() -> None:
    log: list[str] = []
    calls: list[str] = []

    def build(provider: Provider, model: str) -> ChatModel | Failure:
        calls.append(f"{provider.name}:{model}")
        return Failure("openrouter: api_key: no secret with provider=openrouter")

    choice = LayerChoice(LayerSettings("ollama", "m"), OLLAMA)
    layer = LayerModels(Choices(choice), build, log=log.append)
    chain = layer.current()
    assert chain is not None
    failure = Failure("openrouter: api_key: no secret with provider=openrouter")
    assert chain.ask("s", "t", {}) == failure
    assert chain.ask("s", "t", {}) == failure
    assert calls == ["ollama:m"]
    assert log == [
        "slot LLM: ollama:m off: openrouter: api_key: no secret with provider=openrouter"
    ]


def test_layer_models_name_their_layer_in_the_log() -> None:
    log: list[str] = []
    choice = Choices(LayerChoice(LayerSettings("ollama", "m"), OLLAMA))
    layer = LayerModels(choice, lambda _p, _m: Failure("no key"), name="agent", log=log.append)
    assert layer.warm_up() == Failure("no key")
    assert log == ["agent LLM: ollama:m off: no key"]


def test_a_layer_whose_provider_is_missing_is_off() -> None:
    log: list[str] = []
    choice = Choices(LayerChoice(LayerSettings("gone", "m"), None))
    layer = LayerModels(choice, lambda _p, _m: pytest.fail("built"), log=log.append)
    assert layer.current() is None
    assert log == ["slot LLM off: no provider 'gone'"]


def test_layer_models_chain_the_fallbacks_with_their_trust() -> None:
    homelab = Provider(
        name="homelab", kind=ProviderKind.OLLAMA, base_url="http://10.0.0.5:11434", trust=Trust.LAN
    )
    settings = LayerSettings("ollama", "gemma4", fallback=(Fallback("homelab", "qwen3:14b"),))
    built: list[str] = []
    down = ScriptedChat(Failure("ollama: ConnectError at http://127.0.0.1:11434/api/chat"))
    up = ScriptedChat({"intent": "lock", "alternative": NONE, "language": "es"})

    def build(provider: Provider, model: str) -> ChatModel | Failure:
        built.append(f"{provider.name}:{model}")
        return down if provider.name == "ollama" else up

    layer = LayerModels(Choices(LayerChoice(settings, OLLAMA, (homelab,))), build)
    chain = layer.current()
    assert chain is not None
    assert [str(link) for link in chain.links] == ["ollama:gemma4", "homelab:qwen3:14b"]
    assert chain.warm_up() is None
    assert built == ["ollama:gemma4"]
    found = LlmMatcher(CATALOG, layer.current, value_sources=SOURCES, numbers=NUMBERS).match(
        "echa el cierre"
    )
    assert found == Match(LOCK, {}, "es", Layer.LLM)
    assert isinstance(found, Match)
    assert found.trust is Trust.LAN
    assert built == ["ollama:gemma4", "homelab:qwen3:14b"]


# --- questions (ask_general, D-070) -----------------------------------------------------

ASK = Intent(
    id="ask_general",
    risk=Risk.GREEN,
    action=Meta(MetaKind.ASK_GENERAL),
    examples={Language.ES: ("¿cuánto es 2 más 2?",), Language.EN: ("what's 2 plus 2?",)},
)
ASKING = Catalog([LOCK, ASK, CONFIRM])


def test_an_intent_with_only_examples_is_offered_with_them() -> None:
    assert [i.id for i in offered(ASKING)] == ["ask_general", "lock"]
    offer = build_offer(ASKING, {})
    assert '- ask_general: "¿cuánto es 2 más 2?"; "what\'s 2 plus 2?"' in offer.system
    assert "ask_general" not in offer.slots


def test_with_an_ask_intent_a_question_goes_to_it_and_chat_stays_none() -> None:
    system = build_offer(ASKING, {}).system
    assert "(a greeting, chat, dictation)" in system
    assert "A question that wants an answer (a fact, a calculation, a definition) is" in system
    assert 'small talk or a remark that asks nothing is still "none"' in system


def test_without_an_ask_intent_a_question_is_none() -> None:
    system = build_offer(CATALOG, SOURCES).system
    assert "(a greeting, a question, chat, dictation)" in system
    assert "A question that wants an answer" not in system


def test_a_question_matches_the_ask_intent_in_its_language() -> None:
    chat = ScriptedChat({"intent": "ask_general", "alternative": NONE, "language": "en"})
    found = LlmMatcher(ASKING, lambda: chain_of(chat), value_sources={}, numbers=NUMBERS).match(
        "what's 15% of 80"
    )
    assert found == Match(ASK, {}, "en", Layer.LLM)
    assert len(chat.calls) == 1


DETAIL = make_intent(
    "ask_detail",
    action=Meta(MetaKind.ASK_DETAIL),
    slots={},
    templates={Language.ES: ("explícame en detalle",), Language.EN: ("explain in detail",)},
)
MORE = make_intent(
    "ask_more",
    action=Meta(MetaKind.ASK_MORE),
    slots={},
    templates={Language.ES: ("cuéntame más",), Language.EN: ("tell me more",)},
)
EXPLAINING = Catalog([LOCK, ASK, DETAIL, MORE])


def test_the_prompt_sends_a_detailed_question_and_a_follow_up_to_their_intents() -> None:
    system = build_offer(EXPLAINING, {}).system
    assert (
        "A question that asks for a detailed, in-depth or long explanation is ask_detail" in system
    )
    assert "ask_more only asks to hear more about an answer just given" in system
    asking = build_offer(ASKING, {}).system
    assert "ask_detail" not in asking
    assert "ask_more" not in asking


@pytest.mark.parametrize(
    ("first", "second"), [("ask_detail", "ask_general"), ("ask_more", "ask_detail")]
)
def test_two_ways_to_answer_are_no_choice(first: str, second: str) -> None:
    chain = chain_of(ScriptedChat({"intent": first, "alternative": second, "language": "es"}))
    found = LlmMatcher(EXPLAINING, lambda: chain, value_sources={}, numbers=NUMBERS).match(
        "¿me lo explicas?"
    )
    assert found == Match(EXPLAINING.get(first), {}, "es", Layer.LLM)


def test_an_answer_or_a_command_is_still_a_choice() -> None:
    chain = chain_of(ScriptedChat({"intent": "ask_more", "alternative": "lock", "language": "es"}))
    found = LlmMatcher(EXPLAINING, lambda: chain, value_sources={}, numbers=NUMBERS).match("más")
    assert found == Choice((Match(MORE, {}, "es", Layer.LLM), Match(LOCK, {}, "es", Layer.LLM)))


ACT = Intent(
    id="act",
    risk=Risk.GREEN,
    action=Meta(MetaKind.ACT),
    examples={Language.ES: ("pon música y sube el volumen",), Language.EN: ("play and lock",)},
)
ACTING = Catalog([LOCK, ASK, ACT])


def test_the_prompt_sends_several_actions_to_act_and_one_to_its_own_intent() -> None:
    system = build_offer(ACTING, {}).system
    assert "A request for two or more desktop actions in one sentence" in system
    assert "is act. A request for one action is that action's intent, never act." in system
    assert "is act" not in build_offer(ASKING, {}).system


@pytest.mark.parametrize(
    ("first", "second"), [("act", "lock"), ("lock", "act"), ("act", "ask_general")]
)
def test_a_plan_is_never_offered_beside_another_reading(first: str, second: str) -> None:
    """D-116: a plan's alternative is one of its own steps or an answer."""
    chain = chain_of(ScriptedChat({"intent": first, "alternative": second, "language": "es"}))
    found = LlmMatcher(ACTING, lambda: chain, value_sources={}, numbers=NUMBERS).match(
        "bloquea y pon música"
    )
    assert found == Match(ACTING.get(first), {}, "es", Layer.LLM)


def test_the_actions_are_counted_first_only_when_act_is_offered() -> None:
    acting, asking = build_offer(ACTING, {}).schema, build_offer(ASKING, {}).schema
    assert isinstance(acting["properties"], dict)
    assert isinstance(asking["properties"], dict)
    assert next(iter(acting["properties"])) == "actions"
    assert "actions" not in asking["properties"]
    assert "never a second action the text also asks for" in build_offer(ACTING, {}).system


@pytest.mark.parametrize("alternative", ["none", "ask_general"])
def test_several_actions_counted_make_a_plan_of_one_named_intent(alternative: str) -> None:
    """D-121: two actions came back as one intent and the other as its alternative."""
    answer: Json = {"actions": 2, "intent": "lock", "alternative": alternative, "language": "es"}
    chain = chain_of(ScriptedChat(answer))
    found = LlmMatcher(ACTING, lambda: chain, value_sources={}, numbers=NUMBERS).match(
        "bloquea y pon música"
    )
    assert found == Match(ACT, {}, "es", Layer.LLM)


@pytest.mark.parametrize(
    ("actions", "said", "found"),
    [
        (2, "revisa mis correos y léeme el primero", Match(ACT, {}, "es", Layer.LLM)),
        (1, "revisa mis correos y léeme el primero", None),
        (0, "y entonces le dije que no", None),
        (2, "escribe hola y luego adiós", None),
    ],
)
def test_several_actions_counted_with_no_intent_are_a_plan(
    actions: int, said: str, found: Match | None
) -> None:
    """D-228: Qwen4 counted two actions and named none of them, and nothing ran. What
    starts as dictation stays out: its words are the user's text, not a request."""
    answer: Json = {"actions": actions, "intent": "none", "alternative": "none", "language": "es"}
    chain = chain_of(ScriptedChat(answer))
    matcher = LlmMatcher(ACTING, lambda: chain, value_sources={}, numbers=NUMBERS)
    assert matcher.match(said) == found


def test_the_router_shows_one_example_per_language_and_the_slot_question_three() -> None:
    phrases = {
        Language.ES: ("pon uno", "pon dos", "pon tres", "pon cuatro"),
        Language.EN: ("put one", "put two", "put three", "put four"),
    }
    put = replace(make_intent("put", templates={}), examples=phrases)
    offer = build_offer(Catalog([put]), {})
    assert '- put: "pon uno"; "put one"' in offer.system.splitlines()
    assert '"pon tres"; "put one"; "put two"; "put three")' in offer.slots["put"].system
    assert "cuatro" not in offer.slots["put"].system


@pytest.mark.parametrize(("actions", "intent"), [(1, "lock"), (2, "ask_general")])
def test_one_action_or_a_question_is_not_a_plan(actions: int, intent: str) -> None:
    answer: Json = {"actions": actions, "intent": intent, "alternative": "none", "language": "es"}
    chain = chain_of(ScriptedChat(answer))
    found = LlmMatcher(ACTING, lambda: chain, value_sources={}, numbers=NUMBERS).match(
        "bloquea la pantalla"
    )
    assert found == Match(ACTING.get(intent), {}, "es", Layer.LLM)


QUERYING = make_intent(
    "web_search",
    action=Handler("orfeo.web:search"),
    slots={"query": TextSlot(name="query")},
    templates={Language.ES: ("busca {query}",), Language.EN: ("search {query}",)},
)
TRIGGERED = Intent(
    id="act",
    risk=Risk.GREEN,
    action=Meta(MetaKind.ACT),
    slots={"then": TextSlot(name="then")},
    templates={
        Language.ES: ("mira la pantalla y {then}",),
        Language.EN: ("look at it and {then}",),
    },
    examples={Language.ES: ("pon música y sube el volumen",), Language.EN: ("play and lock",)},
)
POINTING = Catalog([LOCK, ASK, TRIGGERED, QUERYING])


def pointing(*answers: Json) -> LlmMatcher:
    chain = chain_of(ScriptedChat(*answers))
    return LlmMatcher(POINTING, lambda: chain, value_sources={}, numbers=NUMBERS)


def test_nothing_but_the_count_is_asked_beside_the_intent() -> None:
    """D-124: a `reads` question beside the count acted on noise ("C", "Or fail.")."""
    schema = build_offer(POINTING, {}).schema
    assert isinstance(schema["properties"], dict)
    assert list(schema["properties"]) == ["actions", "intent", "alternative", "language"]


def test_a_plan_is_shown_by_its_examples_and_never_asked_its_slot() -> None:
    """Its templates are triggers for the template layer; the plan reads the utterance."""
    offer = build_offer(POINTING, {})
    assert '- act: "pon música y sube el volumen"; "play and lock"' in offer.system
    assert "act" not in offer.slots


@pytest.mark.parametrize(
    ("text", "language", "query"),
    [
        ("busca lo seleccionado", "es", "lo seleccionado"),
        ("search for what I selected", "en", "what I selected"),
    ],
)
def test_a_query_that_only_points_at_the_selection_is_a_plan(
    text: str, language: str, query: str
) -> None:
    first: Json = {"actions": 1, "intent": "web_search", "alternative": "lock"}
    found = pointing({**first, "language": language}, {"query": query}).match(text)
    assert found == Match(TRIGGERED, {}, language, Layer.LLM)


def test_a_query_that_says_something_is_searched() -> None:
    first: Json = {"actions": 1, "intent": "web_search", "alternative": "none"}
    found = pointing({**first, "language": "es"}, {"query": "recetas"}).match("busca recetas")
    assert found == Match(QUERYING, {"query": "recetas"}, "es", Layer.LLM)


def test_warm_up_loads_the_model_in_force() -> None:
    chat = ScriptedChat()
    choice = LayerChoice(LayerSettings("ollama", "gemma4"), OLLAMA)
    assert LayerModels(Choices(choice), lambda _p, _m: chat).warm_up() is None
    assert chat.warmed == 1


def test_priming_asks_with_the_instructions_and_schema_an_utterance_is_asked_with() -> None:
    nothing: Json = {"intent": NONE, "alternative": NONE, "language": "es"}
    chat = ScriptedChat(nothing, nothing)
    chain = chain_of(chat)
    matcher = LlmMatcher(CATALOG, lambda: chain, value_sources=SOURCES, numbers=NUMBERS)
    assert matcher.prime() is None
    _ = matcher.ask("echa el cierre")
    primed, asked = chat.calls
    assert (primed[0], primed[2]) == (asked[0], asked[2])


def test_priming_with_the_layer_off_does_nothing() -> None:
    matcher = LlmMatcher(CATALOG, lambda: None, value_sources=SOURCES, numbers=NUMBERS)
    assert matcher.prime() is None


def test_an_int_slot_has_no_range_in_the_schema_but_is_bound_to_it() -> None:
    offer = build_offer(CATALOG, SOURCES)
    assert offer.slots["window_move_ws"].schema["properties"] == {"ws": {"type": "integer"}}
    assert "a whole number from 1 to 10, in digits" in offer.slots["window_move_ws"].system
    assert IntSlot(name="ws", minimum=1, maximum=10).coerce(10) == 10


SEARCH = make_intent(
    "web_search",
    action=Handler("orfeo.web:search"),
    slots={"query": TextSlot(name="query")},
    templates={Language.ES: ("busca {query}",), Language.EN: ("search for {query}",)},
)
SEARCHES = Catalog([SEARCH, LOCK])


def searching(chat: ChatModel, logged: list[str] | None = None) -> LlmMatcher:
    logged = [] if logged is None else logged
    chain = chain_of(chat)
    return LlmMatcher(SEARCHES, lambda: chain, value_sources={}, numbers=NUMBERS, log=logged.append)


def test_a_text_slot_is_asked_as_free_text_copied_from_the_command() -> None:
    question = build_offer(SEARCHES, {}).slots["web_search"]
    assert question.schema["properties"] == {"query": {"type": "string", "maxLength": 200}}
    assert "- query: free text, the words of the command that say it" in question.system


def test_a_date_slot_that_repeats_is_asked_for_how_often_too() -> None:
    adding = make_intent(
        "todo_add",
        action=Handler("orfeo.todos:add"),
        slots={"when": DateSlot(name="when", repeat=True)},
        templates={Language.ES: ("recuérdame {when}",), Language.EN: ("remind me {when}",)},
    )
    question = build_offer(Catalog([adding, LOCK]), {}).slots["todo_add"]
    assert "or how often it comes back" in question.system
    assert "cada martes a las 8" in question.system


def test_free_text_the_model_copied_from_the_utterance_is_bound_and_normalised() -> None:
    chat = ScriptedChat({"intent": "web_search", "language": "es"}, {"query": "Recetas de  pasta."})
    found = searching(chat).match("¿me buscas recetas de pasta en internet?")
    assert found == Match(SEARCH, {"query": "Recetas de pasta"}, "es", Layer.LLM)


@pytest.mark.parametrize("query", ["recetas de pasta carbonara", "cetas de pas", 7])
def test_free_text_the_model_wrote_itself_is_no_match_and_logged_without_it(query: Json) -> None:
    messages: list[str] = []
    chat = ScriptedChat({"intent": "web_search", "language": "es"}, {"query": query})
    assert searching(chat, messages).match("busca recetas de pasta") is None
    # Free text may be a dictation (D-091): the log names the slot, never what it held.
    assert messages == ["slot LLM: the model answered a query that was not said"]


TRANSLATE = make_intent(
    "translate_type",
    action=Handler("orfeo.dictate:translate"),
    slots={
        "lang": ChoiceSlot(
            name="lang",
            phrases={
                Language.ES: {"inglés": "en", "español": "es"},
                Language.EN: {"english": "en", "spanish": "es"},
            },
        ),
        "text": TextSlot(name="text"),
    },
    templates={
        Language.ES: ("(traduce|tradúcelo) [esto] al {lang} {text}",),
        Language.EN: ("translate (to|into) {lang} {text}",),
    },
)


@pytest.mark.parametrize("text", ["tradúcelo", "Tradúcelo al", "al inglés", "inglés"])
def test_text_made_only_of_the_commands_own_words_is_no_text(text: str) -> None:
    # "Tradúcelo al inglés" asks for what was typed; it is not text to translate.
    chat = ScriptedChat(
        {"intent": "translate_type", "language": "es"}, {"lang": "es", "text": text}
    )
    matcher = LlmMatcher(
        Catalog([TRANSLATE, LOCK]),
        lambda: chain_of(chat),
        value_sources={},
        numbers=NUMBERS,
        log=lambda _message: None,
    )
    assert matcher.match("tradúcelo al inglés") is None


def test_text_with_a_word_of_its_own_is_kept() -> None:
    chat = ScriptedChat(
        {"intent": "translate_type", "language": "es"}, {"lang": "en", "text": "esto es nuevo"}
    )
    matcher = LlmMatcher(
        Catalog([TRANSLATE, LOCK]),
        lambda: chain_of(chat),
        value_sources={},
        numbers=NUMBERS,
        log=lambda _message: None,
    )
    found = matcher.match("traduce al inglés esto es nuevo")
    assert found == Match(TRANSLATE, {"lang": "en", "text": "esto es nuevo"}, "es", Layer.LLM)


def test_a_text_slot_asks_for_at_most_its_own_length() -> None:
    long = replace(SEARCH, slots={"query": TextSlot(name="query", max_length=1000)})
    question = build_offer(Catalog([long, LOCK]), {}).slots["web_search"]
    assert question.schema["properties"] == {"query": {"type": "string", "maxLength": 1000}}


def test_free_text_over_the_limit_is_no_match() -> None:
    long = "palabra " * 30
    messages: list[str] = []
    chat = ScriptedChat({"intent": "web_search", "language": "es"}, {"query": long})
    assert searching(chat, messages).match(f"busca {long}") is None
    assert messages == [
        "slot LLM: the model's slots do not fit web_search:"
        + " query: 239 characters exceed the limit of 200"
    ]


# --- a number only when it was said (D-100) ---------------------------------------------

TAB_GO = make_intent(
    "tab_go",
    action=Handler("orfeo.browser:tab_go"),
    slots={"tab": IntSlot(name="tab", minimum=1, maximum=8)},
    templates={Language.ES: ("ve a la pestaña {tab}",), Language.EN: ("go to tab {tab}",)},
)
TABS = SpelledNumbers(
    {
        4: ("cuatro", "cuarta", "cuarto", "four", "fourth"),
        3: ("tres", "tercera", "tercer", "three", "third"),
    }
)


def tabs(chat: ChatModel, logged: list[str]) -> LlmMatcher:
    chain = chain_of(chat)
    return LlmMatcher(
        Catalog([TAB_GO, LOCK]),
        lambda: chain,
        value_sources={},
        numbers=TABS,
        log=logged.append,
    )


def test_a_number_nobody_said_is_no_match_and_logged() -> None:
    logged: list[str] = []
    chat = ScriptedChat({"intent": "tab_go", "language": "es"}, {"tab": 4})
    assert tabs(chat, logged).match("ve a la pestaña de YouTube") is None
    assert logged == ["slot LLM: the model answered a tab that was not said"]


@pytest.mark.parametrize(
    "heard",
    [
        "ve a la pestaña 4",
        "pasa a la cuarta pestaña",
        "cambia a la pestaña cuatro",
        "switch to tab four",
        "go to the fourth tab",
        "go to the 4th tab",
    ],
)
def test_a_number_said_in_digits_or_words_is_bound(heard: str) -> None:
    chat = ScriptedChat({"intent": "tab_go", "language": "es"}, {"tab": 4})
    assert tabs(chat, []).match(heard) == Match(TAB_GO, {"tab": 4}, "es", Layer.LLM)


def test_a_number_other_than_the_one_said_is_no_match() -> None:
    logged: list[str] = []
    chat = ScriptedChat({"intent": "tab_go", "language": "es"}, {"tab": 4})
    assert tabs(chat, logged).match("pasa a la tercera pestaña") is None
    assert logged == ["slot LLM: the model answered a tab that was not said"]


# --- dictation phrases are not stretched to the dictation intents (D-104) ---------------

EDIT = make_intent(
    "dictate_edit",
    risk=Risk.YELLOW,
    action=Meta(MetaKind.DICTATE_EDIT),
    slots={},
    templates={Language.ES: ("hazlo más formal",), Language.EN: ("make it formal",)},
)
LATCH = make_intent(
    "dictate_start",
    action=Meta(MetaKind.DICTATE_START),
    slots={},
    templates={Language.ES: ("comienza el dictado",), Language.EN: ("start dictation",)},
)
DICTATING = Catalog([LOCK, EDIT, LATCH])


def dictating(chat: ChatModel, logged: list[str]) -> LlmMatcher:
    chain = chain_of(chat)
    return LlmMatcher(
        DICTATING, lambda: chain, value_sources={}, numbers=NUMBERS, log=logged.append
    )


def test_the_model_sees_dictate_start_with_its_phrases() -> None:
    system = build_offer(DICTATING, {}).system
    assert '- dictate_start: "comienza el dictado"; "start dictation"' in system


@pytest.mark.parametrize(
    ("intent", "said"),
    [
        ("dictate_edit", "escribe esto es una prueba"),
        ("dictate_edit", "Orfeo, escribe más formal"),
        ("dictate_edit", "escribe"),
        ("dictate_edit", "write it more formally"),
        ("dictate_start", "escribe buenas Luis"),
        ("dictate_start", "fin del dictado"),
        ("dictate_start", "End dictation."),
    ],
)
def test_a_dictation_phrase_stretched_to_a_dictation_intent_is_no_match(
    intent: str, said: str
) -> None:
    logged: list[str] = []
    chat = ScriptedChat({"intent": intent, "language": "es"})
    assert dictating(chat, logged).match(said) is None
    assert logged == [f"slot LLM: the model stretched {intent} over a dictation phrase"]


@pytest.mark.parametrize(
    ("intent", "said"),
    [
        ("dictate_edit", "pásalo a limpio por favor"),
        ("dictate_start", "dicta"),
        ("dictate_start", "quiero dictar"),
    ],
)
def test_the_dictation_intents_are_still_reached_by_other_phrases(intent: str, said: str) -> None:
    chat = ScriptedChat({"intent": intent, "language": "es"})
    assert dictating(chat, []).match(said) == Match(DICTATING.get(intent), {}, "es", Layer.LLM)


def test_a_stretched_alternative_leaves_the_first_reading() -> None:
    chat = ScriptedChat({"intent": "lock", "alternative": "dictate_edit", "language": "es"})
    assert dictating(chat, []).match("escribe bloquea") == Match(LOCK, {}, "es", Layer.LLM)


SELECTED = make_intent(
    "ask_selection",
    action=Meta(MetaKind.ASK_SELECTION),
    slots={},
    templates={Language.ES: ("qué significa esto",), Language.EN: ("what does this mean",)},
)
SCREEN = make_intent(
    "ask_screen",
    action=Meta(MetaKind.ASK_SCREEN),
    slots={},
    templates={Language.ES: ("qué hay en la pantalla",), Language.EN: ("what's on my screen",)},
)
LOOKING = Catalog([LOCK, ASK, SELECTED, SCREEN])


def test_the_prompt_sends_a_question_about_the_selection_or_the_screen_to_its_intent() -> None:
    system = build_offer(LOOKING, {}).system
    assert 'A question about the text the user selected ("this word", "the' in system
    assert 'what does this mean") is ask_selection.' in system
    assert "A question about what is on the screen or in this window" in system
    assert "is ask_screen." in system
    asking = build_offer(ASKING, {}).system
    assert "ask_selection" not in asking
    assert "ask_screen" not in asking


def test_a_question_about_the_screen_is_routed_to_it_and_never_offered_beside_another() -> None:
    reply: Json = {"intent": "ask_screen", "alternative": "ask_selection", "language": "es"}
    chain = chain_of(ScriptedChat(reply))
    found = LlmMatcher(LOOKING, lambda: chain, value_sources={}, numbers=NUMBERS).match(
        "¿qué botón pulso aquí?"
    )
    assert found == Match(SCREEN, {}, "es", Layer.LLM)


WEB = make_intent(
    "ask_web",
    action=Meta(MetaKind.ASK_WEB),
    slots={"query": TextSlot(name="query")},
    templates={Language.ES: ("busca en internet {query}",), Language.EN: ("look up {query}",)},
)
SEARCHING = Catalog([LOCK, ASK, WEB])


def test_the_prompt_sends_a_question_to_look_up_to_ask_web_only_when_offered() -> None:
    system = build_offer(SEARCHING, {}).system
    assert "A question whose answer must be looked up on the web because it" in system
    assert "a question about the date, the time or what is generally known is not." in system
    assert "is ask_web; a question about the date" in system
    assert "ask_web" not in build_offer(ASKING, {}).system


def test_a_question_to_look_up_is_routed_with_no_second_question() -> None:
    """D-127: the executor searches the whole question when no template left a query."""
    reply: Json = {"intent": "ask_web", "alternative": "ask_general", "language": "en"}
    chain = chain_of(ScriptedChat(reply))
    found = LlmMatcher(SEARCHING, lambda: chain, value_sources={}, numbers=NUMBERS).match(
        "who won the game last night?"
    )
    assert found == Match(WEB, {}, "en", Layer.LLM)


# --- a rewrite copied to the clipboard is one action, never a plan (D-125) --------------

COPY_EDIT = make_intent(
    "dictate_edit",
    risk=Risk.YELLOW,
    action=Meta(MetaKind.DICTATE_EDIT),
    slots={
        "style": ChoiceSlot(name="style", values={"formal": "formal"}),
        "to": ChoiceSlot(
            name="to",
            phrases={
                Language.ES: {"cópialo": "clipboard", "cópialo en el clipboard": "clipboard"},
                Language.EN: {"copy it": "clipboard"},
            },
        ),
    },
    templates={
        Language.ES: ("hazlo más {style} [y {to}]", "corrígelo [y {to}]"),
        Language.EN: ("make it {style} [and {to}]", "fix the grammar [and {to}]"),
    },
)
CLIP = make_intent(
    "clipboard_read",
    action=Handler("orfeo.clipboard:read"),
    slots={},
    templates={Language.ES: ("qué tengo copiado",), Language.EN: ("what did I copy",)},
)
COPYING = Catalog([LOCK, ASK, ACT, COPY_EDIT, CLIP])
LIVE = (
    "Mira la pantalla y mira el texto que tengo seleccionado. Quiero mejorar ese mensaje con"
    " una forma más formal. Hazlo y copialo en el clipboard."
)


def copying(*answers: Json) -> LlmMatcher:
    chain = chain_of(ScriptedChat(*answers))
    return LlmMatcher(COPYING, lambda: chain, value_sources={}, numbers=NUMBERS)


def test_a_slot_only_inside_brackets_is_optional() -> None:
    found = copying({"intent": "dictate_edit", "language": "es"}, {"style": "formal"})
    assert found.match("hazlo más formal") == Match(COPY_EDIT, {"style": "formal"}, "es", Layer.LLM)


def test_the_live_request_planned_by_the_model_is_the_edit_to_the_clipboard() -> None:
    # Seen live: gemma4 named act for it, which no plan step can carry out.
    found = copying({"actions": 2, "intent": "act", "alternative": "none", "language": "es"})
    assert found.match(LIVE) == Match(COPY_EDIT, {"to": "clipboard"}, "es", Layer.LLM)


@pytest.mark.parametrize(
    ("said", "language"),
    [("ponlo más bonito y cópialo", "es"), ("make it nicer and copy it", "en")],
)
def test_a_rewrite_and_its_copy_counted_as_two_actions_stay_the_edit(
    said: str, language: str
) -> None:
    # Words no rewrite list holds: the model's own reading is kept, its slots too.
    first: Json = {"actions": 2, "intent": "dictate_edit", "alternative": "none"}
    slots: Json = {"style": "formal", "to": "clipboard"}
    found = copying({**first, "language": language}, slots).match(said)
    assert found == Match(COPY_EDIT, {"style": "formal", "to": "clipboard"}, language, Layer.LLM)


def test_copying_is_where_the_rewrite_goes_not_another_reading() -> None:
    first: Json = {"actions": 1, "intent": "dictate_edit", "alternative": "clipboard_read"}
    slots: Json = {"style": "formal", "to": "clipboard"}
    found = copying({**first, "language": "es"}, slots).match("hazlo más formal y cópialo")
    assert found == Match(COPY_EDIT, {"style": "formal", "to": "clipboard"}, "es", Layer.LLM)


def test_two_actions_beside_an_edit_without_the_tail_are_still_a_plan() -> None:
    first: Json = {"actions": 2, "intent": "dictate_edit", "alternative": "none"}
    found = copying({**first, "language": "es"}).match("hazlo más formal y bloquea")
    assert found == Match(ACT, {}, "es", Layer.LLM)


def test_a_plan_that_asks_for_no_rewrite_stays_a_plan() -> None:
    first: Json = {"actions": 2, "intent": "act", "alternative": "none", "language": "es"}
    assert copying(first).match("bloquea y cópialo") == Match(ACT, {}, "es", Layer.LLM)


DUE_ADD = make_intent(
    "todo_add",
    action=Meta(MetaKind.TODO_ADD),
    slots={"title": TextSlot(name="title", max_length=120), "when": DateSlot(name="when")},
    templates={Language.ES: ("recuérdame {title} {when}",), Language.EN: ("remind me {title}",)},
)


def dated(chat: ChatModel, logged: list[str] | None = None) -> LlmMatcher:
    logged = [] if logged is None else logged
    return LlmMatcher(
        Catalog([DUE_ADD]),
        lambda: chain_of(chat),
        value_sources=SOURCES,
        numbers=NUMBERS,
        log=logged.append,
    )


def test_a_date_is_the_words_said_read_by_the_same_reading_as_a_template() -> None:
    chat = ScriptedChat(
        {"intent": "todo_add", "language": "es"},
        {"title": "pagar la luz", "when": "el 15 de diciembre a las 9"},
    )
    found = dated(chat).match("oye, que no se me olvide pagar la luz el 15 de diciembre a las 9")
    assert found == Match(
        DUE_ADD,
        {"title": "pagar la luz", "when": "el 15 de diciembre a las 9"},
        "es",
        Layer.LLM,
    )
    system, _, schema = chat.calls[1]
    assert schema["properties"] == {
        "title": {"type": "string", "maxLength": 120},
        "when": {"type": "string", "maxLength": DATE_MAX_LENGTH},
    }
    assert "- when: the words of the command that say when" in system


@pytest.mark.parametrize(
    ("when", "logged"),
    [
        # A date the model worked out, not the words said, is refused (D-205).
        ("2026-12-15 09:00", "slot LLM: the model answered a when that was not said"),
        ("pagar la luz", "slot LLM: the model's slots do not fit todo_add: when: 'pagar la luz'"),
    ],
)
def test_a_date_not_said_or_no_date_at_all_is_no_match(when: str, logged: str) -> None:
    log: list[str] = []
    chat = ScriptedChat({"intent": "todo_add", "language": "es"}, {"title": "luz", "when": when})
    assert dated(chat, log).match("que no se me olvide pagar la luz el 15") is None
    assert len(log) == 1
    assert log[0].startswith(logged)


# --- a model's slots fill at least one of the intent's templates (D-229) -----------------

SITE = make_intent(
    "open_url",
    action=Handler("orfeo.web:open"),
    slots={
        "site": DynamicSlot(name="site", source="sites"),
        "bare_site": DynamicSlot(name="bare_site", source="bare_sites"),
    },
    templates={
        Language.ES: ("abre la página {site}", "abre {bare_site}"),
        Language.EN: ("open the site {site}", "open {bare_site}"),
    },
)
TIMER = make_intent(
    "timer_set",
    action=Handler("orfeo.timers:set"),
    slots={
        "amount": IntSlot(name="amount", minimum=1, maximum=60),
        "unit": ChoiceSlot(name="unit", values={"minutos": "min", "minutes": "min"}),
        "half": ChoiceSlot(name="half", values={"y medio": "30", "and a half": "30"}),
        "length": ChoiceSlot(name="length", values={"una hora": "60", "an hour": "60"}),
    },
    templates={
        Language.ES: ("temporizador de ({amount} {unit} [{half}]|{length})",),
        Language.EN: ("timer for ({amount} [{half}] {unit}|{length})",),
    },
)
SITES = {"site": frozenset({"youtube"}), "bare_site": frozenset({"github"})}


def filled(intent: Intent, answer: Json, heard: str) -> Match | Failure | None:
    return read_slots(answer, Chosen(intent, Language.ES), SITES, heard=heard, numbers=NUMBERS)


@pytest.mark.parametrize("answer", [{}, {"site": NONE, "bare_site": NONE}])
def test_slots_that_fill_none_of_the_templates_are_no_match(answer: Json) -> None:
    # Seen live: open_url with neither slot ran, and failed "no site named".
    assert filled(SITE, answer, "abre netflix") is None


@pytest.mark.parametrize(("slot", "value"), [("site", "youtube"), ("bare_site", "github")])
def test_the_slots_of_any_one_template_are_enough(slot: str, value: str) -> None:
    found = filled(SITE, {slot: value}, "abre youtube")
    assert found == Match(SITE, {slot: value}, "es", Layer.LLM)


def test_each_alternative_is_a_way_and_a_slot_in_brackets_is_never_needed() -> None:
    assert filled(TIMER, {"length": "60"}, "temporizador de una hora") == Match(
        TIMER, {"length": "60"}, "es", Layer.LLM
    )
    assert filled(TIMER, {"amount": 2, "unit": "min"}, "temporizador de 2 minutos") == Match(
        TIMER, {"amount": 2, "unit": "min"}, "es", Layer.LLM
    )
    assert filled(TIMER, {"amount": 2, "half": "30"}, "temporizador de 2 y medio") is None
    assert filled(TIMER, {"half": "30"}, "temporizador y medio") is None


def test_a_template_that_fills_no_slot_needs_none() -> None:
    later = make_intent(
        "later",
        action=Handler("orfeo.todos:later"),
        slots={"when": ChoiceSlot(name="when", values={"mañana": "tomorrow"})},
        templates={Language.ES: ("más tarde", "para {when}"), Language.EN: ("later",)},
    )
    assert filled(later, {}, "más tarde") == Match(later, {}, "es", Layer.LLM)


def test_a_slot_question_says_what_the_intent_does_and_what_goes_in_each_slot() -> None:
    """D-239: the model filling the slots reads what the planner read, and more."""
    described = replace(
        MOVE,
        description="Moves the focused window to a workspace.",
        slot_descriptions={"ws": "the workspace's number alone"},
    )
    system = build_offer(Catalog([described]), SOURCES).slots["window_move_ws"].system
    assert "window_move_ws: Moves the focused window to a workspace. (" in system
    assert "- ws: a whole number from 1 to 10, in digits\n  the workspace's number alone" in (
        system
    )
