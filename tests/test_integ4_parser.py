"""The parser's cases that needed both how targets are read and how units are read, or that came up when the fixes
were put together, with the cases next to them: what each rule reads and what it must leave alone.

- ADJ-2 with ADJ-3: a chapter or a large section listed after units with a comma ("Điều 12, 13 và 15, Chương VI của
  …") is an object of its own and records its reason; without the comma it locates the units (PT masks the locator).
- FIX4-BUILD-2: lower units no article takes, before the document named after them ("Khoản 2 … Mục II Phần B Thông tư
  số X … hướng dẫn … quy định tại Điều 18 …"), are X's (a reason, never Điều 18 of another act); a guide's title may
  list words before the units it places.
- FIX4-BUILD-3: a whole document listed on its own spares the units its exception names ("…, trừ Điều 8 của …").
- FIX4-PT-1: a law named without a number inside a regulation's name that runs on to "ban hành kèm theo" and a
  numbered document is a word of the name; the units are the numbered document's (attached).

Every number, name and sentence is invented.
"""

from __future__ import annotations

import pytest

from vn_legal_validity.amendments import METHOD, parse_document

DECREE = "\n".join([
    "CHÍNH PHỦ", "Số: 61/2034/NĐ-CP", "Hà Nội, ngày 10 tháng 5 năm 2034", "NGHỊ ĐỊNH VỀ QUẢN LÝ VẬT TƯ MẪU",
    "Điều 1. Phạm vi điều chỉnh", "Nghị định này quy định việc quản lý vật tư mẫu.",
    "Điều 2. Hiệu lực thi hành", "1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2034."])
OF_45 = "của Nghị định số 45/2029/NĐ-CP ngày 14 tháng 9 năm 2029 của Chính phủ"
PROV = "ỦY BAN NHÂN DÂN TỈNH MẪU\nSố: {n}\nTỉnh Mẫu, ngày {d}\nQUYẾT ĐỊNH\n{t}\nQUYẾT ĐỊNH:\n"
DECISION = PROV.format(n="40/2035/QĐ-UBND", d="03 tháng 6 năm 2035", t="SỬA ĐỔI QUY ĐỊNH MẪU")
EFFECT = "Điều 9. Quyết định này có hiệu lực thi hành kể từ ngày 15 tháng 6 năm 2035.\n"


def target(text: str, number: str):
    return next((tp for tp in parse_document(text).targets if tp.target.number == number), None)


def units(text: str, number: str) -> list[tuple]:
    tp = target(text, number)
    return [] if tp is None else [(c.article_no, c.clause, c.point, c.op, c.attached) for c in tp.changes]


def test_the_method_names_this_parser() -> None:
    assert METHOD == "amend-parse-v3" and parse_document("").method == METHOD


# --- ADJ-2 / ADJ-3 ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("line", "reason"), [
    (f"2. Điều 12, 13 và 15, Chương VI {OF_45} hết hiệu lực.", "chapter"),
    (f"2. Điều 12, 13 và 15, Mục 2 {OF_45} hết hiệu lực.", "section"),
    (f"2. Điều 12, 13 và 15 Mục 3 Chương II {OF_45} hết hiệu lực.", None),     # a locator: the articles only
    (f"2. Điều 12, 13 và 15 Chương II {OF_45} hết hiệu lực.", None),
])
def test_a_container_listed_after_a_comma_is_an_object_and_one_without_it_a_locator(line: str, reason) -> None:
    text = DECREE + "\n" + line + "\n"
    assert {(a, op) for a, _c, _p, op, _at in units(text, "45/2029/NĐ-CP")} == {
        ("12", "repealed"), ("13", "repealed"), ("15", "repealed")}
    unparsed = target(text, "45/2029/NĐ-CP").unparsed
    assert (reason in unparsed) if reason else not unparsed


# --- FIX4-BUILD-2 ----------------------------------------------------------------------------------------------------
CLOSING = "\n".join([
    "BỘ MẪU", "Số: 80/2031/TT-BMA", "THÔNG TƯ Hướng dẫn quản lý thuế mẫu",
    "Điều 1. Phạm vi điều chỉnh", "Thông tư này hướng dẫn quản lý thuế mẫu.",
    "Điều 2. Hiệu lực thi hành", "1. Thông tư này có hiệu lực thi hành kể từ ngày 01 tháng 01 năm 2032.",
    "2. Thông tư này bãi bỏ nội dung tại các Thông tư sau:"])


def test_units_of_a_section_are_reported_for_their_own_document_never_for_one_its_title_names() -> None:
    text = CLOSING + "\n" + ("a) Khoản 2, khoản 3 Mục II Thông tư số 56/2028/TT-BMA ngày 23/6/2028 của Bộ Mẫu hướng dẫn "
                             "kê khai, nộp và quyết toán các khoản thu quy định tại Điều 18 Quy chế tài chính mẫu ban "
                             "hành kèm theo Nghị định số 142/2027/NĐ-CP ngày 5/9/2027 của Chính phủ.")
    assert target(text, "142/2027/NĐ-CP") is None
    assert target(text, "56/2028/TT-BMA").unparsed == ("section",) and units(text, "56/2028/TT-BMA") == []


def test_an_object_after_a_guides_title_and_a_semicolon_is_still_read() -> None:
    text = CLOSING + "\n" + ("a) Thông tư số 56/2028/TT-BMA ngày 23/6/2028 của Bộ Mẫu hướng dẫn kê khai, nộp và quyết "
                             "toán các khoản thu; Điều 18 Thông tư số 57/2028/TT-BMA ngày 24/6/2028 của Bộ Mẫu.")
    assert units(text, "57/2028/TT-BMA") == [("18", None, None, "repealed", False)]


def test_a_guides_title_never_swallows_the_contents_listed_after_it() -> None:
    # "… và các nội dung quy định tại Điều 18 Thông tư số Y": a second object, not words of X's title
    text = CLOSING + "\n" + ("a) Thông tư số 56/2028/TT-BMA ngày 23/6/2028 của Bộ Mẫu hướng dẫn kê khai và các nội dung "
                             "quy định tại Điều 18 Thông tư số 57/2028/TT-BMA ngày 24/6/2028 của Bộ Mẫu.")
    assert target(text, "57/2028/TT-BMA") is not None


# --- FIX4-BUILD-3 ----------------------------------------------------------------------------------------------------
EXPIRING = "\n".join([
    "BỘ MẪU", "Số: 10/2031/TT-BMA", "THÔNG TƯ Quy định về hồ sơ mẫu",
    "Điều 1. Phạm vi điều chỉnh", "Thông tư này quy định về hồ sơ mẫu.",
    "Điều 2. Hiệu lực thi hành", "1. Thông tư này có hiệu lực thi hành kể từ ngày 01 tháng 8 năm 2031."])


@pytest.mark.parametrize("intro", ["2. Các Thông tư sau đây hết hiệu lực kể từ ngày Thông tư này có hiệu lực thi hành:",
                                   "2. Bãi bỏ các Thông tư sau:"])
@pytest.mark.parametrize("spared", ["Điều 8", "khoản 2 Điều 5", "các Điều 8 và 9"])
def test_a_listed_whole_document_spares_what_its_exception_names(intro: str, spared: str) -> None:
    text = EXPIRING + "\n" + intro + "\n" + (
        f"a) Thông tư số 33/2027/TT-BMA ngày 29 tháng 9 năm 2027 của Bộ Mẫu, trừ {spared} của Thông tư số "
        "33/2027/TT-BMA;\nb) Thông tư số 34/2027/TT-BMA ngày 30 tháng 9 năm 2027 của Bộ Mẫu.")
    assert units(text, "33/2027/TT-BMA") == []
    assert target(text, "33/2027/TT-BMA").unparsed == ("whole_document",)


def test_an_exception_inside_a_units_repeal_still_narrows_the_article_it_names() -> None:
    text = EXPIRING + "\n2. Bãi bỏ Điều 5, Điều 6 của Thông tư số 33/2027/TT-BMA, trừ khoản 2 Điều 6.\n"
    got = {(a, op) for a, _c, _p, op, _at in units(text, "33/2027/TT-BMA")}
    assert ("5", "repealed") in got and ("6", "repealed") not in got


# --- FIX4-PT-1 -------------------------------------------------------------------------------------------------------
def test_a_law_named_inside_a_regulations_name_leaves_its_units_to_the_issuing_decision() -> None:
    body = ("Điều 1. Bãi bỏ Điều 7 của Quy định chi tiết một số điều của Luật Thủy lợi mẫu trên địa bàn tỉnh ban hành "
            "kèm theo Quyết định số 22/2031/QĐ-UBND ngày 05/3/2031 của Ủy ban nhân dân tỉnh.\n")
    assert units(DECISION + body + EFFECT, "22/2031/QĐ-UBND") == [("7", None, None, "repealed", True)]
    assert [tp.target.title for tp in parse_document(DECISION + body + EFFECT).targets
            if tp.target.number is None] == []


def test_a_law_named_with_its_own_units_before_a_regulation_keeps_them() -> None:
    body = ("Điều 1. Sửa đổi Điều 5 Luật Thủy lợi mẫu và Điều 3 Quy chế mẫu ban hành kèm theo Quyết định số "
            "22/2031/QĐ-UBND ngày 05/3/2031 của Ủy ban nhân dân tỉnh.\n")
    assert units(DECISION + body + EFFECT, "22/2031/QĐ-UBND") == [("3", None, None, "amended", True)]
    assert any(tp.target.number is None and "Luật" in (tp.target.title or "")
               for tp in parse_document(DECISION + body + EFFECT).targets)


@pytest.mark.parametrize("line", [
    "1. Sửa đổi Khoản 11, Điều 3, Chương II của Nghị định số 45/2029/NĐ-CP như sau:",
    "1. Sửa đổi Điều 6, Chương II và Điều 10, Chương III của Nghị định số 45/2029/NĐ-CP như sau:",
    "1. Sửa đổi điểm a khoản 1 Điều 12, mục II của Nghị định số 45/2029/NĐ-CP như sau:",
])
def test_a_container_after_one_unit_and_a_comma_locates_it(line: str) -> None:
    tp = target(DECREE + "\n" + line + "\n“Nội dung mẫu.”\n", "45/2029/NĐ-CP")
    assert tp is not None and tp.changes and not tp.unparsed


# --- D11 (AS-6): the effect date of a council's resolution, after the day it was passed -------------------------------
RESOLUTION = ("HỘI ĐỒNG NHÂN DÂN TỈNH MẪU\nSố: 07/2034/NQ-HĐND\nNGHỊ QUYẾT\nQUY ĐỊNH MẪU\n"
              "Điều 1. Bãi bỏ khoản 1 Điều 2 Nghị quyết số 32/2032/NQ-HĐND ngày 09 tháng 12 năm 2032.\n"
              "Điều 2. Điều khoản thi hành\n")


@pytest.mark.parametrize(("line", "day"), [
    ("Nghị quyết này đã được Hội đồng nhân dân tỉnh Mẫu khóa X, kỳ họp thứ 20 thông qua ngày 14 tháng 6 năm 2034 và có "
     "hiệu lực từ ngày 01 tháng 7 năm 2034.", "2034-07-01"),
    ("Nghị quyết này đã được Hội đồng nhân dân tỉnh Mẫu khóa X, kỳ họp thứ 20 thông qua ngày 14/6/2034, có hiệu lực thi "
     "hành kể từ ngày 01/7/2034.", "2034-07-01"),
    ("Nghị quyết này đã được Hội đồng nhân dân tỉnh Mẫu khóa X thông qua ngày 14 tháng 6 năm 2034 và có hiệu lực kể từ "
     "ngày thông qua.", None),                                                  # a relative day: none
    ("Nghị quyết này đã được Hội đồng nhân dân tỉnh Mẫu thông qua ngày 14 tháng 6 năm 2034; riêng khoản 2 Điều 1 có "
     "hiệu lực từ ngày 01 tháng 7 năm 2034.", None),                             # an exception's day: never
])
def test_a_council_resolution_takes_effect_on_the_day_after_its_passing_formula(line: str, day) -> None:
    assert parse_document(RESOLUTION + line + "\n").effective_from == day


# --- AO-2: an exception that names the target's unit and the acting text's unit that amends it -------------------------
CIRCULAR = ("BỘ MẪU\nSố: 105/2035/TT-BMA\nHà Nội, ngày 31 tháng 10 năm 2035\nTHÔNG TƯ\nSỬA ĐỔI THÔNG TƯ MẪU\n"
            "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 02/2034/TT-BMA\n"
            "1. Sửa đổi, bổ sung khoản 1 Điều 3 như sau:\n“1. Nội dung mẫu đã sửa.”.\n"
            "2. Sửa đổi, bổ sung khoản 1 Điều 15 như sau:\n“1. Nội dung mẫu khác.”.\n"
            "Điều 2. Điều khoản thi hành\n"
            "1. Thông tư này có hiệu lực thi hành kể từ ngày 31 tháng 10 năm 2035, trừ trường hợp quy định tại khoản 2 "
            "Điều này.\n")


@pytest.mark.parametrize(("exception", "day15"), [
    ("2. Quy định tại khoản 1 Điều 15 của Thông tư số 02/2034/TT-BMA (được sửa đổi, bổ sung tại khoản 2 Điều 1 của "
     "Thông tư này) có hiệu lực thi hành kể từ ngày 01 tháng 01 năm 2036.", "2036-01-01"),
    ("2. Quy định tại khoản 1 Điều 15 của Thông tư số 02/2034/TT-BMA có hiệu lực thi hành kể từ ngày 01 tháng 01 năm "
     "2036.", None),                       # names no unit of this text: the act's date (no own date)
])
def test_an_exception_that_names_the_unit_of_this_text_dates_its_change(exception: str, day15) -> None:
    result = parse_document(CIRCULAR + exception + "\n")
    dates = {(c.article_no, c.clause): c.effective_date for tp in result.targets for c in tp.changes}
    assert dates == {("3", "1"): None, ("15", "1"): day15} and result.effective_from == "2035-10-31"


# --- the real shapes the audits named that the earlier tests did not cover (FZ-8, FZ-13) ----------------------------
CITY = ("ỦY BAN NHÂN DÂN THÀNH PHỐ MẪU\nSố: 26/2034/QĐ-UBND\nMẫu, ngày 01 tháng 11 năm 2034\nQUYẾT ĐỊNH\n"
        "SỬA ĐỔI QUY CHẾ MẪU\n")
CITY_EFFECT = "Điều 2. Quyết định này có hiệu lực thi hành kể từ ngày 20 tháng 11 năm 2034.\n"


@pytest.mark.parametrize("gap", [", được ban hành", " được ban hành", ", ban hành", " ban hành"])
def test_a_quoted_regulation_name_closed_by_a_comma_keeps_d1s_flag(gap: str) -> None:
    body = (f"Điều 1. Bãi bỏ Điểm c Khoản 19 Điều 2 của “Quy chế (mẫu) về tổ chức của Phòng Mẫu”{gap} kèm theo "
            "Quyết định số 10/2031/QĐ-UBND ngày 05 tháng 4 năm 2031 của Ủy ban nhân dân thành phố.\n")
    assert units(CITY + body + CITY_EFFECT, "10/2031/QĐ-UBND") == [("2", "19", "c", "repealed", True)]


GOV = ("CHÍNH PHỦ\nSố: 54/2032/NĐ-CP\nHà Nội, ngày 01 tháng 8 năm 2032\nNGHỊ ĐỊNH\nSỬA ĐỔI NGHỊ ĐỊNH MẪU\n"
       "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 39/2029/NĐ-CP\n")
GOV_EFFECT = "Điều 2. Nghị định này có hiệu lực từ ngày 10 tháng 8 năm 2032.\n"


@pytest.mark.parametrize(("item", "expected"), [
    ("1. Bổ sung Khoản 1 Điều 16 như sau:\n“1. Nội dung mẫu.”\n", ("16", "1", None, "amended", False)),
    ("1. Điều 16 được sửa đổi, bổ sung như sau:\na) Bổ sung khoản 1 như sau:\n“1. Nội dung mẫu.”\n",
     ("16", "1", None, "amended", False)),
    ("1. Bổ sung khoản 5 Điều 16 như sau:\n“5. Nội dung mẫu.”\n", ("16", "5", None, "added", False)),
    ("1. Bổ sung điểm a khoản 2 Điều 16 như sau:\n“a) Nội dung mẫu.”\n", ("16", "2", "a", "added", False)),
])
def test_a_first_clause_added_to_an_article_is_its_rewrite_and_a_later_one_is_new(item: str, expected: tuple) -> None:
    assert units(GOV + item + GOV_EFFECT, "39/2029/NĐ-CP") == [expected]


# --- AO-2's own act: PDF extraction cut the effect sentence's syllables ("có hi ệu lực thi h ành k ể từ ng ày …") -------
SPLIT_HEAD = CIRCULAR.split("Điều 2. Điều khoản thi hành\n")[0] + "Điều 2. Điều khoản thi hành\n"


@pytest.mark.parametrize(("line", "day"), [
    ("1. Thông tư này có hi ệu lực thi hành kể từ ngày 31 tháng 10 năm 2035, trừ trường hợp quy định tại khoản 2 Điều "
     "này.", "2035-10-31"),
    ("1. Thông tư này có hi ệu lực thi h ành k ể từ ng ày 31 tháng 10 năm 2035.", "2035-10-31"),   # "từng ày" once
    ("1. Thông tư này có hi ệu l ực kể từ ngày 31 th áng 10 n ăm 2035.", "2035-10-31"),
    ("1. Thông tư này có hi ệu lực thi hành từ ngày 31/10/2035.", "2035-10-31"),
    ("1. Thông tư này có hi ệu lực sau 45 ng ày k ể từ ng ày ký ban hành.", None),         # a relative day: none
    ("1. Quy đ ịnh tại khoản 1 Điều 3 có hi ệu lực từ ngày 31 tháng 10 năm 2035.", None),  # not the text itself
])
def test_an_effect_sentence_cut_by_pdf_extraction_is_still_read(line: str, day) -> None:
    whole = parse_document(SPLIT_HEAD + line + "\n")
    plain = parse_document(SPLIT_HEAD + "1. Thông tư này có hiệu lực từ ngày 31 tháng 10 năm 2035.\n")
    assert whole.effective_from == day
    assert whole.targets == plain.targets                   # only the date is read again: the changes stay as they are
