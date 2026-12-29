"""Built-in handlers `orfeo.system:status` and `orfeo.system:processes` (D-110): they
tell, and run nothing."""

from orfeo.application.ports import Failure, ProcessTable, Reply, SystemProbe
from orfeo.domain.catalog import Match
from orfeo.domain.language import Language
from orfeo.domain.system import Sort, loads, processes_text, status_text, top

SORT_SLOT = "by"


class StatusReply:
    def __init__(self, probe: SystemProbe) -> None:
        self._probe: SystemProbe = probe

    def resolve(self, match: Match) -> Reply | Failure:
        status = self._probe.status()
        if isinstance(status, Failure):
            return status
        return Reply(status_text(status, Language(match.language)))


class ProcessesReply:
    """The heaviest programs by CPU, or by memory when the `by` slot says so."""

    def __init__(self, table: ProcessTable) -> None:
        self._table: ProcessTable = table

    def resolve(self, match: Match) -> Reply | Failure:
        by = Sort.MEMORY if match.slots.get(SORT_SLOT) == Sort.MEMORY else Sort.CPU
        sample = self._table.sample()
        if isinstance(sample, Failure):
            return sample
        return Reply(processes_text(top(loads(sample), by), by, Language(match.language)))
