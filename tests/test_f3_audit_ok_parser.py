"""The audit of verified `ok` verdicts, parser area (amendments.py): readings behind verdicts the real-data audit found wrong. Invented
texts only (every number, name and sentence is made up).

- AO-1: an article heading hard-wrapped before a province's name ("… tỉnh Bình" / "Phước ban hành kèm theo Quyết định
  số …") loses its target: the instruction is `no_target_doc`.
- AO-3: "Bổ sung 28b vào sau Điều 28a" (no "Điều" before the new number) is read as an amendment of the anchor Điều
  28a, and the added Điều 28b is lost.
- AO-4: the D1 flag is lost when the regulation's name holds a semicolon or stands in quotes, so the regulation's
  Điều 1-5 become the issuing decision's own: a wrong `article_repealed` on articles the decision itself has.
- AO-6: a whole-document replacement ("Quyết định này thay thế Quyết định số …") yields nothing at all (by design the
  parser skips whole documents), so a pack whose document-level event was downgraded to "amended" reads the replaced
  document as partly amended and nothing in the article data says otherwise. The test states the proposed behaviour:
  the target is reported (with the existing `whole_document` reason), so the caution can stop saying "một phần".
- AO-8: an instruction that names the issuing decision itself while it changes the regulation's units is read as the
  decision's own change: a unit path through a chapter and section of the regulation ("Khoản 3, Điều 4, Mục 1,
  Chương II" under "… của Quyết định số … về việc ban hành Quy định …"), or the decision named with the regulation it
  issues right after its number ("Các Điều 2, …, 7 Quyết định số … ban hành Quy chế …", "Điểm đ, Khoản 11, Điều 2
  Quyết định số … ban hành Quy định …"). At Điều 1-5 the decision's own articles then read `article_repealed`.
"""

from __future__ import annotations

from vn_legal_validity.amendments import parse_document

PROV = "ỦY BAN NHÂN DÂN TỈNH MẪU\nSố: {n}\nTỉnh Mẫu, ngày {d}\nQUYẾT ĐỊNH\n{t}\nQUYẾT ĐỊNH:\n"
GOV = "CHÍNH PHỦ\nSố: 14/2035/NĐ-CP\nHà Nội, ngày 27 tháng 01 năm 2035\nNGHỊ ĐỊNH\nSỬA ĐỔI NGHỊ ĐỊNH MẪU\n"


def changes(text: str, number: str) -> list[tuple]:
    return [(c.article_no, c.clause, c.point, c.op, c.attached)
            for tp in parse_document(text).targets if tp.target.number == number for c in tp.changes]


def targets(text: str) -> list[str | None]:
    return [tp.target.number for tp in parse_document(text).targets]


WRAPPED = PROV.format(n="22/2034/QĐ-UBND", d="21 tháng 4 năm 2034", t="SỬA ĐỔI QUY ĐỊNH SỞ MẪU") + (
    "Điều 1. Sửa đổi Điểm b, Khoản 5, Điều 2 Quy định chức năng, nhiệm vụ, quyền hạn và cơ cấu tổ chức của Sở Mẫu tỉnh "
    "Bình\nPhước ban hành kèm theo Quyết định số 05/2031/QĐ-UBND ngày 21/01/2031 của Ủy ban nhân dân tỉnh, như sau:\n"
    "“b) Nội dung mẫu đã sửa;”.\n"
    "Điều 2. Quyết định này có hiệu lực thi hành kể từ ngày 01 tháng 5 năm 2034.\n")


def test_a_heading_wrapped_before_a_place_name_keeps_its_target() -> None:
    assert None not in targets(WRAPPED)
    assert changes(WRAPPED, "05/2031/QĐ-UBND") == [("2", "5", "b", "amended", True)]


def test_the_same_heading_on_one_line_is_read() -> None:
    joined = WRAPPED.replace("tỉnh Bình\nPhước", "tỉnh Bình Phước")
    assert changes(joined, "05/2031/QĐ-UBND") == [("2", "5", "b", "amended", True)]


ANCHOR = GOV + (
    "Điều 2. Sửa đổi, bổ sung một số điều của Nghị định số 119/2030/NĐ-CP\n"
    "1. Bổ sung Điều 28a vào sau Điều 28 như sau:\n“Điều 28a. Nội dung mẫu”.\n"
    "2. Bổ sung 28b vào sau Điều 28a như sau:\n“Điều 28b. Nội dung mẫu khác”.\n"
    "Điều 3. Hiệu lực thi hành\nNghị định này có hiệu lực từ ngày 27 tháng 01 năm 2035.\n")


def test_an_addition_after_an_anchor_adds_the_new_unit_and_leaves_the_anchor() -> None:
    assert changes(ANCHOR, "119/2030/NĐ-CP") == [("28a", None, None, "added", False),
                                                 ("28b", None, None, "added", False)]


def test_an_addition_after_an_existing_article_leaves_that_article_unchanged() -> None:
    existing = ANCHOR.replace("1. Bổ sung Điều 28a vào sau Điều 28 như sau:\n“Điều 28a. Nội dung mẫu”.\n", "").replace(
        "2. Bổ sung 28b vào sau Điều 28a như sau:\n“Điều 28b. Nội dung mẫu khác”.\n",
        "1. Bổ sung 5a vào sau Điều 5 như sau:\n“Điều 5a. Nội dung mẫu khác”.\n")
    assert changes(existing, "119/2030/NĐ-CP") == [("5a", None, None, "added", False)]


SEMICOLON = PROV.format(n="82/2034/QĐ-UBND", d="07 tháng 10 năm 2034", t="BÃI BỎ MỘT SỐ ĐIỀU") + (
    "Điều 1. Bãi bỏ Điều 1, Điều 3 và Điều 10 Quy định một số nội dung hỗ trợ hoạt động thử nghiệm; hệ sinh thái mẫu "
    "trên địa bàn tỉnh Mẫu ban hành kèm theo Quyết định số 13/2031/QĐ-UBND ngày 09 tháng 4 năm 2031 của Ủy ban nhân dân "
    "tỉnh Mẫu.\nĐiều 2. Quyết định này có hiệu lực từ ngày 17 tháng 10 năm 2034.\n")
QUOTED = PROV.format(n="21/2037/QĐ-UBND", d="28 tháng 9 năm 2037", t="SỬA ĐỔI QUY CHẾ MẪU") + (
    "Điều 1. Sửa đổi, bổ sung một số điều của “Quy chế quản lý mẫu trên địa bàn tỉnh Mẫu” ban hành kèm theo Quyết "
    "định số 03/2037/QĐ-UBND ngày 05 tháng 3 năm 2037 của UBND tỉnh Mẫu như sau:\n"
    "1. Bãi bỏ điểm d khoản 2 Điều 2.\n2. Bãi bỏ Điều 3.\n"
    "Điều 2. Quyết định này có hiệu lực từ ngày 08 tháng 10 năm 2037.\n")


def test_a_regulation_named_with_a_semicolon_is_still_attached() -> None:
    assert changes(SEMICOLON, "13/2031/QĐ-UBND") == [("1", None, None, "repealed", True),
                                                     ("3", None, None, "repealed", True),
                                                     ("10", None, None, "repealed", True)]


def test_a_regulation_named_in_quotes_is_still_attached() -> None:
    assert changes(QUOTED, "03/2037/QĐ-UBND") == [("2", "2", "d", "repealed", True), ("3", None, None, "repealed", True)]


def test_the_same_regulations_named_plainly_are_attached() -> None:
    plain = SEMICOLON.replace("thử nghiệm; hệ sinh thái", "thử nghiệm và hệ sinh thái")
    assert {c[4] for c in changes(plain, "13/2031/QĐ-UBND")} == {True}
    unquoted = QUOTED.replace("“Quy chế quản lý mẫu trên địa bàn tỉnh Mẫu”", "Quy chế quản lý mẫu trên địa bàn tỉnh Mẫu")
    assert {c[4] for c in changes(unquoted, "03/2037/QĐ-UBND")} == {True}


CHAPTER_PATH = PROV.format(n="06/2036/QĐ-UBND", d="01 tháng 3 năm 2036", t="SỬA ĐỔI QUY ĐỊNH MẪU") + (
    "Điều 1. Thay thế, bổ sung, bãi bỏ một số nội dung của Quyết định số 08/2033/QĐ-UBND ngày 29 tháng 7 năm 2033 của "
    "Ủy ban nhân dân tỉnh về việc ban hành Quy định một số chính sách hỗ trợ mẫu tỉnh Mẫu như sau:\n"
    "1. Bãi bỏ Khoản 3, Điều 4, Mục 1, Chương II.\n"
    "Điều 2. Quyết định này có hiệu lực thi hành sau 10 ngày kể từ ngày ký.\n")
LISTED = "BỘ MẪU\nSố: 05/2040/TT-BMA\nHà Nội, ngày 25 tháng 6 năm 2040\nTHÔNG TƯ\nQUY ĐỊNH QUẢN LÝ MẪU\n" + (
    "Điều 1. Phạm vi điều chỉnh\nThông tư này quy định quản lý mẫu.\n"
    "Điều 19. Hiệu lực thi hành\n1. Thông tư này có hiệu lực từ ngày 25 tháng 8 năm 2040.\n"
    "2. Bãi bỏ các quy định sau đây:\n"
    "a) Quyết định số 11/2034/QĐ-BMA ngày 10 tháng 3 năm 2034 của Bộ trưởng Bộ Mẫu;\n"
    "b) Các Điều 2, Điều 3, Điều 4, Điều 5, Điều 6 và Điều 7 Quyết định số 05/2037/QĐ-BMA ngày 12 tháng 02 năm 2037 "
    "của Bộ trưởng Bộ Mẫu ban hành Quy chế quản lý nhiệm vụ mẫu của Bộ Mẫu;\n")
NAMED_ISSUING = PROV.format(n="55/2037/QĐ-UBND", d="31 tháng 10 năm 2037", t="BÃI BỎ MỘT ĐIỂM") + (
    "Điều 1. Bãi bỏ Điểm đ, Khoản 11, Điều 2 Quyết định số 18/2035/QĐ-UBND ngày 15/4/2035 của Ủy ban nhân dân tỉnh ban "
    "hành Quy định chức năng, nhiệm vụ, quyền hạn và cơ cấu tổ chức của Sở Mẫu tỉnh Mẫu.\n"
    "Điều 2. Quyết định này có hiệu lực thi hành kể từ ngày 10 tháng 11 năm 2037.\n")


def test_a_unit_under_a_chapter_of_the_issued_regulation_is_attached() -> None:
    assert changes(CHAPTER_PATH, "08/2033/QĐ-UBND") == [("4", "3", None, "repealed", True)]


def test_articles_listed_for_a_decision_that_issues_a_regulation_are_attached() -> None:
    # the decision itself has three articles; Điều 4-7 exist only in the regulation, and the list is one instruction
    assert {c[4] for c in changes(LISTED, "05/2037/QĐ-BMA")} == {True}


def test_a_point_of_a_decision_named_as_issuing_a_regulation_is_attached() -> None:
    assert changes(NAMED_ISSUING, "18/2035/QĐ-UBND") == [("2", "11", "đ", "repealed", True)]


def test_the_regulation_named_before_the_decision_is_attached() -> None:
    plain = NAMED_ISSUING.replace(
        "Điều 2 Quyết định số 18/2035/QĐ-UBND ngày 15/4/2035 của Ủy ban nhân dân tỉnh ban hành Quy định",
        "Điều 2 Quy định").replace(
        "Sở Mẫu tỉnh Mẫu.\n", "Sở Mẫu tỉnh Mẫu ban hành kèm theo Quyết định số 18/2035/QĐ-UBND ngày 15/4/2035 của Ủy ban "
        "nhân dân tỉnh.\n")
    assert changes(plain, "18/2035/QĐ-UBND") == [("2", "11", "đ", "repealed", True)]


REPLACING = PROV.format(n="120/2035/QĐ-UBND", d="25 tháng 12 năm 2035", t="QUY ĐỊNH GIÁ MẪU NĂM 2036") + (
    "Điều 1. Quy định giá mẫu năm 2036 như sau: 6.000 đồng/kg.\n"
    "Điều 2. Hiệu lực thi hành\nQuyết định này có hiệu lực thi hành kể từ ngày 05 tháng 01 năm 2036.\n"
    "Quyết định này thay thế Quyết định số 73/2034/QĐ-UBND ngày 27 tháng 12 năm 2034 của Ủy ban nhân dân tỉnh Mẫu về "
    "việc quy định giá mẫu năm 2035.\n")


def test_a_whole_document_replacement_is_reported_for_its_target() -> None:
    assert "73/2034/QĐ-UBND" in targets(REPLACING)
