from orfeo.application.ports import Failure, Reply
from orfeo.application.system import ProcessesReply, StatusReply
from orfeo.domain.catalog import Match
from orfeo.domain.intent import Handler
from orfeo.domain.slots import SlotValue
from orfeo.domain.system import Process, ProcessSample, SystemStatus, Usage
from tests.factories import make_intent
from tests.fakes import FixedProcesses, FixedSystem

GB = 1 << 30
STATUS = make_intent("system_status", action=Handler("orfeo.system:status"), slots={}, templates={})
PROCESSES = make_intent(
    "process_list", action=Handler("orfeo.system:processes"), slots={}, templates={}
)
MACHINE = SystemStatus(12.0, Usage(GB, 4 * GB), 120.0)
SAMPLE = ProcessSample(
    before=[Process(1, "firefox", 0, GB), Process(2, "kitty", 0, 3 * GB)],
    after=[Process(1, "firefox", 50, GB), Process(2, "kitty", 10, 3 * GB)],
    seconds=1.0,
    cpus=1,
    ticks_per_second=100,
)


def test_the_status_is_told_in_the_language_of_the_match() -> None:
    system = FixedSystem(MACHINE)
    handler = StatusReply(system)
    assert handler.resolve(Match(STATUS, {}, "es")) == Reply(
        "CPU 12 % · RAM 1,0/4,0 GB · encendido 2 min"
    )
    assert handler.resolve(Match(STATUS, {}, "en")) == Reply("CPU 12% · RAM 1.0/4.0 GB · up 2 min")
    assert system.calls == 2


def test_a_status_that_cannot_be_read_fails() -> None:
    failure = Failure("/proc: unreadable")
    assert StatusReply(FixedSystem(failure)).resolve(Match(STATUS, {}, "en")) == failure


def processes(language: str, **slots: SlotValue) -> Match:
    return Match(PROCESSES, slots, language)


def test_processes_rank_by_cpu_unless_memory_is_asked() -> None:
    handler = ProcessesReply(FixedProcesses(SAMPLE))
    assert handler.resolve(processes("en")) == Reply("Top CPU: firefox 50%, kitty 10%")
    assert handler.resolve(processes("es", by="cpu")) == Reply("Más CPU: firefox 50 %, kitty 10 %")
    assert handler.resolve(processes("en", by="memory")) == Reply(
        "Top memory: kitty 3.0 GB, firefox 1.0 GB"
    )


def test_processes_that_cannot_be_read_fail() -> None:
    failure = Failure("/proc: unreadable")
    assert ProcessesReply(FixedProcesses(failure)).resolve(processes("es")) == failure
