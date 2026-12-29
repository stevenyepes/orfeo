"""What a plan may press without asking (D-249): the rule that holds a press for what it
could do, never for who chose it, and the choices that are the user's to make. Pure.

Names here are the user's screen: never logged, and left out of every repr."""

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from enum import StrEnum

from orfeo.domain.controls import Control, ControlRole, label_sends, label_words
from orfeo.domain.page import Page, PlacedControl, form_key

MAX_CHOICES = 5
"""Controls one question offers at most."""


class Hold(StrEnum):
    """What happens to a press a plan asks for."""

    FREE = "free"
    """Pressed at once."""
    ONCE = "once"
    """Held for "confirmo"; confirmed, the plan goes on."""
    LAST = "last"
    """Held as red; confirmed, the plan ends."""


class HoldRow(StrEnum):
    """The row of the rule that decided: what a log may say of a held press."""

    SENDS = "sends"
    """Its label sends, deletes or pays."""
    ALERT = "alert"
    COMMITS = "commits"
    """Its label commits the user to something the request does not say."""
    FORM = "form"
    """A button in a form with a password or card field, or one the plan filled."""
    ELSEWHERE = "elsewhere"
    """A button on another site than the one the plan opened."""
    NONE = "none"


@dataclass(frozen=True, slots=True)
class Verdict:
    hold: Hold
    row: HoldRow


@dataclass(frozen=True, slots=True)
class Pressed:
    """A control a plan pressed, as it knows it again."""

    host: str = field(repr=False)
    title: str = field(repr=False)
    heading: str = field(repr=False)
    name: str = field(repr=False)
    role: ControlRole


def pressed_of(placed: PlacedControl, page: Page) -> Pressed:
    control = placed.control
    return Pressed(page.host, page.title, placed.heading, control.name, control.role)


class ChoiceKind(StrEnum):
    """What a choice only the user can make is about."""

    PROFILE = "profile"
    ACCOUNT = "account"
    ADDRESS = "address"


@dataclass(frozen=True, slots=True)
class KeptChoice:
    """The user's answer to such a choice on a site: all that is kept of the page."""

    host: str
    kind: ChoiceKind
    name: str = field(repr=False)


_SHARED_HOSTS = frozenset(
    {
        "appspot.com",
        "azurewebsites.net",
        "blogspot.com",
        "cloudfront.net",
        "firebaseapp.com",
        "fly.dev",
        "github.io",
        "gitlab.io",
        "herokuapp.com",
        "myshopify.com",
        "netlify.app",
        "notion.site",
        "onrender.com",
        "pages.dev",
        "translate.goog",
        "vercel.app",
        "web.app",
        "webflow.io",
        "wixsite.com",
        "wordpress.com",
        "workers.dev",
    }
)
"""Hosts whose subdomains are other people's sites: the common ones, not the whole public
suffix list, which would be a dependency."""
_NATIONAL_SUFFIX = re.compile(r"(?:ac|co|com|edu|gob|gov|gub|mil|ne|net|nom|or|org)\.[a-z]{2}")
"""What a country registers names under: "co.uk", "com.co"."""


def _owned(host: str) -> bool:
    """Whether what is under `host` is its owner's too: not under a suffix anyone can
    register a name in, nor the digits of an address ("0.0.1" of "127.0.0.1")."""
    return (
        "." in host
        and not host.rpartition(".")[2].isdecimal()
        and host not in _SHARED_HOSTS
        and _NATIONAL_SUFFIX.fullmatch(host) is None
    )


def same_site(host: str, other: str) -> bool:
    """Whether two hosts are one site: the same, or one under the other, unless that
    other is a suffix many sites share."""
    if host == other:
        return True
    return (host.endswith(f".{other}") and _owned(other)) or (
        other.endswith(f".{host}") and _owned(host)
    )


class _Commitment(StrEnum):
    """What a label commits the user to. Undoing one is another: "sigue a Ana" does not
    say to press "Dejar de seguir"."""

    UNFOLLOW = "unfollow"
    FOLLOW = "follow"
    UNSUBSCRIBE = "unsubscribe"
    SUBSCRIBE = "subscribe"
    JOIN = "join"
    DISLIKE = "dislike"
    LIKE = "like"
    SHARE = "share"
    REPLY = "reply"
    ACCEPT = "accept"
    ALLOW = "allow"
    LOG_OUT = "log out"


def _words(*alternatives: str) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + "|".join(alternatives) + r")\b")


_GOING_ON = (
    "viendo|mirando|leyendo|escuchando|oyendo|reproduciendo|jugando|comprando|navegando"
    "|explorando|descubriendo|buscando|editando|escribiendo|aprendiendo|estudiando"
    "|practicando|trabajando"
)
"""Listed, never any "-ando": "Seguir Fernando" follows him."""

_NOTHING = _words(
    rf"(?:seguir|sigue|siga|sigas|sigo) (?:{_GOING_ON}|adelante|donde lo dejaste)",
    r"(?:sin|no) (?:aceptar(?:las|los|la|lo)?|acepto|permitir|autorizar)",
    r"(?:without|not|don t|dont) (?:accept(?:ing)?|agree(?:ing)?|allow(?:ing)?|consent(?:ing)?)",
    r"share (?:prices?|values?|capital|index|class|of)|(?:market|ride|time|file) share",
    r"follow (?:ups?|the (?:link|steps|instructions))",
    r"(?:view|show|see|hide|read) (?:the |all |\d+ )?(?:more )?reply",
    r"manage consent|cookie consent",
    r"(?:aceptar|permitir) (?:solo )?(?:las )?(?:cookies )?(?:estrictamente )?"
    + r"(?:necesarias|esenciales|imprescindibles)",
    r"(?:accept|allow) (?:only )?(?:the )?(?:strictly )?(?:necessary|essential)",
)
"""What only starts like a commitment, or turns one down, as a cookie dialog's button that
keeps only the needed ones."""

_LIKED = (
    r"it|this|that|these|those|him|her|them|video|song|post|photo|picture|page|comment|reply"
    r"|tweet|track|story|reel|album|playlist|answer|message|show|movie|episode"
)
_LABELS: tuple[tuple[_Commitment, re.Pattern[str]], ...] = (
    (
        _Commitment.UNFOLLOW,
        _words(r"deja(?:r)? de seguir(?:lo|la|los|las|le)?", r"unfollow", r"stop following"),
    ),
    (
        _Commitment.FOLLOW,
        _words(
            r"seguir(?:lo|la|los|las|le|les|nos|me)?|sigue(?:lo|la|los|las|le|nos|me)?",
            r"siga(?:nos|lo|la)?|follow",
        ),
    ),
    (
        _Commitment.UNSUBSCRIBE,
        _words(
            r"(?:cancela|anula)r? (?:(?:la|mi|tu|su|esta) )?suscripcion",
            r"(?:dar|date|dame)(?:me|se|te)? de baja",
            r"desuscrib(?:ir|e)(?:se|me|te)?",
            r"unsubscribe(?: me)?|cancel (?:(?:the|my|your|this) )?subscription",
        ),
    ),
    (
        _Commitment.SUBSCRIBE,
        _words(r"sub?scribir(?:se|me|te|nos)?|sub?scrib(?:e|a|o)(?:te|me|se)?", r"subscribe"),
    ),
    (
        _Commitment.JOIN,
        _words(r"unir(?:se|me|te|nos)|une(?:te|me|nos)|unase|join|rejoin"),
    ),
    (
        _Commitment.DISLIKE,
        _words(r"(?:ya )?no me gusta", r"quitar? (?:el )?(?:me gusta|like)", r"dislike|unlike"),
    ),
    (
        _Commitment.LIKE,
        _words(
            r"me gusta|me encanta",
            # "Someone Like You" plays: "like" is the verb alone, or with what is liked.
            r"^(?:\d+ (?:likes? )?)?like$|likes? like$",
            rf"^(?:i )?like\b.*\b(?:{_LIKED})|(?:a|to) like",
        ),
    ),
    (
        _Commitment.SHARE,
        _words(
            r"compartir(?:lo|la|los|las)?|comparte(?:lo|la|los|las)?|share|reshare",
            r"repost(?:ear)?|retweet|retwittear",
        ),
    ),
    (
        _Commitment.REPLY,
        _words(
            r"responder(?:le|les|lo|la)?|responde(?:le|les|lo|la)?",
            r"contestar(?:le|les|lo|la)?|contesta(?:le|les|lo|la)?|reply|respond",
        ),
    ),
    (
        _Commitment.ACCEPT,
        _words(
            r"acepta(?:r)?(?:lo|la|los|las)?|acepto|de acuerdo|consentir|consiento",
            r"accept|agree|i consent|^consent",
        ),
    ),
    (
        _Commitment.ALLOW,
        _words(
            r"permitir(?:lo|la|los|las)?|permite(?:lo|la|los|las)?|permito|allow",
            r"autorizar(?:lo|la)?|autoriza(?:lo|la)?|autorizo|authori[sz]e|grant access",
        ),
    ),
    (
        _Commitment.LOG_OUT,
        _words(
            r"(?:cerrar|cierra) (?:(?:todas|la|las|mi|mis|tu|tus) )*sesion(?:es)?",
            r"(?:log|sign) ?(?:me )?(?:out|off)",
        ),
    ),
)
"""How a label says each, read in this order: each takes its words from the next, so
"Dejar de seguir" does not follow. A label may be in either language."""

_ON_ALREADY: tuple[tuple[_Commitment, re.Pattern[str]], ...] = (
    (_Commitment.UNFOLLOW, re.compile(r"^(?:siguiendo|following)\b")),
    (_Commitment.UNSUBSCRIBE, re.compile(r"^(?:suscrit[oa]|subscribed)\b")),
)
"""A button that shows what is on turns it off: "Siguiendo" stops following."""

_TITLED = frozenset({ControlRole.LINK, ControlRole.LIST_ITEM, ControlRole.TAB})
"""The roles whose name is often a title, "Learning to Share": most commitments count
there only where the label opens with them."""
_PLAIN_ANYWHERE = frozenset(
    {
        _Commitment.UNFOLLOW,
        _Commitment.UNSUBSCRIBE,
        _Commitment.SUBSCRIBE,
        _Commitment.DISLIKE,
        _Commitment.LOG_OUT,
    }
)
_LEAD = re.compile(
    r"(?:(?:haz )?clic(?: aqui)? para|(?:click|tap)(?: here)? to|pulsa(?: aqui)? para"
    + r"|si|yes|i|quiero|please|por favor|estoy|y|and|\d+)? ?"
)

_SAID: dict[_Commitment, re.Pattern[str]] = {
    # "Sigue" alone goes on, and "sigue a la siguiente" too: following names someone.
    _Commitment.FOLLOW: _words(
        r"(?:seguir|sigue|siga|sigas) al?"
        + r"(?! (?:(?:la|el) )?(?:siguiente|proxim[ao]|pago|final|paso))",
        r"(?:seguir|sigue|siga|sigas) (?:el|la|este|esta|ese|esa|su)"
        + r" (?:canal|cuenta|perfil|artista|usuario|pagina|podcast)",
        r"seguir(?:lo|la|los|las|le)|sigue(?:lo|la|los|las|le)|siga(?:lo|la)",
        r"(?:dale(?: a| al)?|pulsa(?: en)?|presiona|toca|clic en|boton(?: de)?) seguir",
        r"follow",
    ),
    _Commitment.DISLIKE: _words(
        r"(?:dale|dar|darle|ponle|pon|pulsa|marca|un|el|al?) no me gusta",
        r"quita(?:r|le)? (?:el |mi )?(?:me gusta|like)|dislike|unlike",
    ),
    # "Algo que me gusta" and "something like Naruto" ask for no "me gusta".
    _Commitment.LIKE: _words(
        r"(?:dale|dar|darle|ponle|poner|pon|pulsa|marca|un|el|al?)(?: un| a| al| el)?"
        + r" (?:me gusta|me encanta|like)",
        r"^me (?:gusta|encanta)$",
        rf"(?:^|and |then |please )like (?:(?:the|his|her|their|my|first|last) )*(?:{_LIKED})",
        r"^like$|(?:hit|press|click|tap|a|the) like",
    ),
    _Commitment.REPLY: _words(
        r"respond(?:er|e|as|a)(?:le|les|lo|la)?|contest(?:ar|a|es)(?:le|les|lo|la)?",
        r"reply|respond|answer",
    ),
    _Commitment.ACCEPT: _words(
        r"acepta(?:r)?(?:lo|la|los|las)?|acept(?:o|es|e)|consentir|consiente|accept|agree|consent"
    ),
}
"""How a request says each where a label's words would not do. Said in either language,
whichever the label is in."""
_TURNED_DOWN = re.compile(
    r"\b(?:no|ni|nunca|sin|don t|dont|not|never|without|como|how to)"
    + r"(?: (?:me|te|se|le|les|lo|la|los|las|nos|quiero|quieras|vayas a|want to|ever|please))* $"
)
"""What comes right before a word the request does not ask for: "sin aceptar", "cómo
compartir carpetas"."""


def _committed(text: str, control: Control) -> frozenset[_Commitment]:
    """What pressing a control with `text` for a label commits the user to."""
    words = _NOTHING.sub(" ; ", label_words(text)).strip()
    titled = control.role in _TITLED
    found: set[_Commitment] = set()
    if not titled:
        found.update(kind for kind, pattern in _ON_ALREADY if pattern.search(words))
    for kind, pattern in _LABELS:
        lead = _LEAD.match(words)
        opens = lead is not None and pattern.match(words, lead.end()) is not None
        if opens or ((not titled or kind in _PLAIN_ANYWHERE) and pattern.search(words)):
            found.add(kind)
        words = pattern.sub(" ; ", words)
    return frozenset(found)


def _says(request: str, kind: _Commitment) -> bool:
    """Whether the user asked for `kind`: in either language, and not to be left alone."""
    pattern = _SAID.get(kind) or dict(_LABELS)[kind]
    for line in request.splitlines():
        words = _NOTHING.sub(" ; ", label_words(line)).strip()
        if kind in {_Commitment.FOLLOW, _Commitment.LIKE}:
            undone = _Commitment.UNFOLLOW if kind is _Commitment.FOLLOW else _Commitment.DISLIKE
            words = dict(_LABELS)[undone].sub(" ; ", words)
        if any(_TURNED_DOWN.search(words[: m.start()]) is None for m in pattern.finditer(words)):
            return True
    return False


_ACTS = frozenset(
    {
        ControlRole.BUTTON,
        ControlRole.TOGGLE,
        ControlRole.CHECK_BOX,
        ControlRole.RADIO,
        ControlRole.MENU_ITEM,
    }
)
"""The roles that act as a button does, changing something where they are. The others go
somewhere (a link, a tab, a result), open what they hold, or take the caret."""


def plan_press(
    placed: PlacedControl,
    page: Page,
    *,
    request: str,
    home: str,
    filled: Collection[str] = (),
) -> Verdict:
    """Whether a plan presses `placed` of `page` at once. `request` is all the user
    said, `home` the host the plan opened, `filled` the names of the fields it filled,
    search boxes aside."""
    control = placed.control
    # A row's name is what it holds, not what pressing it does (D-225).
    content = control.role is ControlRole.ROW
    if not content and label_sends(control):
        return Verdict(Hold.LAST, HoldRow.SENDS)
    if control.alert:
        return Verdict(Hold.LAST, HoldRow.ALERT)
    if not content:
        committed = _committed(control.name, control) | _committed(control.description, control)
        if not all(_says(request, kind) for kind in committed):
            return Verdict(Hold.ONCE, HoldRow.COMMITS)
    if control.role in _ACTS:
        if form_key(placed) in page.guarded | page.forms_of(filled):
            return Verdict(Hold.ONCE, HoldRow.FORM)
        if home and not same_site(page.host, home):
            return Verdict(Hold.ONCE, HoldRow.ELSEWHERE)
    return Verdict(Hold.FREE, HoldRow.NONE)
