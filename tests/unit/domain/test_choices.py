"""Which kept choices "olvida mi perfil de Netflix" names (D-249), and what is said."""

import pytest

from orfeo.domain.choices import choices_named, forgotten_text
from orfeo.domain.language import Language
from orfeo.domain.pressing import ChoiceKind, KeptChoice


def on(host: str, kind: ChoiceKind = ChoiceKind.PROFILE) -> KeptChoice:
    return KeptChoice(host, kind, "Marta")


@pytest.mark.parametrize(
    ("site", "host"),
    [
        ("Netflix", "netflix.com"),
        ("netflix", "www.netflix.com"),
        ("Google", "accounts.google.com"),
        ("amazon", "amazon.com.co"),
        ("Disney Plus", "disneyplus.com"),
        ("Mercado Libre", "mercado-libre.com"),
        ("Pokémon", "pokemon.com"),
        ("netflix.com", "netflix.com"),
        ("Netflix.com", "www.netflix.com"),
        ("www.netflix.com", "netflix.com"),
        ("https://netflix.com/browse", "netflix.com"),
        ("google.com", "accounts.google.com"),
        ("localhost", "localhost"),
    ],
)
def test_a_site_is_named_by_a_whole_label_or_its_host(site: str, host: str) -> None:
    assert choices_named(site, ChoiceKind.PROFILE, [on(host)]) == (on(host),)


@pytest.mark.parametrize(
    ("site", "host"),
    [
        ("flix", "netflix.com"),
        ("net", "netflix.com"),
        ("netflix", "notnetflix.com"),
        ("com", "netflix.com"),
        ("flix.com", "netflix.com"),
        ("accounts.google.com", "google.com"),
        ("netflix.com", "netflix.com.evil.org"),
        ("¿?", "netflix.com"),
    ],
)
def test_a_part_of_a_label_or_another_host_names_nothing(site: str, host: str) -> None:
    assert choices_named(site, ChoiceKind.PROFILE, [on(host)]) == ()


def test_only_the_kind_said_is_named_on_every_host_of_the_site() -> None:
    account, address = ChoiceKind.ACCOUNT, ChoiceKind.ADDRESS
    kept = [
        on("amazon.com", account),
        on("amazon.com", address),
        on("amazon.es", account),
        on("google.com", account),
    ]
    assert choices_named("Amazon", account, kept) == (kept[0], kept[2])


@pytest.mark.parametrize(
    ("kind", "count", "language", "text"),
    [
        ("profile", 0, "es", "No tengo guardado ningún perfil de Netflix."),
        ("address", 0, "en", "I have no address kept for Netflix."),
        ("account", 1, "es", "Olvidé tu cuenta de Netflix; la próxima vez te pregunto."),
        ("profile", 1, "en", "Forgot your Netflix profile; I'll ask next time."),
        ("address", 2, "es", "Olvidé 2 direcciones de Netflix; la próxima vez te pregunto."),
        ("account", 2, "en", "Forgot 2 Netflix accounts; I'll ask next time."),
    ],
)
def test_what_was_forgotten_is_said(kind: str, count: int, language: str, text: str) -> None:
    assert forgotten_text("Netflix", ChoiceKind(kind), count, Language(language)) == text
