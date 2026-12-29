"""Which of the user's kept choices (D-249) a request to forget one names, and what is
said of it. Pure: a host reaches no text here, only the site as the user said it."""

from collections.abc import Iterable

from orfeo.domain.language import Language
from orfeo.domain.page import host_of
from orfeo.domain.pressing import ChoiceKind, KeptChoice
from orfeo.domain.transcript import folded
from orfeo.domain.web import link_url

_ONE = {
    Language.ES: {
        ChoiceKind.PROFILE: "tu perfil",
        ChoiceKind.ACCOUNT: "tu cuenta",
        ChoiceKind.ADDRESS: "tu dirección",
    },
    Language.EN: {
        ChoiceKind.PROFILE: "profile",
        ChoiceKind.ACCOUNT: "account",
        ChoiceKind.ADDRESS: "address",
    },
}
_MANY = {
    Language.ES: {
        ChoiceKind.PROFILE: "perfiles",
        ChoiceKind.ACCOUNT: "cuentas",
        ChoiceKind.ADDRESS: "direcciones",
    },
    Language.EN: {
        ChoiceKind.PROFILE: "profiles",
        ChoiceKind.ACCOUNT: "accounts",
        ChoiceKind.ADDRESS: "addresses",
    },
}
_NONE = {
    Language.ES: {
        ChoiceKind.PROFILE: "No tengo guardado ningún perfil",
        ChoiceKind.ACCOUNT: "No tengo guardada ninguna cuenta",
        ChoiceKind.ADDRESS: "No tengo guardada ninguna dirección",
    },
    Language.EN: {
        ChoiceKind.PROFILE: "I have no profile kept",
        ChoiceKind.ACCOUNT: "I have no account kept",
        ChoiceKind.ADDRESS: "I have no address kept",
    },
}


def choices_named(
    site: str, kind: ChoiceKind, kept: Iterable[KeptChoice]
) -> tuple[KeptChoice, ...]:
    """The choices of `kind` on the site the user said: a host ("netflix.com"), which
    takes those under it too, or a name, which one whole label of the host must be,
    compared as letters and digits ("Mercado Libre" is mercado-libre.com). Never a part
    of a label, and never the top-level domain."""
    host = host_of(link_url(site))
    name = _letters(site)
    return tuple(
        choice
        for choice in kept
        if choice.kind is kind and (_under(choice.host, host) if host else _has(choice.host, name))
    )


def forgotten_text(site: str, kind: ChoiceKind, count: int, language: Language) -> str:
    """What is said once `count` choices of `kind` on `site` were forgotten."""
    one, many, none = _ONE[language][kind], _MANY[language][kind], _NONE[language][kind]
    match language:
        case Language.ES:
            if count == 0:
                return f"{none} de {site}."
            what = one if count == 1 else f"{count} {many}"
            return f"Olvidé {what} de {site}; la próxima vez te pregunto."
        case Language.EN:
            if count == 0:
                return f"{none} for {site}."
            what = f"your {site} {one}" if count == 1 else f"{count} {site} {many}"
            return f"Forgot {what}; I'll ask next time."


def _under(host: str, said: str) -> bool:
    return host == said or host.endswith(f".{said}")


def _has(host: str, name: str) -> bool:
    labels = host.split(".")
    return bool(name) and name in {_letters(label) for label in labels[:-1] or labels}


def _letters(text: str) -> str:
    return "".join(c for c in folded(text) if c.isalnum())
