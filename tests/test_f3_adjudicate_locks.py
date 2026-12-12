"""The blind adjudication of the parser's gold test split: behaviour checked during it and found correct (passing locks).

Each lock is the neighbour of a finding in tests/test_f3_adjudicate_parser.py (the same construction without the part
that breaks it), so a fix of that finding cannot break what works today; two end-to-end locks show that the verdicts
the findings' end-to-end tests expect are what a correct parse gives. One lock is the shape of the held-out controls
the adjudication confirmed (phrase replacements across several laws cited with their amendment history).

Invented text only: every number, date, name and sentence is made up; the drafting formulas imitate the real ones.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from tests.synth import vbpl_tables, vileon_tables
from vn_legal_validity.amendments import parse_document
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import build_pack
from vn_legal_validity.vendor import vnlegal_text as V


def _parse(text: str) -> dict[str, tuple[set[tuple], list[str]]]:
    """{target number: ({(article, clause, point, op, attached, own date)}, unparsed reasons)}."""
    return {tp.target.number: ({(c.article_no, c.clause, c.point, c.op, c.attached, c.effective_date)
                                for c in tp.changes}, list(tp.unparsed)) for tp in parse_document(text).targets}


# --- ADJ-1's neighbours ---------------------------------------------------------------------------------------------
SUBS = [
    "a) Thay cụm từ “phiên họp thường kỳ” bằng cụm từ “phiên họp định kỳ” tại tên gọi của Chương III và tại các điều "
    "12, 13 và 15;",
    "b) Thay cụm từ “Thư ký phiên họp” bằng cụm từ “Thư ký Hội đồng” tại điểm c khoản 1 Điều 17, khoản 4 Điều 18;",
    "c) Thay cụm từ “Ban Tổng hợp” bằng cụm từ “Văn phòng” tại Mẫu 8 của Phụ lục."]


def _resolution(parent: str) -> str:
    return "\n".join([
        "ỦY BAN THƯỜNG VỤ MẪU", "Nghị quyết số: 48/2033/UBTVQH19", "Hà Nội, ngày 11 tháng 3 năm 2033",
        "NGHỊ QUYẾT SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ QUYẾT SỐ 12/2031/UBTVQH19", "QUYẾT NGHỊ:",
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị quyết số 12/2031/UBTVQH19 quy định về phiên họp chuyên đề",
        parent, *SUBS, "Điều 2. Hiệu lực thi hành", "Nghị quyết này có hiệu lực thi hành từ ngày được thông qua."])


def test_lock_phrase_changes_under_a_parent_that_names_no_annex_are_the_documents_own() -> None:
    changes, unparsed = _parse(_resolution("1. Thay thế cụm từ tại các điều, khoản như sau:"))["12/2031/UBTVQH19"]
    assert {u[:4] for u in changes} == {("12", None, None, "wording"), ("13", None, None, "wording"),
                                        ("15", None, None, "wording"), ("17", "1", "c", "wording"),
                                        ("18", "4", None, "wording")}
    # Mẫu 8 is reported. (Chương III's name, reworded beside the articles, leaves no "chapter" reason today: ADJ-3's
    # mechanism, harmless here since no article changes, so it is neither locked nor a test; gold g1 D14 counts it.)
    assert unparsed.count("annex") == 1


def test_lock_sub_items_under_an_annex_parent_are_reported_so_the_pair_is_never_silent() -> None:
    """ADJ-1 fixed: under a parent that names the annex's forms beside articles and clauses, each sub-item decides: its
    articles, clauses and points are the document's own wording changes, its form is reported (never silent)."""
    changes, unparsed = _parse(_resolution("1. Thay thế cụm từ tại các điều, khoản và mẫu của Phụ lục như sau:"))[
        "12/2031/UBTVQH19"]
    assert {u[:4] for u in changes} == {("12", None, None, "wording"), ("13", None, None, "wording"),
                                        ("15", None, None, "wording"), ("17", "1", "c", "wording"),
                                        ("18", "4", None, "wording")}
    assert unparsed.count("annex") == 1
    # a parent whose list names only the annex's units keeps every sub-item an annex change
    changes, unparsed = _parse(_resolution("1. Thay thế cụm từ tại các điều, khoản của Phụ lục như sau:"))[
        "12/2031/UBTVQH19"]
    assert changes == set() and unparsed.count("annex") == len(SUBS)


# --- ADJ-2's neighbours ---------------------------------------------------------------------------------------------
HEAD_2 = ["CHÍNH PHỦ", "Số: 63/2034/NĐ-CP", "NGHỊ ĐỊNH VỀ QUẢN LÝ VẬT TƯ MẪU"]
CLOSING = ["Điều 2. Hiệu lực thi hành", "1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2034."]
OF_45 = "của Nghị định số 45/2029/NĐ-CP ngày 14 tháng 9 năm 2029 của Chính phủ"
TITLE_45 = " quy định chi tiết thi hành một số điều của Luật Vật tư mẫu"
ENDS = " hết hiệu lực kể từ ngày Nghị định này có hiệu lực thi hành."
REPEALS_12_15 = {(str(n), None, None, "repealed", False, None) for n in (12, 13, 14, 15)}


@pytest.mark.parametrize("line", [f"2. Điều 12, 13, 14 và 15 {OF_45}{ENDS}",
                                  f"2. Điều 12, 13, 14 và 15 {OF_45}{TITLE_45}{ENDS}"], ids=["plain", "titled"])
def test_lock_an_expiry_list_without_a_locator_is_read(line: str) -> None:
    text = "\n".join([*HEAD_2, "Điều 1. Phạm vi điều chỉnh", "Nghị định này quy định việc quản lý vật tư mẫu.",
                      *CLOSING, line])
    assert _parse(text)["45/2029/NĐ-CP"] == (REPEALS_12_15, [])


def test_lock_a_located_list_naming_one_document_is_read_when_the_decree_is_amended_elsewhere() -> None:
    text = "\n".join([*HEAD_2, f"Điều 1. Sửa đổi, bổ sung một số điều {OF_45[4:]}",
                      "1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:", "“2. Cơ sở kinh doanh phải có kho riêng.”",
                      *CLOSING, f"2. Điều 12, 13, 14 và 15 Mục 3 Chương II {OF_45}{ENDS}"])
    assert _parse(text)["45/2029/NĐ-CP"] == (REPEALS_12_15 | {("5", "2", None, "amended", False, None)}, [])


# --- ADJ-3's neighbour ----------------------------------------------------------------------------------------------
CIRCULAR = ["BỘ MẪU", "Số: 64/2035/TT-BMU", "THÔNG TƯ QUY ĐỊNH ĐIỀU KIỆN KINH DOANH HÀNG MẪU"]
OF_19 = "Thông tư số 19/2031/TT-BMU ngày 06 tháng 4 năm 2031 của Bộ trưởng Bộ Mẫu quy định về kho hàng mẫu"
CHAPTER_ALONE = "\n".join([
    *CIRCULAR, f"Điều 3. Bãi bỏ một số điều của {OF_19}", "1. Bãi bỏ Chương III Thông tư số 19/2031/TT-BMU.",
    "2. Bãi bỏ Điều 40 Thông tư số 19/2031/TT-BMU.", "Điều 9. Hiệu lực thi hành",
    "Thông tư này có hiệu lực thi hành kể từ ngày 15 tháng 3 năm 2035."])


def test_lock_a_chapter_repealed_on_its_own_in_an_amending_article_is_reported() -> None:
    assert _parse(CHAPTER_ALONE)["19/2031/TT-BMU"] == ({("40", None, None, "repealed", False, None)}, ["chapter"])


# --- ADJ-4's neighbours ---------------------------------------------------------------------------------------------
HOLDERS = ["CHÍNH PHỦ", "Số: 37/2035/NĐ-CP", "NGHỊ ĐỊNH VỀ CHẾ ĐỘ HỖ TRỢ HỌC VIÊN MẪU", "Điều 1. Phạm vi điều chỉnh",
           "Nghị định này quy định một số chế độ đối với học viên mẫu.", "Điều 2. Hiệu lực thi hành",
           "1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 6 năm 2035."]
WHOLE_A = "Nghị định số 33/2026/NĐ-CP ngày 18 tháng 11 năm 2026 của Chính phủ quy định chế độ đối với học viên mẫu"
WHOLE_C = "Nghị định số 52/2028/NĐ-CP ngày 29 tháng 9 năm 2028 của Chính phủ về chế độ đối với gia đình học viên mẫu"
UNITS_B = "Khoản 2, Khoản 3, Khoản 8 Điều 4 Nghị định số 21/2027/NĐ-CP ngày 03 tháng 4 năm 2027 của Chính phủ"


@pytest.mark.parametrize("line", [f"2. {WHOLE_A}; {UNITS_B}{ENDS}", f"2. {UNITS_B}; {WHOLE_C}{ENDS}",
                                  f"2. {UNITS_B}{ENDS}"], ids=["document-then-units", "units-then-document", "units"])
def test_lock_units_before_or_after_one_whole_document_are_read_without_a_date_of_their_own(line: str) -> None:
    """The expiry "kể từ ngày Nghị định này có hiệu lực thi hành" is the acting document's date: no own date."""
    assert _parse("\n".join([*HOLDERS, line]))["21/2027/NĐ-CP"] == (
        {("4", k, None, "repealed", False, None) for k in ("2", "3", "8")}, [])


# --- ADJ-5's neighbour ----------------------------------------------------------------------------------------------
CHARTER = ("Điều lệ Quản lý kho mẫu ban hành kèm theo Nghị định số 171/2026/NĐ-CP ngày 22-11-2026 của Hội đồng Mẫu (nay "
           "là Chính phủ)")


@pytest.mark.parametrize("article", ["4", "7"])
def test_lock_a_dot_numbered_old_item_on_a_numbered_clause_of_a_charter_is_the_decrees_attached_change(
        article: str) -> None:
    """D1: a unit of a regulation issued with a decree is the decree's change with attached=True, at every number."""
    text = "\n".join(["CHÍNH PHỦ", "Số: 71/2029/NĐ-CP", "NGHỊ ĐỊNH BAN HÀNH QUY CHẾ QUẢN LÝ HOẠT ĐỘNG KINH DOANH NGỌC MẪU",
                      "NGHỊ ĐỊNH:", "Điều 1. Ban hành kèm theo Nghị định này Quy chế Quản lý hoạt động kinh doanh ngọc mẫu.",
                      "Điều 2.", "1. Nghị định này thay thế Nghị định số 88/2027/NĐ-CP.",
                      f"2. Khoản 3 Điều {article} của {CHARTER} được sửa lại: \"Các loại ngọc mẫu khi đưa ra khỏi kho\".",
                      "Điều 3. Nghị định này có hiệu lực thi hành từ ngày ban hành."])
    assert _parse(text)["171/2026/NĐ-CP"] == ({(article, "3", None, "amended", True, None)}, [])


# --- ADJ-7's neighbour ----------------------------------------------------------------------------------------------
def test_lock_dropping_a_point_named_as_a_point_repeals_only_that_point() -> None:
    of_61 = "Nghị định số 61/2030/NĐ-CP ngày 14 tháng 2 năm 2030 của Chính phủ"
    text = "\n".join(["CHÍNH PHỦ", "Số: 43/2032/NĐ-CP", "NGHỊ ĐỊNH SỬA ĐỔI MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 61/2030/NĐ-CP",
                      "NGHỊ ĐỊNH:", f"Điều 1. Sửa đổi Điều 5 và điểm c Điều 9 của {of_61}, như sau:",
                      "1. Sửa đổi Điều 5 như sau: “Điều 5. Cơ sở phải có kho riêng.”", f"2. Bỏ điểm c Điều 9 của {of_61}.",
                      "Điều 2. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 3 năm 2032."])
    assert _parse(text)["61/2030/NĐ-CP"] == (
        {("5", None, None, "amended", False, None), ("9", None, "c", "repealed", False, None)}, [])


# --- ADJ-6's neighbours ---------------------------------------------------------------------------------------------
def _multi(item: str) -> str:
    return "\n".join([
        "CHÍNH PHỦ", "Số: 57/2036/NĐ-CP", "NGHỊ ĐỊNH SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 26/2031/NĐ-CP",
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 26/2031/NĐ-CP ngày 05 tháng 8 năm 2031 của Chính phủ",
        "1. Sửa đổi, bổ sung khoản 4 Điều 6 như sau:", "“4. Cơ sở kinh doanh hàng mẫu là cơ sở đã đăng ký.”", item,
        "Điều 2. Hiệu lực thi hành", "Nghị định này có hiệu lực thi hành từ ngày 15 tháng 9 năm 2036."])


ADD_LOWER = "2. Bổ sung điểm đ khoản 2 Điều 17 như sau:\n“đ) Cơ sở không duy trì đủ điều kiện về kho bảo quản.”"


@pytest.mark.parametrize(("item", "op"), [(ADD_LOWER, "added"), ("2. Bãi bỏ điểm đ khoản 2 Điều 17.", "repealed")],
                         ids=["add", "repeal"])
def test_lock_a_lower_case_point_letter_is_that_point(item: str, op: str) -> None:
    assert _parse(_multi(item))["26/2031/NĐ-CP"] == (
        {("6", "4", None, "amended", False, None), ("17", "2", "đ", op, False, None)}, [])


# --- the held-out controls' shape: phrase replacements across several laws, history references --------------------
def test_lock_phrase_replacements_across_laws_with_history_references() -> None:
    """Units of each law named after its own units are wording changes; "đã được sửa đổi, bổ sung … theo Luật số …"
    names history, not a target (gold g1 D12, D20)."""
    text = "\n".join([
        "QUỐC HỘI MẪU", "Luật số: 41/2034/QH19", "LUẬT TỔ CHỨC MẪU", "Chương IX ĐIỀU KHOẢN THI HÀNH",
        "Điều 120. Hiệu lực thi hành", "1. Luật này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2035.",
        "2. Thay thế cụm từ “cơ sở công lập” bằng cụm từ “đơn vị sự nghiệp công lập” quy định tại điểm c khoản 3 Điều 52 "
        "của Bộ luật Mẫu số 11/2031/QH19 đã được sửa đổi, bổ sung một số điều theo Luật số 12/2033/QH19 ; Điều 19 của "
        "Luật Thanh tra mẫu số 13/2032/QH19 ; các điều 3, 20 và 34 của Luật Kho mẫu số 14/2032/QH19 ."])
    got = _parse(text)
    assert set(got) == {"11/2031/QH19", "13/2032/QH19", "14/2032/QH19"}
    assert got["11/2031/QH19"] == ({("52", "3", "c", "wording", False, None)}, [])
    assert got["13/2032/QH19"] == ({("19", None, None, "wording", False, None)}, [])
    assert got["14/2032/QH19"] == ({(a, None, None, "wording", False, None) for a in ("3", "20", "34")}, [])


# --- end to end: what a correct parse gives (the verdicts the findings' end-to-end tests expect) --------------------
REVISION = "fedcba9876543210fedcba9876543210fedcba98"       # a made-up texts revision (the snapshot folder's name)
T_PT, A_PT = "Q81", "Q82"                # 26/2031/NĐ-CP and the decree adding its point đ (lower case)
T_CH, A_CH = "Q83", "Q84"                # 19/2031/TT-BMU and the circular repealing its Chương III and Điều 40


def _inputs(root: Path) -> tuple[Path, Path, Path]:
    vt = vileon_tables()
    docs = vt["documents"]
    rows = [(T_PT, "26/2031/NĐ-CP", "Nghị định", "2031-08-05", "2031-10-01", "in_force_amended"),
            (A_PT, "57/2036/NĐ-CP", "Nghị định", "2036-06-17", "2036-09-15", "in_force"),
            (T_CH, "19/2031/TT-BMU", "Thông tư", "2031-04-06", "2031-06-01", "in_force_amended"),
            (A_CH, "64/2035/TT-BMU", "Thông tư", "2035-01-20", "2035-03-15", "in_force")]
    extra = pl.DataFrame([{
        "doc_id": d, "doc_number": n, "doc_number_key": V.docnum_key(n), "doc_type_vi": t,
        "title_vi": f"{t} {n} về hoạt động mẫu", "title_core": "hoạt động mẫu", "issue_date": iss,
        "effective_date": eff, "expiry_date": None, "validity": val, "in_force": True, "status_text_conflict": False,
        "legal_force_rank": 1, "url": f"https://example.invalid/{d}"} for d, n, t, iss, eff, val in rows],
        schema=docs.schema)
    arts = vt["articles"]
    own = pl.DataFrame([{"article_id": f"{d}::dieu-{no}", "doc_id": d, "article_no": str(no), "segment": "main",
                         "heading": f"Điều {no}", "position": no} for d in (T_PT, T_CH) for no in range(1, 41)],
                       schema=arts.schema)
    changes = vt["changes"]
    events = pl.DataFrame([{"change_id": f"{a}-amended-{f}", "acting_doc_id": a, "affected_doc_id": f,
                            "kind": "amended", "effective_date": day, "evidence": "(synthetic evidence)"}
                           for a, f, day in ((A_PT, T_PT, "2036-09-15"), (A_CH, T_CH, "2035-03-15"))],
                          schema=changes.schema)
    vt = {**vt, "documents": pl.concat([docs, extra]), "articles": pl.concat([arts, own]),
          "changes": pl.concat([changes, events])}
    kg, vb, texts = root / "vileon-kg", root / "vbpl", root / "texts" / REVISION
    for d in (kg, vb, texts):
        d.mkdir(parents=True)
    for name, df in vt.items():
        df.write_parquet(kg / f"{name}.parquet")
    meta, rels = vbpl_tables()
    meta.write_parquet(vb / "metadata.parquet")
    rels.write_parquet(vb / "relationships.parquet")
    pl.DataFrame([{"id": A_PT, "doc_number": "57/2036/NĐ-CP", "vn_text": _multi(ADD_LOWER)},
                  {"id": A_CH, "doc_number": "64/2035/TT-BMU", "vn_text": CHAPTER_ALONE}]).write_parquet(
        texts / "documents-00000-of-00001.parquet")
    return kg, vb, texts


@pytest.fixture(scope="module")
def idx(tmp_path_factory) -> ValidityIndex:
    kg, vb, texts = _inputs(tmp_path_factory.mktemp("adj-lock-inputs"))
    pack = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", count_on="2026-12-09",
                      out_dir=tmp_path_factory.mktemp("adj-lock-pack"), texts_dir=texts)
    return ValidityIndex.load(pack, verify=True)


def test_lock_a_point_added_in_lower_case_is_not_yet_before_its_date_and_leaves_its_siblings(idx) -> None:
    assert idx.article_coverage(T_PT, A_PT) == "parsed"
    assert idx.article_state(T_PT, "17", clause="2", point="đ", on="2036-09-14").state == "not_yet"
    assert idx.article_state(T_PT, "17", clause="2", point="đ", on="2036-10-01").state == "amended"
    sibling = idx.article_state(T_PT, "17", clause="2", point="a", on="2036-10-01")
    assert sibling.state == "in_force" and sibling.complete


def test_lock_a_reported_chapter_leaves_the_documents_other_articles_unverified(idx) -> None:
    assert idx.article_coverage(T_CH, A_CH) == "partial"
    assert idx.article_state(T_CH, "40", on="2035-04-01").state == "repealed"
    other = idx.article_state(T_CH, "15", on="2035-04-01")
    assert other.state == "unverified" and not other.complete
    before = idx.article_state(T_CH, "15", on="2035-03-14")
    assert before.state == "in_force" and before.complete
