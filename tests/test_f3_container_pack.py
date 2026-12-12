"""The Linux container checks: doctor against the documented container floors (pack area: commands/doctor.py,
footprint.py).

docs/requirements.md (§1, §2.1) and README's requirements table give the smallest memory limit that loads a pack and
serves it as 416 MiB for both layers with 18 CPUs and 384 MiB with one CPU; the Linux containers of these checks
reproduced both (serve + 600 checks: 18 of 18 runs at 416 MiB over three images and both layers, 6 of 6 at 384 MiB
with one CPU). `doctor` says it checks a machine against these numbers, and exits 1 ("not ready") when its
`memory available` check fails. Synthetic sizes only: the pack sizes below are the row counts the docs measured.
"""

from __future__ import annotations

import pytest

from vn_legal_validity import footprint
from vn_legal_validity.commands import doctor

# The measured packs (docs/requirements.md): Layer 1 has 169,632 documents and no article files; the 2026-12 Layer-2
# pack has 21 more documents and 88,974 article events.
LAYER1 = footprint.PackSize(mib=14.6, documents=169_632, article_events=0)
LAYER2 = footprint.PackSize(mib=15.3, documents=169_653, article_events=88_974)


def _memory_status(monkeypatch, tmp_path, *, limit: int, cpus: float, size: footprint.PackSize) -> tuple[str, str]:
    """doctor's `memory available` check in a container with this memory limit and CPU quota (machine readings
    replaced; the service's allocator setting applies, as in the measured containers)."""
    monkeypatch.setattr(doctor.sysinfo, "memory", lambda *a, **k: {
        "total_mib": 7931, "available_mib": 3000, "cgroup_limit_mib": limit, "effective_mib": limit})
    monkeypatch.setattr(doctor.sysinfo, "cpus", lambda *a, **k: {
        "count": 18, "affinity": 18, "cgroup_quota": None if cpus >= 18 else cpus, "effective": cpus})
    monkeypatch.setattr(doctor._allocator, "service_tuned", lambda: True)
    _, checks = doctor.requirements(size, tmp_path)
    [(status, detail)] = [(s, d) for name, s, d in checks if name == "memory available"]
    return status, detail


@pytest.mark.parametrize(("limit", "cpus", "size"), [
    (416, 18.0, LAYER2),     # docs: 416 MiB serves both layers (measured: 9 of 9 Layer-2 runs, three images)
    (384, 1.0, LAYER1),      # docs: 384 MiB with one CPU (measured: 3 of 3 Layer-1 runs)
    (384, 1.0, LAYER2),      # docs: 384 MiB with one CPU, both layers (measured: 3 of 3 Layer-2 runs)
], ids=["layer2-416MiB-18cpus", "layer1-384MiB-1cpu", "layer2-384MiB-1cpu"])
def test_doctor_does_not_block_a_container_at_a_documented_floor(monkeypatch, tmp_path, limit, cpus, size) -> None:
    status, detail = _memory_status(monkeypatch, tmp_path, limit=limit, cpus=cpus, size=size)
    assert status != "fail", detail
