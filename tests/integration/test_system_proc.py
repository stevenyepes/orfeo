"""`ProcSystem` and `ProcProcesses` over a made-up /proc and /sys; never the machine's."""

from collections.abc import Callable
from pathlib import Path

import pytest

from orfeo.adapters.system.proc import ProcProcesses, ProcSystem
from orfeo.application.ports import Failure
from orfeo.domain.system import Battery, Process, ProcessSample, SystemStatus, Usage

GB = 1 << 30
MIB = 1 << 20
MEMINFO = "MemTotal:       4194304 kB\nMemFree:         100000 kB\nMemAvailable:    3145728 kB\n"
CPU_BEFORE = "cpu  100 0 100 700 100 0 0 0 5 0\ncpu0 1 2 3 4 5 6 7 8 9 10\n"
# 300 more busy (user, system, irq) and 100 more idle: 75% busy.
CPU_AFTER = "cpu  250 0 200 750 150 50 0 0 9 0\ncpu0 1 2 3 4 5 6 7 8 9 10\n"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(text, encoding="utf-8")


def machine(root: Path) -> None:
    write(root / "proc" / "stat", CPU_BEFORE)
    write(root / "proc" / "meminfo", MEMINFO)
    write(root / "proc" / "uptime", "7384.52 50000.00\n")


def then(path: Path, text: str) -> Callable[[float], None]:
    """A sleep that changes `path` meanwhile, as time passing would."""

    def sleep(seconds: float) -> None:
        assert seconds == pytest.approx(0.3)
        write(path, text)

    return sleep


def supply(root: Path, name: str, **files: str) -> None:
    for file, text in files.items():
        write(root / "sys" / "class" / "power_supply" / name / file, text + "\n")


def nvidia_smi(tmp_path: Path, stdout: str, status: int = 0) -> str:
    out = tmp_path / "gpu.txt"
    _ = out.write_text(stdout, encoding="utf-8")
    program = tmp_path / "bin" / "nvidia-smi"
    program.parent.mkdir()
    expected = "--query-gpu=memory.used,memory.total --format=csv,noheader,nounits"
    _ = program.write_text(
        f"#!/bin/sh\n[ \"$*\" = '{expected}' ] || exit 9\ncat '{out}'\nexit {status}\n",
        encoding="utf-8",
    )
    program.chmod(0o755)
    return str(program)


def test_status_reads_cpu_twice_memory_uptime_gpus_and_the_system_battery(
    tmp_path: Path,
) -> None:
    root = tmp_path / "root"
    machine(root)
    supply(root, "AC", type="Mains", online="1")
    supply(root, "BAT0", type="Battery", scope="System", capacity="81", status="Charging")
    supply(root, "hidpp_battery_0", type="Battery", scope="Device", capacity="5")
    smi = nvidia_smi(tmp_path, "3072, 12288\n512, 4096\n[N/A], 8192\nbad line\n")
    probe = ProcSystem(root, nvidia_smi=smi, sleep=then(root / "proc" / "stat", CPU_AFTER))
    assert probe.status() == SystemStatus(
        cpu=75.0,
        memory=Usage(1 * GB, 4 * GB),
        uptime=7384.52,
        gpus=(Usage(3072 * MIB, 12288 * MIB), Usage(512 * MIB, 4096 * MIB)),
        battery=Battery(81, charging=True),
    )


def test_a_mouse_battery_is_not_the_machines_and_no_gpu_tool_means_no_gpus(
    tmp_path: Path,
) -> None:
    root = tmp_path / "root"
    machine(root)
    supply(root, "hidpp_battery_0", type="Battery", scope="Device", capacity="5")
    supply(root, "BAT1", type="Battery", capacity="unknown")
    missing = str(tmp_path / "no-such-nvidia-smi")
    status = ProcSystem(root, nvidia_smi=missing, sleep=lambda _: None).status()
    assert isinstance(status, SystemStatus)
    assert (status.battery, status.gpus) == (None, ())


def test_a_gpu_tool_that_fails_leaves_gpus_out(tmp_path: Path) -> None:
    root = tmp_path / "root"
    machine(root)
    smi = nvidia_smi(tmp_path, "NVIDIA-SMI has failed\n", status=9)
    status = ProcSystem(root, nvidia_smi=smi, sleep=lambda _: None).status()
    assert isinstance(status, SystemStatus)
    assert status.gpus == ()


def test_an_unreadable_proc_fails(tmp_path: Path) -> None:
    status = ProcSystem(tmp_path, nvidia_smi=None, sleep=lambda _: None).status()
    assert isinstance(status, Failure)
    assert status.message.startswith("/proc: unreadable:")


def stat(pid: int, comm: str, utime: int, stime: int, rss_pages: int) -> str:
    """A /proc/<pid>/stat line: fields 14, 15 and 24 matter; the rest are filler."""
    fields = ["S", *["0"] * 10, str(utime), str(stime), *["0"] * 8, str(rss_pages), "0"]
    return f"{pid} ({comm}) {' '.join(fields)}\n"


def process(root: Path, pid: int, line: str, cmdline: bytes = b"") -> None:
    write(root / "proc" / str(pid) / "stat", line)
    (root / "proc" / str(pid) / "cmdline").write_bytes(cmdline)


def test_processes_are_read_twice_and_named_by_their_command_line(tmp_path: Path) -> None:
    root = tmp_path / "root"
    process(root, 10, stat(10, "Isolated Web Co", 100, 50, 256), b"/usr/lib/firefox/firefox\0-x\0")
    process(root, 11, stat(11, "odd) name", 7, 0, 2), b"")
    process(root, 12, stat(12, "gone", 1, 1, 1))
    write(root / "proc" / "self" / "stat", "not a pid directory")
    write(root / "proc" / "13" / "stat", "13 noparens " + " ".join(["7"] * 30) + "\n")

    def sleep(_: float) -> None:
        process(root, 10, stat(10, "Isolated Web Co", 130, 60, 512), b"/usr/lib/firefox/firefox\0")
        (root / "proc" / "12" / "stat").unlink()
        write(root / "proc" / "14" / "stat", "14 (short) S 0 0\n")

    table = ProcProcesses(root, sleep=sleep, cpus=4, ticks_per_second=100, page_size=4096)
    sample = table.sample()
    assert isinstance(sample, ProcessSample)
    assert sorted(sample.before, key=lambda p: p.pid) == [
        Process(10, "Isolated Web Co", 150, 256 * 4096),
        Process(11, "odd) name", 7, 2 * 4096),
        Process(12, "gone", 2, 4096),
    ]
    assert sorted(sample.after, key=lambda p: p.pid) == [
        Process(10, "firefox", 190, 512 * 4096),
        Process(11, "odd) name", 7, 2 * 4096),
    ]
    assert (sample.seconds, sample.cpus, sample.ticks_per_second) == (0.3, 4, 100)


def test_processes_without_a_proc_fail(tmp_path: Path) -> None:
    sample = ProcProcesses(tmp_path, sleep=lambda _: None).sample()
    assert isinstance(sample, Failure)
