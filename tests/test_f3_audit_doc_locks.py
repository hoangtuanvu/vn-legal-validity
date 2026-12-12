"""Locks of the document-level audit: patterns of the document-level state of acts stored as several documents that the audit
checked right on the real 2026-12 pack (a random sample of the 1,363 documents 0.4.0 changes; each pattern below stands
for sampled cases verified against the repealing act's text or an official list of expired documents). Every
document, number, title and date here is invented (the world helper: tests/test_f3_audit_doc_core.py).
"""

from __future__ import annotations

import pytest

from tests.test_f3_audit_doc_core import ON, flag, record, vdoc, world
from vn_legal_validity.index import ValidityIndex

ENDED, LIVE, SUSP = "Hết hiệu lực toàn bộ", "Còn hiệu lực", "Ngưng hiệu lực"
DOCS = [
    # L1: ViLeOn silent; one record ended on a date (an expired-documents list), the other a copy still "in force"
    vdoc("LK1", "961/1994/TT-BMQ", "Thông tư", "Thông tư 961/1994/TT-BMQ hướng dẫn kinh phí thẩm định mẫu",
         "1994-11-07", None, None, "unknown"),
    record("vbpl:LK1a", "961/1994/TT-BMQ", "Thông tư", "Thông tư số 961/1994/TT-BMQ Hướng dẫn kinh phí thẩm định mẫu",
           "1994-11-07", "1994-11-07", None, LIVE, "Bộ Mẫu Q"),
    record("vbpl:LK1b", "961/1994/TT-BMQ", "Thông tư", "Thông tư số 961/1994/TT-BMQ hướng dẫn kinh phí thẩm định mẫu",
           "1994-11-07", "1994-11-07", "1999-10-16", ENDED, "Bộ Mẫu Q"),
    # L2: no ViLeOn document; one body's resolution listed twice, one record ended without a date
    record("vbpl:LK2a", "962/2020/NQ-HĐND", "Nghị quyết", "Nghị quyết số 962/2020/NQ-HĐND Quy định mức hỗ trợ mẫu",
           "2020-07-10", "2020-07-20", None, LIVE, "HĐND Thành phố Mẫu"),
    record("vbpl:LK2b", "962/2020/NQ-HĐND", "Nghị quyết", "Nghị quyết số 962/2020/NQ-HĐND Quy định mức hỗ trợ mẫu",
           "2020-07-10", "2020-07-20", None, ENDED, "HĐND Thành phố Mẫu"),
    # L3: ViLeOn's explicit in-force claim against an undated ended record and beside an in-force one
    vdoc("LK3", "963/2023/TT-BMR", "Thông tư", "Thông tư 963/2023/TT-BMR hướng dẫn vị trí việc làm mẫu",
         "2023-09-11", "2023-10-25", None, "in_force"),
    record("vbpl:LK3a", "963/2023/TT-BMR", "Thông tư", "Ban hành hướng dẫn vị trí việc làm mẫu", "2023-09-11", None,
           None, ENDED, "Bộ Mẫu R"),
    record("vbpl:LK3b", "963/2023/TT-BMR", "Thông tư", "Thông tư số 963/2023/TT-BMR Hướng dẫn vị trí việc làm mẫu",
           "2023-09-11", "2023-10-25", None, LIVE, "Bộ Mẫu R"),
    # L4: ViLeOn silent; vbpl.vn's records disagree (suspended, in force): nothing decides
    vdoc("LK4", "964/1975/TTLT-BMQ-BMR", "Thông tư liên tịch", "Thông tư liên tịch 964/1975/TTLT-BMQ-BMR",
         "1975-02-07", None, None, "unknown"),
    record("vbpl:LK4a", "964/1975/TTLT-BMQ-BMR", "Thông tư liên tịch", "Thông tư liên tịch số 964/1975/TTLT-BMQ-BMR "
           "Hướng dẫn chế độ khám chữa bệnh mẫu", "1975-02-07", "1975-02-22", None, SUSP, "Bộ Mẫu Q, Bộ Mẫu R"),
    record("vbpl:LK4b", "964/1975/TTLT-BMQ-BMR", "Thông tư liên tịch", "Thông tư liên tịch số 964/1975/TTLT-BMQ-BMR "
           "Hướng dẫn chế độ khám chữa bệnh mẫu", "1975-02-07", "1975-02-07", None, LIVE, "Bộ Mẫu R, Bộ Mẫu Q"),
    # L5: ViLeOn "no longer applicable" (newer snapshot) against two records still "in force" (older snapshot)
    vdoc("LK5", "965/2007/TTLT-BMQ-BMS", "Thông tư liên tịch", "Thông tư liên tịch 965/2007/TTLT-BMQ-BMS hướng dẫn "
         "kinh phí chương trình mẫu đến năm 2010", "2007-06-26", "2007-08-07", None, "not_applicable"),
    record("vbpl:LK5a", "965/2007/TTLT-BMQ-BMS", "Thông tư liên tịch", "Thông tư liên tịch số 965/2007/TTLT-BMQ-BMS "
           "Hướng dẫn kinh phí chương trình mẫu", "2007-06-26", "2007-08-07", None, LIVE, "Bộ Mẫu Q, Bộ Mẫu S"),
    record("vbpl:LK5b", "965/2007/TTLT-BMQ-BMS", "Thông tư liên tịch", "Thông tư liên tịch số 965/2007/TTLT-BMQ-BMS "
           "Hướng dẫn kinh phí chương trình mẫu", "2007-06-26", "2007-08-07", None, LIVE, "Bộ Mẫu S, Bộ Mẫu Q"),
]


@pytest.fixture(scope="module")
def lk(fused_pack) -> ValidityIndex:
    return world(fused_pack, DOCS)


def _states(idx: ValidityIndex, ids: tuple[str, ...], on: str) -> set[str]:
    return {idx.doc_state(d, on) for d in ids}


def test_l1_a_stale_in_force_copy_ends_with_its_act_on_the_ended_records_date(lk) -> None:
    """Sampled in_force→ended (30 of 30 right): 0.3.2 read the copy in force for ever; the act ends on the ended
    record's date for all its documents, and its number, which 0.3.2 found ambiguous, is stale (exit 1)."""
    ids = ("LK1", "vbpl:LK1a", "vbpl:LK1b")
    assert set(lk._act("LK1").members) == set(ids)
    assert _states(lk, ids, ON) == {"ended"} and {lk.end_date(d) for d in ids} == {"1999-10-16"}
    assert _states(lk, ids, "1998-01-01") == {"in_force"}
    assert flag(lk, "Theo Thông tư 961/1994/TT-BMQ, kinh phí được cấp.") == "ended"
    assert flag(lk, "Theo Thông tư 961/1994/TT-BMQ, kinh phí được cấp.", "1998-01-01") == "ok"


def test_l2_one_bodys_twin_records_end_together_after_vbpl_snapshot(lk) -> None:
    """Sampled local acts (e.g. a city council resolution a 2026 resolution ended): the act reads ended after
    vbpl.vn's snapshot, the in-force copy included."""
    ids = ("vbpl:LK2a", "vbpl:LK2b")
    assert set(lk._act("vbpl:LK2a").members) == set(ids)
    assert _states(lk, ids, ON) == {"ended"}
    assert flag(lk, "Theo Nghị quyết 962/2020/NQ-HĐND, mức hỗ trợ được áp dụng.") == "ended"


def test_l3_vileons_explicit_in_force_claim_outweighs_an_undated_ended_record(lk) -> None:
    """Sampled ended→in_force (2 of 2 right, both amended or cited as in force after vbpl.vn's ended record)."""
    ids = ("LK3", "vbpl:LK3a", "vbpl:LK3b")
    assert _states(lk, ids, ON) == {"in_force"}
    assert flag(lk, "Theo Thông tư 963/2023/TT-BMR, vị trí việc làm được xác định.") == "ok"


def test_l4_a_suspended_record_beside_an_in_force_one_is_a_conflict_not_a_verdict(lk) -> None:
    """Sampled →conflict (6 of 6 warranted: no text decides between vbpl.vn's own two records)."""
    ids = ("LK4", "vbpl:LK4a", "vbpl:LK4b")
    assert _states(lk, ids, ON) == {"conflict"}
    assert flag(lk, "Theo Thông tư liên tịch 964/1975/TTLT-BMQ-BMR, chế độ được áp dụng.") == "conflict"


def test_l5_vileons_newer_not_applicable_status_ends_the_act_after_its_snapshot_only(lk) -> None:
    """Sampled in_force→ended resting on ViLeOn's 'Không còn phù hợp' (a programme to 2010): in force until ViLeOn's
    snapshot (2026-11-08), ended after it, for every document of the act."""
    ids = ("LK5", "vbpl:LK5a", "vbpl:LK5b")
    assert _states(lk, ids, "2026-06-01") == {"in_force"}
    assert _states(lk, ids, ON) == {"ended"}
