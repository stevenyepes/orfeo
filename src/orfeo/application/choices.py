"""Built-in handler `orfeo.memory:forget_choice` (D-249): drops the profile, account or
address kept for a site, so the next plan there asks again.

It forgets as it resolves, where the other handlers only read: its intent must stay
green, since a red one is resolved when held, before "confirmo"."""

from orfeo.application.ports import Failure, MemoryStore, Reply
from orfeo.domain.catalog import Match
from orfeo.domain.choices import choices_named, forgotten_text
from orfeo.domain.language import Language
from orfeo.domain.pressing import ChoiceKind

KIND_SLOT = "kind"
SITE_SLOT = "site"
_NO_MEMORY = {
    Language.ES: "aquí no tengo acceso a lo que recuerdo; pídelo al daemon o con `orfeo run`",
    Language.EN: "what I remember is out of reach here; ask the daemon, or use `orfeo run`",
}


class ForgetChoice:
    def __init__(self, memory: MemoryStore | None) -> None:
        self._memory: MemoryStore | None = memory

    def resolve(self, match: Match) -> Reply | Failure:
        language = Language(match.language)
        if self._memory is None:
            return Failure(_NO_MEMORY[language])
        kind = ChoiceKind(str(match.slots[KIND_SLOT]))
        site = str(match.slots[SITE_SLOT])
        kept = self._memory.choices()
        if isinstance(kept, Failure):
            return kept
        named = choices_named(site, kind, kept)
        for choice in named:
            if (failure := self._memory.forget(choice)) is not None:
                return failure
        return Reply(forgotten_text(site, kind, len(named), language))
