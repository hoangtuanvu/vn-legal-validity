"""The hot-reload guard counts the pack by rows, the article level included (CONS-8): what it adds to the process is
footprint.py's measurement, for the allocator options the process runs with."""

from __future__ import annotations

from pathlib import Path

import pytest

from vn_legal_validity import footprint, service

LAYER1 = footprint.PackSize(14.56, footprint.MEASURED_DOCUMENTS, 0)
LAYER2 = footprint.PackSize(15.25, footprint.MEASURED_DOCUMENTS, 82_595)


@pytest.fixture
def guard(monkeypatch):
    """reload_headroom_problem for a container limit, a resident set, a pack and the allocator's state."""
    monkeypatch.setattr("vn_legal_validity.pack.find_pack", lambda ref=None: Path(str(ref)))

    def problem(limit: int, rss_mib: float, size: footprint.PackSize, *, tuned: bool = True) -> str | None:
        monkeypatch.setattr(service.sysinfo, "cgroup_memory_limit_mib", lambda root=Path("/"): limit)
        monkeypatch.setattr(service, "_rss_bytes", lambda: int(rss_mib * 2**20))
        monkeypatch.setattr(service.footprint, "pack_size", lambda d: size)
        monkeypatch.setattr(service._allocator, "tuned", lambda: tuned)
        return service.reload_headroom_problem("/packs/current")

    return problem


def test_layer1_reloads_from_its_measured_floor(guard) -> None:
    """640 MiB: the smallest limit at which a reload of the Layer 1 pack survived (the service settled at ~323 MiB)."""
    assert guard(footprint.RELOAD_LIMIT_MIB, footprint.MEASURED_SETTLED_MIB, LAYER1) is None
    refused = guard(footprint.RELOAD_LIMIT_MIB - 32, footprint.MEASURED_SETTLED_MIB, LAYER1)
    assert refused is not None and "raise the limit to at least 640 MiB" in refused


def test_the_article_level_counts_by_rows(guard) -> None:
    """The article files are 0.7 MiB on disk: by bytes the guard saw almost nothing of them (CONS-8). By rows the
    Layer 2 pack needs more than Layer 1 from the same resident set."""
    settled = 344                                     # the Layer 2 service, settled (the median of 20 runs)
    need = footprint.reload_extra_mib(LAYER2)
    assert need > footprint.reload_extra_mib(LAYER1) and need == round(footprint.RELOAD_EXTRA_MIB
                                                                       + footprint.ARTICLE_RELOAD_MIB * 0.82595)
    assert guard(704, settled, LAYER2) is None
    assert guard(672, settled, LAYER2) is not None


def test_cons_8_the_reload_that_killed_the_service_at_768_is_refused(guard) -> None:
    """CONS-8: polars' default allocator options, the Layer 2 service at 459 MiB, a 768 MiB limit: the old guard
    computed 459 + 288 = 747 and let the reload through, and the kernel killed the service. Now it is refused; with
    the service's own allocator options the same pack settles at ~344 MiB and the reload fits."""
    refused = guard(768, 459, LAYER2, tuned=False)
    assert refused is not None and "not enough memory for a hot reload" in refused
    assert guard(768, 344, LAYER2, tuned=True) is None


def test_an_unknown_limit_or_pack_never_blocks_a_reload(guard, monkeypatch) -> None:
    monkeypatch.setattr(service.sysinfo, "cgroup_memory_limit_mib", lambda root=Path("/"): None)
    assert service.reload_headroom_problem("/packs/current") is None
    assert guard(512, 300, LAYER1) is not None
    monkeypatch.setattr(service.footprint, "pack_size", lambda d: None)
    assert service.reload_headroom_problem("/packs/current") is None
