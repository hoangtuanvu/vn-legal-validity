"""Findings of the real-verdict audit, parser area: mechanisms seen in real amending texts behind
wrong article-level verdicts, reproduced on invented texts (numbers, names and wording are made up)."""

from __future__ import annotations

from vn_legal_validity.amendments import parse_document

DECREE = "CHÍNH PHỦ\nSố: 99/2033/NĐ-CP\nHà Nội, ngày 01 tháng 02 năm 2033\nNGHỊ ĐỊNH\nVỀ VIỆC THỬ NGHIỆM MẪU\n"
CIRCULAR = "BỘ MẪU\nSố: 9/2034/TT-BMA\nHà Nội, ngày 01 tháng 02 năm 2034\nTHÔNG TƯ\nSỬA ĐỔI MẪU\n"


def changes(text: str, number: str) -> list[tuple[str, str | None, str | None, str, str | None]]:
    """(article, clause, point, op, own date) of one target's changes."""
    return [(c.article_no, c.clause, c.point, c.op, c.effective_date)
            for tp in parse_document(text).targets if tp.target.number == number for c in tp.changes]


# REAL-2 (a date inside the cited document's title became the repeal's own date): fixed by the parser's own-date rules
def test_a_date_in_the_target_s_title_is_not_the_instruction_s_own_date() -> None:
    # the instruction's own time is "kể từ ngày Nghị định này có hiệu lực thi hành" (no date: the act's own date applies);
    # "có hiệu lực từ ngày 01 tháng 7 năm 2032" belongs to the title of the law the target details
    text = DECREE + (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định mẫu.\n"
        "Điều 2. Hiệu lực thi hành\n1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 01 năm 2034.\n"
        "2. Bãi bỏ khoản 1 Điều 4 Nghị định số 92/2032/NĐ-CP ngày 13 tháng 8 năm 2032 quy định chi tiết thi hành "
        "một số điều có hiệu lực từ ngày 01 tháng 7 năm 2032 của Luật Mẫu kể từ ngày Nghị định này có hiệu lực thi "
        "hành.\n")
    assert changes(text, "92/2032/NĐ-CP") == [("4", "1", None, "repealed", None)]


# REAL-2 ('… từ ngày 30 tháng 4 năm 1975 trở về trước' in a title dated a wording change): fixed, as above
def test_a_period_in_the_target_s_title_is_not_the_instruction_s_own_date() -> None:
    text = DECREE + (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định mẫu.\n"
        "Điều 2. Hiệu lực thi hành\n1. Nghị định này có hiệu lực thi hành từ ngày 21 tháng 7 năm 2034.\n"
        "2. Thay thế một số cụm từ như sau:\na) Thay thế cụm từ “Bộ Mẫu Cũ” bằng cụm từ “Bộ Mẫu Mới” tại khoản 1 "
        "Điều 7 Nghị định số 159/2031/NĐ-CP ngày 28 tháng 12 năm 2031 của Chính phủ về chế độ đối với người tham "
        "gia công tác mẫu từ ngày 30 tháng 4 năm 1975 trở về trước.\n")
    assert changes(text, "159/2031/NĐ-CP") == [("7", "1", None, "wording", None)]


# REAL-3 (an open quote swallowed the act's own closing article, whose generic repeal became a repeal of the target's
# Điều 2): fixed in the parser: a closing heading resumes the acting text, and such a line is never an instruction
def test_the_act_s_own_closing_article_after_an_open_quote_repeals_nothing() -> None:
    # item 1's new text never closes its quote; item 2's new text is balanced; the act's own Điều 2 follows.
    # The target is the decision itself: units at or below Điều 5 of a regulation issued with a document are now
    # reported (attached_regulation, O4), which hides the swallowed repeal there but not in a document's own articles.
    text = CIRCULAR + (
        "Điều 1. Sửa đổi, bổ sung một số điều của Quyết định số 14/2030/QĐ-BMA ngày "
        "07 tháng 4 năm 2030 của Bộ trưởng Bộ Mẫu, như sau:\n"
        "1. Khoản 2 Điều 2 được sửa đổi, bổ sung như sau:\n“2. Nội dung mẫu đã sửa.\n"
        "2. Điều 12 được sửa đổi, bổ sung như sau:\n“Điều 12. Điều kiện mẫu\n1. Nội dung mẫu một.\n"
        "2. Nội dung mẫu hai.”\n"
        "Điều 2. Thông tư này có hiệu lực từ ngày 15 tháng 02 năm 2035. Các quy định trước đây trái với Thông tư này "
        "đều bị bãi bỏ.\n"
        "Điều 3. Chánh Văn phòng, Thủ trưởng các đơn vị chịu trách nhiệm thi hành Thông tư này.\n")
    found = changes(text, "14/2030/QĐ-BMA")
    assert ("2", "2", None, "amended", None) in found and ("12", None, None, "amended", None) in found
    assert ("2", None, None, "repealed", None) not in found


# REAL-4 ("một phần" of a document read as a part of each unit listed): fixed in the parser
def test_units_listed_under_a_partial_repeal_of_a_document_are_repealed() -> None:
    text = CIRCULAR + (
        "Điều 1. Phạm vi điều chỉnh\nThông tư này quy định mẫu.\n"
        "Điều 2. Bãi bỏ một phần văn bản quy phạm pháp luật\n"
        "Bãi bỏ một phần các văn bản quy phạm pháp luật do Bộ trưởng Bộ Mẫu ban hành sau đây:\n"
        "1. Bãi bỏ một phần Thông tư số 3/2031/TT-BMA ngày 22 tháng 01 năm 2031 của Bộ trưởng Bộ Mẫu quy định mẫu "
        "như sau:\na) Điểm b và c khoản 3 Điều 7;\nb) Điều 9.\n")
    assert changes(text, "3/2031/TT-BMA") == [("7", "3", "b", "repealed", None), ("7", "3", "c", "repealed", None),
                                             ("9", None, None, "repealed", None)]


# REAL-4: fixed in the parser, as above
def test_a_document_s_units_under_a_partial_repeal_list_are_repealed() -> None:
    text = CIRCULAR + (
        "Điều 1. Phạm vi điều chỉnh\nThông tư này quy định mẫu.\n"
        "Điều 2. Bãi bỏ một phần văn bản\nBãi bỏ một phần các văn bản quy phạm pháp luật sau đây:\n"
        "1. Điều 1, Điều 2 và khoản 1 Điều 5 Thông tư số 50/2031/TT-BMA ngày 17 tháng 10 năm 2031 của Bộ trưởng "
        "Bộ Mẫu quy định mẫu;\n")
    assert {op for *_u, op, _d in changes(text, "50/2031/TT-BMA")} == {"repealed"}


# REAL-6 (the first document's title, "quy định về …", read as a part marker for the second's units): fixed in the
# parser: the words after a numbered document are its title, unless they place the next units ("… tại")
def test_both_documents_named_in_one_repeal_sentence_lose_their_units() -> None:
    text = DECREE + (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định mẫu.\n"
        "Điều 2. Hiệu lực thi hành\n1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 3 năm 2034.\n"
        "2. Bãi bỏ Điều 6 của Nghị định số 32/2031/NĐ-CP ngày 12 tháng 6 năm 2031 của Chính phủ quy định về phân định "
        "thẩm quyền của chính quyền địa phương 02 cấp trong lĩnh vực quản lý nhà nước của Bộ Mẫu và Điều 34, Điều 35 "
        "của Nghị định số 33/2031/NĐ-CP ngày 12 tháng 6 năm 2031 của Chính phủ quy định về phân quyền, phân cấp trong "
        "lĩnh vực quản lý nhà nước của Bộ Mẫu.\n")
    assert changes(text, "32/2031/NĐ-CP") == [("6", None, None, "repealed", None)]
    assert changes(text, "33/2031/NĐ-CP") == [("34", None, None, "repealed", None), ("35", None, None, "repealed", None)]


# REAL-10 (a list item of units wrapped before the document that owns them lost its first line): fixed in the
# parser: a units-only item ended by ";" and a next line that goes on with units are one paragraph
def test_a_closing_list_item_wrapped_over_two_lines_keeps_its_first_line() -> None:
    # "d) Khoản 1 Điều 3; Điều 4; Điều 12;" then "Điều 13; Điều 21; … Thông tư số …": the document is named only on the
    # second line; the first line's units are dropped without a reason, so a citation of Điều 4 gets a verified ok
    text = DECREE + (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định mẫu.\n"
        "Điều 2. Hiệu lực thi hành\n1. Nghị định này có hiệu lực thi hành từ ngày 15 tháng 4 năm 2034.\n"
        "2. Kể từ ngày Nghị định này có hiệu lực, các quy định sau sẽ hết hiệu lực, bao gồm:\n"
        "a) Điều 21 Thông tư số 24/2033/TT-BMA ngày 18 tháng 8 năm 2033 của Bộ trưởng Bộ Mẫu quy định về tài nguyên "
        "mẫu;\n"
        "b) Khoản 1 Điều 3; Điều 4; Điều 12;\nĐiều 13; Điều 21; Điều 22 Thông tư số 24/2032/TT-BMA ngày 29 tháng 12 năm "
        "2032 của Bộ trưởng Bộ Mẫu quy định về dịch vụ mẫu.\n")
    (tp,) = [t for t in parse_document(text).targets if t.target.number == "24/2032/TT-BMA"]
    read = {(c.article_no, c.clause, c.op) for c in tp.changes}
    assert {("13", None, "repealed"), ("21", None, "repealed"), ("22", None, "repealed")} <= read
    # precision first: the first line's units are repealed too, or at least counted as unparsed (status partial)
    assert {("3", "1", "repealed"), ("4", None, "repealed"), ("12", None, "repealed")} <= read or tp.unparsed


# REAL-7 (unquoted new text hid every later instruction, uncounted): fixed in the parser: "Thay Điều 9 bằng …" is an
# instruction, the item sequence goes on after a missed item, and an instruction still hidden in new text is reported
def test_an_instruction_after_unquoted_new_text_is_read_or_reported() -> None:
    # older texts give the new wording without quotes; "Thay Điều 9 bằng Điều 9 mới" is not read as an instruction, so
    # the unquoted new text of item 2 runs on and items 4 and 5 are never counted: the pair would be 'parsed'
    # (complete) and a citation of Điều 17 would get a verified ok
    text = CIRCULAR + (
        "Điều 1. Sửa đổi, bổ sung một số điều trong Quy chế mẫu ban hành kèm theo Quyết định số 4/2030/QĐ-BMA ngày "
        "13 tháng 10 năm 2030 của Bộ trưởng Bộ Mẫu như sau:\n"
        "1. Bãi bỏ khoản 4 Điều 5.\n"
        "2. Sửa đổi khoản 1 Điều 8 như sau:\n1. Nội dung mẫu một.\n- Gạch đầu dòng mẫu.\n"
        "3. Thay Điều 9 bằng Điều 9 mới như sau:\n1. Nội dung một.\n2. Nội dung hai.\n3. Nội dung ba.\n"
        "4. Sửa đổi khoản 2 Điều 10 như sau:\n2. Nội dung mẫu hai.\n"
        "5. Bổ sung khoản 4, 5, 6 Điều 17 như sau:\n4. Nội dung bốn.\n5. Nội dung năm.\n6. Nội dung sáu.\n"
        "Điều 2. Thông tư này có hiệu lực kể từ ngày ký.\n")
    (tp,) = parse_document(text).targets
    read = {(c.article_no, c.clause) for c in tp.changes}
    # precision first: either the lost instructions become changes, or they are counted as unparsed (status partial)
    assert {("10", "2"), ("17", "4")} <= read or len(tp.unparsed) >= 2
