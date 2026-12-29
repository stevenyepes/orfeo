"""The machine and its processes, read from /proc and /sys (D-110). Nothing is written,
nothing is signalled."""

import os
import time
from collections.abc import Callable
from pathlib import Path

from orfeo.adapters.execution.subprocess_runner import run_captured
from orfeo.application.ports import Failure
from orfeo.domain.system import (
    Battery,
    CpuTimes,
    Process,
    ProcessSample,
    SystemStatus,
    Usage,
    cpu_percent,
    program_name,
)

# Long enough to see what loads the CPU, short enough not to keep the answer waiting.
INTERVAL = 0.3
_KIB = 1024
_MIB = 1 << 20
_ROOT = Path("/")


class ProcSystem:
    """`/proc/stat` twice for the CPU, `/proc/meminfo`, `/proc/uptime`, a system
    battery in `/sys/class/power_supply`, and the GPUs' memory from `nvidia-smi` when it
    is installed."""

    def __init__(
        self,
        root: Path = _ROOT,
        *,
        nvidia_smi: str | None = "nvidia-smi",
        interval: float = INTERVAL,
        sleep: Callable[[float], None] = time.sleep,
        timeout: float = 2.0,
    ) -> None:
        self._root: Path = root
        self._nvidia_smi: str | None = nvidia_smi
        self._interval: float = interval
        self._sleep: Callable[[float], None] = sleep
        self._timeout: float = timeout

    def status(self) -> SystemStatus | Failure:
        proc = self._root / "proc"
        try:
            before = _cpu_times(proc)
            self._sleep(self._interval)
            after = _cpu_times(proc)
            memory = _memory(proc)
            uptime = float((proc / "uptime").read_text().split()[0])
        except (OSError, ValueError, IndexError, KeyError) as error:
            return Failure(f"/proc: unreadable: {error}")
        return SystemStatus(
            cpu=cpu_percent(before, after),
            memory=memory,
            uptime=uptime,
            gpus=self._gpus(),
            battery=_battery(self._root / "sys" / "class" / "power_supply"),
        )

    def _gpus(self) -> tuple[Usage, ...]:
        """No nvidia-smi, or a driver that does not answer, leaves VRAM out of the reply
        rather than failing it."""
        if self._nvidia_smi is None:
            return ()
        argv = (
            self._nvidia_smi,
            "--query-gpu=memory.used,memory.total",
            "--format=csv,noheader,nounits",
        )
        output = run_captured(argv, self._timeout)
        if isinstance(output, Failure):
            return ()
        gpus: list[Usage] = []
        for line in output.splitlines():
            match [field.strip() for field in line.split(",")]:
                case [used, total] if used.isdigit() and total.isdigit():
                    gpus.append(Usage(int(used) * _MIB, int(total) * _MIB))
                case _:
                    pass
        return tuple(gpus)


def _cpu_times(proc: Path) -> CpuTimes:
    """user nice system idle iowait irq softirq steal; guest time is already in user."""
    first = (proc / "stat").read_text().splitlines()[0].split()
    if first[0] != "cpu":
        raise ValueError("/proc/stat does not start with the cpu line")
    fields = [int(value) for value in first[1:9]]
    idle = fields[3] + fields[4]
    total = sum(fields)
    return CpuTimes(total - idle, total)


def _memory(proc: Path) -> Usage:
    """Used is what is not available: the kernel's own estimate, cache it can drop
    counted as free."""
    values: dict[str, int] = {}
    for line in (proc / "meminfo").read_text().splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            values[name] = int(parts[0]) * _KIB
    total = values["MemTotal"]
    return Usage(total - values.get("MemAvailable", values.get("MemFree", 0)), total)


def _battery(supplies: Path) -> Battery | None:
    """The first battery that powers the system: a wireless mouse's battery is a
    `Battery` too, with `scope` `Device`, and is not it."""
    try:
        entries = sorted(supplies.iterdir())
    except OSError:
        return None
    for entry in entries:
        if _read(entry / "type") != "Battery" or _read(entry / "scope") == "Device":
            continue
        capacity = _read(entry / "capacity")
        if capacity is not None and capacity.isdigit():
            return Battery(int(capacity), _read(entry / "status") == "Charging")
    return None


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


class ProcProcesses:
    """Every process's CPU time and resident memory from `/proc/<pid>/stat`, read twice
    `interval` seconds apart."""

    def __init__(  # noqa: PLR0913 - each a seam for tests, all defaulted
        self,
        root: Path = _ROOT,
        *,
        interval: float = INTERVAL,
        sleep: Callable[[float], None] = time.sleep,
        cpus: int | None = None,
        ticks_per_second: int | None = None,
        page_size: int | None = None,
    ) -> None:
        self._proc: Path = root / "proc"
        self._interval: float = interval
        self._sleep: Callable[[float], None] = sleep
        self._cpus: int = cpus or os.cpu_count() or 1
        self._ticks: int = ticks_per_second or os.sysconf("SC_CLK_TCK")
        self._page: int = page_size or os.sysconf("SC_PAGE_SIZE")

    def sample(self) -> ProcessSample | Failure:
        before = self._processes(named=False)
        if isinstance(before, Failure):
            return before
        self._sleep(self._interval)
        after = self._processes(named=True)
        if isinstance(after, Failure):
            return after
        return ProcessSample(before, after, self._interval, self._cpus, self._ticks)

    def _processes(self, *, named: bool) -> list[Process] | Failure:
        """Only the second reading needs names: the first only gives CPU time to subtract."""
        try:
            entries = [entry for entry in self._proc.iterdir() if entry.name.isdigit()]
        except OSError as error:
            return Failure(f"{self._proc}: unreadable: {error}")
        return [p for entry in entries if (p := self._process(entry, named=named)) is not None]

    def _process(self, entry: Path, *, named: bool) -> Process | None:
        """None for a process that ended while being read, or a line that makes no sense."""
        text = _read(entry / "stat")
        if text is None:
            return None
        # The name sits in parentheses and may hold spaces or ")" itself.
        opened, closed = text.find("("), text.rfind(")")
        if opened < 0 or closed < opened:
            return None
        rest = text[closed + 1 :].split()
        try:
            # Fields 14 and 15 (utime, stime) and 24 (rss, in pages); `rest` starts at 3.
            ticks = int(rest[11]) + int(rest[12])
            pages = int(rest[21])
        except IndexError, ValueError:
            return None
        comm = text[opened + 1 : closed]
        name = program_name(comm, _argv(entry)) if named else comm
        return Process(int(entry.name), name, ticks, pages * self._page)


def _argv(entry: Path) -> list[str]:
    try:
        return entry.joinpath("cmdline").read_bytes().decode(errors="replace").split("\0")
    except OSError:
        return []
