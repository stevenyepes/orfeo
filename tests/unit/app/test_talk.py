"""The conversation's requests (D-215): a typed line as a typed transcript, a button's
phrase as the daemon's own, a red question confirmed by click by its inbox id, an
attachment sent only as the phrase that reaches its intent, and who saw each turn."""

import asyncio
from collections.abc import Coroutine
from datetime import UTC, datetime

from orfeo.adapters.ipc.async_client import Connected, Disconnected, Event
from orfeo.adapters.ipc.protocol import Json
from orfeo.application.ports import Failure
from orfeo.entrypoints.app.chat_model import Asked, Note, NoteKind, Said, Turn, Via
from orfeo.entrypoints.app.desk import Desk
from orfeo.entrypoints.app.plugins_model import plugins_of
from orfeo.entrypoints.app.shell_model import Profiles
from orfeo.entrypoints.app.strings import Lang, Strings
from orfeo.entrypoints.app.talk import Attach, Bound, Reach, Talk, Talked, bound_text, phrases_of
from tests.unit.app.answers import CONFIG_GET, Daemon, Reply, snapshot

AT = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)
HELP_ES: dict[str, object] = {
    "ok": True,
    "lang": "es",
    "intents": [
        {"id": "undo", "phrases": ["deshaz", "vuelve como estaba"]},
        {"id": "open_link", "phrases": ["abre el enlace <url>"]},
        {
            "id": "ask_screen",
            "phrases": ["qué hay en la pantalla", "mira la pantalla dime <question>"],
        },
        {
            "id": "ask_selection",
            "phrases": ["qué significa esto", "sobre lo seleccionado <question>"],
        },
        {"phrases": ["sin id"]},
    ],
}
HELP_EN: dict[str, object] = {
    "ok": True,
    "lang": "en",
    "intents": [{"id": "undo", "phrases": ["undo"]}],
}


def run[T](coroutine: Coroutine[None, None, T]) -> T:
    return asyncio.run(coroutine)


def loaded(
    *script: tuple[dict[str, Json], Reply], history: list[object] | None = None
) -> tuple[Talk, Daemon]:
    daemon = Daemon(
        ({"cmd": "history", "limit": 200}, {"ok": True, "entries": history or []}),
        ({"cmd": "help", "lang": "es"}, HELP_ES),
        ({"cmd": "help", "lang": "en"}, HELP_EN),
        *script,
    )
    desk = Desk(daemon, Strings(Lang.ES))
    talk = Talk(desk, clock=lambda: AT, monotonic=lambda: 100.0)
    run(talk.heard(Connected()))
    return talk, daemon


def test_connecting_reads_the_history_and_the_cheat_sheet_once() -> None:
    entry = {"at": AT.isoformat(), "text": "abre firefox", "outcome": "ran", "intent": "a"}
    talk, daemon = loaded(
        ({"cmd": "history", "limit": 200}, {"ok": True, "entries": [entry]}),
        ({"cmd": "help", "lang": "es"}, HELP_ES),
        ({"cmd": "help", "lang": "en"}, Failure("gone")),
        history=[entry],
    )
    told: list[Talked] = []
    _ = talk.listen(told.append)
    assert [turn.text for turn in talk.thread.turns] == ["abre firefox"]
    assert talk.connected
    assert talk.ready
    run(talk.heard(Disconnected("down")))
    assert not talk.connected
    run(talk.heard(Connected()))
    daemon.done()
    assert len(talk.thread.turns) == 1
    assert talk.phrases_in("en").first("undo") == "deshaz"
    assert Talked.READY in told


def test_a_typed_line_is_a_typed_transcript_shown_before_it_is_answered() -> None:
    talk, daemon = loaded(
        (
            {"cmd": "transcript", "text": "pon un temporizador de 5 minutos", "typed": True},
            {"ok": True, "outcome": "handled", "intent": "timer_set"},
        ),
    )
    made: list[Turn] = []
    assert run(talk.send("  pon un temporizador de 5 minutos ", made=made.append)) is None
    daemon.done()
    (turn,) = made
    assert turn.awaiting
    assert run(talk.send("   ")) is None


def test_with_no_event_stream_the_response_fills_the_turn() -> None:
    talk, _ = loaded(
        ({"cmd": "transcript", "text": "hola", "typed": True}, {"ok": True, "outcome": "no_match"}),
    )
    run(talk.heard(Disconnected("down")))
    assert run(talk.send("hola")) is None
    assert talk.thread.turns[-1].cards == [Note(NoteKind.NO_MATCH)]


def test_a_line_the_daemon_refused_says_why_on_its_turn() -> None:
    talk, _ = loaded(
        ({"cmd": "transcript", "text": "hola", "typed": True}, {"ok": False, "error": "busy"}),
    )
    assert run(talk.send("hola")) == "busy"
    assert talk.thread.turns[-1].cards == [Note(NoteKind.UNSENT, "busy")]


def test_an_attachment_is_sent_only_as_the_phrase_that_reaches_its_intent() -> None:
    line = "mira la pantalla dime qué dice el error"
    talk, daemon = loaded(
        (
            {"cmd": "match", "text": line, "lang": "es"},
            {"ok": True, "outcome": "match", "intent": "ask_screen"},
        ),
        ({"cmd": "transcript", "text": line, "typed": True}, {"ok": True}),
        ({"cmd": "transcript", "text": "qué significa esto", "typed": True}, {"ok": True}),
        (
            {"cmd": "match", "text": "sobre lo seleccionado y esto", "lang": "es"},
            {"ok": True, "outcome": "match", "intent": "act"},
        ),
    )
    assert run(talk.send("qué dice el error", Attach.SCREEN)) is None
    assert run(talk.send("", Attach.SELECTION)) is None
    refused = run(talk.send("y esto", Attach.SELECTION))
    daemon.done()
    assert (
        refused
        == "No pude dirigir la pregunta así; prueba a escribir «sobre lo seleccionado <question>»."
    )


def test_an_attachment_with_no_phrase_is_not_sent() -> None:
    talk, _ = loaded()
    talk.phrases = {}
    assert run(talk.send("x", Attach.SCREEN)) == "Orfeo no tiene una frase para eso."
    assert run(talk.send("", Attach.SCREEN)) == "Orfeo no tiene una frase para eso."


def test_buttons_send_the_daemon_s_own_phrases_as_a_button_s() -> None:
    talk, daemon = loaded(
        ({"cmd": "transcript", "text": "undo", "button": True}, {"ok": True}),
        (
            {"cmd": "transcript", "text": "abre el enlace https://a.example/x", "button": True},
            {"ok": True},
        ),
        ({"cmd": "transcript", "text": "la tres", "button": True, "listing": 4}, {"ok": True}),
    )
    assert run(talk.undo("en")) is None
    assert run(talk.open_source("https://a.example/x", "es")) is None
    assert run(talk.say("la tres", 4)) is None
    assert run(talk.say("")) is None
    assert (
        run(talk.open_source("file:///etc/passwd", "es")) == "Solo se abren enlaces http y https."
    )
    assert run(talk.open_source("https://a b", "es")) == "Solo se abren enlaces http y https."
    daemon.done()
    talk.phrases = {}
    assert run(talk.undo(None)) == "Orfeo no tiene una frase para deshacer."
    run(talk.heard(Event({"event": "heard", "text": "undo"})))
    assert talk.thread.turns[-1].via is Via.BUTTON


PENDING: dict[str, object] = {
    "event": "pending",
    "intent": "reboot",
    "label": "Reiniciar",
    "argv": ["systemctl", "reboot"],
    "seconds_left": 5,
}
INBOX: dict[str, object] = {
    "ok": True,
    "items": [
        {"id": "session:1", "source": "session", "kind": "tool"},
        {"id": "orfeo:42", "source": "orfeo", "kind": "confirm"},
    ],
}


def test_a_red_question_is_confirmed_by_click_by_its_inbox_id_and_too_soon_keeps_it() -> None:
    talk, daemon = loaded(
        ({"cmd": "inbox"}, INBOX),
        ({"cmd": "confirm", "held": "orfeo:42", "click": True}, {"ok": False, "error": "too soon"}),
        ({"cmd": "confirm", "held": "orfeo:42", "click": True}, {"ok": True, "outcome": "ran"}),
    )
    run(talk.heard(Event({"event": "heard", "text": "reinicia el equipo"})))
    run(talk.heard(Event(PENDING)))
    question = talk.thread.question()
    assert question is not None
    assert question.held == "orfeo:42"
    error = run(talk.confirm(question))
    assert error == "Demasiado pronto: espera medio segundo y vuelve a pulsar."
    assert question.error == error
    assert question.state is Asked.OPEN
    assert run(talk.confirm(question)) is None
    assert question.error is None
    daemon.done()


def test_a_question_gone_from_the_inbox_cannot_be_confirmed() -> None:
    talk, _ = loaded(
        ({"cmd": "inbox"}, {"ok": True, "items": []}),
        ({"cmd": "inbox"}, Failure("down")),
        ({"cmd": "cancel"}, {"ok": False, "error": "nothing to confirm"}),
    )
    run(talk.heard(Event({"event": "heard", "text": "cierra la sesión"})))
    run(talk.heard(Event(PENDING)))
    question = talk.thread.question()
    assert question is not None
    assert run(talk.confirm(question)) == "Ya no está esperando."
    assert run(talk.cancel(question)) == "Orfeo no lo aceptó: nothing to confirm"


def test_the_inbox_event_names_the_held_question_and_cancel_uses_it() -> None:
    talk, daemon = loaded(
        ({"cmd": "inbox"}, {"ok": True, "items": []}),
        ({"cmd": "cancel", "held": "orfeo:7", "click": True}, {"ok": True, "outcome": "cancelled"}),
    )
    run(talk.heard(Event({"event": "inbox", "items": []})))
    run(talk.heard(Event(PENDING)))
    run(
        talk.heard(
            Event(
                {"event": "inbox", "items": [{"id": "orfeo:7", "source": "orfeo", "kind": "look"}]}
            )
        )
    )
    question = talk.thread.question()
    assert question is not None
    assert question.held == "orfeo:7"
    assert run(talk.cancel(question)) is None
    daemon.done()


CHOICE: dict[str, object] = {
    "event": "choice",
    "intent": "app_open",
    "options": ["abrir Firefox", "abrir Files"],
    "lang": "es",
}
CHOICE_HELD: dict[str, object] = {
    "ok": True,
    "items": [
        {"id": "orfeo:42", "source": "orfeo", "kind": "confirm"},
        {"id": "orfeo:9", "source": "orfeo", "kind": "choice", "options": ["a", "b"]},
    ],
}


def test_a_choice_s_option_is_clicked_by_its_number_and_a_refusal_keeps_the_card() -> None:
    talk, daemon = loaded(
        ({"cmd": "inbox"}, CHOICE_HELD),
        (
            {"cmd": "confirm", "held": "orfeo:9", "click": True, "option": 2},
            {"ok": False, "error": "too soon"},
        ),
        (
            {"cmd": "confirm", "held": "orfeo:9", "click": True, "option": 2},
            {"ok": True, "outcome": "ran"},
        ),
    )
    run(talk.heard(Event({"event": "heard", "text": "abre fire"})))
    run(talk.heard(Event(CHOICE)))
    choice = talk.thread.choice()
    assert choice is not None
    assert choice.held == "orfeo:9"
    assert (
        run(talk.choose(choice, 2)) == "Demasiado pronto: espera medio segundo y vuelve a pulsar."
    )
    assert (choice.state, choice.picked) == (Asked.OPEN, None)
    assert run(talk.choose(choice, 2)) is None
    assert (choice.error, choice.picked) == (None, 2)
    daemon.done()


def test_a_choice_said_no_to_by_click_cancels_it_by_its_id() -> None:
    talk, daemon = loaded(
        ({"cmd": "inbox"}, CHOICE_HELD),
        (
            {"cmd": "cancel", "held": "orfeo:9", "click": True},
            {"ok": False, "error": "no such option"},
        ),
    )
    run(talk.heard(Event(CHOICE)))
    choice = talk.thread.choice()
    assert choice is not None
    assert run(talk.cancel(choice)) == "Orfeo no lo aceptó: no such option"
    daemon.done()


def test_the_chat_or_the_bar_on_screen_makes_the_app_a_feedback_ui() -> None:
    talk, _ = loaded()
    told: list[Talked] = []
    _ = talk.listen(told.append)
    talk.shown("chat", visible=True)
    talk.shown("bar", visible=True)
    assert talk.ui_wanted
    talk.shown("chat", visible=False)
    assert talk.ui_wanted
    talk.shown("bar", visible=False)
    assert not talk.ui_wanted
    assert told == [Talked.PRESENCE, Talked.PRESENCE]


def test_a_draft_is_taken_once() -> None:
    talk, _ = loaded()
    told: list[Talked] = []
    _ = talk.listen(told.append)
    talk.offer_draft("abre firefox")
    assert told == [Talked.DRAFT]
    assert talk.take_draft() == "abre firefox"
    assert talk.take_draft() is None


def test_how_far_an_attachment_goes_is_the_layer_s_provider_and_the_policy_s_cap() -> None:
    talk, _ = loaded()
    strings = talk.strings
    assert bound_text(talk.bound(Attach.SCREEN), strings) == (
        "Aún no se leyeron los ajustes: no se sabe a dónde irá."
    )
    talk.desk.snapshot = snapshot()
    selection = talk.bound(Attach.SELECTION)
    assert selection == Bound("agent", "qwen3", "ollama", "local", "local")
    assert bound_text(selection, strings) == (
        "Irá a «Responder y actuar»: qwen3 en ollama (local). Tu política permite hasta: local."
    )
    assert bound_text(talk.bound(Attach.SCREEN), strings) == (
        "«Pantalla» no tiene modelo en este perfil: Orfeo no podrá responder."
    )
    assert bound_text(Bound("agent", None, "x", "odd", "lan"), strings).startswith(
        "Irá a «Responder y actuar»: un modelo sin nombre en x (odd)."
    )


def test_who_answered_and_what_each_turn_reached() -> None:
    talk, _ = loaded()
    talk.desk.snapshot = snapshot()
    general = Said("ask_general", "q", "a", "es", trust="local")
    assert talk.answerer(general) == Reach("layer", "agent", "local", "qwen3")
    assert talk.answerer(Said("ask_general", "q", "a", "es", trust="cloud")) == Reach(
        "layer", "agent", "cloud", None
    )
    assert talk.answerer(Said("now_playing", "q", "a", "es")) is None
    assert talk.answerer(Said("session_open", "q", "a", "es")) == Reach("session", "session", None)
    said: list[dict[str, object]] = [
        {"event": "heard", "text": "busca el clima"},
        {"event": "thinking", "layer": "slot", "trust": "local"},
        {"event": "thinking", "layer": "search", "trust": "cloud"},
        {"event": "thinking", "layer": "session"},
        {
            "event": "answered",
            "intent": "ask_web",
            "answer": "Sol",
            "layer": "llm",
            "trust": "cloud",
        },
        {"event": "heard", "text": "abre firefox"},
        {"event": "ran", "intent": "app_open", "label": "Abrir Firefox"},
        {"event": "heard", "text": "mira y abre"},
        {"event": "step", "kind": "look", "target": "screen", "trust": "local"},
        {"event": "plan_done", "intent": "act", "layer": "llm"},
    ]
    for body in said:
        run(talk.heard(Event(body)))
    reached, stayed = talk.ledger()
    assert stayed == 1
    plan, web = reached
    assert web.turn.text == "busca el clima"
    assert web.reaches == (
        Reach("layer", "slot", "local", "gemma3"),
        Reach("search", "search", "cloud"),
        Reach("session", "session", None),
        Reach("layer", "agent", "cloud", None),
    )
    assert plan.reaches == (
        Reach("look", "screen", "local"),
        Reach("layer", "slot", "local", "gemma3"),
    )


def test_a_plugin_s_intent_reaches_the_plugin() -> None:
    talk, _ = loaded()
    found = plugins_of(
        {
            "ok": True,
            "plugins": [
                {"name": "weather", "reaches": "cloud", "intents": [{"id": "weather_rain"}]}
            ],
        }
    )
    assert not isinstance(found, Failure)
    talk.desk.plugins = found
    said = Said("weather_rain", "q", "Llueve", "es", trust="cloud")
    assert talk.answerer(said) == Reach("plugin", "weather", "cloud")
    run(talk.heard(Event({"event": "heard", "text": "va a llover"})))
    run(talk.heard(Event({"event": "answered", "intent": "weather_rain", "answer": "Sí"})))
    (only,), _ = talk.ledger()
    assert only.reaches == (Reach("plugin", "weather", "cloud"),)


def test_the_settings_unread_name_no_model_and_the_profile_in_force_is_used() -> None:
    talk, _ = loaded()
    assert talk.layer_model("agent") == (None, None, None)
    talk.desk.snapshot = snapshot()
    talk.desk.profiles = Profiles("gaming", ("default", "gaming"))
    assert talk.layer_model("agent") == ("cloud", "qwen3", "cloud")
    assert talk.layer_model("slot") == (None, None, None)
    assert phrases_of(Failure("x")).all() == []
    assert CONFIG_GET["ok"] is True


def test_the_history_is_read_again_for_the_bar_and_the_thread_kept() -> None:
    entry = {"at": AT.isoformat(), "text": "abre firefox", "outcome": "ran", "intent": "a"}
    talk, daemon = loaded(
        ({"cmd": "history", "limit": 200}, {"ok": True, "entries": [entry]}),
        ({"cmd": "history", "limit": 200}, Failure("down")),
    )
    run(talk.refresh_history())
    assert talk.history == [entry]
    assert talk.thread.turns == []
    run(talk.refresh_history())
    assert talk.history == [entry]
    daemon.done()
