"""Parser findings from the blind adjudication of the held-out test split (area: parser,
amendments.py).

Each test is one confirmed construction, ``xfail(strict=True)`` with its finding id until a fix makes it pass; the
records (the real cases, their consequences on the final pack, suggested fixes) are in the findings file of that adjudication.
The parser-level tests reproduce each construction; the end-to-end tests (a pack built from invented tables and
texts) show the verdict a construction gives today where the same text also changes the target in a way the parser
reads, so the pair reads as ``parsed``.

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


def _target(text: str, number: str):
    found = [tp for tp in parse_document(text).targets if tp.target.number == number]
    assert len(found) <= 1
    return found[0] if found else None


def _units(text: str, number: str) -> set[tuple[str, str | None, str | None, str]]:
    tp = _target(text, number)
    return {(c.article_no, c.clause, c.point, c.op) for c in tp.changes} if tp else set()


# --- ADJ-1: a parent that names the annex's forms among its places makes every sub-item an annex change ------------
RESOLUTION = "\n".join([
    "ỦY BAN THƯỜNG VỤ MẪU", "Nghị quyết số: 47/2033/UBTVQH19", "Hà Nội, ngày 10 tháng 3 năm 2033",
    "NGHỊ QUYẾT SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ QUYẾT SỐ 12/2031/UBTVQH19 QUY ĐỊNH VỀ PHIÊN HỌP CHUYÊN ĐỀ",
    "QUYẾT NGHỊ:",
    "Điều 1. Sửa đổi, bổ sung một số điều của Nghị quyết số 12/2031/UBTVQH19 quy định về phiên họp chuyên đề",
    "1. Thay thế cụm từ tại các điều, khoản và mẫu của Phụ lục như sau:",
    "a) Thay cụm từ “phiên họp thường kỳ” bằng cụm từ “phiên họp định kỳ” tại tên gọi của Chương III và tại các "
    "điều 12, 13 và 15;",
    "b) Thay cụm từ “Thư ký phiên họp” bằng cụm từ “Thư ký Hội đồng” tại điểm c khoản 1 Điều 17, khoản 4 Điều 18;",
    "c) Thay cụm từ “thị xã” bằng cụm từ “phường” tại điểm a khoản 3 Điều 20 và Mẫu 5 của Phụ lục;",
    "d) Thay cụm từ “Ban Tổng hợp” bằng cụm từ “Văn phòng” tại Mẫu 8 của Phụ lục.",
    "2. Bổ sung hoặc bỏ cụm từ tại các điều, khoản và mẫu của Phụ lục như sau:",
    "a) Bổ sung cụm từ “; khoản 5 Điều 31” vào sau cụm từ “khoản 1 Điều 16” tại Điều 2;",
    "b) Bỏ cụm từ “cấp huyện” tại khoản 2 Điều 21, điểm b khoản 3 Điều 22 và tại Mẫu 5 của Phụ lục.",
    "Điều 2. Hiệu lực thi hành", "Nghị quyết này có hiệu lực thi hành từ ngày được thông qua."])


def test_adj1_units_under_a_parent_that_also_names_the_annex_forms_are_the_documents_own() -> None:
    """The sub-items name the resolution's articles and, apart, its annex's forms ("… và Mẫu 5 của Phụ lục"): each
    named article, clause and point is a wording change; only the forms are annex instructions (gold g1 D2, D20)."""
    tp = _target(RESOLUTION, "12/2031/UBTVQH19")
    assert tp is not None
    assert {(c.article_no, c.clause, c.point, c.op) for c in tp.changes} == {
        ("12", None, None, "wording"), ("13", None, None, "wording"), ("15", None, None, "wording"),
        ("17", "1", "c", "wording"), ("18", "4", None, "wording"), ("20", "3", "a", "wording"),
        ("2", None, None, "wording"), ("21", "2", None, "wording"), ("22", "3", "b", "wording")}
    assert "annex" in tp.unparsed            # "tại Mẫu 8 của Phụ lục": a form, not an article unit


# --- ADJ-2: an expiry list located by section and chapter ("Điều …, … Mục 3 Chương II, Chương VI của …") -----------
DECREE = "\n".join([
    "CHÍNH PHỦ", "Số: 61/2034/NĐ-CP", "Hà Nội, ngày 10 tháng 5 năm 2034",
    "NGHỊ ĐỊNH VỀ QUẢN LÝ VẬT TƯ MẪU",
    "Điều 1. Phạm vi điều chỉnh", "Nghị định này quy định việc quản lý vật tư mẫu.",
    "Điều 2. Hiệu lực thi hành", "1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2034."])
OF_45 = ("của Nghị định số 45/2029/NĐ-CP ngày 14 tháng 9 năm 2029 của Chính phủ quy định chi tiết thi hành một số điều "
         "của Luật Vật tư mẫu")
LOCATED = (f"2. Điều 12 , 13 , 14 và 15 Mục 3 Chương II , Chương VI {OF_45} hết hiệu lực kể từ ngày Nghị định này có "
           "hiệu lực thi hành.")


@pytest.mark.parametrize("line", [
    LOCATED,                                                                    # as written, spaces before commas
    LOCATED.replace(" , ", ", "),
    LOCATED.replace(" , Chương VI", ""),                                        # the locator alone
    LOCATED.replace(" Mục 3 Chương II", ""),                                    # the chapter alone
], ids=["spaced", "plain", "locator", "chapter"])
def test_adj2_articles_ended_with_a_section_locator_or_a_chapter_are_read(line: str) -> None:
    """"Mục 3 Chương II" only locates the listed articles (gold g1 D11): each listed article is repealed; a chapter
    named on its own ("Chương VI") is a chapter instruction, so the pair is partial."""
    text = DECREE + "\n" + line + "\n"
    assert {(a, c, p, op) for a, c, p, op in _units(text, "45/2029/NĐ-CP")} == {
        (str(n), None, None, "repealed") for n in (12, 13, 14, 15)}
    tp = _target(text, "45/2029/NĐ-CP")
    assert ("chapter" in tp.unparsed) == ("Chương VI" in line)


AMENDS_45 = "\n".join([
    "CHÍNH PHỦ", "Số: 63/2034/NĐ-CP", "Hà Nội, ngày 11 tháng 5 năm 2034",
    "NGHỊ ĐỊNH SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 45/2029/NĐ-CP NGÀY 14 THÁNG 9 NĂM 2029 CỦA CHÍNH PHỦ",
    "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 45/2029/NĐ-CP ngày 14 tháng 9 năm 2029 của Chính phủ",
    "1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:", "“2. Cơ sở kinh doanh phải có kho bảo quản riêng.”",
    "Điều 2. Hiệu lực thi hành", "1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2034."])


@pytest.mark.parametrize("line", [LOCATED.replace(" , ", ", "), LOCATED.replace(" , Chương VI", "")],
                         ids=["locator-and-chapter", "locator"])
def test_adj2_located_articles_are_read_when_the_decree_is_amended_elsewhere(line: str) -> None:
    """The sentence names two documents (the decree and, in its title, the law it implements), so the fallback to
    "the one document the sentence names" fails and the instruction is dropped before any reason is recorded."""
    assert _units(AMENDS_45 + "\n" + line + "\n", "45/2029/NĐ-CP") == {("5", "2", None, "amended")} | {
        (str(n), None, None, "repealed") for n in (12, 13, 14, 15)}


# --- ADJ-3: a chapter or section ended beside units, or outside an amending article, leaves no reason --------------
AMENDING = "\n".join([
    "CHÍNH PHỦ", "Số: 62/2034/NĐ-CP", "Hà Nội, ngày 12 tháng 5 năm 2034",
    "NGHỊ ĐỊNH SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 47/2030/NĐ-CP NGÀY 23 THÁNG 10 NĂM 2030 CỦA CHÍNH PHỦ",
    "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 47/2030/NĐ-CP ngày 23 tháng 10 năm 2030 của Chính phủ",
    "1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:", "“2. Cơ sở kinh doanh phải có kho bảo quản riêng.”",
    "Điều 2. Hiệu lực thi hành", "1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2034."])
OF_47 = "của Nghị định số 47/2030/NĐ-CP ngày 23 tháng 10 năm 2030 của Chính phủ"


@pytest.mark.parametrize(("line", "reason"), [
    (f"2. Chương VII {OF_47} hết hiệu lực kể từ ngày Nghị định này có hiệu lực thi hành.", "chapter"),
    (f"2. Bãi bỏ Chương VII {OF_47}.", "chapter"),
    (f"2. Mục 3 Chương IV {OF_47} hết hiệu lực kể từ ngày Nghị định này có hiệu lực thi hành.", "section"),
    (f"2. Điều 12, 13 và Chương VII {OF_47} hết hiệu lực kể từ ngày Nghị định này có hiệu lực thi hành.", "chapter"),
    (f"2. Chương II, Chương III và Điều 17 Chương V {OF_47} hết hiệu lực thi hành kể từ ngày Nghị định này có hiệu "
     "lực thi hành.", "chapter"),
], ids=["chapter-expiry", "chapter-repeal", "section-expiry", "articles-and-chapter", "chapters-and-article"])
def test_adj3_a_chapter_or_section_ended_in_a_closing_article_is_reported(line: str, reason: str) -> None:
    tp = _target(AMENDING + "\n" + line + "\n", "47/2030/NĐ-CP")
    assert tp is not None and reason in tp.unparsed


CIRCULAR = "\n".join(["BỘ MẪU", "Số: 64/2035/TT-BMU", "THÔNG TƯ QUY ĐỊNH ĐIỀU KIỆN KINH DOANH HÀNG MẪU"])
OF_19 = "Thông tư số 19/2031/TT-BMU ngày 06 tháng 4 năm 2031 của Bộ trưởng Bộ Mẫu quy định về kho hàng mẫu"


@pytest.mark.parametrize("body", [
    # an amending article: the article is read, the chapter beside it is dropped
    [f"Điều 3. Bãi bỏ một số điều của {OF_19}", "1. Bãi bỏ Chương III và Điều 40 Thông tư số 19/2031/TT-BMU."],
    # an article whose heading is only its first item's number, the item's text on the next line
    ["Điều 8. 1.", f"Bãi bỏ Chương III {OF_19}.", "2. Sửa đổi, bổ sung Điều 30 Thông tư số 19/2031/TT-BMU như sau:",
     "“Điều 30. Cơ sở kinh doanh hàng mẫu phải có kho riêng.”"],
], ids=["chapter-and-article", "bare-heading"])
def test_adj3_a_chapter_repealed_beside_units_or_outside_an_amending_heading_is_reported(body: list[str]) -> None:
    text = "\n".join([CIRCULAR, "Điều 1. Phạm vi điều chỉnh", "Thông tư này quy định điều kiện kinh doanh hàng mẫu.",
                      *body, "Điều 9. Hiệu lực thi hành", "Thông tư này có hiệu lực thi hành kể từ ngày 15 tháng 3 "
                      "năm 2035."])
    tp = _target(text, "19/2031/TT-BMU")
    assert tp is not None and tp.changes and "chapter" in tp.unparsed


# --- ADJ-4: units of a document between two whole documents, one expiry verb at the end -----------------------------
HOLDERS = "\n".join([
    "CHÍNH PHỦ", "Số: 37/2035/NĐ-CP", "Hà Nội, ngày 15 tháng 4 năm 2035",
    "NGHỊ ĐỊNH VỀ CHẾ ĐỘ HỖ TRỢ HỌC VIÊN MẪU",
    "Điều 1. Phạm vi điều chỉnh", "Nghị định này quy định một số chế độ đối với học viên mẫu.",
    "Điều 2. Hiệu lực thi hành", "1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 6 năm 2035."])
WHOLE_A = "Nghị định số 33/2026/NĐ-CP ngày 18 tháng 11 năm 2026 của Chính phủ quy định chế độ đối với học viên mẫu"
WHOLE_C = "Nghị định số 52/2028/NĐ-CP ngày 29 tháng 9 năm 2028 của Chính phủ về chế độ đối với gia đình học viên mẫu"
UNITS_B = ("Khoản 2, Khoản 3, Khoản 8 Điều 4 Nghị định số 21/2027/NĐ-CP ngày 03 tháng 4 năm 2027 của Chính phủ về việc "
           "sửa đổi Điều lệ tổ chức của trường mẫu ban hành kèm theo Nghị định số 44/2025/NĐ-CP "
           "ngày 07 tháng 8 năm 2025 của Chính phủ")
EXPIRY = "hết hiệu lực kể từ ngày Nghị định này có hiệu lực thi hành."


@pytest.mark.parametrize("line", [
    f"2. {WHOLE_A}; {UNITS_B}; {WHOLE_C} {EXPIRY}",
    f"2. {WHOLE_A}; {UNITS_B.replace('Khoản ', 'khoản ')}; {WHOLE_C} {EXPIRY}",
    f"2. Bãi bỏ {WHOLE_A}; {UNITS_B}; {WHOLE_C}.",
], ids=["expiry", "lower-case", "repeal"])
def test_adj4_units_between_two_whole_documents_before_one_verb_are_read(line: str) -> None:
    assert _units(HOLDERS + "\n" + line + "\n", "21/2027/NĐ-CP") == {
        ("4", "2", None, "repealed"), ("4", "3", None, "repealed"), ("4", "8", None, "repealed")}


AMENDS_19 = "\n".join([
    "BỘ MẪU", "Số: 66/2035/TT-BMU", "THÔNG TƯ SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA THÔNG TƯ SỐ 19/2031/TT-BMU",
    "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 19/2031/TT-BMU ngày 06 tháng 4 năm 2031 của Bộ trưởng Bộ Mẫu",
    "1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:", "“2. Cơ sở kinh doanh phải có kho riêng.”",
    "Điều 2. Hiệu lực thi hành", "1. Thông tư này có hiệu lực thi hành kể từ ngày 15 tháng 3 năm 2035."])
WHOLE_07 = "Thông tư số 07/2028/TT-BMU ngày 11 tháng 5 năm 2028 của Bộ trưởng Bộ Mẫu"
WHOLE_23 = "Thông tư số 23/2030/TT-BMU ngày 02 tháng 6 năm 2030 của Bộ trưởng Bộ Mẫu"
UNITS_19 = "Thông tư số 19/2031/TT-BMU ngày 06 tháng 4 năm 2031 của Bộ trưởng Bộ Mẫu"


@pytest.mark.parametrize("line", [
    f"2. {WHOLE_07}; Điều 9, Điều 10 {UNITS_19}; {WHOLE_23} {EXPIRY.replace('Nghị định', 'Thông tư')}",
    f"2. Bãi bỏ {WHOLE_07} và Điều 9, Điều 10 {UNITS_19}.",
], ids=["semicolon-list", "whole-and-units"])
def test_adj4_units_after_a_whole_document_are_read_when_the_target_is_amended_elsewhere(line: str) -> None:
    """The same text amends Thông tư 19/2031 in Điều 1, so the target is known and the pair would read as parsed."""
    assert _units(AMENDS_19 + "\n" + line + "\n", "19/2031/TT-BMU") == {
        ("5", "2", None, "amended"), ("9", None, None, "repealed"), ("10", None, None, "repealed")}


# --- ADJ-5: an old-style item: "1- …. 2- Khoản c Điều 4 của Điều lệ … ban hành kèm theo …" in the heading line ----------
OLD = "\n".join([
    "CHÍNH PHỦ", "Số: 71/2029/NĐ-CP", "NGHỊ ĐỊNH CỦA CHÍNH PHỦ SỐ 71/2029/NĐ-CP NGÀY 05-12-2029 BAN HÀNH QUY CHẾ QUẢN LÝ "
    "HOẠT ĐỘNG KINH DOANH NGỌC MẪU", "NGHỊ ĐỊNH:",
    "Điều 1. Ban hành kèm theo Nghị định này Quy chế Quản lý hoạt động kinh doanh ngọc mẫu."])
CHARTER = ("Điều lệ Quản lý kho mẫu ban hành kèm theo Nghị định số 171/2026/NĐ-CP ngày 22-11-2026 của Hội đồng Mẫu (nay "
           "là Chính phủ)")
CLOSE = "Điều 3. Nghị định này có hiệu lực thi hành từ ngày ban hành."
NEW = "\"Các loại ngọc mẫu khi đưa ra khỏi kho\""


@pytest.mark.parametrize(("article", "expected"), [
    # as old decrees write it: dash-numbered items run on in the heading line, a lettered "khoản" under the article
    (f"Điều 2. 1- Nghị định này thay thế Nghị định số 88/2027/NĐ-CP ngày 3-8-2027 của Chính phủ ban hành Quy chế quản "
     f"lý kinh doanh ngọc mẫu. 2- Khoản c Điều 4 của {CHARTER} được sửa lại: {NEW}. Các quy định khác của Điều lệ giữ "
     "nguyên.", ("4", None, "c", "amended")),
    # each blocker alone: the lettered "khoản" on a dot-numbered line of its own ...
    (f"Điều 2.\n1. Nghị định này thay thế Nghị định số 88/2027/NĐ-CP.\n2. Khoản c Điều 4 của {CHARTER} được sửa lại: "
     f"{NEW}.", ("4", None, "c", "amended")),
    # ... dash markers with a numbered clause ...
    (f"Điều 2.\n1- Nghị định này thay thế Nghị định số 88/2027/NĐ-CP.\n2- Khoản 3 Điều 4 của {CHARTER} được sửa lại: "
     f"{NEW}.", ("4", "3", None, "amended")),
    # ... and a passive instruction run on in its article's heading
    (f"Điều 2. Khoản 3 Điều 4 của {CHARTER} được sửa đổi như sau: {NEW}.", ("4", "3", None, "amended")),
], ids=["as-written", "lettered-khoan", "dash-items", "glued-heading"])
def test_adj5_old_style_items_and_lettered_clauses_are_read(article: str, expected: tuple) -> None:
    """The unit is the charter's, so it is the issuing decree's change flagged attached (D1; gold g1 D5, D25). The
    same line with a dot-numbered item and a numbered clause is read (tests/test_f3_adjudicate_locks.py)."""
    tp = _target("\n".join([OLD, article, CLOSE]), "171/2026/NĐ-CP")
    assert tp is not None
    assert [(c.article_no, c.clause, c.point, c.op, c.attached) for c in tp.changes] == [(*expected, True)]


OF_52 = "Nghị định số 52/2027/NĐ-CP ngày 21-3-2027 của Chính phủ về quản lý kho mẫu"
OLD_MIXED = "\n".join([
    "CHÍNH PHỦ", "Số: 72/2029/NĐ-CP", "NGHỊ ĐỊNH CỦA CHÍNH PHỦ SỐ 72/2029/NĐ-CP NGÀY 06-12-2029 SỬA ĐỔI MỘT SỐ ĐIỀU CỦA "
    "NGHỊ ĐỊNH SỐ 52/2027/NĐ-CP", "NGHỊ ĐỊNH:",
    "Điều 1. Ban hành kèm theo Nghị định này Quy chế Quản lý hoạt động kinh doanh ngọc mẫu.",
    f"Điều 2. Khoản 2 Điều 3 của {OF_52} được sửa đổi như sau: {NEW}.",
    "Điều 3. Bộ trưởng các Bộ chịu trách nhiệm thi hành Nghị định này.",
    f"Điều 4. Bãi bỏ Điều 9 của {OF_52}.",
    "Điều 5. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 01 năm 2030."])


def test_adj5_an_old_style_item_beside_a_read_instruction_is_not_lost() -> None:
    tp = _target(OLD_MIXED, "52/2027/NĐ-CP")
    assert tp is not None
    assert {(c.article_no, c.clause, c.point, c.op) for c in tp.changes} == {
        ("3", "2", None, "amended"), ("9", None, None, "repealed")}


# --- ADJ-6: an upper-case point letter ("điểm Đ") is read as no point -----------------------------------------------
MULTI = "\n".join([
    "CHÍNH PHỦ", "Số: 57/2036/NĐ-CP", "Hà Nội, ngày 17 tháng 6 năm 2036",
    "NGHỊ ĐỊNH SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 26/2031/NĐ-CP NGÀY 05 THÁNG 8 NĂM 2031 CỦA CHÍNH PHỦ VỀ "
    "QUẢN LÝ HOẠT ĐỘNG KINH DOANH HÀNG MẪU",
    "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 26/2031/NĐ-CP ngày 05 tháng 8 năm 2031 của Chính phủ về quản "
    "lý hoạt động kinh doanh hàng mẫu",
    "1. Sửa đổi, bổ sung khoản 4 Điều 6 như sau:", "“4. Cơ sở kinh doanh hàng mẫu là cơ sở đã đăng ký.”",
    "{item}",
    "Điều 2. Hiệu lực thi hành", "Nghị định này có hiệu lực thi hành từ ngày 15 tháng 9 năm 2036."])
ADD_UPPER = "2. Bổ sung điểm Đ khoản 2 Điều 17 như sau:\n“Đ) Cơ sở không duy trì đủ điều kiện về kho bảo quản.”"


@pytest.mark.parametrize(("item", "expected"), [
    (ADD_UPPER, ("17", "2", "đ", "added")),
    ("2. Bãi bỏ điểm Đ khoản 2 Điều 17.", ("17", "2", "đ", "repealed")),
    ("2. Bổ sung điểm Đ vào sau điểm d khoản 2 Điều 17 như sau:\n“Đ) Cơ sở không duy trì đủ điều kiện.”",
     ("17", "2", "đ", "added")),
], ids=["add", "repeal", "add-after-point-d"])
def test_adj6_an_upper_case_point_letter_is_that_point(item: str, expected: tuple) -> None:
    """Gold g1 D21: upper-case point letters are recorded lower-case; the change is the point's, never its clause's
    or a neighbouring point's."""
    assert _units(MULTI.format(item=item), "26/2031/NĐ-CP") == {("6", "4", None, "amended"), expected}


# --- ADJ-7: a lettered "khoản <letter>" (old drafting for a point) is no unit: the change lands on the whole article --
OF_61 = "Nghị định số 61/2030/NĐ-CP ngày 14 tháng 2 năm 2030 của Chính phủ"


def _letters(body: list[str]) -> str:
    return "\n".join(["CHÍNH PHỦ", "Số: 43/2032/NĐ-CP", "NGHỊ ĐỊNH SỬA ĐỔI MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 61/2030/NĐ-CP",
                      "NGHỊ ĐỊNH:", *body, "Điều 2. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 3 năm 2032."])


LETTER_DROP = [f"Điều 1. Sửa đổi Điều 5 và khoản c Điều 9 của {OF_61}, như sau:",
               "1. Sửa đổi Điều 5 như sau: “Điều 5. Cơ sở phải có kho riêng.”", f"2. Bỏ khoản c Điều 9 của {OF_61}."]


@pytest.mark.parametrize(("body", "expected"), [
    (LETTER_DROP, {("5", None, None, "amended"), ("9", None, "c", "repealed")}),
    ([f"Điều 1. Bãi bỏ khoản c Điều 9 của {OF_61}."], {("9", None, "c", "repealed")}),
    ([f"Điều 1. Bãi bỏ khoản c, khoản d Điều 9 của {OF_61}."], {("9", None, "c", "repealed"), ("9", None, "d", "repealed")}),
    ([f"Điều 1. Sửa đổi, bổ sung khoản b Điều 3 của {OF_61} như sau:", "- Cơ sở phải có kho riêng."],
     {("3", None, "b", "amended")}),
], ids=["drop-item", "repeal", "repeal-two", "amend"])
def test_adj7_a_lettered_khoan_is_a_point_never_its_whole_article(body: list[str], expected: set) -> None:
    """Gold g1 D5: an old lettered "khoản b" is the point (article, null, "b"). Whatever unit a fix chooses, a repeal
    of one lettered item must never repeal its whole article."""
    assert _units(_letters(body), "61/2030/NĐ-CP") == expected


# --- the consequences where the pair still reads as parsed: a pack built from invented tables and texts -------------
REVISION = "0123456789abcdef0123456789abcdef01234567"       # a made-up texts revision (the snapshot folder's name)
T_POINT, A_POINT = "Q61", "Q62"          # ADJ-6: 26/2031/NĐ-CP and the decree adding its point đ
T_SEMI, A_SEMI = "Q63", "Q64"            # ADJ-4: 45/2029/NĐ-CP and the decree whose closing line ends its articles
T_CHAP, A_CHAP = "Q65", "Q66"            # ADJ-3: 47/2030/NĐ-CP and the decree ending its Chương VII
T_LOC, A_LOC = "Q67", "Q68"              # ADJ-2: 49/2029/NĐ-CP and the decree ending its located articles
T_OLD, A_OLD = "Q69", "Q70"              # ADJ-5: 52/2027/NĐ-CP and the old-style decree amending it
T_LET, A_LET = "Q71", "Q72"              # ADJ-7: 61/2030/NĐ-CP and the decree dropping its "khoản c Điều 9"
SEMI_TEXT = "\n".join([
    "CHÍNH PHỦ", "Số: 64/2034/NĐ-CP", "Hà Nội, ngày 12 tháng 5 năm 2034",
    "NGHỊ ĐỊNH SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 45/2029/NĐ-CP NGÀY 14 THÁNG 9 NĂM 2029 CỦA CHÍNH PHỦ",
    "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 45/2029/NĐ-CP ngày 14 tháng 9 năm 2029 của Chính phủ",
    "1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:", "“2. Cơ sở kinh doanh phải có kho bảo quản riêng.”",
    "Điều 2. Hiệu lực thi hành", "1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2034.",
    f"2. {WHOLE_A}; Điều 12, Điều 13 Nghị định số 45/2029/NĐ-CP ngày 14 tháng 9 năm 2029 của Chính phủ; {WHOLE_C} "
    f"{EXPIRY}"])
CHAP_TEXT = AMENDING + f"\n2. Chương VII {OF_47} hết hiệu lực kể từ ngày Nghị định này có hiệu lực thi hành."
LOC_TEXT = "\n".join([
    "CHÍNH PHỦ", "Số: 65/2034/NĐ-CP", "Hà Nội, ngày 13 tháng 5 năm 2034",
    "NGHỊ ĐỊNH SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 49/2029/NĐ-CP NGÀY 16 THÁNG 9 NĂM 2029 CỦA CHÍNH PHỦ",
    "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 49/2029/NĐ-CP ngày 16 tháng 9 năm 2029 của Chính phủ",
    "1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:", "“2. Cơ sở kinh doanh phải có kho bảo quản riêng.”",
    "Điều 2. Hiệu lực thi hành", "1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2034.",
    "2. Điều 12, 13 và 14 Mục 3 Chương II của Nghị định số 49/2029/NĐ-CP ngày 16 tháng 9 năm 2029 của Chính phủ quy "
    "định chi tiết thi hành một số điều của Luật Vật tư mẫu hết hiệu lực kể từ ngày Nghị định này có hiệu lực thi hành."])
POINT_TEXT = MULTI.format(item=ADD_UPPER)


def _inputs(root: Path) -> tuple[Path, Path, Path]:
    """tests/synth.py's world plus six decrees (articles 1-30 listed), their amending decrees, ViLeOn's
    document-level events and a texts dataset holding the six amending texts."""
    vt = vileon_tables()
    docs = vt["documents"]
    rows = [(T_POINT, "26/2031/NĐ-CP", "2031-08-05", "2031-10-01", "in_force_amended"),
            (A_POINT, "57/2036/NĐ-CP", "2036-06-17", "2036-09-15", "in_force"),
            (T_SEMI, "45/2029/NĐ-CP", "2029-09-14", "2029-11-01", "in_force_amended"),
            (A_SEMI, "64/2034/NĐ-CP", "2034-05-12", "2034-07-01", "in_force"),
            (T_CHAP, "47/2030/NĐ-CP", "2030-10-23", "2030-12-01", "in_force_amended"),
            (A_CHAP, "62/2034/NĐ-CP", "2034-05-12", "2034-07-01", "in_force"),
            (T_LOC, "49/2029/NĐ-CP", "2029-09-16", "2029-11-01", "in_force_amended"),
            (A_LOC, "65/2034/NĐ-CP", "2034-05-13", "2034-07-01", "in_force"),
            (T_OLD, "52/2027/NĐ-CP", "2027-03-21", "2027-05-01", "in_force_amended"),
            (A_OLD, "72/2029/NĐ-CP", "2029-12-06", "2030-01-01", "in_force"),
            (T_LET, "61/2030/NĐ-CP", "2030-02-14", "2030-04-01", "in_force_amended"),
            (A_LET, "43/2032/NĐ-CP", "2032-01-20", "2032-03-01", "in_force")]
    extra = pl.DataFrame([{
        "doc_id": d, "doc_number": n, "doc_number_key": V.docnum_key(n), "doc_type_vi": "Nghị định",
        "title_vi": f"Nghị định {n} về hoạt động mẫu", "title_core": "hoạt động mẫu", "issue_date": iss,
        "effective_date": eff, "expiry_date": None, "validity": val, "in_force": True, "status_text_conflict": False,
        "legal_force_rank": 1, "url": f"https://example.invalid/{d}"} for d, n, iss, eff, val in rows], schema=docs.schema)
    arts = vt["articles"]
    own = pl.DataFrame([{"article_id": f"{d}::dieu-{no}", "doc_id": d, "article_no": str(no), "segment": "main",
                         "heading": f"Điều {no}", "position": no} for d in (T_POINT, T_SEMI, T_CHAP, T_LOC, T_OLD, T_LET)
                        for no in range(1, 31)], schema=arts.schema)
    changes = vt["changes"]
    events = pl.DataFrame([{"change_id": f"{a}-amended-{f}", "acting_doc_id": a, "affected_doc_id": f,
                            "kind": "amended", "effective_date": day, "evidence": "(synthetic evidence)"}
                           for a, f, day in ((A_POINT, T_POINT, "2036-09-15"), (A_SEMI, T_SEMI, "2034-07-01"),
                                             (A_CHAP, T_CHAP, "2034-07-01"), (A_LOC, T_LOC, "2034-07-01"),
                                             (A_OLD, T_OLD, "2030-01-01"), (A_LET, T_LET, "2032-03-01"))],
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
    pl.DataFrame([{"id": A_POINT, "doc_number": "57/2036/NĐ-CP", "vn_text": POINT_TEXT},
                  {"id": A_SEMI, "doc_number": "64/2034/NĐ-CP", "vn_text": SEMI_TEXT},
                  {"id": A_CHAP, "doc_number": "62/2034/NĐ-CP", "vn_text": CHAP_TEXT},
                  {"id": A_LOC, "doc_number": "65/2034/NĐ-CP", "vn_text": LOC_TEXT},
                  {"id": A_OLD, "doc_number": "72/2029/NĐ-CP", "vn_text": OLD_MIXED},
                  {"id": A_LET, "doc_number": "43/2032/NĐ-CP", "vn_text": _letters(LETTER_DROP)}]).write_parquet(
        texts / "documents-00000-of-00001.parquet")
    return kg, vb, texts


@pytest.fixture(scope="module")
def idx(tmp_path_factory) -> ValidityIndex:
    kg, vb, texts = _inputs(tmp_path_factory.mktemp("adj-inputs"))
    pack = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", count_on="2026-12-09",
                      out_dir=tmp_path_factory.mktemp("adj-pack"), texts_dir=texts)
    return ValidityIndex.load(pack, verify=True)


def test_adj6_a_point_added_in_upper_case_is_not_yet_before_its_date(idx) -> None:
    before = idx.article_state(T_POINT, "17", clause="2", point="đ", on="2036-09-14")
    assert before.state == "not_yet"
    assert idx.article_state(T_POINT, "17", clause="2", point="a", on="2036-10-01").state == "in_force"


def test_adj4_an_article_ended_mid_list_is_not_verified_after_its_expiry(idx) -> None:
    after = idx.article_state(T_SEMI, "12", on="2034-08-01")
    assert after.state == "repealed"


def test_adj3_after_a_chapter_ends_no_article_is_verified(idx) -> None:
    after = idx.article_state(T_CHAP, "15", on="2034-08-01")
    assert after.state == "unverified" and not after.complete


def test_adj2_a_located_article_is_not_verified_after_its_expiry(idx) -> None:
    after = idx.article_state(T_LOC, "12", on="2034-08-01")
    assert after.state == "repealed"


def test_adj5_a_clause_amended_in_old_style_is_not_verified_after_the_amendment(idx) -> None:
    after = idx.article_state(T_OLD, "3", clause="2", on="2030-02-01")
    assert after.state == "amended"


def test_adj7_dropping_one_lettered_item_does_not_repeal_its_article(idx) -> None:
    assert idx.article_state(T_LET, "9", clause="1", on="2032-04-01").state == "in_force"
    assert idx.article_state(T_LET, "9", on="2032-04-01").state == "amended"
