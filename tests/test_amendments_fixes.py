"""The amendment parser's second round of fixes and the cases next to them: what each finding's fix reads, and what it must
leave alone. Invented numbers, names and wording only (no real document text)."""

from __future__ import annotations

from vn_legal_validity.amendments import TargetParse, logical_lines, parse_document

AMEND = "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n"
CLOSING = "Điều 1. Phạm vi điều chỉnh\nThông tư này quy định mẫu.\nĐiều 2. Hiệu lực thi hành\n"

Unit = tuple[str, str | None, str | None, str]


def target_of(text: str, number: str) -> TargetParse:
    return next(tp for tp in parse_document(text).targets if tp.target.number == number)


def units(text: str, number: str) -> list[Unit]:
    return [(c.article_no, c.clause, c.point, c.op) for c in target_of(text, number).changes]


def all_units(text: str) -> list[Unit]:
    return [(c.article_no, c.clause, c.point, c.op) for tp in parse_document(text).targets for c in tp.changes]


# --- REAL-3: the acting text's own closing article, swallowed by a quote left open --------------------------------
def test_a_closing_article_two_numbers_on_resumes_the_acting_text_and_keeps_its_own_repeals() -> None:
    # A quote left open (straight quotes out of step) swallows Điều 2 and Điều 3; Điều 3 is the act's effect article
    # (two numbers on) and repeals units of the target by name: they are read, as the act's Điều 3, not as Điều 1's.
    text = ("Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP như sau:\n"
            "1. Sửa đổi Điều 4 như sau:\n\"Điều 4. Nội dung mẫu.\n2. Nội dung có dấu \" lạc.\n"
            "Điều 2. Bộ trưởng Bộ Mẫu chịu trách nhiệm hướng dẫn tổ chức thi hành Nghị định này.\n"
            "Điều 3. Nghị định này có hiệu lực thi hành sau 15 ngày, kể từ ngày ký. Các Điều: từ Điều 9 đến Điều 10 "
            "Nghị định số 7/2031/NĐ-CP hết hiệu lực thi hành.\n")
    got = [(c.article_no, c.op, c.acting_article_no) for c in target_of(text, "7/2031/NĐ-CP").changes]
    assert ("4", "amended", "1") in got
    assert {("9", "repealed", "3"), ("10", "repealed", "3")} <= set(got)


def test_the_execution_article_resumes_the_acting_text() -> None:
    text = ("Điều 1. Sửa đổi, bổ sung một số điều của Quyết định số 14/2030/QĐ-BMA như sau:\n"
            "1. Khoản 2 Điều 7 được sửa đổi như sau:\n“2. Nội dung mẫu.\n"
            "Điều 2. Chánh Văn phòng, Thủ trưởng các đơn vị chịu trách nhiệm thi hành Quyết định này. Các quy định trước "
            "đây trái với Quyết định này đều bị bãi bỏ.\n")
    assert units(text, "14/2030/QĐ-BMA") == [("7", "2", None, "amended")]


def test_a_closing_heading_inside_an_article_is_never_an_instruction() -> None:
    # "Điều 3. Thông tư này có hiệu lực …" read inside Điều 1 (its number does not follow) is no passive repeal of the
    # target's Điều 3, and the act's closing article seen as a wording item under a list intro is no wording change
    text = ("Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 8/2031/TT-BXX như sau:\n"
            "1. Thay thế một số cụm từ tại khoản 1 Điều 5 như sau:\n"
            "Điều 5. Thông tư này có hiệu lực từ ngày ký. Các quy định trước đây trái với Thông tư này đều bị bãi bỏ.\n")
    assert all(op != "repealed" for *_u, op in all_units(text))
    assert ("5", None, None, "wording") not in all_units(text)


# --- REAL-7: what new text without quotes hides ----------------------------------------------------------------------
def test_replacing_a_unit_amends_it_and_the_new_content_s_own_numbers_are_not_changes() -> None:
    text = AMEND + (
        "1. Thay Điều 9 bằng Điều 9 mới như sau:\n1. Nội dung một.\n"
        "2. Thay khoản 2 Điều 10 bằng khoản 2 mới như sau:\n2. Nội dung hai.\n"
        "3. Thay thế Điều 30 bằng các Điều 30a, 30b như sau:\n“Điều 30a. Tên”\n"
        "4. Thay thế khoản 1 Điều 13 bằng khoản 1 Điều 3.\n"
        "5. Thay thế cụm từ “A” bằng cụm từ “B” khoản 2 Điều 15.\n"
        "6. Hủy Điều 16.\n7. Hủy các phụ lục số 1, 2 ban hành kèm theo Nghị định số 7/2031/NĐ-CP.\n")
    assert units(text, "7/2031/NĐ-CP") == [
        ("9", None, None, "amended"), ("10", "2", None, "amended"), ("30", None, None, "amended"),
        ("30a", None, None, "added"), ("30b", None, None, "added"), ("13", "1", None, "amended"),
        ("15", "2", None, "wording"), ("16", None, None, "repealed")]
    assert target_of(text, "7/2031/NĐ-CP").unparsed == ("annex",)


def test_an_unknown_instruction_numbered_next_ends_the_new_text_and_is_reported() -> None:
    text = AMEND + (
        "1. Sửa đổi khoản 1 Điều 8 như sau:\n“1. Nội dung mẫu.”\n"
        "2. Xóa bỏ nội dung Điều 9.\n"
        "3. Sửa đổi khoản 2 Điều 10 như sau:\n2. Nội dung mẫu.\n"
        "4. Xóa Điều 12.\n5. Bãi bỏ Điều 13.\n")
    tp = target_of(text, "7/2031/NĐ-CP")
    assert units(text, "7/2031/NĐ-CP") == [("8", "1", None, "amended"), ("10", "2", None, "amended"),
                                           ("13", None, None, "repealed")]
    assert tp.unparsed == ("unrecognized", "unrecognized")


def test_the_next_number_that_is_also_the_new_text_s_is_reported_when_not_sure() -> None:
    # item 1's new text numbers its clause "1."; "2. Xóa bỏ …" may be its clause 2 or the next instruction: reported,
    # and the sure instruction after it ("3. Sửa đổi khoản 2 Điều 10 như sau:") is read
    text = AMEND + (
        "1. Sửa đổi khoản 1 Điều 8 như sau:\n1. Nội dung mẫu.\n"
        "2. Xóa bỏ nội dung Điều 9.\n"
        "3. Sửa đổi khoản 2 Điều 10 như sau:\n2. Nội dung mẫu.\n")
    tp = target_of(text, "7/2031/NĐ-CP")
    assert units(text, "7/2031/NĐ-CP") == [("8", "1", None, "amended"), ("10", "2", None, "amended")]
    assert tp.unparsed == ("unrecognized",)


def test_an_item_two_or_three_numbers_on_ends_new_text_without_quotes() -> None:
    # item 3 is in a form nobody reads (no verb): item 4 still starts the next instruction; one four numbers on is
    # only reported (the sequence is too far off to read it)
    text = AMEND + (
        "1. Sửa đổi khoản 1 Điều 8 như sau:\n1. Nội dung mẫu.\n2. Nội dung mẫu.\n"
        "3. Điều 9 mới như sau:\nNội dung mẫu.\n"
        "4. Sửa đổi điểm a khoản 2 Điều 11 như sau:\na) Nội dung mẫu.\n")
    assert units(text, "7/2031/NĐ-CP") == [("8", "1", None, "amended"), ("11", "2", "a", "amended")]
    far = text.replace("4. Sửa đổi điểm a", "5. Sửa đổi điểm a")
    assert units(far, "7/2031/NĐ-CP") == [("8", "1", None, "amended")]
    assert target_of(far, "7/2031/NĐ-CP").unparsed == ("unrecognized",)


def test_the_new_text_s_own_numbering_is_not_taken_for_instructions() -> None:
    # the new text of item 2 numbers its clauses 1-3; its clause 3 starts with a verb but names no unit: new text
    text = AMEND + (
        "1. Bãi bỏ Điều 4.\n"
        "2. Sửa đổi Điều 8 như sau:\nĐiều 8. Hồ sơ mẫu\n1. Đơn đề nghị.\n2. Bản sao giấy tờ.\n"
        "3. Bổ sung hồ sơ theo quy định tại khoản 2 Điều 4 khi có thay đổi.\n")
    assert units(text, "7/2031/NĐ-CP") == [("4", None, None, "repealed"), ("8", None, None, "amended")]
    assert target_of(text, "7/2031/NĐ-CP").unparsed == ()


def test_an_instruction_hidden_in_a_quote_never_closed_is_reported_not_read() -> None:
    # item 2's quote is never closed; items 3 (in a form only read at the next number) and 5 hide in it: item 5,
    # numbered well past the last instruction read, starts like an instruction: reported, so the pair is partial
    text = AMEND + (
        "1. Bãi bỏ Điều 4.\n"
        "2. Sửa đổi Điều 8 như sau:\n“Điều 8. Hồ sơ mẫu\n1. Đơn đề nghị.\n"
        "5. Bãi bỏ khoản 3 Điều 12.\n")
    tp = target_of(text, "7/2031/NĐ-CP")
    assert units(text, "7/2031/NĐ-CP") == [("4", None, None, "repealed"), ("8", None, None, "amended")]
    assert tp.unparsed == ("unrecognized",)


def test_a_marker_written_twice_is_one_marker() -> None:
    text = AMEND + "1. Bãi bỏ Điều 4.\n2. 2. Sửa đổi khoản 2 Điều 10 như sau:\n“2. Nội dung.”\n"
    assert units(text, "7/2031/NĐ-CP") == [("4", None, None, "repealed"), ("10", "2", None, "amended")]


# --- REAL-10: a list item of units wrapped before its document ----------------------------------------------------
def test_a_wrapped_unit_list_joins_only_a_line_that_goes_on_with_units() -> None:
    assert logical_lines("d) Khoản 1 Điều 3; Điều 4;\nĐiều 13; Điều 21 Thông tư số 2/2031/TT-BXX.") == [
        "d) Khoản 1 Điều 3; Điều 4; Điều 13; Điều 21 Thông tư số 2/2031/TT-BXX."]
    assert logical_lines("a) Điều 5;\nb) Điều 6 Thông tư số 2/2031/TT-BXX.") == [
        "a) Điều 5;", "b) Điều 6 Thông tư số 2/2031/TT-BXX."]
    assert logical_lines("a) Bãi bỏ Điều 5;\nĐiều 6. Tên điều") == ["a) Bãi bỏ Điều 5;", "Điều 6. Tên điều"]


# --- SEM-10: an article's letter however it is written --------------------------------------------------------------
def test_an_article_letter_written_after_a_dot_in_upper_case_or_spaced_in_an_addition() -> None:
    text = AMEND + (
        "1. Sửa đổi khoản 2 Điều 4A như sau:\n“2. Nội dung.”\n"
        "2. Bổ sung Điều 9.a vào sau Điều 9 như sau:\n“Điều 9.a. Tên”\n"
        "3. Bổ sung Điều 12 a như sau:\n“Điều 12 a. Tên”\n")
    assert units(text, "7/2031/NĐ-CP") == [("4a", "2", None, "amended"), ("9a", None, None, "added"),
                                           ("12a", None, None, "added")]
    # a spaced letter elsewhere may be a list marker or a split syllable: left alone
    assert logical_lines("Quy định cụ thể khoản 3 Điều 1 a. Hộ gia đình mẫu") == [
        "Quy định cụ thể khoản 3 Điều 1 a. Hộ gia đình mẫu"]
    assert logical_lines("theo Điều 5.a) Trường hợp mẫu") == ["theo Điều 5.a) Trường hợp mẫu"]


# --- COV-1 and the titles of cited documents -----------------------------------------------------------------------
def test_units_in_a_cited_document_s_title_are_not_this_text_s() -> None:
    # "… Thông tư số X về việc hướng dẫn chi tiết Điều 4 Nghị định số Y": Điều 4 of Y is X's subject, not a change, and
    # it never makes Y the target of the sub-instructions
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 8/2031/TT-BXX ngày 01 tháng 02 năm 2031 của Bộ trưởng "
        "Bộ Mẫu về việc hướng dẫn chi tiết Điều 4 Nghị định số 7/2031/NĐ-CP như sau:\n"
        "1. Sửa đổi khoản 2 Điều 5 như sau:\n“2. Nội dung.”\n")
    assert units(text, "8/2031/TT-BXX") == [("5", "2", None, "amended")]
    assert all(tp.target.number != "7/2031/NĐ-CP" or not tp.changes for tp in parse_document(text).targets)
    # a title describing another document's repeal is no instruction the recall guard reports
    described = AMEND + (
        "1. Bãi bỏ khoản 2 Điều 5 của Thông tư số 6/2030/TT-BXX ngày 01 tháng 3 năm 2030 của Bộ trưởng Bộ Mẫu ban "
        "hành Thông tư bãi bỏ khoản 6 Điều 7 Thông tư số 5/2029/TT-BXX.\n")
    assert units(described, "6/2030/TT-BXX") == [("5", "2", None, "repealed")]
    assert all(not tp.unparsed for tp in parse_document(described).targets)


# --- REAL-4 and REAL-6: what a part marker qualifies ------------------------------------------------------------------
def test_a_part_of_a_unit_stays_amended() -> None:
    text = AMEND + (
        "1. Bãi bỏ một phần Điều 5 như sau:\n“Nội dung mẫu.”\n"
        "2. Bãi bỏ phần chế độ mẫu quy định tại các điều sau:\na) Điều 6;\n"
        "3. Bãi bỏ Điều 8 Nghị định số 7/2031/NĐ-CP; nội dung về phí tại Điều 9 Nghị định số 6/2030/NĐ-CP.\n")
    assert units(text, "7/2031/NĐ-CP") == [("5", None, None, "amended"), ("6", None, None, "amended"),
                                           ("8", None, None, "repealed")]
    assert units(text, "6/2030/NĐ-CP") == [("9", None, None, "amended")]


def test_a_part_repeal_of_documents_repeals_whole_units() -> None:
    text = CLOSING + (
        "Bãi bỏ một số quy định của Nghị định số 7/2031/NĐ-CP ngày 01 tháng 7 năm 2031 của Chính phủ quy định về "
        "hoạt động mẫu:\na) Điểm b, c khoản 1 Điều 9.\n")
    assert units(text, "7/2031/NĐ-CP") == [("9", "1", "b", "repealed"), ("9", "1", "c", "repealed")]


# --- exceptions and scopes ("trừ …", "đối với các quy định về …") -----------------------------------------------------
def test_an_exception_list_names_units_that_stay() -> None:
    text = CLOSING + (
        "1. Bãi bỏ Thông tư số 9/2031/TT-BXX, trừ các nội dung sau:\na) Điểm b khoản 3 Điều 1; Điều 7;\nb) Điều 16.\n"
        "2. Luật Mẫu số 24/2030/QH15 hết hiệu lực kể từ ngày Luật này có hiệu lực thi hành, trừ trường hợp sau đây:\n"
        "a) Các điều 77, 78 của Luật Mẫu số 24/2030/QH15 tiếp tục áp dụng đến hết ngày 31 tháng 12 năm 2032.\n")
    tp = target_of(text, "9/2031/TT-BXX")
    assert (tp.changes, tp.unparsed) == ((), ("whole_document",))
    assert all(c.op != "repealed" for c in target_of(text, "24/2030/QH15").changes)


def test_an_exception_or_a_scope_narrows_a_repeal_to_a_part() -> None:
    text = CLOSING + (
        "1. Bãi bỏ Điều 5, Điều 6 Thông tư số 9/2031/TT-BXX, trừ khoản 2 Điều 6.\n"
        "2. Bãi bỏ khoản 2 Điều 8 Thông tư số 9/2031/TT-BXX đối với các quy định về bù trừ, thanh toán mẫu.\n"
        "3. Thông tư số 8/2031/TT-BXX, trừ quy định về quản lý mẫu tại khoản 2 Điều 1, hết hiệu lực thi hành.\n"
        "4. Bãi bỏ khoản 3 Điều 9 Thông tư số 9/2031/TT-BXX về bù trừ công nợ mẫu.\n"
        "5. Bãi bỏ Điều 4 Quy định về hạn mức mẫu đối với trường hợp thửa đất mẫu ban hành kèm theo Quyết định số "
        "27/2031/QĐ-UBND ngày 01 tháng 11 năm 2031.\n")
    assert units(text, "9/2031/TT-BXX") == [("5", None, None, "repealed"), ("6", None, None, "amended"),
                                           ("8", "2", None, "amended"), ("9", "3", None, "repealed")]
    tp = target_of(text, "8/2031/TT-BXX")
    assert (tp.changes, tp.unparsed) == ((), ("whole_document",))
    # a scope inside a regulation's name ("Quy định về … đối với trường hợp …") narrows nothing
    assert [(c.article_no, c.op, c.attached) for c in target_of(text, "27/2031/QĐ-UBND").changes] == [
        ("4", "repealed", True)]


# --- D1: a regulation issued with a document, named in lower case after "của" -------------------------------------
def test_a_regulation_named_in_lower_case_after_of_is_attached() -> None:
    text = AMEND.replace("Nghị định số 7/2031/NĐ-CP", "quy định mẫu ban hành kèm theo Quyết định số 3/2031/QĐ-UBND") + (
        "1. Bãi bỏ Điều 4 của quy định bồi thường mẫu ban hành kèm theo Quyết định số 3/2031/QĐ-UBND.\n"
        "2. Bãi bỏ Điều 2 Quyết định số 3/2031/QĐ-UBND.\n")
    assert [(c.article_no, c.op, c.attached) for c in target_of(text, "3/2031/QĐ-UBND").changes] == [
        ("4", "repealed", True), ("2", "repealed", False)]


# --- PACK-15: joining a paragraph once gives the same lines ---------------------------------------------------------
def test_a_paragraph_of_many_wrapped_lines_is_joined_as_before() -> None:
    wrapped = "1. Sửa đổi khoản 1 Điều 2 như sau\n" + "\n".join(["và khoản 2 Điều 3"] * 500) + "\n2. Bãi bỏ Điều 4."
    lines = logical_lines(wrapped)
    assert lines == ["1. Sửa đổi khoản 1 Điều 2 như sau " + " ".join(["và khoản 2 Điều 3"] * 500), "2. Bãi bỏ Điều 4."]


# --- articles swallowed by unbalanced quotes, headings glued after a quote --------------------------------------------
def test_an_amending_heading_glued_after_a_quote_or_numbers_on_starts_its_article() -> None:
    # "Điều 2." is glued after item 2's closing quote, and the quotes after it are out of step: each article that
    # amends a numbered document still starts its own article, so its instructions go to its own target
    text = ("Điều 1. Sửa đổi, bổ sung Quyết định số 3/2030/QĐ-BYY ngày 19 tháng 9 năm 2030\n"
            "1. Sửa đổi khoản 2 Điều 4 như sau:\n“2. Nội dung mẫu “một” mẫu.\n"
            "2. Bổ sung điểm d vào khoản 3 Điều 6 như sau:\n“d) Mẫu “Phiếu mẫu: 1 loại” Điều 2. Sửa đổi, bổ sung "
            "Thông tư số 4/2031/TT-BYY ngày 28 tháng 10 năm 2031\n“- Nội dung mẫu;\n"
            "Điều 3. Sửa đổi, bổ sung Thông tư số 5/2032/TT-BYY ngày 14 tháng 8 năm 2032\n"
            "1. Bãi bỏ khoản 2 Điều 5.\n")
    assert units(text, "3/2030/QĐ-BYY") == [("4", "2", None, "amended"), ("6", "3", "d", "added")]
    assert [(c.article_no, c.clause, c.op, c.acting_article_no) for c in target_of(text, "5/2032/TT-BYY").changes] == [
        ("5", "2", "repealed", "3")]


# --- O11: renumbering ---------------------------------------------------------------------------------------------------
def test_renumbering_is_reported_and_no_repeal_stands_where_numbers_move() -> None:
    # khoản 11 becomes khoản 10 after khoản 10 is repealed: "khoản 10" now names the old khoản 11, so the repeal is
    # only a caution; units moved or merged are no change the model can say, the pair is partial; other articles keep
    # their verdicts
    text = AMEND + (
        "1. Bãi bỏ khoản 10 Điều 5.\n2. Chuyển khoản 11 thành khoản 10 Điều 5.\n3. Bãi bỏ Điều 7.\n"
        "4. Gộp điểm a, b thành điểm a khoản 2 Điều 8.\n5. Điều 9 nay là Điều 10.\n")
    tp = target_of(text, "7/2031/NĐ-CP")
    assert units(text, "7/2031/NĐ-CP") == [("5", "10", None, "amended"), ("7", None, None, "repealed")]
    assert tp.unparsed == ("renumbered", "renumbered", "renumbered")
    # words that only look alike ("khoản nợ được chuyển thành vốn góp", in new text or not) are no renumbering
    debt = AMEND + "1. Sửa đổi khoản 2 Điều 5 như sau:\n“2. Khoản nợ được chuyển thành vốn góp.”\n"
    assert target_of(debt, "7/2031/NĐ-CP").unparsed == ()


# --- lower units shared by a list of articles, and sections of an article --------------------------------------------
def test_lower_units_of_a_list_of_articles_belong_to_each_of_them() -> None:
    # "điểm c khoản 4 của các Điều 6, 7 và Điều 12": point c of clause 4 of each, never Điều 7 or 12 whole; without
    # "của"/"các" a following article is whole ("khoản 1 Điều 5, Điều 6")
    text = CLOSING + (
        "1. Bãi bỏ điểm d khoản 4 của Điều 5 và Điều 8; điểm c khoản 4 của các Điều 6, 7 và Điều 12 của Thông tư số "
        "3/2031/TT-BXX.\n2. Bãi bỏ khoản 1 Điều 15, Điều 16 Thông tư số 3/2031/TT-BXX.\n")
    assert units(text, "3/2031/TT-BXX") == [
        ("5", "4", "d", "repealed"), ("8", "4", "d", "repealed"), ("6", "4", "c", "repealed"),
        ("7", "4", "c", "repealed"), ("12", "4", "c", "repealed"), ("15", "1", None, "repealed"),
        ("16", None, None, "repealed")]


def test_a_section_of_an_article_is_a_part_of_it() -> None:
    text = CLOSING + ("2. Các quy định sau hết hiệu lực:\na) Mục VII Điều 1 và Mục VII Điều 2 Thông tư số 7/2031/TT-BXX;\n"
                      "b) Điều 9 Thông tư số 7/2031/TT-BXX.\n")
    assert units(text, "7/2031/TT-BXX") == [("1", None, None, "amended"), ("2", None, None, "amended"),
                                           ("9", None, None, "repealed")]


def test_a_part_of_a_unit_is_never_repealed_whole() -> None:
    text = AMEND + "1. Bãi bỏ một phần khoản 2 Điều 5.\n2. Bãi bỏ một phần Điều 6 (nội dung về thôn mẫu).\n"
    assert units(text, "7/2031/NĐ-CP") == [("5", "2", None, "amended"), ("6", None, None, "amended")]


# --- GOLD open issues 2, 4 and 5: what a cited document's title describes ----------------------------------------------
def test_units_a_cited_title_describes_are_not_changes() -> None:
    # "… hướng dẫn trợ cấp đối với đối tượng quy định tại khoản 1, 2 Điều 1 Nghị định số Y hết hiệu lực": the units are
    # the subject of X's title, not repealed or amended in Y; "… về A và mức B quy định tại Điều 5 …" is a list item
    # of its own (a part of Điều 5 goes); "… hướng dẫn thi hành Điều 5 của Nghị định số Y" names Y's article in a title
    text = CLOSING + (
        "1. Thông tư số 9/2030/TT-BXX ngày 05 tháng 7 năm 2030 hướng dẫn trợ cấp đối với đối tượng quy định tại khoản "
        "1, 2 Điều 1 Nghị định số 7/2031/NĐ-CP hết hiệu lực thi hành.\n"
        "2. Quyết định số 9/2030/QĐ-TTg ngày 05 tháng 7 năm 2030 của Thủ tướng Chính phủ về trợ cấp mẫu và mức trợ cấp "
        "hằng tháng quy định tại Điều 5 Nghị định số 7/2031/NĐ-CP hết hiệu lực thi hành.\n"
        "3. Nghị định số 23/2030/NĐ-CP ngày 19 tháng 3 năm 2030 của Chính phủ quy định chi tiết khoản 3 Điều 37 và Điều 39 "
        "của Luật Mẫu số 38/2029/QH15 hết hiệu lực.\n")
    assert units(text, "7/2031/NĐ-CP") == [("5", None, None, "amended")]
    assert all(not tp.changes for tp in parse_document(text).targets if tp.target.number == "38/2029/QH15")
    # the recall guard does not report a description of another document as an instruction nobody read
    listed = AMEND + (
        "1. Bãi bỏ Điều 4.\n2. Thay thế các văn bản sau:\n"
        "a) Quyết định số 239/2029/QĐ-TTg ngày 28 tháng 12 năm 2029 của Thủ tướng Chính phủ bổ sung, sửa đổi khoản a "
        "Điều 1 của Quyết định số 1121/2027/QĐ-TTg ngày 23 tháng 12 năm 2027 của Thủ tướng Chính phủ về học bổng mẫu.\n")
    assert all("unrecognized" not in tp.unparsed for tp in parse_document(listed).targets)


# --- O11: items run together with a heading or glued after the closing quote of new text -------------------------------
def test_a_heading_run_together_with_its_first_item_and_an_item_glued_after_a_quote() -> None:
    # "Điều 1. … như sau: 1. Bãi bỏ Điều 6." on one line lost item 1 (its pair stayed "parsed": a wrong verified ok)
    text = ("Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP như sau: 1. Bãi bỏ Điều 6.\n"
            "2. Sửa đổi khoản 2 Điều 5 như sau: “2. Nội dung.” 3. Bãi bỏ Điều 8.\n"
            "4. Sửa đổi Điều 9 như sau:\n“Điều 9. Tên\n1. Nội dung “mẫu” 2. Bổ sung hồ sơ theo khoản 2 Điều 4.”\n")
    assert units(text, "7/2031/NĐ-CP") == [("6", None, None, "repealed"), ("5", "2", None, "amended"),
                                           ("8", None, None, "repealed"), ("9", None, None, "amended")]
    assert target_of(text, "7/2031/NĐ-CP").unparsed == ()
    # the new text of a heading ("… Điều 5 … như sau: 1. Nội dung mới.") stays new text
    alone = "Điều 1. Sửa đổi, bổ sung Điều 5 Nghị định số 7/2031/NĐ-CP như sau: 1. Nội dung mới.\n2. Nội dung mới.\n"
    assert units(alone, "7/2031/NĐ-CP") == [("5", None, None, "amended")]
