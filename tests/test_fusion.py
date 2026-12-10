"""Profile vileon+vbpl: one case per row of the fusion table (docs/design.md §5.3), and the invariant that vbpl only
adds: a document vbpl knows nothing about gets exactly the vileon profile's state."""

from __future__ import annotations

import pytest

from tests.synth import FUSION_EXPECT, VBPL_OF


@pytest.mark.parametrize(("doc", "on", "expected"), FUSION_EXPECT)
def test_fusion_rows(idx_f, doc, on, expected) -> None:
    assert idx_f.doc_state(doc, on) == expected


DATES = ("1990-01-01", "2015-06-30", "2020-01-01", "2021-01-01", "2023-07-01", "2025-01-01", "2026-06-01",
         "2026-11-08", "2026-12-09", "2027-06-01")


def test_vbpl_only_adds(idx_v, idx_f) -> None:
    v_only = [d for d, doc in idx_f.docs.items() if doc.v and not doc.b]
    assert len(v_only) > 10
    for d in v_only:
        for on in DATES:
            assert idx_f.doc_state(d, on) == idx_v.doc_state(d, on), (d, on)
    unknown_b = [d for d, (status, _) in VBPL_OF.items() if status == "Chưa xác định"]
    for d in unknown_b:
        for on in DATES:
            assert idx_f.doc_state(d, on) == idx_v.doc_state(d, on), (d, on)


def test_presumption_loses_to_a_corroborated_end_but_vileon_alone_calls_it_a_conflict(idx_v, idx_f) -> None:
    assert idx_v.doc_state("F06B", "2026-12-09") == "conflict"
    assert idx_f.doc_state("F06B", "2026-12-09") == "ended"


def test_validity_object(idx_f) -> None:
    v = idx_f.state("F11", "2026-12-09")
    assert v.state == "in_force" and v.partial and "sửa đổi" in v.text
    v = idx_f.state("F05", "2026-12-09")
    assert v.state == "conflict" and v.in_force is None and "vbpl.vn: Hết hiệu lực toàn bộ" in v.text
    assert {(s.source, s.field) for s in v.sources} >= {("vileon", "validity"), ("vbpl", "status"), ("vbpl", "end_date")}
    # ViLeOn's snapshot is 2026-11-08: from 2026-12-09 on (31 days) every verdict says its data may be stale
    assert v.data_as_of == "2026-11-08" and v.stale_data and not idx_f.state("F05", "2026-12-01").stale_data
    q = idx_f.state("vbpl:Q2", "2026-12-09")
    assert q.state == "ended" and q.data_as_of == "2026-08-08" and "nguồn: vbpl.vn" in q.text
    assert [s.doc_id for s in q.successors] == ["vbpl:Q3"] and q.successors[0].effective_date == "2026-06-01"
    with pytest.raises(KeyError):
        idx_f.state("nope")


def test_changes_since_lists_both_sources_in_date_order(idx_f) -> None:
    evs = idx_f.changes_since("2026-01-01", until="2026-12-31")
    assert [(e.source, e.affected_doc_id) for e in evs] == [("vileon", "800"), ("vbpl", "vbpl:Q2"), ("vileon", "F04")]
    assert idx_f.changes_since("2027-01-01")[0].affected_doc_id == "F12"
