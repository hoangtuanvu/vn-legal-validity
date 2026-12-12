"""Machine probes (sysinfo), the doctor's requirements checks and the platform guards.

Probes read a fake /proc and /sys tree; nothing here depends on the machine running the tests."""

from __future__ import annotations

import json
import signal
import sys
from pathlib import Path

from vn_legal_validity import footprint, sysinfo
from vn_legal_validity.cli import main
from vn_legal_validity.commands import doctor


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return tmp_path


def test_cgroup_v2_and_v1_memory_limits(tmp_path) -> None:
    v2 = _tree(tmp_path / "v2", {"sys/fs/cgroup/memory.max": "536870912\n"})
    assert sysinfo.cgroup_memory_limit_mib(v2) == 512
    assert sysinfo.cgroup_memory_limit_mib(_tree(tmp_path / "v2max", {"sys/fs/cgroup/memory.max": "max\n"})) is None
    v1 = _tree(tmp_path / "v1", {"sys/fs/cgroup/memory/memory.limit_in_bytes": "1073741824"})
    assert sysinfo.cgroup_memory_limit_mib(v1) == 1024
    v1_unlimited = _tree(tmp_path / "v1u", {"sys/fs/cgroup/memory/memory.limit_in_bytes": str(2**63 - 4096)})
    assert sysinfo.cgroup_memory_limit_mib(v1_unlimited) is None
    assert sysinfo.cgroup_memory_limit_mib(tmp_path / "nothing") is None


def test_effective_memory_is_the_tighter_of_the_limit_and_what_is_available(tmp_path) -> None:
    root = _tree(tmp_path, {"proc/meminfo": "MemTotal: 8000000 kB\nMemAvailable: 2048000 kB\n",
                            "sys/fs/cgroup/memory.max": str(512 * 2**20)})
    m = sysinfo.memory(root)
    assert m["available_mib"] == 2000 and m["cgroup_limit_mib"] == 512 and m["effective_mib"] == 512
    loose = _tree(tmp_path / "loose", {"proc/meminfo": "MemAvailable: 1024000 kB\n",
                                       "sys/fs/cgroup/memory.max": "max"})
    assert sysinfo.memory(loose)["effective_mib"] == 1000


def test_cpu_quota_v2_v1_and_none(tmp_path) -> None:
    assert sysinfo.cgroup_cpu_quota(_tree(tmp_path / "a", {"sys/fs/cgroup/cpu.max": "50000 100000"})) == 0.5
    assert sysinfo.cgroup_cpu_quota(_tree(tmp_path / "b", {"sys/fs/cgroup/cpu.max": "max 100000"})) is None
    v1 = _tree(tmp_path / "c", {"sys/fs/cgroup/cpu/cpu.cfs_quota_us": "200000",
                                "sys/fs/cgroup/cpu/cpu.cfs_period_us": "100000"})
    assert sysinfo.cgroup_cpu_quota(v1) == 2.0
    unlimited = _tree(tmp_path / "d", {"sys/fs/cgroup/cpu/cpu.cfs_quota_us": "-1",
                                       "sys/fs/cgroup/cpu/cpu.cfs_period_us": "100000"})
    assert sysinfo.cgroup_cpu_quota(unlimited) is None
    c = sysinfo.cpus(_tree(tmp_path / "e", {"sys/fs/cgroup/cpu.max": "50000 100000"}))
    assert c["cgroup_quota"] == 0.5 and c["effective"] == 0.5


def test_disk_free_uses_the_nearest_existing_parent(tmp_path) -> None:
    free = sysinfo.disk_free_mib(tmp_path / "not" / "yet" / "there")
    assert isinstance(free, int) and free > 0


def test_needs_scale_with_the_pack_and_never_fall_below_the_base() -> None:
    at = footprint.needs(footprint.MEASURED_PACK_MIB)
    assert at == {"minimum_limit_mib": footprint.MIN_LIMIT_MIB, "serve_limit_mib": footprint.SERVE_LIMIT_MIB,
                  "reload_limit_mib": footprint.RELOAD_LIMIT_MIB,
                  "recommended_limit_mib": footprint.RECOMMENDED_LIMIT_MIB}
    tiny, big = footprint.needs(0.1), footprint.needs(4 * footprint.MEASURED_PACK_MIB)
    assert tiny["minimum_limit_mib"] > footprint.BASE_MIB and tiny["reload_limit_mib"] > tiny["minimum_limit_mib"]
    assert all(big[k] > at[k] for k in at)
    assert footprint.reload_extra_mib(footprint.MEASURED_PACK_MIB) == footprint.RELOAD_EXTRA_MIB
    assert footprint.round_up(681) == 704 and footprint.round_up(768) == 768


def test_the_measured_limits_match_the_reload_measurements() -> None:
    """The settled service plus a reload's extra: over the highest limit at which a reload was killed, within the
    smallest that survived (Layer 1, footprint.py's measurements)."""
    settled = footprint.MEASURED_SETTLED_MIB
    assert settled + footprint.RELOAD_EXTRA_MIB > footprint.RELOAD_LIMIT_MIB - 32
    assert settled + footprint.RELOAD_EXTRA_MIB <= footprint.RELOAD_LIMIT_MIB


def _holder(tmp_path: Path):
    from vn_legal_validity import service

    return service.IndexHolder(object(), loader=lambda ref: object(), pack_ref=str(tmp_path))


def test_a_reload_that_would_not_fit_is_refused_and_the_pack_keeps_serving(tmp_path, monkeypatch) -> None:
    from vn_legal_validity import service

    settled = footprint.MEASURED_SETTLED_MIB
    monkeypatch.setattr(service._allocator, "tuned", lambda: True)          # as in the service's own process
    monkeypatch.setattr(service.sysinfo, "cgroup_memory_limit_mib", lambda root=Path("/"): 512)
    monkeypatch.setattr(service, "_rss_bytes", lambda: settled * 2**20)
    monkeypatch.setattr(service.footprint, "pack_size", lambda d: footprint.PackSize(footprint.MEASURED_PACK_MIB,
                                                                                      footprint.MEASURED_DOCUMENTS))
    monkeypatch.setattr("vn_legal_validity.pack.find_pack", lambda ref=None: Path(str(ref)))
    holder = _holder(tmp_path)
    before = holder.current
    result = holder.reload()
    assert result["ok"] is False and "not enough memory for a hot reload" in result["error"]
    raise_to = footprint.round_up(settled + footprint.RELOAD_EXTRA_MIB)
    assert f"{raise_to:,} MiB" in result["error"] and holder.current is before and holder.reloads == {"ok": 0, "error": 1}


def test_a_reload_that_fits_or_cannot_be_judged_goes_ahead(tmp_path, monkeypatch) -> None:
    from vn_legal_validity import service

    monkeypatch.setattr(service._allocator, "tuned", lambda: True)
    monkeypatch.setattr(service, "_rss_bytes", lambda: footprint.MEASURED_SETTLED_MIB * 2**20)
    monkeypatch.setattr(service.footprint, "pack_size", lambda d: footprint.PackSize(footprint.MEASURED_PACK_MIB,
                                                                                      footprint.MEASURED_DOCUMENTS))
    monkeypatch.setattr("vn_legal_validity.pack.find_pack", lambda ref=None: Path(str(ref)))
    for limit in (footprint.RELOAD_LIMIT_MIB, None):         # enough, or no container limit at all
        monkeypatch.setattr(service.sysinfo, "cgroup_memory_limit_mib", lambda root=Path("/"), v=limit: v)
        assert _holder(tmp_path).reload()["ok"] is True
    monkeypatch.setattr(service.sysinfo, "cgroup_memory_limit_mib", lambda root=Path("/"): 512)
    monkeypatch.setenv(service.RELOAD_GUARD_ENV, "0")       # the operator turned the guard off
    assert _holder(tmp_path).reload()["ok"] is True


def _status(report: dict) -> dict[str, str]:
    return {c["check"]: c["status"] for c in report["checks"]}


def test_too_little_memory_fails_and_skips_loading(fused_pack, capsys, monkeypatch) -> None:
    monkeypatch.setattr(sysinfo, "memory", lambda root=Path("/"): {
        "total_mib": 100, "available_mib": 90, "cgroup_limit_mib": 100, "effective_mib": 90})
    code = main(["doctor", "--pack", str(fused_pack), "--json"])
    r = json.loads(capsys.readouterr().out)
    s = _status(r)
    assert code == 1 and s["memory available"] == "fail" and s["load"] == "info" and "memory" not in s
    assert r["requirements"]["needs"]["minimum_limit_mib"] > footprint.BASE_MIB


def test_enough_memory_passes_and_no_load_skips_only_the_load(fused_pack, capsys, monkeypatch) -> None:
    monkeypatch.setattr(sysinfo, "memory", lambda root=Path("/"): {
        "total_mib": 65536, "available_mib": 60000, "cgroup_limit_mib": None, "effective_mib": 60000})
    code = main(["doctor", "--pack", str(fused_pack), "--no-load", "--json"])
    r = json.loads(capsys.readouterr().out)
    s = _status(r)
    assert code == 0 and s["memory available"] == "pass" and s["load"] == "info" and "memory" not in s
    assert s["cpus"] in ("pass", "warn") and s["disk"] in ("pass", "warn", "info")


def test_python_and_platform_checks() -> None:
    assert doctor._python_check((3, 10))[0] == "fail"
    assert doctor._python_check((3, 11))[0] == doctor._python_check((3, 13))[0] == "pass"
    assert doctor._python_check((3, 14))[0] == "warn"
    status, detail = doctor._platform_check("win32")
    assert status == "warn" and "POST /admin/reload" in detail
    assert doctor._platform_check("linux")[0] == doctor._platform_check("darwin")[0] == "pass"


def test_no_sighup_means_no_signal_reload(monkeypatch) -> None:
    """Windows has no SIGHUP: the service starts anyway and reloads only through /admin/reload."""
    from vn_legal_validity import service

    monkeypatch.delattr(signal, "SIGHUP", raising=False)
    assert service.install_reload_signal(object()) is False


def test_no_resource_module_degrades_to_unknown(monkeypatch) -> None:
    """Windows has no `resource` module: peak memory is reported as unknown, never a crash."""
    monkeypatch.setitem(sys.modules, "resource", None)
    assert doctor._peak_rss_mib() is None
    from vn_legal_validity import service

    if not Path("/proc/self/statm").exists():                  # Linux reads /proc first
        assert service._rss_bytes() is None
