from collections.abc import Mapping
from datetime import datetime

from orfeo.domain.focus import FocusItem
from orfeo.domain.intent import (
    ITEM_NUMBER_SLOT,
    ITEM_ROLE_SLOT,
    Action,
    Command,
    Handler,
    Intent,
    Meta,
    MetaKind,
    Risk,
)
from orfeo.domain.items import Item, Need, Role
from orfeo.domain.language import Language
from orfeo.domain.offers import Needs, Offer, OfferSet
from orfeo.domain.providers import Provider, ProviderKind, Trust
from orfeo.domain.slots import ChoiceSlot, IntSlot, RefSlot, SlotSpec
from tests.fakes import START

WS = IntSlot(name="ws", minimum=1, maximum=10)
TIMER_SLOTS: Mapping[str, SlotSpec] = {
    "amount": IntSlot(name="amount", minimum=1, maximum=1440),
    "unit": ChoiceSlot(name="unit", values={"segundos": "s", "minutos": "min", "horas": "h"}),
    "length": ChoiceSlot(name="length", values={"media hora": "1800"}),
}
"""What a `timer_set` or `remind` intent needs (D-085)."""


def make_intent(
    intent_id: str = "window_move_ws",
    *,
    risk: Risk = Risk.GREEN,
    action: Action | None = None,
    slots: Mapping[str, SlotSpec] | None = None,
    templates: Mapping[Language, tuple[str, ...]] | None = None,
    undo: Command | Handler | None = None,
    answers: bool = False,
    acts_on: str = "",
    role: Role | None = None,
    description: str = "",
    slot_descriptions: Mapping[str, str] | None = None,
    asked_by: Mapping[Language, tuple[str, ...]] | None = None,
) -> Intent:
    return Intent(
        id=intent_id,
        risk=risk,
        action=action or Command(("hyprctl", "dispatch", "movetoworkspace", "{ws}")),
        slots={"ws": WS} if slots is None else slots,
        templates=(
            {
                Language.ES: ("mueve esto al workspace {ws}",),
                Language.EN: ("move this to workspace {ws}",),
            }
            if templates is None
            else templates
        ),
        undo=undo,
        answers=answers,
        acts_on=acts_on,
        role=role,
        description=description,
        asked_by=asked_by or {},
        slot_descriptions=slot_descriptions or {},
    )


OLLAMA = Provider(
    name="ollama", kind=ProviderKind.OLLAMA, base_url="http://127.0.0.1:11434", trust=Trust.LOCAL
)
"""A local Ollama, the provider a test layer names."""


THREAD_KIND = "mail.thread@mailspring"
VERB = {Language.ES: "Ábrelo", Language.EN: "Open"}
SAY = {Language.ES: "ábrelo", Language.EN: "open it"}
OPTION_VALUES = {
    "uno": "1",
    "dos": "2",
    "tres": "3",
    "cuatro": "4",
    **{str(n): str(n) for n in range(5, 21)},
}
"""`choose_option`'s values: an option, or a listed item's number (D-201)."""
"""An offered intent's button and spoken word (D-201), for tests whose words don't matter."""
"""A mail thread as Mailspring lists it (D-182)."""


def make_item(
    item_id: str = "t1",
    label: str = "Factura de octubre",
    *,
    kind: str = THREAD_KIND,
    important: bool = False,
    need: Need | None = None,
) -> Item:
    return Item(id=item_id, label=label, kind=kind, important=important, need=need)


def make_reader(
    intent_id: str = "mail_read", *, kind: str = THREAD_KIND, risk: Risk = Risk.GREEN
) -> Intent:
    """An intent that acts on one item of `kind`, through its `thread` ref slot."""
    return Intent(
        id=intent_id,
        risk=risk,
        action=Handler("mail:read"),
        slots={"thread": RefSlot(name="thread", kind=kind)},
        examples={Language.ES: ("lee el correo",), Language.EN: ("read the email",)},
    )


def make_focus_item(
    item: Item | None = None, *, at: datetime = START, trust: Trust | None = None
) -> FocusItem:
    return FocusItem(make_item() if item is None else item, at, trust)


def make_offer(
    item: Item | None = None,
    *,
    role: Role = Role.READ,
    intent: str = "mail_read",
    position: int = 0,
    text: str = "Léeme «Factura de octubre»",
    take: str = "la uno",
    risk: Risk = Risk.GREEN,
) -> Offer:
    return Offer(
        role=role,
        intent=intent,
        item=make_item() if item is None else item,
        position=position,
        text=text,
        take=take,
        risk=risk,
    )


def make_offer_set(
    *offers: Offer,
    listing: str = "mail_unread",
    language: Language = Language.ES,
    at: datetime = START,
    trust: Trust | None = None,
    needs: Needs = ((None, False),),
) -> OfferSet:
    return OfferSet(
        offers=offers or (make_offer(),),
        listing=listing,
        language=language,
        at=at,
        trust=trust,
        needs=needs,
    )


ITEM_ACT = Intent(
    id="item_act",
    risk=Risk.GREEN,
    action=Meta(MetaKind.ITEM_ACT),
    slots={
        ITEM_NUMBER_SLOT: ChoiceSlot(
            name=ITEM_NUMBER_SLOT,
            values={str(n): str(n) for n in range(1, 21)},
            phrases={
                Language.ES: {"uno": "1", "dos": "2", "tres": "3"},
                Language.EN: {"one": "1", "two": "2", "three": "3"},
            },
        ),
        ITEM_ROLE_SLOT: ChoiceSlot(
            name=ITEM_ROLE_SLOT,
            phrases={
                Language.ES: {"ábrela": "read", "hecha": "done", "para mañana": "later"},
                Language.EN: {"open it": "read", "done": "done", "tomorrow": "later"},
            },
        ),
    },
    templates={
        Language.ES: ("la {number} {act}",),
        Language.EN: ("number {number} {act}",),
    },
)
"""`item_act` as the catalog has it (D-201): "la uno ábrela", "number one done"."""
FOCUS_ACT = Intent(
    id="focus_act",
    risk=Risk.GREEN,
    action=Meta(MetaKind.FOCUS_ACT),
    slots={
        ITEM_ROLE_SLOT: ChoiceSlot(
            name=ITEM_ROLE_SLOT,
            phrases={
                Language.ES: {"ábrelo": "read", "hecho": "done"},
                Language.EN: {"open it": "read", "done": "done"},
            },
        ),
    },
    templates={Language.ES: ("{act}",), Language.EN: ("{act}",)},
)
"""`focus_act` (D-201): "ábrelo", "hecho" on the focus item."""
FOCUS_READ = Intent(
    id="focus_read",
    risk=Risk.GREEN,
    action=Meta(MetaKind.FOCUS_READ),
    templates={Language.ES: ("[y] qué dice ese",), Language.EN: ("what does it say",)},
)
"""`focus_read` (D-203): "¿y qué dice ese?" on the focus item."""
