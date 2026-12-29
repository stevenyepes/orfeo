from orfeo.application.choices import ForgetChoice
from orfeo.application.ports import Failure, Reply
from orfeo.domain.agent import FORGET_HANDLER
from orfeo.domain.catalog import Match
from orfeo.domain.intent import Handler
from orfeo.domain.pressing import ChoiceKind, KeptChoice
from tests.factories import make_intent
from tests.fakes import ScriptedMemory

FORGET = make_intent("choice_forget", action=Handler(FORGET_HANDLER), slots={}, templates={})
NETFLIX = KeptChoice("netflix.com", ChoiceKind.PROFILE, "Marta")
AMAZON = KeptChoice("amazon.com", ChoiceKind.ADDRESS, "Casa")
AMAZON_ES = KeptChoice("amazon.es", ChoiceKind.ADDRESS, "Oficina")
KEPT = (NETFLIX, AMAZON, AMAZON_ES)


def said(kind: str, site: str, language: str = "es") -> Match:
    return Match(FORGET, {"kind": kind, "site": site}, language)


def test_the_choice_named_is_forgotten_and_the_others_kept() -> None:
    memory = ScriptedMemory(choices=KEPT)
    reply = ForgetChoice(memory).resolve(said("profile", "Netflix"))
    assert reply == Reply("Olvidé tu perfil de Netflix; la próxima vez te pregunto.")
    assert memory.choices() == (AMAZON, AMAZON_ES)


def test_a_site_with_several_hosts_is_forgotten_on_all_of_them() -> None:
    memory = ScriptedMemory(choices=KEPT)
    reply = ForgetChoice(memory).resolve(said("address", "Amazon", "en"))
    assert reply == Reply("Forgot 2 Amazon addresses; I'll ask next time.")
    assert memory.choices() == (NETFLIX,)


def test_nothing_kept_is_an_answer_not_a_failure() -> None:
    memory = ScriptedMemory(choices=KEPT)
    reply = ForgetChoice(memory).resolve(said("account", "Netflix"))
    assert reply == Reply("No tengo guardada ninguna cuenta de Netflix.")
    assert memory.choices() == KEPT


def test_a_store_that_fails_is_never_told_as_forgotten() -> None:
    failure = Failure("cannot open it")
    for method in ("choices", "forget"):
        memory = ScriptedMemory(choices=KEPT, failing={method: failure})
        assert ForgetChoice(memory).resolve(said("profile", "Netflix")) == failure


def test_without_a_store_it_fails_in_the_language_said() -> None:
    spanish = ForgetChoice(None).resolve(said("profile", "Netflix"))
    english = ForgetChoice(None).resolve(said("profile", "Netflix", "en"))
    assert isinstance(spanish, Failure)
    assert isinstance(english, Failure)
    assert "no tengo acceso" in str(spanish)
    assert "out of reach" in str(english)
