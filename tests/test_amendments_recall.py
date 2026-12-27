"""The amendment parser's recall guard, instructions' own dates and the drafting forms found by scoring it against
hand-labelled texts: invented numbers, names and wording only, no real document text."""

from __future__ import annotations

import time

from tests.timing import limit
from vn_legal_validity import article_events
from vn_legal_validity.amendments import REASONS, TargetParse, logical_lines, parse_document

AMEND = "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n"


def target_of(text: str, number: str) -> TargetParse:
    return next(tp for tp in parse_document(text).targets if tp.target.number == number)


def changes(text: str, number: str) -> list[tuple[str, str | None, str | None, str, str | None]]:
    return [(c.article_no, c.clause, c.point, c.op, c.effective_date) for c in target_of(text, number).changes]


# --- O1: an instruction the reader does not know never leaves its pair "parsed" -----------------------------------
def test_an_instruction_in_a_form_the_reader_does_not_know_is_reported_unrecognized() -> None:
    text = AMEND + (
        "1. Bãi bỏ khoản 2 Điều 5.\n"
        "2. Đình chỉ thi hành Điều 4.\n"
        "3. Trong khoản 1 Điều 8, cụm từ “mẫu cũ” được thay bằng cụm từ “mẫu mới”.\n"
        "4. Khoản 3 Điều 9 được thay đổi như sau:\n“3. Nội dung.”\n")
    tp = target_of(text, "7/2031/NĐ-CP")
    assert changes(text, "7/2031/NĐ-CP") == [("5", "2", None, "repealed", None)]
    assert (tp.items_seen, tp.unparsed) == (4, ("unrecognized", "unrecognized", "unrecognized"))
    # the pack counts the code under its own name and marks the pair partial (any unparsed reason does)
    assert "unrecognized" in REASONS and article_events._reason("unrecognized") == "unrecognized"


def test_an_instruction_naming_its_own_document_is_reported_under_that_document() -> None:
    text = AMEND + "1. Bãi bỏ khoản 2 Điều 5.\n2. Đình chỉ thi hành Điều 4 Thông tư số 8/2032/TT-BXX.\n"
    assert target_of(text, "8/2032/TT-BXX").unparsed == ("unrecognized",)
    assert target_of(text, "7/2031/NĐ-CP").unparsed == ()


def test_the_recall_guard_leaves_subject_matter_history_and_the_acting_text_alone() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung Điều 10 của Nghị định số 7/2031/NĐ-CP\n"   # no "như sau:": unquoted new text follows
        "Người đề nghị có quyền yêu cầu thu hẹp phạm vi theo quy định tại khoản 3 Điều 9 của Luật Thử nghiệm với điều "
        "kiện phải nộp phí thẩm định yêu cầu sửa đổi văn bằng, phí công bố và phí đăng bạ.\n"
        "Khoản 2 Điều 6 đã được sửa đổi, bổ sung tại khoản 3 Điều 1 Nghị định số 9/2032/NĐ-CP.\n"
        "Việc bổ sung hồ sơ thực hiện theo khoản 2 Điều 3 Nghị định này.\n")
    tp = target_of(text, "7/2031/NĐ-CP")
    assert "unrecognized" not in tp.unparsed
    assert [(c.article_no, c.op) for c in tp.changes] == [("10", "amended")]


# --- O5: an instruction's own date ----------------------------------------------------------------------------------
def test_an_instruction_s_own_date_written_in_it() -> None:
    text = AMEND + (
        "1. Bãi bỏ khoản 2 Điều 7 kể từ ngày 01 tháng 7 năm 2034.\n"
        "2. Kể từ ngày 01/01/2035, bãi bỏ Điều 8.\n"
        "3. Kể từ ngày 15 tháng 3 năm 2035, bãi bỏ các khoản sau của Điều 9:\na) Khoản 1;\nb) Khoản 3.\n"
        "4. Khoản 4 Điều 10 hết hiệu lực kể từ ngày 01 tháng 6 năm 2035.\n"
        "5. Bãi bỏ Điều 11.\n")
    assert changes(text, "7/2031/NĐ-CP") == [
        ("7", "2", None, "repealed", "2034-07-01"), ("8", None, None, "repealed", "2035-01-01"),
        ("9", "1", None, "repealed", "2035-03-15"), ("9", "3", None, "repealed", "2035-03-15"),
        ("10", "4", None, "repealed", "2035-06-01"), ("11", None, None, "repealed", None)]


def test_a_date_of_a_cited_title_or_of_quoted_words_is_not_the_instruction_s() -> None:
    text = (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định về thử nghiệm.\n"
        "Điều 2. Hiệu lực thi hành\n"
        "1. Bãi bỏ khoản 1 Điều 4 Nghị định số 5/2029/NĐ-CP quy định chi tiết một số điều có hiệu lực từ ngày 01 "
        "tháng 7 năm 2029 của Luật Thử nghiệm kể từ ngày Nghị định này có hiệu lực.\n"
        "2. Thay thế cụm từ “cơ quan cũ” bằng cụm từ “cơ quan mới” tại khoản 1 Điều 7 Nghị định số 6/2030/NĐ-CP về "
        "chế độ đối với người tham gia từ ngày 30 tháng 4 năm 2010 trở về trước.\n")
    assert changes(text, "5/2029/NĐ-CP") == [("4", "1", None, "repealed", None)]
    assert changes(text, "6/2030/NĐ-CP") == [("7", "1", None, "wording", None)]


def test_a_list_in_a_closing_article_takes_its_intro_s_date() -> None:
    text = (
        "Điều 1. Phạm vi điều chỉnh\nThông tư này quy định về thử nghiệm.\n"
        "Điều 2. Hiệu lực thi hành\n"
        "Các quy định sau hết hiệu lực kể từ ngày 01 tháng 7 năm 2034:\n"
        "a) Điều 2 của Thông tư số 8/2031/TT-BXX;\n"
        "b) Khoản 3 Điều 4 Thông tư số 9/2032/TT-BXX.\n")
    assert changes(text, "8/2031/TT-BXX") == [("2", None, None, "repealed", "2034-07-01")]
    assert changes(text, "9/2032/TT-BXX") == [("4", "3", None, "repealed", "2034-07-01")]


# --- forms found by scoring against the hand-labelled texts ------------------------------------------------------------
def test_this_document_replacing_units_of_another_repeals_them() -> None:
    # The units stop applying and their content now lives in the acting text (no new text goes into the target).
    text = (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định về thử nghiệm.\n"
        "Điều 2. Hiệu lực thi hành\n"
        "1. Nghị định này thay thế quy định tại Điều 75 và Điều 77 Nghị quyết số 5/2029/NQ-UBTVQH15.\n"
        "2. Nghị định này thay thế Nghị định số 6/2030/NĐ-CP ngày 01 tháng 02 năm 2030 của Chính phủ về thử nghiệm, "
        "khoản 1 Điều 13 Nghị định số 7/2031/NĐ-CP ngày 05 tháng 10 năm 2031 của Chính phủ về mẫu.\n")
    assert changes(text, "5/2029/NQ-UBTVQH15") == [("75", None, None, "repealed", None),
                                                   ("77", None, None, "repealed", None)]
    assert changes(text, "7/2031/NĐ-CP") == [("13", "1", None, "repealed", None)]
    assert all(tp.target.number != "6/2030/NĐ-CP" or not tp.changes for tp in parse_document(text).targets)
    # with new text, or "bằng …", a replacement stays an amendment
    amend = AMEND + "1. Thay thế Điều 5 như sau:\n“Điều 5. Tên”\n"
    assert changes(amend, "7/2031/NĐ-CP") == [("5", None, None, "amended", None)]
    by = text.replace("khoản 1 Điều 13 Nghị định số 7/2031/NĐ-CP ngày 05 tháng 10 năm 2031 của Chính phủ về mẫu.",
                      "khoản 1 Điều 13 Nghị định số 7/2031/NĐ-CP bằng khoản 1 Điều 3 Nghị định này.").replace(
        "Nghị định này thay thế Nghị định số 6/2030/NĐ-CP ngày 01 tháng 02 năm 2030 của Chính phủ về thử nghiệm, ",
        "Nghị định này thay thế ")
    assert changes(by, "7/2031/NĐ-CP") == [("13", "1", None, "amended", None)]


def test_a_described_part_of_a_unit_s_content_is_amended_not_repealed() -> None:
    text = (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định về thử nghiệm.\n"
        "Điều 2. Điều khoản thi hành\n"
        "1. Nghị định này có hiệu lực thi hành từ ngày 15 tháng 02 năm 2034.\n"
        "2. Quyết định số 9/2030/QĐ-TTg ngày 05 tháng 7 năm 2030 của Thủ tướng Chính phủ về trợ cấp mẫu và mức trợ "
        "cấp hằng tháng quy định tại Điều 5 Nghị định số 7/2031/NĐ-CP ngày 06 tháng 10 năm 2031 của Chính phủ hết "
        "hiệu lực thi hành kể từ ngày 15 tháng 02 năm 2034.\n"
        "3. Các quy định tại Điều 6 Nghị định số 7/2031/NĐ-CP hết hiệu lực kể từ ngày 15 tháng 02 năm 2034.\n"
        "4. Riêng quy định tại Điều 8 Nghị định số 7/2031/NĐ-CP hết hiệu lực kể từ ngày 15 tháng 02 năm 2034.\n")
    assert changes(text, "7/2031/NĐ-CP") == [("5", None, None, "amended", "2034-02-15"),
                                            ("6", None, None, "repealed", "2034-02-15"),
                                            ("8", None, None, "repealed", "2034-02-15")]
    parts = AMEND + ("1. Bãi bỏ điều kiện kinh doanh về thử nghiệm quy định tại Điều 12.\n"
                     "2. Bãi bỏ nội dung quy định tại khoản 3 Điều 13.\n")
    assert changes(parts, "7/2031/NĐ-CP") == [("12", None, None, "amended", None),
                                             ("13", "3", None, "repealed", None)]


def test_a_heading_after_a_comma_starts_its_article() -> None:
    text = (
        "BỘ MẪU\nSố: 99/2033/TT-BXX\nTHÔNG TƯ SỬA ĐỔI MỘT SỐ ĐIỀU CỦA THÔNG TƯ SỐ 8/2031/TT-BXX\n"
        "Bộ trưởng Bộ Mẫu ban hành Thông tư sửa đổi, bổ sung một số điều của Thông tư số 8/2031/TT-BXX về thử nghiệm,\n"
        "Điều 1. Sửa đổi, bổ sung Điều 1 Thông tư số 8/2031/TT-BXX:\n"
        "1. Khoản 1 Điều 1 được sửa đổi, bổ sung như sau:\n“1. Nội dung.”\n"
        "Điều 2. Tổ chức thực hiện\n"
        "1. Bãi bỏ các quy định sau:\na) Điểm c khoản 4 Điều 7 Thông tư số 8/2031/TT-BXX về thử nghiệm,\n"
        "Điều 3. Trách nhiệm thi hành.\nThông tư này có hiệu lực từ ngày ký.\n")
    assert changes(text, "8/2031/TT-BXX") == [("1", "1", None, "amended", None),
                                              ("7", "4", "c", "repealed", None)]
    assert "Điều 3. Trách nhiệm thi hành." in logical_lines(text)


def test_a_unit_list_wrapped_inside_a_heading_stays_one_instruction() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung Điều 3 của Thông tư số 8/2031/TT-BXX như sau:\n“Điều 3. Tên”\n"
        "Điều 2. Bãi bỏ Điều 29 , Điều 30 , Khoản 2\n"
        "Điều 34 , Khoản 5 Điều 36 Thông tư số 8/2031/TT-BXX .\n"
        "Điều 3. Thông tư này thay thế Thông tư số 6/2030/TT-BXX ngày 31 tháng 8 năm 2030, Điều 12\n"
        "Thông tư số 9/2032/TT-BXX ngày 13 tháng 6 năm 2032 của Bộ trưởng Bộ Mẫu.\n")
    assert changes(text, "8/2031/TT-BXX") == [
        ("3", None, None, "amended", None), ("29", None, None, "repealed", None),
        ("30", None, None, "repealed", None), ("34", "2", None, "repealed", None),
        ("36", "5", None, "repealed", None)]
    assert changes(text, "9/2032/TT-BXX") == [("12", None, None, "repealed", None)]
    assert all(tp.target.number != "6/2030/TT-BXX" or not tp.changes for tp in parse_document(text).targets)


def test_an_article_number_split_by_a_space_is_read_whole() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điểm, khoản của Điều 29 Nghị định số 7/2031/NĐ-CP\n"
        "1. Sửa đổi, bổ sung điểm d khoản 2 như sau:\n“d) Nội dung;”\n"
        "Điều 2. Sửa đổi, bổ sung một số điểm, khoản của Điều 32 Nghị định số 7/2031/NĐ-CP\n"
        "1. Sửa đổi điểm b khoản 3 như sau:\n“b) Nội dung;”\n"
        "Điều 3 . Sửa đổi, bổ sung một số điểm của khoản 4 Điều 41 Nghị định số 7/2031/NĐ-CP\n"
        "a) Sửa đổi điểm a như sau:\n“a) Nội dung;”\n")
    split = text.replace("Điều 3 . Sửa đổi", "Điều 1 0 . Sửa đổi").replace("Điều 2. Sửa đổi", "Điều 9. Sửa đổi")
    split = split.replace("Điều 1. Sửa đổi", "Điều 8. Sửa đổi", 1)
    got = [(c.article_no, c.clause, c.point, c.acting_article_no) for c in target_of(split, "7/2031/NĐ-CP").changes]
    assert got == [("29", "2", "d", "8"), ("32", "3", "b", "9"), ("41", "4", "a", "10")]


def test_older_active_forms_and_parts_of_units() -> None:
    text = AMEND + (
        "1. Điều 5 sửa đổi như sau:\n“Điều 5. Tên”\n"
        "2. Điều 6 bổ sung khoản 4 như sau:\n“4. Nội dung.”\n"
        "3. Khoản 1 Điều 7 sửa đổi, bổ sung như sau:\n“1. Nội dung.”\n"
        "4. Đoạn đầu khoản 2 Điều 8 được sửa đổi, bổ sung như sau:\n“Nội dung.”\n"
        "5. Gạch đầu dòng thứ nhất khoản 5, Điều 9 được sửa đổi như sau:\n“- Nội dung;”\n"
        "6. Đoạn 2 Điều 10 bị bãi bỏ.\n")
    assert changes(text, "7/2031/NĐ-CP") == [
        ("5", None, None, "amended", None), ("6", "4", None, "added", None), ("7", "1", None, "amended", None),
        ("8", "2", None, "amended", None), ("9", "5", None, "amended", None), ("10", None, None, "amended", None)]
    assert target_of(text, "7/2031/NĐ-CP").unparsed == ()


def test_the_units_of_an_amending_title_are_not_changes() -> None:
    text = (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định về thử nghiệm.\n"
        "Điều 2. Hiệu lực thi hành\n"
        "Nghị định này thay thế Nghị định số 6/2030/NĐ-CP ngày 02 tháng 8 năm 2030 của Chính phủ về thử nghiệm; "
        "Nghị định số 9/2032/NĐ-CP ngày 09 tháng 01 năm 2032 của Chính phủ sửa đổi điểm b khoản 13 Điều 1 của Nghị "
        "định số 7/2031/NĐ-CP ngày 11 tháng 5 năm 2031 sửa đổi, bổ sung một số điều của Nghị định số 6/2030/NĐ-CP; "
        "bãi bỏ khoản 2 Điều 4 Nghị định số 8/2031/NĐ-CP.\n")
    targets = {tp.target.number: [(c.article_no, c.clause, c.point, c.op) for c in tp.changes]
               for tp in parse_document(text).targets}
    assert targets.get("7/2031/NĐ-CP", []) == []
    assert targets["8/2031/NĐ-CP"] == [("4", "2", None, "repealed")]


def test_long_blanked_text_after_a_document_word_stays_linear() -> None:
    # A long parenthesis or quote is blanked before units are read; after "Nghị định" or between units and their
    # document, the reading must not backtrack through every split of the blank run (it took minutes before).
    note = "(" + "ghi chú nội dung dài " * 1500 + ")"
    line = ("1. Bãi bỏ khoản 2 Điều 5 Nghị định " + note + " và Điều 6 " + note + " của Quy chế thử nghiệm ban hành "
            "kèm theo Thông tư số 8/2031/TT-BXX ngày 01 tháng 02 năm 2031.\n")
    text = AMEND + line + "Điều 2. Hiệu lực thi hành\n" + line
    start = time.perf_counter()
    parse_document(text)
    assert time.perf_counter() - start < limit(2)


def test_the_expiry_date_of_a_paper_is_no_expiry_of_the_units_it_cites() -> None:
    # "… được tiếp tục sử dụng từ ngày hết hiệu lực …": "ngày hết hiệu lực" is a date, the line repeals nothing.
    text = (
        "Điều 1. Phạm vi điều chỉnh\nNghị quyết này quy định về thử nghiệm.\n"
        "Điều 2. Quy định chuyển tiếp\n"
        "Giấy chứng nhận mẫu hết thời hạn từ ngày 01/01/2034 đến ngày 31/12/2035 được kéo dài theo quy định tại khoản 5 "
        "Điều 6 của Nghị quyết số 31/2031/NQ-BXX thì được tiếp tục sử dụng từ ngày hết hiệu lực đến hết ngày "
        "31/12/2035, trừ trường hợp sau đây:\n"
        "a) Cơ sở bị thu hồi giấy chứng nhận.\n")
    assert all(not tp.changes for tp in parse_document(text).targets)
