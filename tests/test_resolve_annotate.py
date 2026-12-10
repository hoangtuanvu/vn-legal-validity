"""Resolution with issuer and date narrowing (§5.4) and annotate / order (§5.5)."""

from __future__ import annotations

import pytest


@pytest.mark.parametrize(("ref", "issuer", "doc", "method"), [
    ("Quyết định 25/2024/QĐ-UBND", None, None, "number_ambiguous"),
    ("Quyết định 25/2024/QĐ-UBND", "UBND tỉnh Bình Phước", "vbpl:Q2", "number+issuer"),
    ("Quyết định 25/2024/QĐ-UBND của Ủy ban nhân dân tỉnh An Giang", None, "vbpl:Q1", "number+issuer"),
    ("25/2024/QĐ-UBND ngày 30/10/2024", None, "vbpl:Q1", "number+date"),
    ("25/2024/QĐ-UBND ngày 2 tháng 3 năm 2024", None, "vbpl:Q2", "number+date"),
    ("vbpl:Q3", None, "vbpl:Q3", "doc_id"),
    ("Bộ luật Lao động", None, "4519", "name+version_on_date"),
])
def test_resolve(idx_f, ref, issuer, doc, method) -> None:
    r = idx_f.resolve(ref, issuer=issuer, on="2026-12-09")
    assert (r.doc_id, r.method) == (doc, method)


def test_resolve_by_name_follows_the_date(idx_f) -> None:
    assert idx_f.resolve("Bộ luật Lao động", on="2015-01-01").doc_id == "1012"
    assert idx_f.resolve("Bộ luật Lao động", on="2021-06-01").doc_id == "4519"
    assert set(idx_f.resolve("Quyết định 25/2024/QĐ-UBND").candidates) == {"vbpl:Q1", "vbpl:Q2"}


def test_annotate_badges_and_policies(idx_f) -> None:
    hits = [{"number": "10/2012/QH13"}, {"number": "45/2019/QH14"}, "25/2024/QĐ-UBND",
            {"number": "25/2024/QĐ-UBND", "issuer": "UBND tỉnh An Giang"}, "9/9999/XX-YY", {"vv_doc_id": "F12N"}]
    out = idx_f.annotate(hits, "2026-12-09")
    assert [a.rank for a in out] == [1, 2, 3, 4, 5, 6]
    assert out[0].badge.startswith("[Hiệu lực tại 2026-12-09: không còn hiệu lực") and "45/2019/QH14" in out[0].badge
    assert out[2].badge == "[Hiệu lực tại 2026-12-09: số hiệu trùng nhiều văn bản, cần cơ quan ban hành]"
    assert out[3].resolution.doc_id == "vbpl:Q1" and out[3].validity.state == "in_force"
    assert out[4].badge == "[Hiệu lực tại 2026-12-09: không xác định được văn bản]"
    demoted = idx_f.annotate(hits, "2026-12-09", policy="demote")
    assert [a.hit for a in demoted][-1] == {"number": "10/2012/QH13"} and demoted[-1].rank == 6
    kept = idx_f.annotate(hits, "2026-12-09", policy="filter")
    assert {"number": "10/2012/QH13"} not in [a.hit for a in kept] and len(kept) == 5   # forthcoming F12N stays
    with pytest.raises(ValueError):
        idx_f.annotate(hits, policy="drop")


def test_ref_of_may_return_reference_and_issuer(idx_f) -> None:
    out = idx_f.annotate([("25/2024/QĐ-UBND", "UBND tỉnh Bình Phước")], "2026-12-09", ref_of=lambda h: h)
    assert out[0].resolution.doc_id == "vbpl:Q2" and out[0].validity.state == "ended"


def test_a_name_and_year_shared_by_two_laws_is_ambiguous_in_the_fused_profile(idx_f, idx_v) -> None:
    r = idx_f.resolve("Luật Mẫu Kép 2025")
    assert (r.doc_id, r.method, set(r.candidates)) == (None, "title_ambiguous", {"1100", "1101"})
    assert idx_v.resolve("Luật Mẫu Kép 2025").doc_id == "1100"        # profile vileon: the reference evaluation's first match
    r = idx_f.resolve("Luật Mẫu Kép", on="2026-12-09")                  # no year: the latest version on the date
    assert (r.doc_id, r.method) == ("1101", "name+version_on_date")
    assert idx_v.resolve("Luật Mẫu Kép", on="2026-12-09").method == "name+in_force_on_date"
    (c,) = idx_f.check_answer("Theo Luật Mẫu Kép 2025, người dân được hưởng quyền mẫu.", "2026-12-09").citations
    assert c.flag == "ambiguous" and "số hiệu" in c.suggestion
    (a,) = idx_f.annotate(["Luật Mẫu Kép 2025"], "2026-12-09")
    assert "cần số hiệu" in a.badge


def test_a_customers_doc_id_is_never_read_as_a_pack_id(idx_f) -> None:
    """ViLeOn's ids are numeric strings, and so are many customers' chunk ids: only vv_doc_id names a pack id."""
    out = idx_f.annotate([{"doc_id": "1012", "ref": "45/2019/QH14"}, {"doc_id": "1012"}, {"vv_doc_id": "1012"}],
                         "2026-12-09")
    assert out[0].resolution.doc_id == "4519" and out[0].resolution.method != "doc_id"
    assert out[1].resolution.doc_id is None and out[1].validity is None
    assert (out[2].resolution.doc_id, out[2].resolution.method) == ("1012", "doc_id")


def test_an_issuer_is_matched_as_whole_words_never_as_a_prefix(idx_f) -> None:
    """ "UBND tỉnh A" names no province: matching it against "UBND tỉnh An Giang" by substring was a guess (it
    resolved a local decision to An Giang). Whole-word phrases still match: "An Giang", the long form."""
    ref = "Quyết định 25/2024/QĐ-UBND"
    for vague in ("UBND tỉnh A", "UBND tỉnh B", "tỉnh", "UBND"):
        r = idx_f.resolve(ref, issuer=vague, on="2026-12-09")
        assert r.doc_id is None and r.method == "number_ambiguous", (vague, r)
    for named in ("An Giang", "UBND tỉnh An Giang", "Ủy ban nhân dân tỉnh An Giang"):
        r = idx_f.resolve(ref, issuer=named, on="2026-12-09")
        assert (r.doc_id, r.method) == ("vbpl:Q1", "number+issuer"), (named, r)
    assert idx_f.resolve(f"{ref} của UBND tỉnh A", on="2026-12-09").doc_id is None
