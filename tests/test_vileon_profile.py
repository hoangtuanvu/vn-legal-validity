"""Profile vileon reproduces the reference evaluation's rules: these are the reference evaluation's own tests (tests/test_kg.py), on the same
synthetic mini KG, run against the port."""

from __future__ import annotations

import pytest


@pytest.mark.parametrize(("doc", "on", "expected"), [
    ("100", "2015-06-01", True), ("100", "2021-01-01", False), ("100", "2010-07-01", False),
    ("200", "2020-06-01", False), ("200", "2021-06-01", True), ("200", "2026-11-08", True),
    ("300", "2021-01-01", None), ("600", "2019-01-01", True), ("600", "2020-03-01", False),
    ("800", "2020-01-01", True), ("800", "2026-06-01", None), ("900", "2026-06-01", True),
    ("missing", "2026-01-01", None),
])
def test_in_force(idx_v, doc, on, expected) -> None:
    assert idx_v.in_force(doc, on) is expected


def test_successors_and_amendments(idx_v) -> None:
    assert idx_v.successor_tuples("100") == [("200", "replaced", 1)]
    assert idx_v.current_successors("100") == ["200"] and idx_v.current_successors("200") == []
    assert [e.acting_doc_id for e in idx_v.amendments("400")] == ["500"]
    assert idx_v.amendments("400", after="2025-06-01") == []
    assert [e.affected_doc_id for e in idx_v.predecessors("300")] == ["600"]


@pytest.mark.parametrize(("ref", "on", "doc", "method"), [
    ("1/2010/QH12", None, "100", "number"),
    ("Bộ luật số 2/2019/QH14", None, "200", "number"),
    ("Bộ luật Mẫu", "2015-01-01", "100", "name+in_force_on_date"),
    ("Bộ luật Mẫu", "2022-01-01", "200", "name+in_force_on_date"),
    ("Bộ luật Mẫu 2019", None, "200", "name+year"),
    ("bộ luật mẫu năm 2010", None, "100", "name+year"),
    ("Luật Thuế Mẫu", "2026-06-01", "900", "name+in_force_on_date"),
    ("Quyết định 7/2024/QĐ-UBND", None, None, "number_ambiguous"),
    ("Luật Không Có", None, None, "name_not_in_kg"),
    ("Nghị định 99/2099/NĐ-CP", None, None, "number_not_in_kg"),
])
def test_resolve_document(idx_v, ref, on, doc, method) -> None:
    r = idx_v.resolve_document(ref, on)
    assert (r.doc_id, r.method) == (doc, method)


def test_validity_text_and_badge_match_reference(idx_v) -> None:
    assert idx_v.validity_text("100", "2022-01-01") == ("không còn hiệu lực tại ngày 2022-01-01; hiệu lực từ 2011-01-01; "
                                                        "hết hiệu lực từ 2021-01-01; thay thế bởi Bộ luật Mẫu (2/2019/QH14)")
    assert idx_v.badge("200", "2026-12-09").startswith("[Hiệu lực tại 2026-12-09: còn hiệu lực tại ngày 2026-12-09")
    assert idx_v.validity_text("nope", "2026-01-01") == "không có trong dữ liệu"


def test_the_vileon_profile_ignores_vbpl(idx_v) -> None:
    assert "vbpl:Q1" not in idx_v.docs and all(e.source == "vileon" for e in idx_v.events)
    assert idx_v.doc_state("F05", "2026-12-09") == "in_force"   # vbpl's end is not seen
