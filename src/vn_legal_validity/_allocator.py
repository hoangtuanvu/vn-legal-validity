"""polars' memory allocator, told to give freed memory back at once, and transparent huge pages turned off for the
process (the services, ``doctor`` and the CLI's commands).

polars allocates with jemalloc (``dirty_decay_ms:500,muzzy_decay_ms:1000`` by default, set by polars itself). An
idle process still keeps much of what polars' threads (about three per CPU) freed while a pack loaded: each thread's
arena holds its own freed pages, and the small amounts left in many arenas are not purged. ``dirty_decay_ms:0`` makes
every freed page go back at once. Measured in Linux containers with 18 CPUs and the 2026-12 packs (footprint.py,
docs/requirements.md): the smallest limit that serves 576 -> 416 MiB, that survives a hot reload 864 -> 640 MiB (the
Layer 2 pack), a load's peak 665 -> 463 MiB, settled 25-80 MiB less; a check's latency unchanged (requests do not use
polars), the load's time too.

jemalloc reads ``_RJEM_MALLOC_CONF`` once, when polars loads; polars puts its defaults first and the environment's
value after them, and the last value of an option wins. This module is imported before polars by the modules that load
a pack in a process of their own (service.py, for ``serve`` and ``mcp``; commands/doctor.py; cli.py for every
command): it sets the variable unless the environment already has it (an operator's value wins, an empty one too:
polars then keeps its defaults) and records what applies. Imported after polars it changes nothing, not even the
environment of child processes.

Transparent huge pages (THP): on a Linux host whose THP mode is ``always`` (the default of many distributions and of
Docker Desktop's VM) the kernel backs the process's heap with 2 MiB pages when it has them free, and a page is
resident whole: the settled service measured 369-425 MiB instead of ~323, and the hot reload, ``selftest`` and
``doctor`` were killed at limits that pass without them (measured 2026-12-11, CT-2..CT-5). On Linux this module turns THP off for
its own process where it sets the allocator option (``prctl(PR_SET_THP_DISABLE)``: this process and the processes it
starts; the host's setting and other processes are untouched), unless ``VN_LEGAL_VALIDITY_THP=system`` (or ``on``)
keeps the host's setting. The library (an adopter's own process) never imports this module, so it is untouched.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping

ENV = "_RJEM_MALLOC_CONF"
CONF = "dirty_decay_ms:0,muzzy_decay_ms:0"
LATE = "polars" in sys.modules                           # polars loaded first: its options are fixed already
ORIGINAL = None if LATE else os.environ.get(ENV)          # the environment's own value, before this module

THP_ENV = "VN_LEGAL_VALIDITY_THP"                          # "system" (or on, keep, 1, true, yes): the host's THP setting
THP_KEEP = frozenset({"system", "on", "keep", "1", "true", "yes"})
THP_HOST_FILE = "/sys/kernel/mm/transparent_hugepage/enabled"
PR_SET_THP_DISABLE = 41                                   # linux/prctl.h (kernel 3.15+)
PR_GET_THP_DISABLE = 42


def _tune() -> str:
    if LATE:
        return "late"               # polars came first: what it read decides (polars' defaults, or an operator's)
    if ORIGINAL is not None:
        return "operator"           # the image, the chart or a person set it (even to ""): theirs decides
    os.environ[ENV] = CONF
    return "tuned"


STATE = _tune()     # "tuned" (set here), "operator" (set before this process started) or "late" (polars came first)


def thp_kept(env: Mapping[str, str] | None = None) -> bool:
    """Whether the operator keeps the host's THP setting for this process (``VN_LEGAL_VALIDITY_THP=system``)."""
    value = (os.environ if env is None else env).get(THP_ENV, "")
    return value.strip().lower() in THP_KEEP


def _prctl(option: int, arg: int = 0) -> int | None:
    """``prctl(option, arg, 0, 0, 0)``'s result, or None when it cannot be called (not Linux, no C library)."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        return int(libc.prctl(option, arg, 0, 0, 0))
    except (ImportError, OSError, AttributeError, TypeError, ValueError):   # no ctypes, no C library, no prctl
        return None


def _thp(*, platform: str | None = None, late: bool | None = None, env: Mapping[str, str] | None = None,
         prctl: Callable[[int, int], int | None] = _prctl) -> str:
    """Turn THP off for this process where this module sets the allocator option; what applies: "off" (turned off
    here), "system" (the operator keeps the host's setting), "late" (polars came first: a library process, left as
    it is), "unsupported" (not Linux) or "unavailable" (prctl refused or missing). The arguments replace this
    process's platform, :data:`LATE`, environment and prctl (tests)."""
    if not (sys.platform if platform is None else platform).startswith("linux"):
        return "unsupported"
    if LATE if late is None else late:
        return "late"
    if thp_kept(env):
        return "system"
    return "off" if prctl(PR_SET_THP_DISABLE, 1) == 0 else "unavailable"


THP = _thp()    # "off", "system", "late", "unsupported" or "unavailable": transparent huge pages for this process


def thp_host(path: str = THP_HOST_FILE) -> str | None:
    """The host's THP mode (``always``, ``madvise`` or ``never``: the bracketed word of the kernel's file), or None
    when it cannot be read (not Linux, no such file)."""
    try:
        with open(path, encoding="ascii") as f:
            text = f.read()
    except (OSError, ValueError):
        return None
    start, end = text.find("["), text.find("]")
    if not 0 <= start < end:
        return None
    return text[start + 1:end].strip() or None


def thp_disabled() -> bool | None:
    """Whether THP is off for this process now (``prctl(PR_GET_THP_DISABLE)``), or None when that cannot be told."""
    got = _prctl(PR_GET_THP_DISABLE)
    return None if got is None or got < 0 else got == 1


def gives_back(value: str | None) -> bool:
    """Whether a ``_RJEM_MALLOC_CONF`` value gives freed memory back at once (its last ``dirty_decay_ms`` is 0)."""
    if not value:
        return False
    options = dict(part.split(":", 1) for part in value.replace(" ", "").split(",") if ":" in part)
    return options.get("dirty_decay_ms") == "0"


def _applied() -> str:
    """The value polars reads in a process this module tuned or left alone: the operator's own, even an empty one
    (polars then keeps its defaults), else :data:`CONF`."""
    return ORIGINAL if ORIGINAL is not None else CONF


def tuned() -> bool:
    """Whether this process's polars gives freed memory back at once."""
    return gives_back(os.environ.get(ENV)) if STATE == "late" else gives_back(_applied())


def service_tuned() -> bool:
    """Whether a service started in this environment would: it sets :data:`CONF` itself unless the environment has
    its own value (an empty value included)."""
    return gives_back(_applied()) if not LATE else tuned()


def describe() -> str:
    """One line for doctor: what a service started in this environment does."""
    if LATE:
        return f"{ENV}={os.environ.get(ENV, '')} (polars was loaded before vn-legal-validity could set it)"
    if ORIGINAL is None:
        return f"polars gives freed memory back at once ({ENV}={CONF}, set by vn-legal-validity)"
    return f"{ENV}={ORIGINAL} (set in the environment" + (")" if gives_back(ORIGINAL) else
                                                          ": polars keeps freed memory for a while)")


def describe_thp(host: str | None, *, state: str | None = None) -> tuple[str, str]:
    """doctor's ``huge pages`` check: (status, detail) for a service started in this environment (``host``: the
    host's mode, :func:`thp_host`; ``state``: what this process did, :data:`THP` by default). A warning only when THP
    stays on for the process on a host whose mode is ``always``: the measured limits assume them off."""
    state = THP if state is None else state
    where = f"the host's mode is {host}" if host else "the host's mode is unknown"
    worse = ("the service's resident memory can be up to ~100 MiB above the measured figures, so a hot reload or a "
             "one-shot command can be killed at the documented limits")
    if state == "unsupported":
        return "info", "not Linux: nothing to turn off"
    if state == "late":
        return "info", f"left as they are (polars was loaded before vn-legal-validity); {where}"
    if state == "system":
        value = os.environ.get(THP_ENV, "").strip()
        if host == "always":
            return "warn", f"kept on ({THP_ENV}={value}) and {where}: {worse}; unset {THP_ENV}"
        return "info", f"the host's setting is kept ({THP_ENV}={value}); {where}"
    if state == "unavailable":
        if host == "always":
            return "warn", f"could not be turned off for this process (prctl refused) and {where}: {worse}"
        return "info", f"could not be turned off for this process (prctl refused); {where}"
    return "info", f"off for the service's process (prctl; {THP_ENV}=system keeps the host's setting); {where}"
