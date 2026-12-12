"""doctor and memory (CONS-9): the limit is checked against the pack's measured needs before the pack loads, each
check is printed as it completes (a process killed while loading has said everything before), and the needs count the
pack's rows. Every pack here is synthetic."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.synth_articles import write_article_pack
from vn_legal_validity import _allocator, footprint, sysinfo
from vn_legal_validity.cli import main
from vn_legal_validity.commands import doctor
from vn_legal_validity.index import ValidityIndex

LAYER2 = footprint.PackSize(15.25, footprint.MEASURED_DOCUMENTS, 82_595)     # the measured Layer 2 pack


def _limit(monkeypatch, mib: int, cpus: float = 18.0) -> None:
    """A container with this memory limit and CPUs (18: the measured machine; the floor differs with one CPU)."""
    monkeypatch.setattr(sysinfo, "memory", lambda root=Path("/"): {
        "total_mib": 8000, "available_mib": 7000, "cgroup_limit_mib": mib, "effective_mib": mib})
    monkeypatch.setattr(sysinfo, "cpus", lambda *a, **k: {
        "count": 18, "affinity": 18, "cgroup_quota": None if cpus >= 18 else cpus, "effective": cpus})


@pytest.fixture(scope="module")
def small_art_pack(fused_pack, tmp_path_factory) -> Path:
    return write_article_pack(fused_pack, tmp_path_factory.mktemp("mem") / "p", parses=[("C803", "A801", "parsed")],
                              changes=[("C803", "A801", "6", None, None, "repealed", "2025-01-01", "52"),
                                       ("C803", "A801", "8", "1", "b", "amended", "2025-01-01", "52")])


class Killed(BaseException):
    """What the kernel does to a process over its memory limit, as far as the output goes: nothing more is printed."""


def test_every_check_is_printed_before_the_pack_loads(fused_pack, capsys, monkeypatch) -> None:
    _limit(monkeypatch, 4096)
    seen = {}

    def killed_while_loading(*a, **k):
        seen.update(capsys.readouterr()._asdict())
        raise Killed

    monkeypatch.setattr(ValidityIndex, "load", killed_while_loading)
    with pytest.raises(Killed):
        main(["doctor", "--pack", str(fused_pack)])
    out = seen["out"]
    assert out.startswith("vn-legal-validity doctor\n")
    for check in ("python", "pack", "memory available", "allocator", "checksums", "article events"):
        assert f"  {check}" in out, check
    assert out.splitlines()[-1].startswith("  ....  load") and "stopped this process for memory" in out


def test_in_json_the_load_is_announced_on_stderr(fused_pack, capsys, monkeypatch) -> None:
    _limit(monkeypatch, 4096)
    assert main(["doctor", "--pack", str(fused_pack), "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["memory_mib"] > 0 and "loading the pack" in captured.err


def test_the_text_report_ends_with_the_verdict(fused_pack, capsys, monkeypatch) -> None:
    _limit(monkeypatch, 4096)
    assert main(["doctor", "--pack", str(fused_pack)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "vn-legal-validity doctor" and lines[-1] == "vn-legal-validity doctor: ready"
    assert any(ln.startswith("  PASS  memory           ") for ln in lines)       # one column for every check


def test_a_limit_under_the_measured_floor_fails_before_anything_loads(fused_pack, capsys, monkeypatch) -> None:
    """448 MiB killed every 0.3.2 and 0.4.0 run in the 2026-12-11 containers, doctor included (CONS-9): now doctor
    stops before loading when the limit is under the measured floor of the pack it would load (footprint.floor_mib:
    D13, CT-1)."""
    monkeypatch.setattr(footprint, "pack_size", lambda d: LAYER2)
    monkeypatch.setattr(ValidityIndex, "load", lambda *a, **k: pytest.fail("loaded although the limit is too low"))
    monkeypatch.setattr(doctor.freshness, "from_pack", lambda *a, **k: pytest.fail("read the tables"))
    need = footprint.floor_mib(LAYER2, tuned=_allocator.service_tuned(), cpus=18.0)
    _limit(monkeypatch, need - 32)
    assert main(["doctor", "--pack", str(fused_pack), "--json"]) == 1
    r = json.loads(capsys.readouterr().out)
    status = {c["check"]: c for c in r["checks"]}
    assert status["memory available"]["status"] == "fail" and f"needs ≥ {need:,} MiB" in status["memory available"]["detail"]
    assert "169,632 documents, 82,595 article events" in status["memory available"]["detail"]
    assert status["load"]["status"] == "info" and status["load"]["detail"].startswith("skipped: not enough memory")
    assert r["requirements"]["documents"] == 169_632 and r["requirements"]["article_events"] == 82_595


def test_the_needs_count_the_article_level_by_rows(small_art_pack, fused_pack) -> None:
    """The article files are small on disk and large in memory: rows, not bytes (CONS-8, PACK-9)."""
    size, plain = footprint.pack_size(small_art_pack), footprint.pack_size(fused_pack)
    assert size is not None and plain is not None and size.article_events == 2 and plain.article_events == 0
    assert size.documents > plain.documents > 0                     # rows of documents.parquet (the world adds some)
    layer1 = footprint.PackSize(14.56, footprint.MEASURED_DOCUMENTS, 0)
    for key in ("minimum_limit_mib", "reload_limit_mib"):
        assert footprint.needs(LAYER2)[key] > footprint.needs(layer1)[key]
    assert footprint.reload_extra_mib(LAYER2) - footprint.reload_extra_mib(layer1) == round(
        footprint.ARTICLE_RELOAD_MIB * 0.82595)
    # The smallest limit as measured (doctor's, D13 and CT-1) holds both packs: the article level adds to it only
    # beyond the article events of the measured Layer-2 pack, by rows.
    assert footprint.floor_mib(LAYER2) == footprint.floor_mib(layer1) == footprint.MIN_LIMIT_MIB
    bigger = footprint.PackSize(16.0, footprint.MEASURED_DOCUMENTS, footprint.MEASURED_ARTICLE_EVENTS + 200_000)
    assert footprint.floor_mib(bigger) == footprint.MIN_LIMIT_MIB + 2 * footprint.ARTICLE_MIB


def test_an_environment_value_that_keeps_freed_memory_is_a_warning_with_bigger_needs(fused_pack, capsys,
                                                                                     monkeypatch) -> None:
    _limit(monkeypatch, 8192)
    monkeypatch.setattr(_allocator, "ORIGINAL", "dirty_decay_ms:10000")
    monkeypatch.setattr(_allocator, "LATE", False)
    assert main(["doctor", "--pack", str(fused_pack), "--no-load", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    check = next(c for c in r["checks"] if c["check"] == "allocator")
    assert check["status"] == "warn" and "dirty_decay_ms:10000" in check["detail"]
    size = footprint.pack_size(fused_pack)
    assert r["requirements"]["needs"] == footprint.needs(size, tuned=False) != footprint.needs(size)
    monkeypatch.setattr(_allocator, "ORIGINAL", None)
    assert main(["doctor", "--pack", str(fused_pack), "--no-load", "--json"]) == 0
    check = next(c for c in json.loads(capsys.readouterr().out)["checks"] if c["check"] == "allocator")
    assert check["status"] == "info" and _allocator.CONF in check["detail"]
