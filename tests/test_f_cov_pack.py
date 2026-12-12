"""Finding COV-2 (fixed): the ViLeOn↔vbpl.vn crosswalk (pack.crosswalk) paired two acts of one number and year issued
on different days in its unique-number stage. Now that stage leaves apart two documents that are two acts: a number
without a type code whose two documents name two type families, or titles that name two acts. Synthetic data only."""

from __future__ import annotations

import polars as pl
import pytest

from tests.synth import vbpl_tables, vileon_tables
from vn_legal_validity import pack as P
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import build_pack, crosswalk, read_manifest, read_table
from vn_legal_validity.vendor import vnlegal_text as V


def _pair(v: dict, b: dict) -> tuple[pl.DataFrame, dict]:
    vdocs = pl.DataFrame([{"doc_id": "v1", "number_key": None, "vileon_issue_date": None, "doc_type": None,
                           "title": None, **v}],
                         schema={c: pl.Utf8 for c in ("doc_id", "number_key", "vileon_issue_date", "doc_type", "title")})
    meta = pl.DataFrame([{"id": "b1", "vbpl_key": None, "vbpl_issue_date": None, "loai_van_ban": None, "title": None,
                          **b}], schema={c: pl.Utf8 for c in ("id", "vbpl_key", "vbpl_issue_date", "loai_van_ban", "title")})
    return crosswalk(vdocs, meta)


def test_a_law_and_a_resolution_of_one_number_and_year_are_not_paired() -> None:
    """The National Assembly numbers its laws and its resolutions apart: Luật 4/2031/QH16 (21 November) and Nghị quyết
    4/2031/QH16 (31 July) are two acts. Real data had such pairs fused into one document, whose sources then disagreed
    (a spurious conflict state)."""
    vdocs = pl.DataFrame({"doc_id": ["v1"], "number_key": ["4/2031/QH16"], "vileon_issue_date": ["2031-11-21"],
                          "doc_type": ["Luật"]})
    meta = pl.DataFrame({"id": ["b1"], "vbpl_key": ["4/2031/QH16"], "vbpl_issue_date": ["2031-07-31"],
                         "loai_van_ban": ["Nghị quyết"]})
    pairs, stats = crosswalk(vdocs, meta)
    assert pairs.height == 0 and stats["total"] == 0
    assert (stats["rejected_type_mismatch"], stats["rejected_title_mismatch"]) == (1, 0)
    assert stats["two_acts_examples"] == [{"number_key": "4/2031/QH16", "reason": "type", "vileon_date": "2031-11-21",
                                           "vbpl_date": "2031-07-31"}]


def test_two_decisions_of_one_number_on_two_subjects_months_apart_are_not_paired() -> None:
    """A typed number shared by two acts (one source misnumbered its act): the titles say so."""
    pairs, stats = _pair(
        {"number_key": "115/2031/QD-TTG", "vileon_issue_date": "2031-07-16", "doc_type": "Quyết định",
         "title": "Quyết định 115/2031/QĐ-TTg về việc ban hành quy chế quản lý kho lưu trữ mẫu thứ nhất"},
        {"vbpl_key": "115/2031/QD-TTG", "vbpl_issue_date": "2031-04-27", "loai_van_ban": "Quyết định",
         "title": "Quyết định số 115/2031/QĐ-TTg Về việc thành lập Trường Cao đẳng Mẫu Một tại tỉnh Mẫu"})
    assert pairs.height == 0 and stats["rejected_title_mismatch"] == 1 and stats["two_acts_examples"][0]["reason"] == "title"


@pytest.mark.parametrize(("v", "b"), [
    # one act whose sources disagree on the day: the titles agree
    ({"number_key": "3/2031/TT-BMA", "vileon_issue_date": "2031-01-29", "doc_type": "Thông tư",
      "title": "Thông tư 03/2031/TT-BMA quy định kỹ thuật đo đạc mẫu tại giếng thử nghiệm"},
     {"vbpl_key": "3/2031/TT-BMA", "vbpl_issue_date": "2031-11-29", "loai_van_ban": "Thông tư",
      "title": "Thông tư số 03/2031/TT-BMA Quy định kỹ thuật đo đạc mẫu tại giếng thử nghiệm"}),
    # a title too short to compare (ViLeOn's is the number alone): nothing tells two acts
    ({"number_key": "30/2031/TT-BMA", "vileon_issue_date": "2031-08-28", "doc_type": "Thông tư",
      "title": "Thông tư 30/2031/TT-BMA"},
     {"vbpl_key": "30/2031/TT-BMA", "vbpl_issue_date": "2031-09-28", "loai_van_ban": "Thông tư",
      "title": "Thông tư số 30/2031/TT-BMA Quy định về hoạt động thiện nguyện mẫu tại cơ sở"}),
    # a number with a type code whose sources label two families (one row says "Công văn"): one act
    ({"number_key": "102/2031/TT-BMA", "vileon_issue_date": "2031-12-20", "doc_type": "Thông tư",
      "title": "Thông tư 102/2031/TT-BMA hướng dẫn cho vay vốn mẫu đối với dự án thử nghiệm"},
     {"vbpl_key": "102/2031/TT-BMA", "vbpl_issue_date": "2031-12-19", "loai_van_ban": "Công văn",
      "title": "Công văn số 102/2031/TT-BMA Thông tư hướng dẫn cho vay vốn mẫu đối với dự án thử nghiệm"}),
    # an ordinance and the order that promulgates it carry one number (…/L-CTN): one act for validity
    ({"number_key": "13/L-CTN", "vileon_issue_date": "2031-04-17", "doc_type": "Pháp lệnh",
      "title": "Pháp lệnh thi hành án mẫu"},
     {"vbpl_key": "13/L-CTN", "vbpl_issue_date": "2031-04-26", "loai_van_ban": "Lệnh",
      "title": "Lệnh số 13/L-CTN Công bố Pháp lệnh thi hành án mẫu"}),
    # a number without a type code, one family on both sides, days apart: one act
    ({"number_key": "3/2031/QH16", "vileon_issue_date": "2031-11-22", "doc_type": "Luật",
      "title": "Luật sửa đổi, bổ sung Điều 9 và Phụ lục 2 về danh mục mẫu đặc biệt"},
     {"vbpl_key": "3/2031/QH16", "vbpl_issue_date": "2031-01-01", "loai_van_ban": "Luật",
      "title": "Sửa đổi, bổ sung Điều 9 và Phụ lục 2 về Danh mục mẫu đặc biệt"}),
    # a missing date: the unique number pairs them, as before
    ({"number_key": "7/2031/TT-BMA", "vileon_issue_date": None, "doc_type": "Thông tư", "title": "Thông tư 7/2031/TT-BMA"},
     {"vbpl_key": "7/2031/TT-BMA", "vbpl_issue_date": "2031-02-02", "loai_van_ban": "Thông tư",
      "title": "Thông tư số 7/2031/TT-BMA Hướng dẫn mẫu"}),
])
def test_one_act_whose_sources_disagree_on_its_day_or_type_is_still_paired(v, b) -> None:
    pairs, stats = _pair(v, b)
    assert pairs.rows() == [("v1", "b1")] and stats["by_unique_number"] == 1
    assert stats["rejected_type_mismatch"] == stats["rejected_title_mismatch"] == 0


def test_the_same_number_and_day_is_never_refused_by_titles_or_types() -> None:
    """The first stage (number and issue day) is unchanged: one act titled two ways, or labelled with two types,
    happens on the same day (126/2031/QH16 is a resolution ViLeOn labels a decision)."""
    pairs, stats = _pair(
        {"number_key": "126/2031/QH16", "vileon_issue_date": "2031-04-07", "doc_type": "Quyết định",
         "title": "Quyết định 126/2031/QH16 về miễn nhiệm chức vụ mẫu thứ nhất"},
        {"vbpl_key": "126/2031/QH16", "vbpl_issue_date": "2031-04-07", "loai_van_ban": "Nghị quyết",
         "title": "Nghị quyết số 126/2031/QH16 Phê chuẩn danh sách thành viên hội đồng mẫu khác"})
    assert pairs.rows() == [("v1", "b1")] and stats["by_number_and_date"] == 1


def test_an_adopters_metadata_match_has_no_type_or_title_rule() -> None:
    """The rules need both sources' types and titles: an adopter's rows keep the join they had (docs/metadata-source.md)."""
    left = pl.DataFrame({"lid": ["d1"], "key": ["4/2031/QH16"], "issued": ["2031-11-21"]})
    right = pl.DataFrame({"rid": ["1"], "key": ["4/2031/QH16"], "issued": ["2031-07-31"]})
    pairs, stats = P._match(left, right, ("pack", "metadata"))
    assert pairs.rows() == [("d1", "1")] and stats["rejected_type_mismatch"] == 0


def test_a_build_keeps_the_two_acts_apart_each_with_its_own_facts(tmp_path) -> None:
    """End to end: the law keeps ViLeOn's facts alone, the resolution becomes its own vbpl.vn document, and neither is
    a conflict any more; a citation of the number with its type names each."""
    vt = vileon_tables()
    docs = vt["documents"]
    law = {c: None for c in docs.columns} | {
        "doc_id": "9001", "doc_number": "4/2031/QH16", "doc_number_key": V.docnum_key("4/2031/QH16"),
        "doc_type_vi": "Luật", "title_vi": "Luật Phí Mẫu Ba", "title_core": "Phí Mẫu Ba",
        "issue_date": "2031-11-21", "effective_date": "2032-01-01", "validity": "in_force", "in_force": True,
        "status_text_conflict": False}
    vt = {**vt, "documents": pl.concat([docs, pl.DataFrame([law], schema=docs.schema)])}
    meta, rels = vbpl_tables()
    row = {c: None for c in meta.columns} | {
        "id": "NQ4", "title": "Nghị quyết số 04/2031/QH16 Về việc điều chỉnh chương trình công tác mẫu năm 2031",
        "so_ky_hieu": "04/2031/QH16", "ngay_ban_hanh": "31/07/2031", "loai_van_ban": "Nghị quyết",
        "ngay_co_hieu_luc": "31/07/2031", "ngay_het_hieu_luc": "31/12/2031", "co_quan_ban_hanh": "Quốc hội",
        "pham_vi": "Toàn quốc", "tinh_trang_hieu_luc": "Hết hiệu lực toàn bộ"}
    meta = pl.concat([meta, pl.DataFrame([row], schema=meta.schema)])
    kg, vb = tmp_path / "kg", tmp_path / "vbpl"
    kg.mkdir()
    vb.mkdir()
    for name, df in vt.items():
        df.write_parquet(kg / f"{name}.parquet")
    meta.write_parquet(vb / "metadata.parquet")
    rels.write_parquet(vb / "relationships.parquet")
    pack = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", out_dir=tmp_path / "out",
                      count_on="2032-06-01")
    d = read_table(pack, "documents").filter(pl.col("doc_id").is_in(["9001", "vbpl:NQ4"]))
    assert sorted(d.select("doc_id", "source", "vbpl_id").rows()) == [("9001", "vileon", None),
                                                                     ("vbpl:NQ4", "vbpl", "NQ4")]
    assert read_manifest(pack)["stats"]["crosswalk"]["rejected_type_mismatch"] == 1
    idx = ValidityIndex.load(pack)
    assert (idx.doc_state("9001", "2032-06-01"), idx.doc_state("vbpl:NQ4", "2032-06-01")) == ("in_force", "ended")
    assert idx.resolve("Luật 4/2031/QH16").doc_id == "9001"
    assert idx.resolve("Nghị quyết 4/2031/QH16").doc_id == "vbpl:NQ4"
