"""What the machine or container offers: memory, CPUs and disk (for `doctor`).

Standard library only. Every probe returns None where the platform cannot tell: cgroup files exist only on Linux,
``MemAvailable`` only in Linux's /proc, ``sysconf`` only on POSIX, ``GlobalMemoryStatusEx`` only on Windows (that
branch is untested here). Paths take a ``root`` so tests can point them at a fake tree.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

MiB = 2**20
_UNLIMITED = 2**60      # cgroup v1 reports "no limit" as a huge number


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None


def cgroup_memory_limit_mib(root: Path = Path("/")) -> int | None:
    """The container's memory limit (cgroup v2 ``memory.max``, else v1 ``memory.limit_in_bytes``), or None."""
    for rel in ("sys/fs/cgroup/memory.max", "sys/fs/cgroup/memory/memory.limit_in_bytes"):
        text = _read(root / rel)
        if text is None:
            continue
        if text == "max" or not text.isdigit():
            return None
        value = int(text)
        return None if value >= _UNLIMITED else value // MiB
    return None


def available_memory_mib(root: Path = Path("/")) -> int | None:
    """Linux's ``MemAvailable`` (what can be allocated without swapping), or None elsewhere."""
    text = _read(root / "proc/meminfo")
    if not text:
        return None
    for line in text.splitlines():
        if line.startswith("MemAvailable:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) // 1024          # kB
    return None


def total_memory_mib() -> int | None:
    """Physical memory: ``sysconf`` on POSIX, ``GlobalMemoryStatusEx`` on Windows; None if neither answers."""
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // MiB
    except (AttributeError, ValueError, OSError):
        pass
    if sys.platform == "win32":                       # pragma: no cover - not testable on POSIX
        try:
            import ctypes

            class _Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            status = _Status()
            status.dwLength = ctypes.sizeof(_Status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
                return int(status.ullTotalPhys) // MiB
        except Exception:                             # any failure: the platform cannot tell
            return None
    return None


def memory(root: Path = Path("/")) -> dict[str, int | None]:
    """Total, available and cgroup limit in MiB, and the effective amount a process can count on."""
    total = total_memory_mib() if root == Path("/") else None
    available = available_memory_mib(root)
    limit = cgroup_memory_limit_mib(root)
    candidates = [x for x in (limit, available if available is not None else total) if x is not None]
    return {"total_mib": total, "available_mib": available, "cgroup_limit_mib": limit,
            "effective_mib": min(candidates) if candidates else None}


def cgroup_cpu_quota(root: Path = Path("/")) -> float | None:
    """CPUs granted by the container's quota (cgroup v2 ``cpu.max``, else v1 cfs quota/period), or None."""
    text = _read(root / "sys/fs/cgroup/cpu.max")
    if text:
        parts = text.split()
        if len(parts) == 2 and parts[0] != "max" and parts[0].isdigit() and parts[1].isdigit() and int(parts[1]):
            return round(int(parts[0]) / int(parts[1]), 2)
        return None
    quota, period = _read(root / "sys/fs/cgroup/cpu/cpu.cfs_quota_us"), _read(root / "sys/fs/cgroup/cpu/cpu.cfs_period_us")
    if quota and period and quota.lstrip("-").isdigit() and period.isdigit() and int(quota) > 0 and int(period):
        return round(int(quota) / int(period), 2)
    return None


def cpus(root: Path = Path("/")) -> dict[str, float | int | None]:
    """CPU count, the CPUs this process may run on, the container quota, and the effective number."""
    count = os.cpu_count()
    affinity = None
    if root == Path("/") and hasattr(os, "sched_getaffinity"):
        try:
            affinity = len(os.sched_getaffinity(0))
        except OSError:
            affinity = None
    quota = cgroup_cpu_quota(root)
    candidates = [float(x) for x in (affinity or count, quota) if x]
    return {"count": count, "affinity": affinity, "cgroup_quota": quota,
            "effective": min(candidates) if candidates else None}


def disk_free_mib(path: str | os.PathLike[str]) -> int | None:
    """Free space on the file system that holds ``path`` (or its nearest existing parent)."""
    p = Path(path).expanduser()
    for candidate in (p, *p.parents):
        if candidate.exists():
            try:
                return shutil.disk_usage(candidate).free // MiB
            except OSError:
                return None
    return None
