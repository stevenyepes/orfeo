"""The machine at a glance (`system_status`) and what loads it (`process_list`), D-110.

Both are replies: they read, and run nothing. Short enough for the OSD.
"""

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from orfeo.domain.language import Language

_GB = 1 << 30
_MB = 1 << 20


@dataclass(frozen=True, slots=True)
class CpuTimes:
    """The first line of /proc/stat summed: jiffies spent busy, and in all."""

    busy: int
    total: int


def cpu_percent(before: CpuTimes, after: CpuTimes) -> float:
    """How busy the whole machine was between two readings, 0 to 100."""
    total = after.total - before.total
    if total <= 0:
        return 0.0
    return min(max((after.busy - before.busy) / total * 100, 0.0), 100.0)


@dataclass(frozen=True, slots=True)
class Usage:
    """Bytes in use of bytes there are: RAM, or a GPU's memory."""

    used: int
    total: int


@dataclass(frozen=True, slots=True)
class Battery:
    percent: int
    charging: bool


@dataclass(frozen=True, slots=True)
class SystemStatus:
    cpu: float
    """Percent of the whole machine, all cores together."""
    memory: Usage
    uptime: float
    """Seconds since boot."""
    gpus: tuple[Usage, ...] = ()
    """Each GPU's memory (VRAM); none when no GPU says."""
    battery: Battery | None = None


_UP = {Language.ES: "encendido", Language.EN: "up"}
_BATTERY = {Language.ES: "batería", Language.EN: "battery"}
_CHARGING = {Language.ES: "cargando", Language.EN: "charging"}


def status_text(status: SystemStatus, language: Language) -> str:
    """ "CPU 12 % · RAM 9,8/31,3 GB · VRAM 3,1/12,0 GB · batería 80 % · encendido 3 h 5 min"."""
    parts = [
        f"CPU {_percent(status.cpu, language)}",
        f"RAM {_usage(status.memory, language)}",
    ]
    for number, gpu in enumerate(status.gpus, start=1):
        label = "VRAM" if len(status.gpus) == 1 else f"VRAM{number}"
        parts.append(f"{label} {_usage(gpu, language)}")
    if (battery := status.battery) is not None:
        charging = f" ({_CHARGING[language]})" if battery.charging else ""
        parts.append(f"{_BATTERY[language]} {_percent(battery.percent, language)}{charging}")
    parts.append(f"{_UP[language]} {_duration(status.uptime)}")
    return " · ".join(parts)


class Sort(StrEnum):
    """What `process_list` ranks by."""

    CPU = "cpu"
    MEMORY = "memory"


# Programs that run another named on their command line: the script is the program.
_INTERPRETERS = re.compile(r"(python|node|perl|ruby|java|bash|sh|dash|zsh|bun|deno)[\d.]*")


def program_name(comm: str, argv: Sequence[str]) -> str:
    """The program a process belongs to, as the user knows it.

    Its command line's program, not the kernel's `comm`: that is a thread name a program
    may set ("Isolated Web Co" for a browser tab, "MainThread"), cut to 15 characters.
    For an interpreter, the script it runs. `comm` when the command line is empty or
    unreadable.

    A program that rewrites its command line as one string (a browser's content
    process) leaves its words joined by spaces, not NULs.
    """
    words = [word for word in argv if word]
    if len(words) == 1:
        words = words[0].split()
    if not words:
        return comm
    program = _basename(words[0])
    if _INTERPRETERS.fullmatch(program):
        script = next((word for word in words[1:] if not word.startswith("-")), None)
        return comm if script is None else _basename(script)
    return program


def _basename(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1] or path


@dataclass(frozen=True, slots=True)
class Process:
    """One process as /proc tells it at one moment."""

    pid: int
    name: str
    cpu_ticks: int
    """User and system time so far, in clock ticks."""
    memory: int
    """Resident bytes."""


@dataclass(frozen=True, slots=True)
class ProcessSample:
    """Two readings of every process, `seconds` apart, on a machine of `cpus` cores."""

    before: Sequence[Process]
    after: Sequence[Process]
    seconds: float
    cpus: int
    ticks_per_second: int


@dataclass(frozen=True, slots=True)
class Load:
    """What one program loads the machine with: every process of that name together."""

    name: str
    cpu: float
    """Percent of the whole machine over the sample."""
    memory: int


TOP = 5


def loads(sample: ProcessSample) -> list[Load]:
    """Each program's load over the sample, its processes added up by name, as the many
    processes of one browser are one thing to the user. A process with no resident
    memory (a kernel thread) is left out; one born during the sample counts no CPU."""
    earlier = {process.pid: process.cpu_ticks for process in sample.before}
    capacity = sample.seconds * sample.cpus * sample.ticks_per_second
    ticks: defaultdict[str, int] = defaultdict(int)
    memory: defaultdict[str, int] = defaultdict(int)
    for process in sample.after:
        if process.memory <= 0:
            continue
        spent = process.cpu_ticks - earlier.get(process.pid, process.cpu_ticks)
        ticks[process.name] += max(spent, 0)
        memory[process.name] += process.memory
    share = 100 / capacity if capacity > 0 else 0.0
    return [Load(name, ticks[name] * share, memory[name]) for name in memory]


def top(found: Iterable[Load], by: Sort, count: int = TOP) -> list[Load]:
    """The `count` heaviest by `by`, heaviest first; ties by name."""

    def weight(load: Load) -> float:
        return load.cpu if by is Sort.CPU else load.memory

    return sorted(found, key=lambda load: (-weight(load), load.name))[:count]


_TOP = {
    (Language.ES, Sort.CPU): "Más CPU",
    (Language.ES, Sort.MEMORY): "Más memoria",
    (Language.EN, Sort.CPU): "Top CPU",
    (Language.EN, Sort.MEMORY): "Top memory",
}
_NONE = {Language.ES: "No hay procesos que leer.", Language.EN: "No processes to read."}


def processes_text(heaviest: Sequence[Load], by: Sort, language: Language) -> str:
    """ "Más CPU: firefox 12 %, kitty 3 %" or "Top memory: firefox 2.1 GB, kitty 180 MB"."""
    if not heaviest:
        return _NONE[language]
    shown = (
        f"{load.name} "
        + (_percent(load.cpu, language) if by is Sort.CPU else _bytes(load.memory, language))
        for load in heaviest
    )
    return f"{_TOP[language, by]}: {', '.join(shown)}"


def _number(value: float, language: Language, digits: int = 1) -> str:
    text = f"{value:.{digits}f}"
    return text.replace(".", ",") if language is Language.ES else text


def _percent(value: float, language: Language) -> str:
    """Spanish spaces the sign (RAE); English does not."""
    rounded = f"{round(value)}"
    return f"{rounded} %" if language is Language.ES else f"{rounded}%"


def _usage(usage: Usage, language: Language) -> str:
    used, total = (_number(n / _GB, language) for n in (usage.used, usage.total))
    return f"{used}/{total} GB"


def _bytes(count: int, language: Language) -> str:
    if count >= _GB:
        return f"{_number(count / _GB, language)} GB"
    return f"{round(count / _MB)} MB"


def _duration(seconds: float) -> str:
    minutes = int(seconds) // 60
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days} d {hours} h"
    if hours:
        return f"{hours} h {minutes} min"
    return f"{minutes} min"
