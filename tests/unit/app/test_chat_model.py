"""The chat's thread from the daemon's events (D-215): a turn per utterance, voice and
typed alike, its cards from the events that follow, a click's confirmation on the turn
that asked, and today's history before it, its answers never stored."""

from collections.abc import Mapping
from datetime import UTC, datetime

from orfeo.entrypoints.app.chat_model import (
    Asked,
    Choice,
    Done,
    Listing,
    Note,
    NoteKind,
    Plan,
    Question,
    Said,
    Thought,
    Thread,
    Via,
)
from orfeo.entrypoints.app.strings import Lang, Strings

AT = datetime(2026, 12, 14, 9, 30, tzinfo=UTC)


def events(thread: Thread, *bodies: Mapping[str, object], now: float = 100.0) -> None:
    for body in bodies:
        _ = thread.event(dict(body), AT, now)


def test_a_voice_turn_is_heard_then_closed_by_its_outcome() -> None:
    thread = Thread()
    events(
        thread,
        {"event": "heard", "text": "abre firefox"},
        {"event": "ran", "intent": "app_open", "label": "Firefox abierto", "undo": True},
    )
    (turn,) = thread.turns
    assert (turn.text, turn.via, turn.closed) == ("abre firefox", Via.VOICE, True)
    assert turn.cards == [Done("ran", "Firefox abierto", None, undo=True)]
    assert turn.intents == ["app_open"]


def test_a_typed_line_shows_at_once_and_its_heard_takes_it() -> None:
    thread = Thread()
    sent = thread.expect("qué hora es", AT)
    assert sent.awaiting
    events(
        thread,
        {"event": "heard", "text": "qué  hora es", "typed": True},
        {
            "event": "answered",
            "intent": "ask_general",
            "question": "qué hora es",
            "answer": "Las 9:30.",
            "lang": "es",
            "trust": "local",
            "typed": True,
        },
    )
    assert thread.turns == [sent]
    assert not sent.awaiting
    assert sent.via is Via.TYPED
    assert sent.cards == [Said("ask_general", "qué hora es", "Las 9:30.", "es", trust="local")]


def test_a_button_s_phrase_is_marked_as_the_button_s() -> None:
    thread = Thread()
    thread.expect_button("deshaz")
    events(thread, {"event": "heard", "text": "deshaz"}, {"event": "heard", "text": "deshaz"})
    assert [turn.via for turn in thread.turns] == [Via.BUTTON, Via.VOICE]


def test_undo_takes_the_undo_off_every_earlier_card() -> None:
    thread = Thread()
    events(
        thread,
        {"event": "heard", "text": "abre firefox"},
        {"event": "ran", "intent": "app_open", "label": "Firefox abierto", "undo": True},
        {"event": "heard", "text": "deshaz"},
        {"event": "undone", "intent": "app_open", "say": "Cerrado", "lang": "es"},
    )
    first, second = thread.turns
    assert first.cards == [Done("ran", "Firefox abierto", None, undo=False)]
    assert second.cards == [Done("undone", "Cerrado", "es")]


def test_a_red_question_is_held_then_confirmed_by_click_on_its_own_turn() -> None:
    thread = Thread()
    events(
        thread,
        {"event": "heard", "text": "reinicia el equipo"},
        {
            "event": "pending",
            "intent": "reboot",
            "label": "Reiniciar",
            "detail": "systemctl reboot",
            "detail_is_argv": True,
            "argv": ["systemctl", "reboot"],
            "seconds_left": 5.0,
            "lang": "es",
        },
    )
    question = thread.question()
    assert question is not None
    assert question == Question(
        "reboot", "Reiniciar", None, ("systemctl", "reboot"), None, "es", 105.0, shown=100.0
    )
    assert question.seconds_left(102.4) == 3
    events(thread, {"event": "confirmed", "intent": "reboot", "label": "Reiniciando"})
    (turn,) = thread.turns
    assert question.state is Asked.CONFIRMED
    assert turn.cards[-1] == Done("confirmed", "Reiniciando", None)
    assert thread.question() is None


def test_a_question_said_no_to_or_left_to_run_out_says_so() -> None:
    thread = Thread()
    pending: dict[str, object] = {"event": "pending", "intent": "logout", "seconds_left": 5}
    events(
        thread,
        {"event": "heard", "text": "cierra la sesión"},
        pending,
        {"event": "heard", "text": "no"},
        {"event": "cancelled", "intent": "logout"},
    )
    first, said_no = thread.turns
    assert first.question() is not None
    assert first.question().state is Asked.CANCELLED  # pyright: ignore[reportOptionalMemberAccess]
    assert said_no.cards == [Note(NoteKind.CANCELLED)]
    events(thread, {"event": "heard", "text": "cierra la sesión"}, pending, {"event": "expired"})
    assert thread.turns[-1].cards[-1] == Note(NoteKind.EXPIRED)
    assert not thread.event({"event": "expired"}, AT, 0.0)


CHOICE: dict[str, object] = {
    "event": "choice",
    "intent": "app_open",
    "options": ["abrir Firefox", "abrir Files"],
    "lang": "es",
}


def test_a_choice_is_a_card_of_options_settled_by_a_click_s_number() -> None:
    thread = Thread()
    events(thread, {"event": "heard", "text": "abre fire"}, CHOICE)
    choice = thread.choice()
    assert choice is not None
    assert choice == Choice(("abrir Firefox", "abrir Files"), "es", 100.0)
    assert thread.asking() is choice
    assert round(choice.wake(100.2), 3) == 0.3
    assert choice.wake(100.5) == 0.0
    events(
        thread,
        {"event": "heard", "text": "2", "click": True},
        {"event": "ran", "intent": "app_open", "label": "Files abierto"},
    )
    first, clicked = thread.turns
    assert clicked.via is Via.CLICK
    assert choice.state is Asked.ANSWERED
    assert thread.choice() is None
    choice.picked = 2
    assert choice.outcome(Strings(Lang.ES)) == "Elegiste la 2: abrir Files"
    assert first.cards == [choice]


def test_a_choice_cancelled_by_click_stays_on_its_turn_and_one_that_runs_out_says_so() -> None:
    thread = Thread()
    events(thread, {"event": "heard", "text": "abre fire"}, CHOICE, {"event": "cancelled"})
    (turn,) = thread.turns
    choice = turn.choice()
    assert choice is not None
    assert choice.state is Asked.CANCELLED
    assert turn.cards == [choice]
    assert choice.outcome(Strings(Lang.EN)) == "Cancelled"
    events(thread, {"event": "heard", "text": "abre fire"}, CHOICE, {"event": "expired"})
    expired = thread.turns[-1]
    assert expired.choice().state is Asked.EXPIRED  # pyright: ignore[reportOptionalMemberAccess]
    assert expired.cards[-1] == Note(NoteKind.EXPIRED)
    events(thread, {"event": "heard", "text": "abre fire"}, CHOICE)
    events(thread, {"event": "heard", "text": "qué hora es"}, {"event": "handled", "say": "Las 9"})
    dropped = thread.turns[-2].choice()
    assert dropped is not None
    assert dropped.state is Asked.ANSWERED
    assert dropped.outcome(Strings(Lang.ES)) == "Ya no espera."


def test_an_answer_with_a_listing_gets_its_numbered_card_and_a_relisting_replaces_it() -> None:
    listing: dict[str, object] = {
        "id": 3,
        "intent": "todo_list",
        "lang": "es",
        "count": 1,
        "panel": "muéstralos todos",
        "sections": [{"key": "today", "label": "Hoy"}, {"key": 1}],
        "items": [
            {
                "n": 1,
                "label": "Renovar el pasaporte",
                "pick": "la uno",
                "due": "17:00",
                "section": "today",
                "actions": [{"label": "Hecho", "take": "la uno hecha", "suggested": True}],
            },
            {"n": "x"},
        ],
    }
    thread = Thread()
    events(
        thread,
        {"event": "heard", "text": "qué tengo pendiente"},
        {"event": "answered", "intent": "todo_list", "answer": "Tienes 1.", "listing": listing},
    )
    said, card = thread.turns[0].cards
    assert isinstance(said, Said)
    assert isinstance(card, Listing)
    assert (card.id, card.sections, card.items[0].pick) == (3, {"today": "Hoy"}, "la uno")
    assert card.items[0].actions[0].take == "la uno hecha"
    assert thread.event({"event": "listing", "listing": {**listing, "id": 4}}, AT, 0.0)
    replaced = thread.turns[0].cards[1]
    assert isinstance(replaced, Listing)
    assert replaced.id == 4
    assert not thread.event({"event": "listing", "listing": {"id": "x"}}, AT, 0.0)
    assert not Thread().event({"event": "listing", "listing": listing}, AT, 0.0)


def test_what_a_turn_reached_is_kept_never_its_words() -> None:
    thread = Thread()
    events(
        thread,
        {"event": "thinking", "layer": "text", "trust": "local"},
        {"event": "typed", "outcome": "typed", "text": "querido diario"},
        {"event": "heard", "text": "busca en internet el clima"},
        {"event": "thinking", "layer": "search", "trust": "cloud"},
        {"event": "thinking", "layer": "search", "trust": "cloud"},
        {
            "event": "answered",
            "intent": "ask_web",
            "answer": "Soleado.",
            "layer": "llm",
            "trust": "cloud",
            "sources": [{"url": "https://a.example", "title": "A"}, {"url": ""}],
        },
    )
    dictation, web = thread.turns
    assert dictation.via is Via.SYSTEM
    assert dictation.cards == [Note(NoteKind.DICTATION, "typed")]
    assert dictation.thoughts == [Thought("text", "local")]
    assert web.thoughts == [Thought("search", "cloud")]
    assert web.routed
    assert web.trust == "cloud"
    said = web.cards[0]
    assert isinstance(said, Said)
    assert [s.url for s in said.sources] == ["https://a.example"]


def test_a_plan_s_steps_and_looks_are_one_card() -> None:
    thread = Thread()
    events(
        thread,
        {"event": "heard", "text": "mira la pantalla y abre el enlace"},
        {"event": "planning", "intent": "act"},
        {"event": "step", "kind": "look", "index": 0, "target": "screen", "trust": "local"},
        {"event": "step", "kind": "action", "index": 1, "intent": "open_link", "label": "Abrir"},
        {"event": "plan_done", "intent": "act", "reason": "done"},
    )
    (turn,) = thread.turns
    (plan,) = turn.cards
    assert isinstance(plan, Plan)
    assert [(s.kind, s.label, s.target) for s in plan.steps] == [
        ("look", None, "screen"),
        ("action", "Abrir", None),
    ]
    assert Thought("look:screen", "local") in turn.thoughts
    assert turn.closed
    assert not Thread().event({"event": "step"}, AT, 0.0)


def test_a_plan_that_could_not_keeps_why_on_its_card() -> None:
    """D-246: its card is titled by how it ended."""
    thread = Thread()
    events(
        thread,
        {"event": "heard", "text": "dale play a Naruto"},
        {"event": "planning", "intent": "act"},
        {"event": "step", "kind": "look", "target": "controls", "outcome": "looked"},
        {"event": "plan_done", "intent": "act", "reason": "cannot", "say": "Falta pulsarlo."},
    )
    (plan,) = thread.turns[0].cards
    assert isinstance(plan, Plan)
    assert (plan.reason, plan.say) == ("cannot", "Falta pulsarlo.")
    assert Thought("look:controls", None) in thread.turns[0].thoughts


def test_events_with_no_utterance_get_a_turn_of_their_own() -> None:
    thread = Thread()
    events(
        thread,
        {"event": "timer_fired", "title": "Té", "text": "5 minutos"},
        {"event": "failed", "intent": "x", "say": "No hay nada que deshacer."},
        {"event": "listening"},
    )
    timer, failed = thread.turns
    assert timer.cards == [Note(NoteKind.TIMER, "Té · 5 minutos")]
    assert failed.cards == [Note(NoteKind.FAILED, "No hay nada que deshacer.")]
    assert len(thread.turns) == 2


def test_other_outcomes_become_notes() -> None:
    thread = Thread()
    outcomes: list[dict[str, object]] = [
        {"event": "no_match", "text": "blablá"},
        {"event": "refused", "intent": "x"},
        {"event": "turned", "intent": "session_said"},
        {"event": "handled", "intent": "help", "say": "Mira la chuleta"},
    ]
    for body in outcomes:
        events(thread, {"event": "heard", "text": "algo"}, body)
    assert [turn.cards[0] for turn in thread.turns] == [
        Note(NoteKind.NO_MATCH, "blablá"),
        Note(NoteKind.REFUSED),
        Note(NoteKind.TURNED),
        Done("handled", "Mira la chuleta", None),
    ]


def test_a_line_the_daemon_did_not_take_says_why() -> None:
    thread = Thread()
    sent = thread.expect("hola", AT)
    thread.unsent(sent, "the daemon is not running")
    assert sent.closed
    assert sent.cards == [Note(NoteKind.UNSENT, "the daemon is not running")]


def test_without_events_the_response_fills_the_turn() -> None:
    thread = Thread()
    sent = thread.expect("pon un temporizador de 5 minutos", AT)
    thread.answered(sent, {"ok": True, "outcome": "handled", "intent": "timer_set"}, AT, 0.0)
    thread.answered(sent, {"ok": True, "outcome": "handled"}, AT, 0.0)
    assert sent.cards == [Done("handled", None, None)]


def test_events_that_come_after_the_response_filled_the_turn_take_it_again() -> None:
    """A line typed as the app opens: answered from its response before the stream is
    known up, its events then arrive all the same, and fill that one turn."""
    thread = Thread()
    sent = thread.expect("nota de prueba", AT)
    thread.answered(sent, {"ok": True, "outcome": "ran", "intent": "demo_note"}, AT, 0.0)
    events(
        thread,
        {"event": "heard", "text": "nota de prueba", "typed": True},
        {"event": "ran", "intent": "demo_note", "label": "Nota", "lang": "es", "undo": True},
    )
    assert thread.turns == [sent]
    assert sent.cards == [Done("ran", "Nota", "es", undo=True)]
    events(thread, {"event": "heard", "text": "nota de prueba", "typed": True})
    assert len(thread.turns) == 2


def test_the_history_seeded_after_a_line_was_typed_does_not_show_it_twice() -> None:
    thread = Thread()
    sent = thread.expect("nota de prueba", AT)
    typed = {"at": AT.isoformat(), "text": "nota de prueba", "outcome": "ran", "via": "typed"}
    said = {**typed, "via": None}
    thread.seed([typed, said, typed], AT.date())
    assert [(turn.text, turn.via) for turn in thread.turns] == [
        ("nota de prueba", Via.TYPED),
        ("nota de prueba", Via.VOICE),
        ("nota de prueba", Via.TYPED),
    ]
    assert thread.turns[-1] is sent


def test_today_s_history_seeds_the_thread_oldest_first_and_keeps_no_answer() -> None:
    entries: list[object] = [
        {
            "at": "2026-12-14T12:10:00+00:00",
            "text": "qué es un quásar",
            "outcome": "ran",
            "intent": "ask_general",
            "meta": "ask_general",
            "via": "typed",
        },
        {
            "at": "2026-12-14T12:05:00+00:00",
            "text": "confirmo",
            "outcome": "ran",
            "intent": "confirm",
            "via": "click",
            "layer": "template",
        },
        {
            "at": "2026-12-14T12:04:00+00:00",
            "text": "reinicia",
            "outcome": "pending",
            "intent": "reboot",
            "label": "Reiniciar",
        },
        {
            "at": "2026-12-14T12:03:00+00:00",
            "text": "abre firefox",
            "outcome": "ran",
            "intent": "app_open",
            "label": "Abrir Firefox",
            "layer": "llm",
        },
        {"at": "2026-12-14T12:02:00+00:00", "text": "blabla", "outcome": "no_match"},
        {"at": "2026-12-14T12:01:00+00:00", "text": "x", "outcome": "failed", "intent": "a"},
        {"at": "2026-12-14T12:00:30+00:00", "text": "y", "outcome": "refused", "intent": "a"},
        {"at": "2026-12-14T12:00:10+00:00", "text": "z", "outcome": "other", "intent": "a"},
        {"at": "2026-12-13T12:00:00+00:00", "text": "ayer", "outcome": "ran", "intent": "a"},
        {"at": "not a time", "text": "?", "outcome": "ran"},
        {"text": "no time"},
    ]
    thread = Thread()
    events(thread, {"event": "heard", "text": "ahora"})
    thread.seed(entries, datetime.fromisoformat("2026-12-14T12:05:00+00:00").astimezone().date())
    texts = [turn.text for turn in thread.turns]
    assert texts[-1] == "ahora"
    assert texts[:-1] == [
        "z",
        "y",
        "x",
        "blabla",
        "abre firefox",
        "reinicia",
        "confirmo",
        "qué es un quásar",
    ]
    cards = [turn.cards for turn in thread.turns[:-1]]
    assert cards == [
        [],
        [Note(NoteKind.REFUSED)],
        [Note(NoteKind.FAILED)],
        [Note(NoteKind.NO_MATCH, "blabla")],
        [Done("ran", "Abrir Firefox", None)],
        [Note(NoteKind.PENDING, "Reiniciar")],
        [Done("ran", None, None)],
        [Note(NoteKind.UNSTORED)],
    ]
    assert [turn.via for turn in thread.turns[-3:-1]] == [Via.CLICK, Via.TYPED]
    assert thread.turns[4].routed


def test_with_nothing_said_an_outcome_answers_the_question_on_its_own_turn() -> None:
    thread = Thread()
    pending: dict[str, object] = {"event": "pending", "intent": "red_test", "seconds_left": 5}
    events(thread, {"event": "heard", "text": "prueba roja"}, pending)
    events(thread, {"event": "failed", "intent": "red_test", "say": "No se pudo hacer."})
    (turn,) = thread.turns
    question = turn.question()
    assert question is not None
    assert question.state is Asked.CONFIRMED
    assert turn.cards[-1] == Note(NoteKind.FAILED, "No se pudo hacer.")
    events(thread, {"event": "heard", "text": "prueba roja"}, pending, {"event": "cancelled"})
    second = thread.turns[-1]
    assert second.cards[-1] == second.question()
    assert len(thread.turns) == 2
