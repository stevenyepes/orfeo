import pytest

from orfeo.domain.language import Language
from orfeo.domain.system import (
    Battery,
    CpuTimes,
    Load,
    Process,
    ProcessSample,
    Sort,
    SystemStatus,
    Usage,
    cpu_percent,
    loads,
    processes_text,
    program_name,
    status_text,
    top,
)

GB = 1 << 30
MB = 1 << 20


def test_cpu_is_the_busy_share_between_two_readings() -> None:
    assert cpu_percent(CpuTimes(100, 1000), CpuTimes(150, 1200)) == 25.0


@pytest.mark.parametrize(
    ("before", "after", "percent"),
    [
        (CpuTimes(100, 1000), CpuTimes(100, 1000), 0.0),
        (CpuTimes(100, 1000), CpuTimes(90, 1100), 0.0),
        (CpuTimes(100, 1000), CpuTimes(300, 1100), 100.0),
    ],
)
def test_cpu_stays_between_none_and_all(before: CpuTimes, after: CpuTimes, percent: float) -> None:
    assert cpu_percent(before, after) == percent


DESKTOP = SystemStatus(
    cpu=12.4,
    memory=Usage(int(9.8 * GB), int(31.3 * GB)),
    uptime=3 * 3600 + 5 * 60 + 59,
    gpus=(Usage(int(3.1 * GB), 12 * GB),),
)


def test_status_in_spanish_spaces_the_percent_and_uses_a_decimal_comma() -> None:
    assert status_text(DESKTOP, Language.ES) == (
        "CPU 12 % · RAM 9,8/31,3 GB · VRAM 3,1/12,0 GB · encendido 3 h 5 min"
    )


def test_status_in_english() -> None:
    assert status_text(DESKTOP, Language.EN) == (
        "CPU 12% · RAM 9.8/31.3 GB · VRAM 3.1/12.0 GB · up 3 h 5 min"
    )


def test_a_laptop_says_its_battery_and_whether_it_charges() -> None:
    laptop = SystemStatus(4.0, Usage(2 * GB, 8 * GB), 59 * 60, battery=Battery(80, charging=True))
    assert status_text(laptop, Language.ES) == (
        "CPU 4 % · RAM 2,0/8,0 GB · batería 80 % (cargando) · encendido 59 min"
    )
    unplugged = SystemStatus(4.0, Usage(2 * GB, 8 * GB), 60, battery=Battery(31, charging=False))
    assert status_text(unplugged, Language.EN) == (
        "CPU 4% · RAM 2.0/8.0 GB · battery 31% · up 1 min"
    )


def test_each_of_several_gpus_is_numbered_and_days_drop_the_minutes() -> None:
    status = SystemStatus(
        50.0,
        Usage(GB, 2 * GB),
        2 * 86400 + 4 * 3600 + 30 * 60,
        gpus=(Usage(GB, 8 * GB), Usage(0, 4 * GB)),
    )
    assert status_text(status, Language.EN) == (
        "CPU 50% · RAM 1.0/2.0 GB · VRAM1 1.0/8.0 GB · VRAM2 0.0/4.0 GB · up 2 d 4 h"
    )


def sample(before: list[Process], after: list[Process]) -> ProcessSample:
    """Two cores at 100 ticks a second over one second: 200 ticks are the whole machine."""
    return ProcessSample(before, after, seconds=1.0, cpus=2, ticks_per_second=100)


def test_a_programs_processes_add_up_under_its_name() -> None:
    before = [Process(10, "firefox", 1000, GB), Process(11, "firefox", 500, GB)]
    after = [Process(10, "firefox", 1040, GB), Process(11, "firefox", 520, 2 * GB)]
    assert loads(sample(before, after)) == [Load("firefox", 30.0, 3 * GB)]


def test_a_process_born_during_the_sample_counts_no_cpu_and_a_kernel_thread_nothing() -> None:
    before = [Process(1, "kthreadd", 0, 0)]
    after = [Process(1, "kthreadd", 90, 0), Process(20, "make", 400, 10 * MB)]
    assert loads(sample(before, after)) == [Load("make", 0.0, 10 * MB)]


def test_a_sample_of_no_time_is_no_load() -> None:
    empty = ProcessSample(
        [Process(1, "a", 0, MB)], [Process(1, "a", 9, MB)], 0.0, cpus=1, ticks_per_second=100
    )
    assert loads(empty) == [Load("a", 0.0, MB)]


LOADS = [
    Load("kitty", 3.0, 180 * MB),
    Load("firefox", 12.0, int(2.1 * GB)),
    Load("code", 3.0, GB),
    Load("idle", 0.0, MB),
]


def test_top_ranks_by_cpu_or_by_memory_ties_by_name() -> None:
    assert [load.name for load in top(LOADS, Sort.CPU)] == ["firefox", "code", "kitty", "idle"]
    assert [load.name for load in top(LOADS, Sort.MEMORY, 2)] == ["firefox", "code"]
    busy, big = Load("busy", 90.0, MB), Load("big", 1.0, GB)
    assert top([busy, big], Sort.MEMORY) == [big, busy]
    assert top([busy, big], Sort.CPU) == [busy, big]


def test_processes_by_cpu_in_both_languages() -> None:
    heaviest = top(LOADS, Sort.CPU, 2)
    assert processes_text(heaviest, Sort.CPU, Language.ES) == "Más CPU: firefox 12 %, code 3 %"
    assert processes_text(heaviest, Sort.CPU, Language.EN) == "Top CPU: firefox 12%, code 3%"


def test_processes_by_memory_name_gigabytes_or_megabytes() -> None:
    heaviest = top(LOADS, Sort.MEMORY, 3)
    assert processes_text(heaviest, Sort.MEMORY, Language.ES) == (
        "Más memoria: firefox 2,1 GB, code 1,0 GB, kitty 180 MB"
    )
    assert processes_text(heaviest, Sort.MEMORY, Language.EN) == (
        "Top memory: firefox 2.1 GB, code 1.0 GB, kitty 180 MB"
    )


def test_no_processes_is_said() -> None:
    assert processes_text([], Sort.CPU, Language.EN) == "No processes to read."


@pytest.mark.parametrize(
    ("comm", "argv", "name"),
    [
        ("Isolated Web Co", ["/usr/lib/firefox/firefox", "-contentproc", ""], "firefox"),
        ("Isolated Web Co", ["/opt/zen/zen-bin -contentproc -isForBrowser"], "zen-bin"),
        ("orfeo", ["/home/u/.venv/bin/python3", "/home/u/.venv/bin/orfeo", "daemon"], "orfeo"),
        ("MainThread", ["node", "--max-old-space-size=4096", "dist/server.js"], "server.js"),
        ("my-tool", ["/usr/bin/python3", "-u"], "my-tool"),
        ("kworker/0:1", [], "kworker/0:1"),
        ("bash", [""], "bash"),
    ],
)
def test_a_program_is_named_by_its_command_line(comm: str, argv: list[str], name: str) -> None:
    assert program_name(comm, argv) == name
