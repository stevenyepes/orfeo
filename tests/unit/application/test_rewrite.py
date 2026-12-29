import pytest

from orfeo.application.ports import ChatModel, Failure, Json
from orfeo.application.rewrite import (
    EDIT_PROMPT,
    TEXT_SCHEMA,
    TIDY_PROMPT,
    TRANSLATE_PROMPT,
    TRANSLATION_SCHEMA,
    TextRewriter,
    answer_schema,
)
from tests.fakes import ScriptedChat, chain_of


def rewriter(chat: ChatModel | None) -> TextRewriter:
    chain = None if chat is None else chain_of(chat)
    return TextRewriter(lambda: chain)


def test_a_dictation_goes_to_the_model_to_be_tidied() -> None:
    chat = ScriptedChat({"text": "Hola Marta, mañana no puedo."})
    said = "Eh, hola Marta, este, mañana no puedo."
    assert rewriter(chat).tidy(said) == "Hola Marta, mañana no puedo."
    assert chat.calls == [(TIDY_PROMPT, said, TEXT_SCHEMA)]


def test_no_text_model_is_a_failure() -> None:
    assert rewriter(None).tidy("hola") == Failure(
        "no text model: [layers.text] is off or has no provider"
    )


def test_a_model_failure_is_passed_on() -> None:
    timeout = Failure("ollama: no answer from gemma4 within 6s")
    assert rewriter(ScriptedChat(timeout)).tidy("hola") == timeout


@pytest.mark.parametrize(
    ("answer", "failure"),
    [
        (["hola"], "the model's answer is not a JSON object"),
        ({"texto": "hola"}, "the model gave no text"),
        ({"text": 3}, "the model gave no text"),
        ({"text": " "}, "the model gave back no tidied dictation"),
        ({"text": "En Tokio son las nueve. " * 3}, "the model gave back no tidied dictation"),
    ],
)
def test_an_unusable_answer_is_a_failure_that_never_holds_the_text(
    answer: Json, failure: str
) -> None:
    result = rewriter(ScriptedChat(answer)).tidy("qué hora es en tokio")
    assert result == Failure(failure)
    assert "tokio" not in str(result).casefold()


def test_a_translation_names_the_language_in_the_prompt_and_beside_the_text() -> None:
    chat = ScriptedChat({"translation": "Hi, how are you?"})
    assert rewriter(chat).translate("hola qué tal", "en") == "Hi, how are you?"
    assert chat.calls == [
        (
            TRANSLATE_PROMPT.format(language="English"),
            "Text to translate into English:\nhola qué tal",
            TRANSLATION_SCHEMA,
        )
    ]


def test_an_unknown_language_never_reaches_the_model() -> None:
    assert rewriter(ScriptedChat()).translate("hola", "xx") == Failure(
        "no language 'xx' to translate into"
    )


@pytest.mark.parametrize(
    ("answer", "failure"),
    [
        ({"text": "Hi"}, "the model gave no translation"),
        ({"translation": ""}, "the model gave back no translation"),
        ({"translation": "Tokyo time is nine. " * 9}, "the model gave back no translation"),
    ],
)
def test_an_unusable_translation_is_a_failure_that_never_holds_the_text(
    answer: Json, failure: str
) -> None:
    result = rewriter(ScriptedChat(answer)).translate("qué hora es en tokio", "en")
    assert result == Failure(failure)
    assert "tokio" not in str(result).casefold()


def test_an_edit_names_the_instruction_in_the_prompt_and_beside_the_text() -> None:
    # The text is marked off, so a long instruction is not taken for it (D-125).
    chat = ScriptedChat({"rewritten": "Mañana no podré asistir.\nUn saludo."})
    result = rewriter(chat).edit("mañana no puedo\nsaludos", "hazlo más formal")
    assert result == "Mañana no podré asistir.\nUn saludo."
    assert chat.calls == [
        (
            EDIT_PROMPT.format(instruction="hazlo más formal"),
            "Instruction: hazlo más formal\n\nText to rewrite:\n<<<\nmañana no puedo\nsaludos\n>>>",
            answer_schema("rewritten"),
        )
    ]


@pytest.mark.parametrize(
    ("answer", "failure"),
    [
        ({"text": "Hola."}, "the model gave no rewritten"),
        ({"rewritten": " \n"}, "the model gave back no rewrite"),
        ({"rewritten": "En Tokio son las nueve. " * 20}, "the model gave back no rewrite"),
    ],
)
def test_an_unusable_rewrite_is_a_failure_that_never_holds_the_text(
    answer: Json, failure: str
) -> None:
    result = rewriter(ScriptedChat(answer)).edit("qué hora es en tokio", "hazlo más formal")
    assert result == Failure(failure)
    assert "tokio" not in str(result).casefold()
