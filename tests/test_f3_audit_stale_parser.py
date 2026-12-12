"""The audit of stale verdicts on real data: wrong `article_repealed` verdicts found on real data whose root cause is the parser
(amendments.py). Each test reproduces the real shape with invented documents only (every number, name, date and
sentence is made up); the real cases are in the audit's findings and report, never here.

- AS-1: "Bãi bỏ nội dung: “…” (quy định) tại <unit>" (a colon before the quoted words) repeals the whole unit; the
  same instruction without the colon is a part (amended).
- AS-2: "Bãi bỏ <content> tại <unit>" (a norm, a fee line: words that are not a unit) repeals the whole unit.
- AS-3: a scoped expiry, "… hết hiệu lực thi hành đối với <subjects>", in a list intro or after the units, repeals the
  whole unit for everyone.
- AS-4: "Bãi bỏ <content>; đồng thời, điều chỉnh … theo quy định tại <units>": the units of the second clause (another
  verb) are read as repealed.
- AS-5: items under "Thay đổi một số cụm từ sau:" ("<units> từ “X” thành “Y”") take the article heading's "Bãi bỏ"
  and are read as repeals.
- AS-7: an article heading that ends with a list of unit words ("Bãi bỏ các điều, khoản") followed by its first item's
  number ("1. Bãi bỏ khoản 4 Điều 7, …"), on one line or two: the item number is read as "khoản 1" of that article.
- AS-8: a clause numbered in Roman numerals ("Bãi bỏ Điểm 4, Khoản III, Điều 1 …") is not read: the whole Điều 1 is
  repealed.
- AS-9: an item that opens with the article's own heading ("2. Điều 12. <its title>, bãi bỏ Điểm b, Khoản 2 “…”")
  repeals the whole article.
- AS-10: "bãi bỏ Điều 3, … Quy định về … và Phụ lục I ban hành kèm theo Quyết định số …": with an annex named between
  the regulation's name and "ban hành kèm theo", the units are not marked ``attached`` (D1), so the decision's own
  Điều 3 is reported repealed instead of a caution.

Each has a parser-level test and an end-to-end one (`pack build --texts` with the real rules parser, then
check_answer): check says `article_repealed` (exit 1) for a unit the text only partly changes (AS-7: does not touch).
Precision first: a part changed is `amended` (or a caution), never a repeal.
"""

from __future__ import annotations

import pytest

from tests.test_f3_audit_stale_locks import HDND, UBND, amending_text, build_world, flags
from vn_legal_validity.amendments import parse_document
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex

BMA = "Bộ trưởng Bộ Mẫu"


def _repealed(text: str, number: str) -> set[tuple[str, str | None, str | None]]:
    """The units the parser reads as repealed in one target."""
    return {(c.article_no, c.clause, c.point) for tp in parse_document(text).targets if tp.target.number == number
            for c in tp.changes if c.op == "repealed"}


# --- AS-1 ------------------------------------------------------------------------------------------------------------
AS1_TEXT = amending_text(
    "07/2035/NQ-HĐND", "Mẫu, ngày 28 tháng 4 năm 2035",
    "NGHỊ QUYẾT Bãi bỏ một số nội dung của Nghị quyết số 01/2035/NQ-HĐND",
    f"Điều 1. Bãi bỏ một số nội dung của Nghị quyết số 01/2035/NQ-HĐND ngày 18 tháng 02 năm 2035 của {HDND} quy định "
    "chính sách hỗ trợ mẫu",
    "1. Bãi bỏ nội dung: “người lao động mẫu nghỉ việc trước tuổi” quy định tại Điều 1.",
    "2. Bãi bỏ nội dung: “Đối với viên chức mẫu” quy định tại khoản 1 Điều 5.",
    "3. Bãi bỏ khoản 2 Điều 5.",
    "Điều 2. Nghị quyết này có hiệu lực từ ngày 01 tháng 5 năm 2035.", issuer=HDND)


def test_as1_quoted_content_after_a_colon_is_a_part_of_the_unit() -> None:
    repealed = _repealed(AS1_TEXT, "01/2035/NQ-HĐND")
    assert ("5", "2", None) in repealed                                   # the plain repeal next to them stands
    assert {("1", None, None), ("5", "1", None)} & repealed == set()


def test_as1_without_the_colon_the_same_words_are_a_part() -> None:
    """The control: the parser already reads "nội dung “…” tại <unit>" as a part; only the colon breaks it."""
    repealed = _repealed(AS1_TEXT.replace("nội dung: “", "nội dung “"), "01/2035/NQ-HĐND")
    assert repealed == {("5", "2", None)}


# --- AS-2 ------------------------------------------------------------------------------------------------------------
AS2_TEXT = amending_text(
    "185/2035/NQ-HĐND", "Mẫu, ngày 20 tháng 7 năm 2035",
    "NGHỊ QUYẾT Sửa đổi Nghị quyết số 110/2033/NQ-HĐND",
    f"Điều 1. Sửa đổi, bổ sung một số nội dung của Nghị quyết số 110/2033/NQ-HĐND ngày 08 tháng 12 năm 2033 của {HDND} "
    "quy định định mức phân bổ kinh phí mẫu",
    "1. Sửa đổi khoản 2 Điều 2 như sau:", "“2. Nội dung mẫu đã sửa.”",
    "2. Bãi bỏ định mức phân bổ kinh phí mẫu của cấp huyện tại điểm a khoản 1; bỏ cụm từ “cấp huyện” tại điểm e "
    "khoản 2 Điều 3.",
    "3. Bãi bỏ nội dung thu và mức thu lệ phí cấp bản sao mẫu: 3.000 đồng/bản sao ở cấp xã tại điểm c khoản 5 Điều 4.",
    "Điều 2. Nghị quyết này có hiệu lực từ ngày 01 tháng 8 năm 2035.", issuer=HDND)


def test_as2_content_named_by_its_words_at_a_unit_is_a_part_of_it() -> None:
    assert _repealed(AS2_TEXT, "110/2033/NQ-HĐND") & {("3", "1", "a"), ("4", "5", "c")} == set()


# --- AS-3 ------------------------------------------------------------------------------------------------------------
AS3_TEXT = amending_text(
    "22/2035/TT-BMA", "Hà Nội, ngày 20 tháng 11 năm 2035", "THÔNG TƯ Quy định tỷ lệ bảo đảm an toàn mẫu",
    "Điều 1. Phạm vi điều chỉnh", "Thông tư này quy định tỷ lệ bảo đảm an toàn mẫu.",
    "Điều 2. Hiệu lực thi hành", "1. Thông tư này có hiệu lực thi hành kể từ ngày 01 tháng 01 năm 2036.",
    "2. Các văn bản, quy định sau đây hết hiệu lực thi hành đối với ngân hàng thương mại mẫu:",
    f"- Điều 4 Thông tư số 13/2035/TT-BMA ngày 21 tháng 8 năm 2035 của {BMA} sửa đổi, bổ sung một số điều của các "
    "Thông tư có liên quan.", issuer="Bộ Mẫu")
AS3_PASSIVE = amending_text(
    "23/2035/TT-BMA", "Hà Nội, ngày 20 tháng 11 năm 2035", "THÔNG TƯ Quy định tỷ lệ bảo đảm an toàn mẫu",
    "Điều 1. Phạm vi điều chỉnh", "Thông tư này quy định tỷ lệ bảo đảm an toàn mẫu.",
    "Điều 2. Hiệu lực thi hành", "1. Thông tư này có hiệu lực thi hành kể từ ngày 01 tháng 01 năm 2036.",
    f"2. Điều 4 Thông tư số 13/2035/TT-BMA ngày 21 tháng 8 năm 2035 của {BMA} hết hiệu lực thi hành đối với các quy "
    "định về ngân hàng thương mại mẫu.", issuer="Bộ Mẫu")


@pytest.mark.parametrize("text", [
    pytest.param(AS3_TEXT, id="list-intro"),
    pytest.param(AS3_PASSIVE, id="passive"),
])
def test_as3_an_expiry_for_some_subjects_only_is_no_repeal(text) -> None:
    assert ("4", None, None) not in _repealed(text, "13/2035/TT-BMA")


def test_as3_the_active_form_keeps_a_scope_it_knows() -> None:
    """The control: "Bãi bỏ <units> … đối với các quy định về …" is already narrowed (amended)."""
    text = AS3_PASSIVE.replace(
        f"2. Điều 4 Thông tư số 13/2035/TT-BMA ngày 21 tháng 8 năm 2035 của {BMA} hết hiệu lực thi hành đối với",
        f"2. Bãi bỏ Điều 4 Thông tư số 13/2035/TT-BMA ngày 21 tháng 8 năm 2035 của {BMA} đối với")
    assert ("4", None, None) not in _repealed(text, "13/2035/TT-BMA")


# --- AS-4 ------------------------------------------------------------------------------------------------------------
AS4_TEXT = amending_text(
    "04/2035/NQ-HĐND", "Mẫu, ngày 11 tháng 7 năm 2035", "NGHỊ QUYẾT Quy định lực lượng mẫu ở cơ sở",
    "Điều 1. Phạm vi điều chỉnh", "Nghị quyết này quy định lực lượng mẫu ở cơ sở.",
    "Điều 2. Điều khoản thi hành",
    "1. Bãi bỏ quy định chức danh Phó Trưởng ban mẫu (không chuyên trách) và mức phụ cấp đối với chức danh này; đồng "
    "thời, điều chỉnh số lượng tương ứng theo quy định tại khoản 1 Điều 2; điểm a khoản 1 Điều 4 và khoản 1 Điều 7 "
    f"Nghị quyết số 38/2033/NQ-HĐND ngày 09 tháng 12 năm 2033 của {HDND}.",
    "2. Nghị quyết này có hiệu lực từ ngày 11 tháng 7 năm 2035.", issuer=HDND)


def test_as4_units_a_second_verb_adjusts_are_not_repealed() -> None:
    assert _repealed(AS4_TEXT, "38/2033/NQ-HĐND") & {("2", "1", None), ("4", "1", "a"), ("7", "1", None)} == set()


# --- AS-5 ------------------------------------------------------------------------------------------------------------
AS5_TEXT = amending_text(
    "19/2035/QĐ-UBND", "Mẫu, ngày 13 tháng 8 năm 2035",
    "QUYẾT ĐỊNH Sửa đổi, bãi bỏ một số điều của Quy định mẫu về nếp sống",
    f"Điều 1. Sửa đổi, bổ sung một số điều của Quyết định số 74/2033/QĐ-UBND ngày 15 tháng 3 năm 2033 của {UBND} như "
    "sau:", "1. Sửa đổi khoản 3 Điều 3 như sau:", "“3. Nội dung mẫu đã sửa.”",
    "Điều 2. Bãi bỏ một số điều, khoản và thay đổi một số cụm từ",
    "1. Bãi bỏ khoản 1 Điều 4; Điều 9 của Quyết định số 74/2033/QĐ-UBND ngày 15 tháng 3 năm 2033.",
    "2. Thay đổi một số cụm từ sau:",
    "a) Khoản 1 Điều 3, khoản 2 Điều 7 từ “không” thành “không nên”.",
    "b) Khoản 1 Điều 13 thay đổi cụm từ “chỉ mời” thành “chỉ nên mời”.",
    "Điều 3. Quyết định này có hiệu lực từ ngày 01 tháng 9 năm 2035.")


def test_as5_a_wording_change_under_a_repealing_heading_is_no_repeal() -> None:
    assert _repealed(AS5_TEXT, "74/2033/QĐ-UBND") & {("3", "1", None), ("7", "2", None), ("13", "1", None)} == set()


# --- AS-7 ------------------------------------------------------------------------------------------------------------
AS7_TEXT = amending_text(
    "12/2036/QĐ-TTg", "Hà Nội, ngày 26 tháng 02 năm 2036",
    "QUYẾT ĐỊNH Sửa đổi, bổ sung một số điều của Quyết định số 72/2033/QĐ-TTg",
    "Điều 1. Sửa đổi, bổ sung một số điều của Quyết định số 72/2033/QĐ-TTg ngày 15 tháng 11 năm 2033 của Thủ tướng "
    "Chính phủ như sau:", "1. Sửa đổi Điều 9 như sau:", "“Điều 9. Nội dung mẫu đã sửa.”",
    "Điều 2. Bãi bỏ các điều, khoản 1. Bãi bỏ khoản 4 Điều 7, Điều 14, Điều 16.",
    "2. Thay đổi từ “xuất khẩu mẫu” thành từ “ngoại thương mẫu” tại các Điều 2, 5.",
    "Điều 3. Quyết định này có hiệu lực từ ngày 15 tháng 4 năm 2036.", issuer="Thủ tướng Chính phủ")


@pytest.mark.parametrize("text", [
    pytest.param(AS7_TEXT, id="glued"),
    pytest.param(AS7_TEXT.replace("các điều, khoản 1. Bãi bỏ", "các điều, khoản\n1. Bãi bỏ"), id="two-lines")])
def test_as7_an_item_number_after_a_heading_s_unit_words_is_no_clause(text) -> None:
    repealed = _repealed(text, "72/2033/QĐ-TTg")
    assert {("7", "4", None), ("14", None, None), ("16", None, None)} <= repealed     # what item 1 repeals
    assert ("7", "1", None) not in repealed


# --- AS-8, AS-9 -------------------------------------------------------------------------------------------------------
AS8_TEXT = amending_text(
    "20/2036/NQ-HĐND", "Mẫu, ngày 10 tháng 3 năm 2036", "NGHỊ QUYẾT Sửa đổi, bổ sung và bãi bỏ một số loại phí mẫu",
    "Điều 1. Sửa đổi, bổ sung và bãi bỏ một số loại phí như sau:",
    f"- Bãi bỏ Điểm 4, Khoản III, Điều 1, Nghị quyết số 37/2032/NQ-HĐND ngày 19 tháng 7 năm 2032 của {HDND}.",
    "Điều 2. Nghị quyết này có hiệu lực từ ngày 01 tháng 4 năm 2036.", issuer=HDND)
AS9_TEXT = amending_text(
    "21/2036/QĐ-UBND", "Mẫu, ngày 10 tháng 3 năm 2036", "QUYẾT ĐỊNH Bãi bỏ một số nội dung của quy chế thi đua mẫu",
    "Điều 1. Bãi bỏ một số nội dung tại Điều 6, 12 của Quy chế thi đua mẫu ban hành kèm theo Quyết định số "
    f"36/2032/QĐ-UBND ngày 04 tháng 11 năm 2032 của {UBND}, cụ thể như sau:",
    "1. Điều 6. Đăng ký thi đua mẫu, bãi bỏ Khoản 3, Điều 6: “Các danh hiệu đăng ký thi đua mẫu”.",
    "2. Điều 12. Cờ Thi đua mẫu, bãi bỏ Điểm b, Khoản 2 “Tổ chức mẫu đạt trong sạch vững mạnh”.",
    "Điều 2. Quyết định này có hiệu lực từ ngày 01 tháng 4 năm 2036.")


def test_as8_a_roman_numbered_clause_s_point_is_no_repeal_of_the_article() -> None:
    assert ("1", None, None) not in _repealed(AS8_TEXT, "37/2032/NQ-HĐND")


def test_as9_an_item_that_names_its_article_s_heading_repeals_only_what_it_names() -> None:
    repealed = _repealed(AS9_TEXT, "36/2032/QĐ-UBND")
    assert ("6", "3", None) in repealed                                    # what item 1 repeals
    assert {("6", None, None), ("12", None, None)} & repealed == set()


# --- AS-10 -----------------------------------------------------------------------------------------------------------
AS10_TEXT = amending_text(
    "62/2034/QĐ-UBND", "Mẫu, ngày 25 tháng 10 năm 2034",
    "QUYẾT ĐỊNH Ban hành quy định về bồi thường chi phí di chuyển tài sản mẫu",
    "Điều 1. Ban hành kèm theo Quyết định này Quy định về bồi thường chi phí di chuyển tài sản mẫu.",
    "Điều 2. Điều khoản thi hành",
    "Quyết định này có hiệu lực từ ngày 05 tháng 11 năm 2034 và bãi bỏ Điều 3, khoản 2 Điều 4, Điều 5 Quy định về giá "
    f"bồi thường mẫu và Phụ lục I ban hành kèm theo Quyết định số 43/2032/QĐ-UBND ngày 28 tháng 9 năm 2032 của {UBND}.")


def _attached(text: str, number: str) -> set[tuple[str, str | None, bool]]:
    return {(c.article_no, c.clause, bool(c.attached)) for tp in parse_document(text).targets
            if tp.target.number == number for c in tp.changes}


def test_as10_control_without_the_annex_the_units_are_the_regulation_s() -> None:
    text = AS10_TEXT.replace(" và Phụ lục I ban hành", " ban hành")
    assert _attached(text, "43/2032/QĐ-UBND") == {("3", None, True), ("4", "2", True), ("5", None, True)}


def test_as10_an_annex_named_with_the_regulation_keeps_its_units_attached() -> None:
    assert _attached(AS10_TEXT, "43/2032/QĐ-UBND") == {("3", None, True), ("4", "2", True), ("5", None, True)}


# --- end to end: check exits 1 on a unit that is only partly changed ---------------------------------------------------
DOCS = [
    ("R01", "01/2035/NQ-HĐND", "Nghị quyết", "Nghị quyết quy định chính sách hỗ trợ mẫu", "2035-02-18", "2035-03-01",
     "in_force_amended"),
    ("R07", "07/2035/NQ-HĐND", "Nghị quyết", "Nghị quyết bãi bỏ một số nội dung của Nghị quyết số 01/2035/NQ-HĐND",
     "2035-04-28", "2035-05-01", "in_force"),
    ("R11", "110/2033/NQ-HĐND", "Nghị quyết", "Nghị quyết quy định định mức phân bổ kinh phí mẫu", "2033-12-08",
     "2034-01-01", "in_force_amended"),
    ("R18", "185/2035/NQ-HĐND", "Nghị quyết", "Nghị quyết sửa đổi Nghị quyết số 110/2033/NQ-HĐND", "2035-07-20",
     "2035-08-01", "in_force"),
    ("R13", "13/2035/TT-BMA", "Thông tư", "Thông tư sửa đổi, bổ sung một số điều của các Thông tư có liên quan",
     "2035-08-21", "2035-10-05", "in_force_amended"),
    ("R22", "22/2035/TT-BMA", "Thông tư", "Thông tư quy định tỷ lệ bảo đảm an toàn mẫu", "2035-11-20", "2036-01-01",
     "in_force"),
    ("R38", "38/2033/NQ-HĐND", "Nghị quyết", "Nghị quyết quy định chức danh mẫu ở cấp xã", "2033-12-09",
     "2034-01-01", "in_force_amended"),
    ("R04", "04/2035/NQ-HĐND", "Nghị quyết", "Nghị quyết quy định lực lượng mẫu ở cơ sở", "2035-07-11", "2035-07-11",
     "in_force"),
    ("R74", "74/2033/QĐ-UBND", "Quyết định", "Quyết định ban hành quy định mẫu về nếp sống", "2033-03-15",
     "2033-03-25", "in_force_amended"),
    ("R19", "19/2035/QĐ-UBND", "Quyết định", "Quyết định sửa đổi, bãi bỏ một số điều của quy định mẫu về nếp sống",
     "2035-08-13", "2035-09-01", "in_force"),
    ("R72", "72/2033/QĐ-TTg", "Quyết định", "Quyết định về chương trình mẫu", "2033-11-15", "2034-01-01",
     "in_force_amended"),
    ("R12", "12/2036/QĐ-TTg", "Quyết định", "Quyết định sửa đổi, bổ sung một số điều của Quyết định số 72/2033/QĐ-TTg",
     "2036-02-26", "2036-04-15", "in_force"),
]
ARTICLES = {"R01": [str(i) for i in range(1, 7)], "R11": [str(i) for i in range(1, 6)],
            "R13": [str(i) for i in range(1, 7)], "R38": [str(i) for i in range(1, 9)],
            "R74": [str(i) for i in range(1, 16)], "R72": [str(i) for i in range(1, 17)]}
EVENTS = [("R07", "R01", "partially_repealed", "2035-05-01"), ("R18", "R11", "amended", "2035-08-01"),
          ("R22", "R13", "partially_repealed", "2036-01-01"), ("R04", "R38", "partially_repealed", "2035-07-11"),
          ("R19", "R74", "amended", "2035-09-01"), ("R12", "R72", "amended", "2036-04-15")]
TEXTS = {"R07": ("07/2035/NQ-HĐND", AS1_TEXT), "R18": ("185/2035/NQ-HĐND", AS2_TEXT),
         "R22": ("22/2035/TT-BMA", AS3_TEXT), "R04": ("04/2035/NQ-HĐND", AS4_TEXT),
         "R19": ("19/2035/QĐ-UBND", AS5_TEXT), "R12": ("12/2036/QĐ-TTg", AS7_TEXT)}


@pytest.fixture(scope="module")
def pack(tmp_path_factory):
    return build_world(tmp_path_factory.mktemp("as-parser"), docs=DOCS, articles=ARTICLES, events=EVENTS, texts=TEXTS)


@pytest.fixture(scope="module")
def idx(pack) -> ValidityIndex:
    return ValidityIndex.load(pack, verify=True)


CASES = [  # id, finding, citation, unit as check reports it, date
    ("AS-1", "khoản 1 Điều 5 Nghị quyết 01/2035/NQ-HĐND", "khoản 1 Điều 5", "2035-06-01"),
    ("AS-2", "điểm a khoản 1 Điều 3 Nghị quyết 110/2033/NQ-HĐND", "điểm a khoản 1 Điều 3", "2035-09-01"),
    ("AS-3", "Điều 4 Thông tư 13/2035/TT-BMA", "Điều 4", "2036-02-01"),
    ("AS-4", "điểm a khoản 1 Điều 4 Nghị quyết 38/2033/NQ-HĐND", "điểm a khoản 1 Điều 4", "2035-08-01"),
    ("AS-5", "khoản 2 Điều 7 Quyết định 74/2033/QĐ-UBND", "khoản 2 Điều 7", "2035-10-01"),
    ("AS-7", "khoản 1 Điều 7 Quyết định 72/2033/QĐ-TTg", "khoản 1 Điều 7", "2036-05-01"),
]


@pytest.mark.parametrize(("citation", "unit", "on"), [
    pytest.param(c, u, on, id=f)
    for f, c, u, on in CASES])
def test_check_does_not_call_a_partly_changed_unit_repealed(idx, citation, unit, on) -> None:
    assert flags(idx, f"Theo {citation}, quy định như sau.", on)[unit][0] != "article_repealed"


def test_the_cli_exits_0_on_the_six_units_still_in_force(pack, tmp_path, capsys) -> None:
    for _, citation, _, on in CASES:
        answer = tmp_path / "answer.txt"
        answer.write_text(f"Theo {citation}, quy định như sau.", encoding="utf-8")
        assert main(["check", "--pack", str(pack), "--on", on, str(answer)]) == 0, citation
        capsys.readouterr()
