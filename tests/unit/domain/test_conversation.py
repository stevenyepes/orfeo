from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from orfeo.domain.conversation import (
    APPROVE_WINDOW,
    PETS,
    Address,
    AgentQuestion,
    Approving,
    Conversation,
    ConversationError,
    Kept,
    ToolRequest,
    addressed,
    find,
    named,
    pet,
    question_aloud,
    question_shown,
)
from orfeo.domain.language import Language

AT = datetime(2026, 11, 24, 15, 0, tzinfo=UTC)


def kept(title: str, used_minutes: int = 0, cid: str | None = None) -> Kept:
    conversation = Conversation(cid or f"id-{title}", title, "/home/u")
    return Kept(conversation, AT, AT + timedelta(minutes=used_minutes))


def test_a_conversation_reports_every_problem() -> None:
    with pytest.raises(ConversationError) as raised:
        Conversation("", "  ", "home/u")
    message = str(raised.value)
    assert "needs an id" in message
    assert "needs a title" in message
    assert "'home/u' is not absolute" in message


def test_a_sound_conversation_is_accepted() -> None:
    assert Conversation("a1", "logs", "/home/u").title == "logs"


@pytest.mark.parametrize(
    ("created", "used", "named"),
    [
        (AT.replace(tzinfo=None), AT, "created"),
        (AT, AT.replace(tzinfo=None), "used"),
        (AT.replace(tzinfo=None), AT.replace(tzinfo=None), "created and used"),
    ],
)
def test_kept_times_must_carry_a_zone(created: datetime, used: datetime, named: str) -> None:
    with pytest.raises(ConversationError, match=f"^{named} must carry a time zone$"):
        Kept(Conversation("a1", "logs", "/home/u"), created, used)


def test_a_title_whose_words_were_all_said_is_found() -> None:
    logs, build = kept("los logs"), kept("the build")
    assert find([build, logs], "retoma la sesión de los logs") == logs


def test_of_two_titles_said_the_most_recently_used_wins() -> None:
    old, new = kept("logs", 1, "old"), kept("logs", 5, "new")
    assert find([old, new], "los logs") == new
    assert find([new, old], "los logs") == new


def test_a_whole_title_beats_a_newer_shared_word() -> None:
    whole = kept("logs nginx", 1)
    partial = kept("logs del kernel", 9)
    assert find([partial, whole], "logs de nginx") == whole


def test_without_a_whole_title_a_long_shared_word_finds_the_newest() -> None:
    old, new = kept("logs del kernel", 1, "old"), kept("logs de nginx", 3, "new")
    assert find([old, new], "los logs") == new


@pytest.mark.parametrize("said", ["la de ayer", "los de antes", "sí"])
def test_a_short_shared_word_alone_finds_nothing(said: str) -> None:
    assert find([kept("logs de la red"), kept("los sí")], said) is None


@pytest.mark.parametrize("said", ["", "   ", "¿?"])
def test_nothing_said_finds_nothing(said: str) -> None:
    assert find([kept("logs")], said) is None


def test_a_title_is_compared_without_case_or_accents() -> None:
    one = kept("Sesión Pública")
    assert find([one], "retoma la sesion publica") == one


def test_an_approval_expires_at_its_deadline() -> None:
    approving = Approving(
        ToolRequest("Bash", "touch x"),
        "call-1",
        Conversation("a1", "logs", "/home/u"),
        AT + APPROVE_WINDOW,
    )
    assert not approving.expired(AT)
    assert approving.left(AT) == APPROVE_WINDOW
    assert approving.expired(AT + APPROVE_WINDOW)
    assert approving.left(AT + APPROVE_WINDOW + timedelta(seconds=3)) == timedelta(0)


# --- the agent's questions (D-168) -----------------------------------------------------


@pytest.mark.parametrize(
    ("text", "options", "problem"),
    [
        (" ", ("a", "b"), "a question needs its text"),
        ("Which?", (), "a question offers 1 to 4 options"),
        ("Which?", ("a", "b", "c", "d", "e"), "a question offers 1 to 4 options"),
        ("Which?", ("a", " "), "an option needs a label"),
    ],
)
def test_a_question_needs_text_and_one_to_four_labelled_options(
    text: str, options: tuple[str, ...], problem: str
) -> None:
    with pytest.raises(ConversationError, match=problem):
        _ = AgentQuestion(text, options)


def test_a_question_is_said_with_each_option_after_its_number() -> None:
    question = AgentQuestion("¿Cómo lo cambio?", ("Reiniciar, retomar", "Teclas"))
    assert question_aloud(question, Language.ES) == (
        "Claude pregunta: ¿Cómo lo cambio? Uno: Reiniciar, retomar. Dos: Teclas."
        + " Di el número de la opción."
    )
    assert question_aloud(AgentQuestion("Which one", ("A.", "B")), Language.EN) == (
        "Claude asks: Which one. One: A. Two: B. Say the option's number."
    )
    assert question_shown(question) == "¿Cómo lo cambio?\n1. Reiniciar, retomar\n2. Teclas"


def test_the_question_asked_is_the_first_without_an_answer() -> None:
    first, second = AgentQuestion("A?", ("x", "y")), AgentQuestion("B?", ("z",))
    request = ToolRequest("AskUserQuestion", "", (first, second))
    held = Approving(request, "c", Conversation("id", "t", "/home/u"), AT + APPROVE_WINDOW)
    assert held.asking == first
    assert replace(held, answers=("x",)).asking == second
    assert replace(held, answers=("x", "z")).asking is None
    assert replace(held, request=ToolRequest("Bash", "ls")).asking is None


def test_a_projects_pet_is_the_same_on_every_run() -> None:
    """D-169: picked by FNV-1a of the name, never the salted `hash`."""
    assert (pet("demeteo"), pet("orfeo"), pet("los logs")) == ("🐢", "🐙", "🐌")
    assert all(pet(name) in PETS for name in ("a", "", "proyecto ñandú"))
    assert len(set(PETS)) == len(PETS)


def test_a_session_is_named_by_its_project_else_its_title() -> None:
    assert Conversation("i", "los tests", "/p", project="demeteo").name == "demeteo"
    assert Conversation("i", "los logs", "/p").name == "los logs"


def test_a_project_needs_a_name() -> None:
    with pytest.raises(ConversationError, match="a project needs a name"):
        Conversation("i", "t", "/p", project=" ")


def test_a_call_held_behind_another_has_no_deadline_and_never_expires() -> None:
    waiting = Approving(ToolRequest("Bash", "ls"), "c", Conversation("i", "t", "/p"), None)
    assert not waiting.expired(AT + timedelta(days=1))
    assert waiting.left(AT) == timedelta(0)


PHRASES = {"demeteo": "demeteo", "dimitrio": "demeteo", "proyecto orfeo": "orfeo", "orfeo": "orfeo"}


@pytest.mark.parametrize(
    ("text", "address"),
    [
        ("Demeteo, corre los tests.", Address("demeteo", "corre los tests")),
        ("dimitrio corre los tests", Address("demeteo", "corre los tests")),
        ("Demeteo.", Address("demeteo", "")),
        ("Proyecto Orfeo: revisa el daemon", Address("orfeo", "revisa el daemon")),
        ("Orfeo, revisa el daemon", None),
        ("orfeo", None),
        ("corre los tests de demeteo", None),
        ("demeteos corre", None),
    ],
)
def test_a_turn_is_addressed_by_a_projects_name_at_its_start(
    text: str, address: Address | None
) -> None:
    assert addressed(text, PHRASES) == address


def test_the_longest_phrase_names_the_project() -> None:
    phrases = {"demeteo": "demeteo", "demeteo web": "web"}
    assert addressed("demeteo web despliega", phrases) == Address("web", "despliega")


DEMETEO = Conversation("d1", "demeteo", "/home/u/demeteo", project="demeteo")
LOGS = Conversation("l1", "los logs", "/home/u")


@pytest.mark.parametrize(
    ("said", "found"),
    [
        ("demeteo", DEMETEO),
        ("Dimitrio", DEMETEO),
        ("los logs", LOGS),
        ("de los logs del sistema", LOGS),
        ("los", None),
        ("orfeo", None),
    ],
)
def test_a_running_conversation_is_named_by_project_or_title(
    said: str, found: Conversation | None
) -> None:
    assert named(said, [LOGS, DEMETEO], PHRASES) == found
