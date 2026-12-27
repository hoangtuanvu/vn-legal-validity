"""vn-legal-validity doctor: is this install, on this machine, ready to serve?

Checks the Python version and the platform, the package and which extras are importable, what the machine offers
(memory, CPUs, disk; docs/requirements.md has the measured minimums), then the pack: found, of a supported format,
every file matching the manifest, how old its data is (a warning after 30 days), its article-level coverage when it
was built with --texts (information; a pack without it checks citations at the document level), and the peak memory
after loading it. Exit 1 when something blocks serving (no pack, an unreadable format, a changed file, too little
memory). The memory needs are the measured floors (footprint.py: 416 MiB for both measured packs, 384 MiB with one
CPU); doctor loads the pack itself only with a margin above them (footprint.DOCTOR_LOAD_MARGIN_MIB): below it the load
is skipped with an INFO line, since doctor's own process also verifies the checksums and reads the tables, and a load
at the floor was killed for memory (2026-12-11, CT-5).
``--no-load`` checks everything but loading the pack (for a machine that has not been sized yet).
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import platform
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

# _allocator comes before anything that imports polars (freshness, pack): it sets polars' allocator options
from vn_legal_validity import __version__, _allocator, footprint, freshness, sysinfo
from vn_legal_validity.dates import today
from vn_legal_validity.pack import (
    ARTICLE_FILES_DROPPED,
    PackError,
    article_files_dropped,
    article_summary,
    article_summary_text,
    find_pack,
    format_problem,
    packs_dir,
    read_manifest,
    verify,
)

EXTRAS = {"mcp": ("mcp",), "server": ("fastapi", "uvicorn"), "milvus": ("pymilvus",), "langchain": ("langchain",),
          "query": ("duckdb",)}
STALE_DAYS = 30
MEMORY_WARN_MIB = 1024
TESTED_PYTHON = ((3, 11), (3, 13))      # the CI matrix

# Memory needs come from footprint.py (measured; docs/requirements.md).
MIN_CPUS_COMFORTABLE = 0.5


def _peak_rss_mib() -> float | None:
    try:
        import resource
    except ImportError:          # not on Windows
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / 2**20 if sys.platform == "darwin" else peak / 2**10     # bytes on macOS, KiB on Linux


def _python_check(version: tuple[int, int] | None = None) -> tuple[str, str]:
    v = version or (sys.version_info[0], sys.version_info[1])
    shown = platform.python_version() if version is None else f"{v[0]}.{v[1]}"
    if v < TESTED_PYTHON[0]:
        return "fail", f"{shown}: Python ≥ 3.11 is required"
    if v > TESTED_PYTHON[1]:
        return "warn", f"{shown}: newer than the tested 3.11-3.13"
    return "pass", shown


def _platform_check(plat: str | None = None) -> tuple[str, str]:
    plat = plat or sys.platform
    if plat.startswith("linux"):
        return "pass", f"Linux {platform.machine()}"
    if plat == "darwin":
        return "pass", f"macOS {platform.machine()}"
    if plat == "win32":
        return "warn", ("Windows: not tested; no SIGHUP reload (use POST /admin/reload) and no peak-memory reading; "
                        "run the container on Linux for production")
    return "warn", f"{plat}: not tested"


def requirements(size: footprint.PackSize | float | None,
                 packs: Path) -> tuple[dict[str, Any], list[tuple[str, str, str]]]:
    """What the machine offers against what the pack needs (``size``: :func:`footprint.pack_size`, or the size on
    disk in MiB; None without a pack); the report part and its checks. The needs are the service's, which gives
    polars' freed memory back at once (:mod:`vn_legal_validity._allocator`), unless the environment says otherwise."""
    mem, cpu = sysinfo.memory(), sysinfo.cpus()
    tuned = _allocator.service_tuned()                        # what a service started here does
    needs = None
    if size is not None:     # the smallest limit is the measured floor (D13, CT-1); the others scale by rows
        needs = {**footprint.needs(size, tuned=tuned),
                 "minimum_limit_mib": footprint.floor_mib(size, tuned=tuned, cpus=cpu["effective"])}
    pack_mib = size.mib if isinstance(size, footprint.PackSize) else size
    disk = sysinfo.disk_free_mib(packs)
    part: dict[str, Any] = {"memory": mem, "cpus": cpu, "disk_free_mib": disk, "packs_dir": str(packs),
                            "needs": needs, "pack_mib": round(pack_mib, 1) if pack_mib is not None else None,
                            "documents": size.documents if isinstance(size, footprint.PackSize) else None,
                            "article_events": size.article_events if isinstance(size, footprint.PackSize) else None,
                            "allocator": {"state": _allocator.STATE, "gives_back": tuned},
                            "huge_pages": {"process": _allocator.THP, "host": _allocator.thp_host()}}
    checks: list[tuple[str, str, str]] = []
    eff = mem["effective_mib"]
    where = ("container limit" if mem["cgroup_limit_mib"] is not None and eff == mem["cgroup_limit_mib"]
             else "available" if mem["available_mib"] is not None else "physical")
    what = ""
    if isinstance(size, footprint.PackSize) and size.documents is not None:
        what = f" ({size.documents:,} documents" + (f", {size.article_events:,} article events)" if size.article_events
                                                    else ")")
    if needs is None:
        checks.append(("memory available", "info", f"{eff:,} MiB ({where})" if eff is not None else "unknown"))
    elif eff is None:
        checks.append(("memory available", "info", f"unknown on this platform; this pack{what} needs ≥ "
                       f"{needs['minimum_limit_mib']:,} MiB, {needs['recommended_limit_mib']:,} MiB recommended"))
    else:
        status = ("fail" if eff < needs["minimum_limit_mib"] else
                  "warn" if eff < needs["serve_limit_mib"] else "pass")
        reload_note = ("" if eff >= needs["reload_limit_mib"] else
                       f"; a hot reload needs ≥ {needs['reload_limit_mib']:,} MiB, so the service refuses it here: "
                       "change packs with a rolling update")
        checks.append(("memory available", status,
                       f"{eff:,} MiB ({where}); this pack{what} needs ≥ {needs['minimum_limit_mib']:,} MiB to load "
                       f"and serve, {needs['serve_limit_mib']:,} MiB to serve with headroom, "
                       f"{needs['recommended_limit_mib']:,} MiB recommended" + reload_note))
    checks.append(("allocator", "info" if tuned else "warn", _allocator.describe() + (
        "" if tuned else f": the limits above count {footprint.UNTUNED_EXTRA_MIB} MiB more for it; "
                         f"unset it, or set {_allocator.ENV}={_allocator.CONF}")))
    checks.append(("huge pages", *_allocator.describe_thp(part["huge_pages"]["host"])))
    ec = cpu["effective"]
    if ec is None:
        checks.append(("cpus", "info", "unknown"))
    else:
        checks.append(("cpus", "warn" if ec < MIN_CPUS_COMFORTABLE else "pass",
                       f"{ec:g} effective (count {cpu['count']}, container quota {cpu['cgroup_quota'] or 'none'})"
                       + ("; below 0.5 CPU the pack loads slowly and requests queue" if ec < MIN_CPUS_COMFORTABLE
                          else "")))
    if disk is None:
        checks.append(("disk", "info", f"free space unknown for {packs}"))
    else:
        need = int(round(3 * pack_mib)) + 16 if pack_mib is not None else None    # archive + staged + installed
        status = "warn" if need is not None and disk < need else "pass"
        checks.append(("disk", status, f"{disk:,} MiB free for packs in {packs}"
                       + (f"; pulling a pack this size needs ~{need:,} MiB" if need is not None else "")))
    return part, checks


def diagnose(pack_ref: str | None, *, load: bool = True, on_check: Callable[[dict[str, str]], None] | None = None,
             on_load: Callable[[str], None] | None = None) -> dict[str, Any]:
    """The report. ``on_check`` sees each check as it completes and ``on_load`` hears what is about to be loaded
    (``run`` prints them then: a process the kernel kills for memory while loading has said everything before)."""
    checks: list[dict[str, str]] = []

    def add(check: str, status: str, detail: str) -> None:
        checks.append({"check": check, "status": status, "detail": detail})
        if on_check is not None:
            on_check(checks[-1])

    add("python", *_python_check())
    add("platform", *_platform_check())
    add("package", "pass", f"vn-legal-validity {__version__}")
    extras = {name: all(importlib.util.find_spec(m) is not None for m in mods) for name, mods in EXTRAS.items()}
    add("extras", "info", ", ".join(f"{k} {'yes' if v else 'no'}" for k, v in extras.items()))
    report: dict[str, Any] = {"version": __version__, "python": platform.python_version(), "extras": extras,
                              "pack": None, "memory_mib": None, "requirements": None, "checks": checks}
    try:
        pack_dir = find_pack(pack_ref)
        m = read_manifest(pack_dir, check_format=False)
    except PackError as e:
        add("pack", "fail", str(e))
        part, reqs = requirements(None, packs_dir())
        report["requirements"] = part
        for c in reqs:
            add(*c)
        return report
    add("pack", "pass", f"{m.get('name')} ({pack_dir})")
    part, reqs = requirements(footprint.pack_size(pack_dir), pack_dir.parent)
    report["requirements"] = part
    for c in reqs:
        add(*c)
    snapshots = m.get("snapshots") or {}
    data_as_of = max(snapshots.values()) if snapshots else None
    age = (dt.date.fromisoformat(today()) - dt.date.fromisoformat(data_as_of)).days if data_as_of else None
    report["pack"] = {"name": m.get("name"), "dir": str(pack_dir), "format_version": m.get("format_version"),
                      "data_as_of": data_as_of, "age_days": age, "evidence_included": m.get("evidence_included")}
    if problem := format_problem(m):
        add("format", "fail", problem)
        return report
    add("format", "pass", f"format_version {m.get('format_version')}")
    problems = verify(pack_dir)
    add("checksums", "fail" if problems else "pass",
        "; ".join(problems) if problems else "every file matches the manifest")
    add("data age", "warn" if age is None or age > STALE_DAYS else "pass",
        f"data as of {data_as_of}, {age} days old" + (f": rebuild or pull a newer pack (over {STALE_DAYS} days)"
                                                       if age is None or age > STALE_DAYS else ""))
    report["freshness"] = None
    if problems:
        return report
    _articles_check(add, report, pack_dir, m)
    if isinstance(m.get("freshness"), dict):
        _freshness_check(add, report, freshness.estimate(m["freshness"], today()))
    if not load:
        if report["freshness"] is None:
            add("unseen endings", "info", "skipped: this pack predates the estimate and --no-load reads no table")
        add("load", "info", "skipped (--no-load)")
        return report
    if any(c["check"] == "memory available" and c["status"] == "fail" for c in checks):
        if report["freshness"] is None:      # reading the tables for it could be what the limit cannot hold
            add("unseen endings", "info", "skipped: not enough memory to read the pack's tables")
        add("load", "info", "skipped: not enough memory to load the pack safely (the limit is checked first, so "
            "the kernel does not stop this process half way)")
        return report
    if (short := _load_room(report)) is not None:
        if report["freshness"] is None:
            add("unseen endings", "info", "skipped: too close to the memory limit to read the pack's tables here")
        add("load", "info", short)
        return report
    if report["freshness"] is None:
        try:
            _freshness_check(add, report, freshness.estimate(freshness.from_pack(pack_dir, m), today()))
        except (PackError, OSError, ValueError, KeyError) as e:
            add("unseen endings", "info", f"not estimated: {e}")
    from vn_legal_validity.index import ValidityIndex

    if on_load is not None:
        needs = (report["requirements"] or {}).get("needs") or {}
        on_load(f"loading the pack (it needs ≥ {needs.get('minimum_limit_mib', '?')} MiB); if nothing follows, the "
                "kernel stopped this process for memory")
    try:
        idx = ValidityIndex.load(pack_dir)
    except PackError as e:
        add("load", "fail", str(e))
        return report
    rss = _peak_rss_mib()
    report["memory_mib"] = round(rss, 1) if rss is not None else None
    add("memory", "warn" if rss is not None and rss > MEMORY_WARN_MIB else "pass",
        f"peak RSS while loading {idx.info()['documents']:,} documents (steady state is lower): "
        + (f"{rss:.0f} MiB" if rss is not None else "unknown on this platform"))
    return report


def _load_room(report: dict[str, Any]) -> str | None:
    """Why doctor does not load the pack itself although the limit holds the service (None: it may): the limit is
    under the smallest limit plus :data:`footprint.DOCTOR_LOAD_MARGIN_MIB`. doctor's process verifies the checksums
    and reads the tables before it loads, so it peaks higher than the service (CT-5: killed at 416 MiB with huge pages on)."""
    req = report.get("requirements") or {}
    needs, eff = req.get("needs"), (req.get("memory") or {}).get("effective_mib")
    if not needs or eff is None:
        return None
    room = needs["minimum_limit_mib"] + load_margin_mib((req.get("huge_pages") or {}).get("host"))
    if eff >= room:
        return None
    return (f"skipped: {eff:,} MiB holds the service (≥ {needs['minimum_limit_mib']:,} MiB), but doctor loads the pack "
            f"itself only from {room:,} MiB (it verifies and reads the files first, so its own peak is higher); "
            "start the service, or give doctor more memory to measure the load")


def load_margin_mib(host: str | None, state: str | None = None) -> int:
    """How far above the smallest limit doctor loads the pack itself: footprint.DOCTOR_LOAD_MARGIN_MIB, doubled when
    transparent huge pages stay on for this process (``state``: :data:`_allocator.THP`) on a host whose mode is
    ``always``, where its load reached a 480 MiB limit (D13, CT-5)."""
    state = _allocator.THP if state is None else state
    if host == "always" and state in ("system", "unavailable"):
        return footprint.DOCTOR_LOAD_MARGIN_THP_MIB
    return footprint.DOCTOR_LOAD_MARGIN_MIB


def _articles_check(add: Any, report: dict[str, Any], pack_dir: Path, m: dict[str, Any]) -> None:
    """Article-level coverage (pack build --texts), from the manifest; a pack without it checks citations at the
    document level only (a caution for an article of a partly changed document), which is not a failure."""
    try:
        s = article_summary(pack_dir, m)
    except Exception as e:  # a listed file that cannot be read: the check says so, the pack still serves
        report["articles"] = None
        add("article events", "warn", f"the article-level files cannot be read ({type(e).__name__}: {e}); "
            "citations are checked at the document level only")
        return
    report["articles"] = s
    if s is None and article_files_dropped(m):
        add("article events", "warn", ARTICLE_FILES_DROPPED)
        return
    add("article events", "info", article_summary_text(s) if s is not None else
        "none: built without --texts, so citations are checked at the document level only")


def _freshness_check(add: Any, report: dict[str, Any], est: dict[str, Any]) -> None:
    report["freshness"] = est
    add("unseen endings", "info", freshness.text(est).replace("estimated documents ended since then: ", "") +
        " (documents that probably ended after the data dates without this pack knowing; freshness.py)")


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    parser.add_argument("--pack", help="path or name (default: $VN_LEGAL_VALIDITY_PACK, else the newest local pack)")
    parser.add_argument("--no-load", action="store_true",
                        help="check everything but loading the pack (a machine that is not sized yet)")
    parser.add_argument("--json", action="store_true", help="the report as JSON")


CHECK_WIDTH = 16       # the longest check name ("memory available"): lines are printed before the last one is known


def _line(c: dict[str, str]) -> None:
    print(f"  {c['status'].upper():4s}  {c['check'].ljust(CHECK_WIDTH)}  {c['detail']}", flush=True)


def run(args: argparse.Namespace, name: str) -> int:
    if not args.json:
        print("vn-legal-validity doctor", flush=True)
    report = diagnose(args.pack, load=not args.no_load, on_check=None if args.json else _line,
                      on_load=(lambda text: print(f"vn-legal-validity doctor: {text}", file=sys.stderr, flush=True))
                      if args.json else (lambda text: _line({"status": "....", "check": "load", "detail": text})))
    blocking = any(c["status"] == "fail" for c in report["checks"])
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(f"vn-legal-validity doctor: {'not ready' if blocking else 'ready'}")
    return 1 if blocking else 0
