"""Memory on hosts with transparent huge pages (D13: CT-1..CT-5) and the allocator's empty setting
(RC-8). The service and the CLI turn THP off for their own process where they set polars' allocator option, unless
VN_LEGAL_VALIDITY_THP keeps the host's setting; doctor uses the measured floors (416 MiB, 384 MiB with one CPU) and
loads the pack itself only with a margin above them. The THP calls are replaced here (these tests also run on macOS);
the containers of the fix report measure the real thing. Packs are synthetic."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from vn_legal_validity import _allocator, footprint, sysinfo
from vn_legal_validity.cli import main
from vn_legal_validity.commands import doctor
from vn_legal_validity.index import ValidityIndex

LAYER1 = footprint.PackSize(mib=14.6, documents=169_632, article_events=0)
LAYER2 = footprint.PackSize(mib=15.3, documents=169_653, article_events=88_974)


# ------------------------------------------------------------------------------- THP off for the process (D13)
class _Prctl:
    """prctl as the module calls it: records the calls, answers ``result``."""

    def __init__(self, result: int | None) -> None:
        self.result, self.calls = result, []

    def __call__(self, option: int, arg: int = 0) -> int | None:
        self.calls.append((option, arg))
        return self.result


@pytest.mark.parametrize(("platform", "late", "env", "result", "expected", "called"), [
    ("linux", False, {}, 0, "off", True),                                  # the default on Linux
    ("linux", False, {"VN_LEGAL_VALIDITY_THP": "off"}, 0, "off", True),
    ("linux", False, {"VN_LEGAL_VALIDITY_THP": "whatever"}, 0, "off", True),  # an unknown value: off, the safe side
    ("linux", False, {"VN_LEGAL_VALIDITY_THP": "system"}, 0, "system", False),
    ("linux", False, {"VN_LEGAL_VALIDITY_THP": " On "}, 0, "system", False),
    ("linux", False, {"VN_LEGAL_VALIDITY_THP": "1"}, 0, "system", False),
    ("linux", False, {}, -1, "unavailable", True),                         # seccomp, an old kernel
    ("linux", False, {}, None, "unavailable", True),                       # no C library with prctl
    ("linux", True, {}, 0, "late", False),                                  # a library process: left alone
    ("darwin", False, {}, 0, "unsupported", False),
    ("win32", False, {}, 0, "unsupported", False),
], ids=["default", "off", "unknown-value", "system", "on-spaced", "one", "refused", "no-libc", "late", "macos",
        "windows"])
def test_thp_is_turned_off_for_the_process_unless_the_operator_keeps_it(platform, late, env, result, expected,
                                                                          called) -> None:
    prctl = _Prctl(result)
    assert _allocator._thp(platform=platform, late=late, env=env, prctl=prctl) == expected
    assert prctl.calls == ([(_allocator.PR_SET_THP_DISABLE, 1)] if called else [])


def test_the_host_mode_is_the_bracketed_word(tmp_path) -> None:
    f = tmp_path / "enabled"
    for text, mode in (("[always] madvise never\n", "always"), ("always [madvise] never\n", "madvise"),
                       ("always madvise [never]\n", "never"), ("garbled\n", None), ("[]\n", None)):
        f.write_text(text, encoding="ascii")
        assert _allocator.thp_host(str(f)) == mode
    assert _allocator.thp_host(str(tmp_path / "missing")) is None


@pytest.mark.parametrize(("state", "host", "env", "status"), [
    ("off", "always", {}, "info"),
    ("system", "always", {"VN_LEGAL_VALIDITY_THP": "system"}, "warn"),
    ("system", "madvise", {"VN_LEGAL_VALIDITY_THP": "system"}, "info"),
    ("unavailable", "always", {}, "warn"),
    ("unavailable", "never", {}, "info"),
    ("late", "always", {}, "info"),
    ("unsupported", None, {}, "info"),
])
def test_doctor_warns_only_when_thp_stays_on_for_an_always_host(monkeypatch, state, host, env, status) -> None:
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    got, detail = _allocator.describe_thp(host, state=state)
    assert got == status, detail
    if status == "warn":
        assert "up to ~100 MiB" in detail


def test_the_cli_and_the_service_decide_thp_where_they_set_the_allocator_option() -> None:
    """In a fresh interpreter: the CLI's entry module decides (on this platform: "unsupported" off Linux), the library
    alone never imports the module, and a module imported after polars leaves the process alone ("late")."""
    probe = ("import sys; {imports}; m = sys.modules.get('vn_legal_validity._allocator'); "
             "print(m.THP if m else 'not imported')")
    env = {k: v for k, v in os.environ.items() if k not in (_allocator.ENV, _allocator.THP_ENV)}

    def run(imports: str) -> str:
        return subprocess.run([sys.executable, "-c", probe.format(imports=imports)], env=env, capture_output=True,
                              text=True, check=True).stdout.strip()

    here = "off" if sys.platform.startswith("linux") else "unsupported"
    assert run("import vn_legal_validity.cli") in (here, "unavailable")
    assert run("import vn_legal_validity.service") in (here, "unavailable")
    assert run("import vn_legal_validity.index") == "not imported"                  # the library is untouched
    assert run("import polars; import vn_legal_validity.service") == ("late" if here == "off" else here)


# ----------------------------------------------------------------------------------- RC-8: an empty setting
@pytest.mark.parametrize(("value", "tuned"), [(None, True), ("", False), ("dirty_decay_ms:0", True),
                                              ("narenas:2", False)])
def test_the_service_s_allocator_reading_follows_what_polars_applies(value, tuned) -> None:
    """An empty value is the operator's: polars then keeps its defaults, so nothing is given back (RC-8)."""
    env = {k: v for k, v in os.environ.items() if k != _allocator.ENV}
    if value is not None:
        env[_allocator.ENV] = value
    code = ("import json, vn_legal_validity._allocator as a; "
            "print(json.dumps([a.STATE, a.tuned(), a.service_tuned()]))")
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True).stdout
    state, got, service = json.loads(out)
    assert state == ("tuned" if value is None else "operator")
    assert (got, service) == (tuned, tuned)


def test_an_empty_setting_makes_doctor_count_the_untuned_needs(fused_pack, capsys, monkeypatch) -> None:
    monkeypatch.setattr(_allocator, "LATE", False)
    monkeypatch.setattr(_allocator, "ORIGINAL", "")
    _limit(monkeypatch, 8192, tuned=None)
    assert main(["doctor", "--pack", str(fused_pack), "--no-load", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    check = next(c for c in r["checks"] if c["check"] == "allocator")
    assert check["status"] == "warn" and "keeps freed memory" in check["detail"]
    size = footprint.pack_size(fused_pack)
    assert r["requirements"]["needs"] == {**footprint.needs(size, tuned=False),
                                          "minimum_limit_mib": footprint.floor_mib(size, tuned=False, cpus=18.0)}


# ------------------------------------------------------------------------- doctor at the floors (CT-1, CT-5)
def _limit(monkeypatch, mib: int, cpus: float = 18.0, *, tuned: bool | None = True) -> None:
    """A container with this memory limit and CPUs; ``tuned``: a service started here gives polars' freed memory back
    (as in the measured containers; None: this test process's own reading)."""
    if tuned is not None:
        monkeypatch.setattr(doctor._allocator, "service_tuned", lambda: tuned)
    monkeypatch.setattr(sysinfo, "memory", lambda root=Path("/"): {
        "total_mib": 7931, "available_mib": 7000, "cgroup_limit_mib": mib, "effective_mib": mib})
    monkeypatch.setattr(sysinfo, "cpus", lambda *a, **k: {
        "count": 18, "affinity": 18, "cgroup_quota": None if cpus >= 18 else cpus, "effective": cpus})


@pytest.mark.parametrize(("size", "cpus", "floor"), [(LAYER1, 18.0, 416), (LAYER2, 18.0, 416), (LAYER1, 1.0, 384),
                                                     (LAYER2, 1.0, 384), (LAYER2, 0.5, 384), (LAYER2, 2.0, 416),
                                                     (LAYER2, None, 416)],
                         ids=["L1-18", "L2-18", "L1-1", "L2-1", "L2-half", "L2-2", "L2-unknown"])
def test_the_smallest_limit_is_the_measured_floor(size, cpus, floor) -> None:
    assert footprint.floor_mib(size, cpus=cpus) == floor
    assert footprint.floor_mib(size, cpus=cpus, tuned=False) == floor + footprint.UNTUNED_EXTRA_MIB


@pytest.mark.parametrize(("limit", "cpus", "size", "loads"), [
    (416, 18.0, LAYER1, False), (416, 18.0, LAYER2, False),       # the floor: ready, the load skipped
    (479, 18.0, LAYER2, False), (480, 18.0, LAYER2, True),        # floor + margin: doctor loads it itself
    (384, 1.0, LAYER1, False), (384, 1.0, LAYER2, False), (448, 1.0, LAYER2, True),
], ids=["L1-416", "L2-416", "L2-479", "L2-480", "L1-384-1cpu", "L2-384-1cpu", "L2-448-1cpu"])
def test_doctor_is_ready_at_the_floor_and_loads_only_with_room(fused_pack, capsys, monkeypatch, limit, cpus, size,
                                                               loads) -> None:
    """CT-1: the floors serve, so doctor says ready there; CT-5: doctor was killed loading the pack at 416 MiB, so it
    loads only from the floor plus footprint.DOCTOR_LOAD_MARGIN_MIB and says why below it (an INFO line)."""
    monkeypatch.setattr(footprint, "pack_size", lambda d: size)
    loaded = []
    real = ValidityIndex.load

    def load(*a, **k):
        loaded.append(True)
        return real(*a, **k)

    monkeypatch.setattr(ValidityIndex, "load", load)
    _limit(monkeypatch, limit, cpus)
    assert main(["doctor", "--pack", str(fused_pack), "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    status = {c["check"]: c for c in r["checks"]}
    assert status["memory available"]["status"] == "warn"           # ready, under the 512 MiB with headroom
    assert bool(loaded) is loads
    if loads:
        assert status["memory"]["status"] == "pass" and r["memory_mib"] is not None
    else:
        room = footprint.floor_mib(size, cpus=cpus) + footprint.DOCTOR_LOAD_MARGIN_MIB
        assert status["load"]["status"] == "info" and f"only from {room:,} MiB" in status["load"]["detail"]
        assert "memory" not in status and r["memory_mib"] is None


def test_doctor_reports_the_huge_pages_check(fused_pack, capsys, monkeypatch) -> None:
    _limit(monkeypatch, 4096)
    assert main(["doctor", "--pack", str(fused_pack), "--no-load", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    check = next(c for c in r["checks"] if c["check"] == "huge pages")
    assert check["status"] in ("info", "warn") and r["requirements"]["huge_pages"]["process"] == _allocator.THP
    assert len("huge pages") <= doctor.CHECK_WIDTH


def test_a_python_without_ctypes_still_starts(monkeypatch) -> None:
    """A minimal Python built without ctypes: the module never fails the CLI's start (THP stays as the host has it)."""
    import builtins

    real = builtins.__import__

    def no_ctypes(name, *a, **k):
        if name == "ctypes":
            raise ImportError("no ctypes in this build")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_ctypes)
    monkeypatch.setattr(_allocator.sys, "platform", "linux")
    assert _allocator._prctl(_allocator.PR_GET_THP_DISABLE) is None
    assert _allocator._thp(platform="linux", late=False, env={}) == "unavailable"
    from vn_legal_validity import service

    service.release_memory()            # no ctypes: nothing to trim, no error


@pytest.mark.parametrize(("state", "host", "margin"), [
    ("off", "always", footprint.DOCTOR_LOAD_MARGIN_MIB), ("system", "always", footprint.DOCTOR_LOAD_MARGIN_THP_MIB),
    ("unavailable", "always", footprint.DOCTOR_LOAD_MARGIN_THP_MIB), ("system", "madvise", footprint.DOCTOR_LOAD_MARGIN_MIB),
    ("late", "always", footprint.DOCTOR_LOAD_MARGIN_MIB), ("unsupported", None, footprint.DOCTOR_LOAD_MARGIN_MIB)])
def test_doctor_s_load_margin_doubles_when_thp_stays_on_for_an_always_host(state, host, margin) -> None:
    """With the operator's VN_LEGAL_VALIDITY_THP=system on an `always` host, doctor's own load reached a 480 MiB limit in
    the containers (6 of 6 not killed, but at the limit): it loads from the floor + 128 MiB there."""
    assert doctor.load_margin_mib(host, state) == margin


def test_doctor_skips_its_load_at_480_mib_when_thp_stays_on(fused_pack, capsys, monkeypatch) -> None:
    monkeypatch.setattr(footprint, "pack_size", lambda d: LAYER2)
    monkeypatch.setattr(_allocator, "THP", "system")
    monkeypatch.setattr(_allocator, "thp_host", lambda *a: "always")
    monkeypatch.setattr(ValidityIndex, "load", lambda *a, **k: pytest.fail("loaded within the THP margin"))
    _limit(monkeypatch, 480)
    assert main(["doctor", "--pack", str(fused_pack), "--json"]) == 0
    status = {c["check"]: c for c in json.loads(capsys.readouterr().out)["checks"]}
    assert status["load"]["status"] == "info" and "only from 544 MiB" in status["load"]["detail"]
    assert status["huge pages"]["status"] == "warn"
