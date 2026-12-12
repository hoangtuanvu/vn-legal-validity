"""Findings of the act-group review in the pack area (fixed): the act groups the builder computes (article_events.groups_of, which
the index's act_group reads too) and the metadata overlay's join. Every document, number and title here is invented."""

from __future__ import annotations

import polars as pl
import pytest

from tests.synth_texts import write_group_inputs
from vn_legal_validity import article_events as AE
from vn_legal_validity import pack as P
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import build_overlay, build_pack, read_table
from vn_legal_validity.vendor import vnlegal_text as V

ON = "2032-06-01"


def _docs(rows: list[tuple]) -> pl.DataFrame:
    """(doc_id, number, issue date, issuer, type[, title]) -> the columns act_groups reads (vbpl.vn records)."""
    return pl.DataFrame([{"doc_id": d, "vbpl_id": d.removeprefix("vbpl:"), "number_key": None,
                          "vbpl_key": V.docnum_key(n), "vileon_issue_date": None, "vbpl_issue_date": day,
                          "issuer": issuer, "doc_type": typ, "title": r[5] if len(r) > 5 else None}
                         for r in rows for d, n, day, issuer, typ in [r[:5]]])


# ----------------------------------------------------------------------------------------- TWIN-1: no number
def test_documents_without_a_number_are_never_one_act() -> None:
    g = AE.act_groups(_docs([("vbpl:K1", "Không số", "1957-01-22", "Quốc hội", "Nghị quyết"),
                             ("vbpl:K2", "Không số", "1957-01-22", "Quốc hội", "Nghị quyết")]))
    assert g.members == {} and g.no_number == 1 and g.group("vbpl:K1") == "d:vbpl:K1"


def test_a_number_key_groups_as_before_beside_a_placeholder() -> None:
    g = AE.act_groups(_docs([("vbpl:K1", "Không số", "1957-01-22", "Quốc hội", "Nghị quyết"),
                             ("vbpl:K2", "Không số", "1957-01-22", "Quốc hội", "Nghị quyết"),
                             ("vbpl:N1", "12/1957/NQ-QH", "1957-01-22", "Quốc hội", "Nghị quyết"),
                             ("vbpl:N2", "12/1957/NQ-QH", "1957-01-22", "Quốc hội", "Nghị quyết")]))
    assert list(g.members.values()) == [("vbpl:N1", "vbpl:N2")] and g.no_number == 1


# ----------------------------------------------------------------------------------- TWIN-2: number collisions
def test_two_acts_sharing_a_number_and_a_day_are_two_groups() -> None:
    g = AE.act_groups(_docs([
        ("vbpl:C1", "748/2006/QĐ-BMD", "2006-05-05", "Bộ Mẫu D", "Quyết định",
         "Quyết định số 748/2006/QĐ-BMD Ban hành danh mục thiết bị mẫu cho trường học"),
        ("vbpl:C2", "748/2006/QĐ-BMD", "2006-05-05", "Bộ Mẫu D", "Quyết định",
         "Quyết định số 748/2006/QĐ-BMD Ban hành chương trình giáo dục mẫu phổ thông")]))
    assert g.members == {} and g.two_acts == 1 and g.split == 0


@pytest.mark.parametrize("titles", [
    # one act titled two ways, the second record its English translation (no evidence either way)
    ("Quyết định số 748/2006/QĐ-BMD Ban hành danh mục thiết bị mẫu cho trường học",
     "Decision No. 748/2006/QD-BMD on the issuance of the list of sample equipment for schools"),
    # titles too short to tell two acts apart
    ("Quyết định 748/2006/QĐ-BMD", "Quyết định số 748/2006/QĐ-BMD Ban hành danh mục thiết bị mẫu"),
    # the same subject in other words
    ("Quyết định số 748/2006/QĐ-BMD Ban hành danh mục thiết bị dạy học mẫu tối thiểu",
     "Quyết định 748/2006/QĐ-BMD về danh mục thiết bị dạy học mẫu tối thiểu cấp tiểu học"),
    (None, None),
])
def test_one_act_titled_two_ways_or_untitled_stays_one_group(titles) -> None:
    g = AE.act_groups(_docs([("vbpl:C1", "748/2006/QĐ-BMD", "2006-05-05", "Bộ Mẫu D", "Quyết định", titles[0]),
                             ("vbpl:C2", "748/2006/QĐ-BMD", "2006-05-05", "Bộ Mẫu D", "Quyết định", titles[1])]))
    assert list(g.members.values()) == [("vbpl:C1", "vbpl:C2")] and g.two_acts == 0


def test_the_index_and_the_builder_tell_two_acts_by_one_rule() -> None:
    from vn_legal_validity.index import _two_acts

    cases = [["Luật Mẫu Một", "Luật Mẫu Một"],
             ["Quyết định số 748/2006/QĐ-BMD Ban hành danh mục thiết bị mẫu cho trường học",
              "Quyết định số 748/2006/QĐ-BMD Ban hành chương trình giáo dục mẫu phổ thông"],
             ["Thông tư 9/2030/TT-BMA quy định mẫu giấy phép lái tàu", "Circular No. 9/2030/TT-BMA on the form"]]
    assert [AE.two_acts(c) for c in cases] == [_two_acts(c) for c in cases] == [False, True, False]


# --------------------------------------------------------------------------------- TWIN-4: twins of one body
def test_twins_of_one_body_are_one_act_beside_another_bodys_document() -> None:
    g = AE.act_groups(_docs([
        ("vbpl:QA1", "741/2025/QĐ-UBND", "2025-03-03", "Ủy ban nhân dân tỉnh An Giang", "Quyết định"),
        ("vbpl:QA2", "741/2025/QĐ-UBND", "2025-03-03", "Ủy ban nhân dân tỉnh An Giang", "Quyết định"),
        ("vbpl:QB1", "741/2025/QĐ-UBND", "2025-03-03", "Ủy ban nhân dân tỉnh Bình Phước", "Quyết định")]))
    assert set(g.members.values()) == {("vbpl:QA1", "vbpl:QA2")}
    assert g.split == 1 and g.group("vbpl:QB1") == "d:vbpl:QB1"


def test_each_bodys_twins_are_their_own_act() -> None:
    g = AE.act_groups(_docs([
        ("vbpl:QA1", "741/2025/QĐ-UBND", "2025-03-03", "Ủy ban nhân dân tỉnh An Giang", "Quyết định"),
        ("vbpl:QB1", "741/2025/QĐ-UBND", "2025-03-03", "Ủy ban nhân dân tỉnh Bình Phước", "Quyết định"),
        ("vbpl:QA2", "741/2025/QĐ-UBND", "2025-03-03", "UBND tỉnh An Giang", "Quyết định"),
        ("vbpl:QB2", "741/2025/QĐ-UBND", "2025-03-03", "UBND tỉnh Bình Phước", "Quyết định")]))
    assert sorted(g.members.values()) == [("vbpl:QA1", "vbpl:QA2"), ("vbpl:QB1", "vbpl:QB2")]
    assert len(set(g.members)) == 2 and g.group("vbpl:QA1") != g.group("vbpl:QB1")


@pytest.mark.parametrize(("key", "issuers", "groups"), [
    # a local number: a document naming no body could be either province's: it stays apart, the named twins join
    ("741/2025/QĐ-UBND", ["Ủy ban nhân dân tỉnh An Giang", "UBND tỉnh An Giang", None], [(0, 1)]),
    # a central number: a document naming no body (a ViLeOn document) joins the one body there is
    ("8/2031/TT-BXY", ["Bộ Mẫu", "Bộ Mẫu", None], [(0, 1, 2)]),
    # ... and none when two bodies use the number that day (it could be either's)
    ("8/2031/TT-BXY", ["Bộ Mẫu", "Bộ Mẫu", "Bộ Khác", None], [(0, 1)]),
    # a joint issuer that names both bodies links them, but two of its documents name two bodies: no act
    ("8/2031/TTLT-BXY-BZZ", ["Bộ Mẫu", "Bộ Mẫu, Bộ Khác", "Bộ Khác"], []),
    # every document a body of its own: as before
    ("8/2031/TT-BXY", ["Bộ Mẫu", "Bộ Khác"], []),
])
def test_documents_are_grouped_by_the_body_that_issued_them(key, issuers, groups) -> None:
    docs = pl.DataFrame([{"doc_id": f"d{i}", "number_key": key, "vileon_issue_date": "2031-03-05", "issuer": x,
                          "doc_type": None, "title": None} for i, x in enumerate(issuers)],
                        schema={c: pl.Utf8 for c in ("doc_id", "number_key", "vileon_issue_date", "issuer", "doc_type",
                                                     "title")})
    g = AE.act_groups(docs)
    assert sorted(g.members.values()) == [tuple(f"d{i}" for i in grp) for grp in groups]


# ---------------------------------------------------------------------------------- TWIN-3: an adopter's row
def test_a_metadata_row_joins_an_act_stored_as_two_documents() -> None:
    key = V.docnum_key("731/2020/QH14")
    docs = pl.DataFrame({"doc_id": ["TW1", "vbpl:TW1a"], "number_key": [key, None], "vbpl_key": [None, key],
                         "vileon_issue_date": ["2020-06-17", None], "vbpl_issue_date": [None, "2020-06-17"],
                         "issuer": [None, "Quốc hội"], "scope": [None, "Trung ương"]})
    meta = pl.DataFrame({"meta_row": [1], "meta_key": [key], "meta_issue_date": ["2020-06-17"], "meta_issuer": [None]},
                        schema={"meta_row": pl.Int64, "meta_key": pl.Utf8, "meta_issue_date": pl.Utf8,
                                "meta_issuer": pl.Utf8})
    pairs, _ = P._match_metadata(docs, meta)
    assert pairs.height == 1 and pairs["lid"][0] in ("TW1", "vbpl:TW1a")


def test_a_local_acts_row_pairs_by_the_issuer_its_records_give() -> None:
    """A province's decision listed twice: the act is one candidate whose issuer is the records' (the index's
    canonical document has none to give, as a ViLeOn document would)."""
    key = V.docnum_key("32/2031/QĐ-UBND")
    docs = pl.DataFrame({"doc_id": ["vbpl:QY1", "vbpl:QY2", "vbpl:QZ1"], "number_key": [None] * 3,
                         "vbpl_key": [key] * 3, "vileon_issue_date": [None] * 3,
                         "vbpl_issue_date": ["2031-03-05", "2031-03-05", "2031-03-05"],
                         "issuer": ["Ủy ban nhân dân tỉnh An Giang", "UBND tỉnh An Giang", "UBND tỉnh Bình Phước"],
                         "scope": ["Địa phương"] * 3})
    meta = pl.DataFrame({"meta_row": [1, 2], "meta_key": [key, key], "meta_issue_date": ["2031-03-05"] * 2,
                         "meta_issuer": ["UBND tỉnh An Giang", "UBND tỉnh Bình Phước"]},
                        schema={"meta_row": pl.Int64, "meta_key": pl.Utf8, "meta_issue_date": pl.Utf8,
                                "meta_issuer": pl.Utf8})
    pairs, _ = P._match_metadata(docs, meta)
    assert sorted(pairs.rows()) == [("vbpl:QY1", "1"), ("vbpl:QZ1", "2")]


ROW = ("number,issue_date,status,end_date,as_of\n"
       "59/2031/QH16,2031-06-17,ended,2032-03-01,2032-05-01\n")


def test_an_adopters_row_reaches_every_document_of_the_act(tmp_path) -> None:
    """End to end (pack overlay): Luật Mẫu Nhóm is a ViLeOn document and two vbpl.vn records (tests/synth_texts.py);
    the adopter's row joins the act, so its number resolves to the act and the act is ended by the adopter's facts."""
    kg, vb = write_group_inputs(tmp_path / "in")
    base = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", out_dir=tmp_path / "base", count_on=ON)
    csv = tmp_path / "own.csv"
    csv.write_text(ROW, encoding="utf-8")
    ov = build_overlay(base, csv, out_dir=tmp_path / "ov", count_on=ON)
    assert (ov.stats["matched"], ov.stats["matched_act_documents"], ov.stats["metadata_only_documents"]) == (1, 2, 0)
    docs = read_table(ov.path, "documents").filter(pl.col("doc_id").is_in(["L59", "vbpl:G1", "vbpl:G2"]))
    assert docs["meta_status"].to_list() == ["ended"] * 3
    idx = ValidityIndex.load(ov.path)
    r = idx.resolve("Luật 59/2031/QH16")
    assert r.doc_id == "L59" and r.method.endswith("_act_group")
    assert {idx.doc_state(d, ON) for d in ("L59", "vbpl:G1", "vbpl:G2")} == {"ended"}


def test_the_overlay_line_counts_the_act_documents_a_row_reached() -> None:
    from vn_legal_validity.commands.pack import _metadata_line

    line = _metadata_line({"rows_used": 1, "matched": 1, "matched_act_documents": 2})
    assert line.startswith("1 rows used, 1 matched to the pack's documents (2 more documents of the same acts), ")
    assert "more documents" not in _metadata_line({"rows_used": 1, "matched": 1})
