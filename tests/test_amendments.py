"""The amendment parser (amendments.py) on synthetic texts: every labelling convention and parsing hazard of the
article-level contract, with invented numbers, names and wording only (no real document text)."""

from __future__ import annotations

import time
import unicodedata

import pytest

from tests.timing import limit
from vn_legal_validity.amendments import (
    METHOD,
    OPS,
    REASONS,
    ParsedChange,
    ParseResult,
    TargetParse,
    TargetRef,
    logical_lines,
    parse_document,
)

HEAD = "CHÍNH PHỦ\nSố: 99/2033/NĐ-CP\nHà Nội, ngày 01 tháng 02 năm 2033\nNGHỊ ĐỊNH\nVỀ VIỆC THỬ NGHIỆM MẪU\n"


def units(text: str, target: str | None = None) -> list[tuple[str, str | None, str | None, str]]:
    """(article, clause, point, op) of every change, or of one target's (by number or title)."""
    out = []
    for tp in parse_document(text).targets:
        if target is None or target in (tp.target.number, tp.target.title):
            out += [(c.article_no, c.clause, c.point, c.op) for c in tp.changes]
    return out


def target_of(text: str, number: str) -> TargetParse:
    return next(tp for tp in parse_document(text).targets if tp.target.number == number)


def test_api_shape_and_empty_texts() -> None:
    assert METHOD == "amend-parse-v3"
    assert OPS == ("amended", "added", "repealed", "wording")
    assert {"no_target_doc", "no_unit", "annex", "chapter", "section", "whole_document", "unknown_verb",
            "ambiguous"} <= set(REASONS)
    # ``attached`` is the last field, with a default: positional construction with the six contract fields still works
    assert ParsedChange("6", None, None, "repealed", "52", None) == ParsedChange("6", None, None, "repealed", "52",
                                                                                  None, False)
    for text in ("", "   \n  ", "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định về việc thử nghiệm."):
        result = parse_document(text)
        assert isinstance(result, ParseResult) and result.targets == () and result.method == METHOD


def test_heading_names_the_target_and_quoted_new_text_is_not_read() -> None:
    text = HEAD + (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định về việc thử nghiệm.\n"
        "Điều 2. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP ngày 15 tháng 3 năm 2031 của Chính phủ\n"
        "1. Sửa đổi, bổ sung Điều 9 như sau:\n"
        "“Điều 9. Phân loại hành vi\n1. Bổ sung hồ sơ theo quy định tại khoản 2 Điều 4.\na) Bãi bỏ yêu cầu cũ;\n"
        "2. Sửa đổi nội dung đăng ký.”.\n"
        "2. Bãi bỏ Điều 12.\n"
        "Điều 3. Hiệu lực thi hành\nNghị định này có hiệu lực thi hành từ ngày 01 tháng 01 năm 2034.\n")
    (tp,) = parse_document(text).targets
    assert tp.target == TargetRef("7/2031/NĐ-CP", "2031-03-15", "Nghị định", None)
    assert tp.changes == (ParsedChange("9", None, None, "amended", "2", None),
                          ParsedChange("12", None, None, "repealed", "2", None))
    assert (tp.items_seen, tp.unparsed) == (2, ())


def test_a_quote_never_closed_ends_at_the_next_instruction_and_the_next_article() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 8/2031/TT-BXX\n"
        "1. Sửa đổi, bổ sung Điều 3 như sau:\n"
        "“Điều 3. Hồ sơ\n1. Đơn đề nghị.\n2. Bản sao giấy tờ.\na) Bổ sung bản khai;\n"
        "2. Bãi bỏ khoản 2 Điều 7.\n"
        "3. Bổ sung khoản 4 vào Điều 8 như sau:\n“4. Nội dung mới.\n"
        "Điều 2. Sửa đổi, bổ sung Điều 16 của Thông tư số 8/2031/TT-BXX\n“Điều 16. Tên điều\n1. Nội dung.\n"
        "Điều 3. Hiệu lực thi hành\nThông tư này có hiệu lực từ ngày 01 tháng 6 năm 2032.\n")
    tp = target_of(text, "8/2031/TT-BXX")
    assert [(c.article_no, c.clause, c.op, c.acting_article_no) for c in tp.changes] == [
        ("3", None, "amended", "1"), ("7", "2", "repealed", "1"), ("8", "4", "added", "1"),
        ("16", None, "amended", "2")]


def test_hard_wrapped_lines_and_markers_alone_on_a_line() -> None:
    text = (
        "Điều\n 1. Sửa đổi, bổ sung một số điều của Nghị\n định số 7/2031/NĐ-CP\n"
        "1.\nBãi bỏ Điều\n6, Điều 7 .\n"
        "2. Sửa\nđổi, bổ sung khoản\n2 Điều 9 như sau:\n“2. Nội dung.”\n"
        "Điều\n2. Hiệu lực thi hành\nNghị định này có hiệu lực từ ngày 01 tháng 01 năm 2034.\n")
    assert units(text, "7/2031/NĐ-CP") == [("6", None, None, "repealed"), ("7", None, None, "repealed"),
                                           ("9", "2", None, "amended")]


def test_lists_ranges_and_distribution_over_a_trailing_article() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung, bãi bỏ một số điều của Nghị định số 7/2031/NĐ-CP\n"
        "1. Bãi bỏ khoản 1; điểm c khoản 2; điểm a, điểm đ khoản 3 Điều 12 .\n"
        "2. Bãi bỏ Điều 5, Điều 6 và Điều 7.\n"
        "3. Bãi bỏ các điều 13, 14 và 15.\n"
        "4. Bãi bỏ từ Điều 20 đến Điều 23.\n"
        "5. Bãi bỏ điểm a, b, d và điểm đ khoản 2 Điều 30.\n"
        "6. Bãi bỏ khoản 9, 10 Điều 31.\n"
        "7. Bãi bỏ các khoản 2, 3 và 4 Điều 32.\n"
        "8. Sửa đổi, bổ sung khoản 2 và khoản 3 Điều 40 như sau:\n“2. Nội dung.\n3. Nội dung.”\n"
        "9. Bãi bỏ từ điểm a đến điểm d khoản 1 Điều 41.\n")
    got = units(text)
    assert got == [
        ("12", "1", None, "repealed"), ("12", "2", "c", "repealed"), ("12", "3", "a", "repealed"),
        ("12", "3", "đ", "repealed"),
        ("5", None, None, "repealed"), ("6", None, None, "repealed"), ("7", None, None, "repealed"),
        ("13", None, None, "repealed"), ("14", None, None, "repealed"), ("15", None, None, "repealed"),
        ("20", None, None, "repealed"), ("21", None, None, "repealed"), ("22", None, None, "repealed"),
        ("23", None, None, "repealed"),
        ("30", "2", "a", "repealed"), ("30", "2", "b", "repealed"), ("30", "2", "d", "repealed"),
        ("30", "2", "đ", "repealed"),
        ("31", "9", None, "repealed"), ("31", "10", None, "repealed"),
        ("32", "2", None, "repealed"), ("32", "3", None, "repealed"), ("32", "4", None, "repealed"),
        ("40", "2", None, "amended"), ("40", "3", None, "amended"),
        ("41", "1", "a", "repealed"), ("41", "1", "b", "repealed"), ("41", "1", "c", "repealed"),
        ("41", "1", "d", "repealed")]
    assert target_of(text, "7/2031/NĐ-CP").items_seen == 9


def test_a_parent_that_introduces_sub_instructions_yields_nothing_itself() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n"
        "1. Sửa đổi, bổ sung một số khoản của Điều 3 như sau:\n"
        "a) Sửa đổi khoản 1 như sau:\n“1. Nội dung.”;\n"
        "b) Bổ sung khoản 4a vào sau khoản 4 như sau:\n“4a. Nội dung.”.\n"
        "2. Sửa đổi, bổ sung Điều 5 như sau:\n"
        "a) Sửa đổi, bổ sung điểm d khoản 1 Điều 5 như sau:\n“d) Nội dung;”\n"
        "3. Sửa đổi, bổ sung Điều 6 như sau:\n“Điều 6. Tên mới\n1. Nội dung.\na) Nội dung;”\n")
    tp = target_of(text, "7/2031/NĐ-CP")
    assert units(text) == [("3", "1", None, "amended"), ("3", "4a", None, "added"), ("5", "1", "d", "amended"),
                           ("6", None, None, "amended")]
    assert tp.items_seen == 4


def test_added_units_carry_their_own_number_and_the_place_is_not_a_change() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n"
        "1. Bổ sung Điều 6a vào sau Điều 6 như sau:\n“Điều 6a. Tên\n1. Nội dung.”\n"
        "2. Bổ sung khoản 5 vào Điều 7 như sau:\n“5. Nội dung.”\n"
        "3. Bổ sung điểm đ vào khoản 2 Điều 7 như sau:\n“đ) Nội dung.”\n"
        "4. Bổ sung khoản 2a, khoản 2b sau khoản 2 Điều 8 như sau:\n“2a. Nội dung.”\n"
        "5. Bổ sung vào sau Điều 22 các Điều 22a, Điều 22b như sau:\n“Điều 22a. Tên”\n"
        "6. Bổ sung đoạn sau vào cuối khoản 2 Điều 9:\n“Nội dung thêm.”\n"
        "7. Sửa đổi khoản 1 và bổ sung khoản 3 sau khoản 2 Điều 15 như sau:\n“1. Nội dung.”\n"
        "8. Bổ sung vào Điều 16 khoản 3 như sau:\n“3. Nội dung.”\n"
        "9. Bổ sung điểm b1 vào sau điểm b khoản 1 Điều 17 như sau:\n“b1) Nội dung;”\n")
    assert units(text) == [
        ("6a", None, None, "added"), ("7", "5", None, "added"), ("7", "2", "đ", "added"),
        ("8", "2a", None, "added"), ("8", "2b", None, "added"), ("22a", None, None, "added"),
        ("22b", None, None, "added"), ("9", "2", None, "amended"), ("15", "1", None, "amended"),
        ("15", "3", None, "added"), ("16", "3", None, "added"), ("17", "1", "b1", "added")]


def test_repeals_and_expiry_in_the_closing_articles_name_their_document() -> None:
    text = HEAD + (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định về việc thử nghiệm mẫu.\n"
        "Điều 2. Hiệu lực thi hành\n"
        "1. Nghị định này có hiệu lực từ ngày 01 tháng 3 năm 2033 và bãi bỏ khoản 3 Điều 4 Nghị định số 6/2030/NĐ-CP.\n"
        "2. Điều 5 và khoản 2 Điều 6 của Nghị định số 7/2031/NĐ-CP hết hiệu lực kể từ ngày Nghị định này có hiệu "
        "lực. Từ Điều 9 đến Điều 10 Nghị định số 5/2029/NĐ-CP hết hiệu lực thi hành kể từ ngày 01 tháng 01 năm 2034.\n"
        "3. Kể từ ngày Nghị định này có hiệu lực, các văn bản, quy định sau hết hiệu lực:\n"
        "a) Khoản 6 Điều 9a Thông tư số 8/2031/TT-BXX được bổ sung tại khoản 4 Điều 1 Thông tư số 9/2032/TT-BXX;\n"
        "b) Thông tư số 10/2030/TT-BXX.\n"
        "4. Bãi bỏ khoản 2 Điều 8 Nghị định này.\n")
    result = parse_document(text)
    got = {tp.target.number: [(c.article_no, c.clause, c.op, c.effective_date) for c in tp.changes]
           for tp in result.targets}
    assert got == {"6/2030/NĐ-CP": [("4", "3", "repealed", None)],
                   "7/2031/NĐ-CP": [("5", None, "repealed", None), ("6", "2", "repealed", None)],
                   "5/2029/NĐ-CP": [("9", None, "repealed", "2034-01-01"), ("10", None, "repealed", "2034-01-01")],
                   "8/2031/TT-BXX": [("9a", "6", "repealed", None)],
                   "10/2030/TT-BXX": []}
    # a whole document that expires has no unit changes and is reported for its target (AO-6)
    assert next(tp for tp in result.targets if tp.target.number == "10/2030/TT-BXX").unparsed == ("whole_document",)


def test_wording_changes_read_the_units_outside_the_quoted_words() -> None:
    text = (
        "Điều 1. Thay thế, bỏ, bổ sung một số cụm từ của Nghị định số 7/2031/NĐ-CP\n"
        "1. Thay thế cụm từ “cơ quan cũ” bằng cụm từ “cơ quan mới” tại khoản 2 Điều 5, điểm a khoản 1 Điều 6.\n"
        "2. Bỏ cụm từ “Điều 9, Điều 10, Điều 11,” tại điểm đ khoản 3 Điều 74.\n"
        "3. Bổ sung cụm từ “, trừ khoản 3 Điều 2” vào sau cụm từ “hồ sơ” tại khoản 1 Điều 8.\n"
        "4. Sửa đổi tên Điều 10 như sau:\n“Điều 10. Tên mới”\n"
        "5. Bãi bỏ điểm b khoản 8 Điều 74; cụm từ “điểm a khoản 2 Điều 16” quy định tại khoản 3a Điều 74.\n"
        "6. Thay thế cụm từ “A” bằng cụm từ “B” trong toàn bộ Nghị định số 7/2031/NĐ-CP.\n")
    assert units(text) == [("5", "2", None, "wording"), ("6", "1", "a", "wording"), ("74", "3", "đ", "wording"),
                           ("8", "1", None, "wording"), ("10", None, None, "wording"),
                           ("74", "8", "b", "repealed"), ("74", "3a", None, "wording")]
    assert target_of(text, "7/2031/NĐ-CP").unparsed == ("whole_document",)


def test_passive_forms_equal_the_active_ones_and_past_amendments_are_not_instructions() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n"
        "1. Điểm a khoản 2 Điều 5 được sửa đổi như sau:\n“a) Nội dung;”\n"
        "2. Điều 6 được bổ sung khoản 3 như sau:\n“3. Nội dung.”\n"
        "3. Khoản 4 Điều 7 bị bãi bỏ.\n"
        "4. Điều 8 được sửa đổi khoản 1, đoạn đầu khoản 2 và điểm a khoản 3 như sau:\n“1. Nội dung.”\n"
        "Điều 2. Điều kiện thử nghiệm\n"
        "Điều kiện thực hiện theo quy định tại Điều 53 Nghị định số 5/2030/NĐ-CP đã được sửa đổi tại khoản 15 Điều 1 "
        "Nghị định số 6/2030/NĐ-CP.\n")
    assert units(text) == [("5", "2", "a", "amended"), ("6", "3", None, "added"), ("7", "4", None, "repealed"),
                           ("8", "1", None, "amended"), ("8", "2", None, "amended"), ("8", "3", "a", "amended")]


def test_an_instruction_that_names_its_own_document_overrides_the_heading() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 8/2031/TT-BXX\n"
        "1. Sửa đổi khoản 1 Điều 2 như sau:\n“1. Nội dung.”\n"
        "2. Bãi bỏ khoản 2 Điều 7 Thông tư số 9/2032/TT-BXX.\n"
        "3. Bãi bỏ một số điều, khoản của Thông tư số 10/2033/TT-BXX như sau:\na) Điều 5;\nb) Khoản 2 Điều 8.\n")
    assert units(text, "8/2031/TT-BXX") == [("2", "1", None, "amended")]
    assert units(text, "9/2032/TT-BXX") == [("7", "2", None, "repealed")]
    assert units(text, "10/2033/TT-BXX") == [("5", None, None, "repealed"), ("8", "2", None, "repealed")]


def test_a_law_amending_several_laws_reads_each_article_s_target() -> None:
    text = (
        "QUỐC HỘI\nLuật số: 98/2033/QH16\nLUẬT\nSỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA CÁC LUẬT VỀ THỬ NGHIỆM\n"
        "Quốc hội ban hành Luật sửa đổi, bổ sung một số điều của Luật Thử nghiệm số 11/2030/QH16 và Luật Đo lường "
        "mẫu.\n"
        "Điều 1. Sửa đổi, bổ sung một số điều của Luật Thử nghiệm số 11/2030/QH16\n"
        "1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:\n“2. Nội dung.”\n"
        "Điều 2. Sửa đổi, bổ sung một số điều của Luật Đo lường mẫu\n1. Bãi bỏ Điều 9.\n"
        "Điều 3. Hiệu lực thi hành\nLuật này có hiệu lực thi hành từ ngày 01 tháng 01 năm 2034.\n")
    targets = parse_document(text).targets
    assert [tp.target for tp in targets] == [TargetRef("11/2030/QH16", None, "Luật", "Luật Thử nghiệm"),
                                            TargetRef(None, None, "Luật", "Luật Đo lường mẫu")]
    assert [[(c.article_no, c.clause, c.op) for c in tp.changes] for tp in targets] == [
        [("5", "2", "amended")], [("9", None, "repealed")]]


def test_chapter_headings_name_the_targets_of_their_articles() -> None:
    text = (
        "NGHỊ ĐỊNH\nSỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA CÁC NGHỊ ĐỊNH VỀ THỬ NGHIỆM\n"
        "Chương I\nSỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 7/2031/NĐ-CP NGÀY 01 THÁNG 02 NĂM 2031\n"
        "Điều 1. Sửa đổi, bổ sung Điều 3\n“Điều 3. Tên”\n"
        "Chương II\nSỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 8/2032/NĐ-CP\n"
        "Điều 2. Bãi bỏ Điều 4\n"
        "Chương III\nĐIỀU KHOẢN THI HÀNH\nĐiều 3. Hiệu lực thi hành\nNghị định này có hiệu lực từ ngày ký.\n")
    assert units(text, "7/2031/NĐ-CP") == [("3", None, None, "amended")]
    assert units(text, "8/2032/NĐ-CP") == [("4", None, None, "repealed")]
    assert target_of(text, "7/2031/NĐ-CP").target.issue_date == "2031-02-01"


def test_the_title_names_the_target_and_past_amendments_in_it_are_not_targets() -> None:
    text = (
        "NGHỊ ĐỊNH\nSỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 7/2031/NĐ-CP ĐƯỢC SỬA ĐỔI, BỔ SUNG BỞI NGHỊ ĐỊNH SỐ "
        "8/2032/NĐ-CP VÀ NGHỊ ĐỊNH SỐ 9/2033/NĐ-CP\nCăn cứ Luật Tổ chức Chính phủ;\n"
        "Điều 1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:\n“2. Nội dung.”\n"
        "Điều 2. Hiệu lực thi hành\nNghị định này có hiệu lực từ ngày 01 tháng 01 năm 2034.\n")
    assert [(tp.target.number, units(text, tp.target.number)) for tp in parse_document(text).targets] == [
        ("7/2031/NĐ-CP", [("5", "2", None, "amended")])]


def test_the_acting_text_itself_is_never_a_target() -> None:
    text = (
        "QUỐC HỘI\nSố: 12/2031/QH16\nLUẬT\nSỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA BỘ LUẬT THỬ NGHIỆM SỐ 12/2031/QH16\n"
        "Điều 1. Sửa đổi, bổ sung một số điều của Bộ luật thử nghiệm\n"
        "1. Bãi bỏ khoản 2 Điều 5 của Luật này.\n2. Bãi bỏ Điều 6.\n"
        "Điều 2. Sửa đổi một số điều của Luật này\n1. Bãi bỏ Điều 7.\n")
    (tp,) = parse_document(text).targets
    assert tp.target == TargetRef(None, None, "Bộ luật", "Bộ luật thử nghiệm")
    assert [(c.article_no, c.op) for c in tp.changes] == [("6", "repealed")]
    assert tp.unparsed == ("self_reference",)


def test_annexes_chapters_sections_and_forms_give_reason_codes() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n"
        "1. Thay thế Phụ lục I ban hành kèm theo Nghị định số 7/2031/NĐ-CP bằng Phụ lục I kèm theo Nghị định này.\n"
        "2. Sửa đổi tên Chương II như sau:\n“Chương II. TÊN MỚI”\n"
        "3. Sửa đổi, bổ sung Mục 3 Chương II như sau:\n“Mục 3. TÊN”\n"
        "4. Bổ sung Mẫu số 05 vào Phụ lục II.\n"
        "5. Sửa đổi điểm 2.3 mục I phần B như sau:\n“2.3. Nội dung.”\n"
        "6. Bãi bỏ tài khoản 62 “Quỹ thử nghiệm”.\n"
        "7. Bãi bỏ Điều 9 và Phụ lục III.\n"
        "8. Bãi bỏ Phụ lục IV - Hướng dẫn thực hiện Điều 6 Phụ lục I ban hành kèm theo Nghị định số 7/2031/NĐ-CP.\n"
        "9. Sửa đổi, bổ sung điểm 2 khoản a Điều 17.035 như sau:\n“2. Nội dung.”\n"
        "10. Bỏ từ “mẫu” tại Điều 4, cụm từ “thử” tại điểm b khoản 4 Điều 41 và cụm từ “B” tại Điều 7 Phụ lục số 09A.\n")
    tp = target_of(text, "7/2031/NĐ-CP")
    assert tp.unparsed == ("annex", "chapter", "section", "annex", "section", "no_unit", "annex", "section")
    assert [(c.article_no, c.clause, c.point, c.op) for c in tp.changes] == [
        ("9", None, None, "repealed"), ("4", None, None, "wording"), ("41", "4", "b", "wording")]
    assert tp.items_seen == 10


def test_an_instruction_s_own_effective_date_only_when_the_text_gives_one() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Luật Thử nghiệm số 11/2030/QH16\n"
        "1. Sửa đổi khoản 1 Điều 3 như sau:\n“1. Nội dung.”\n"
        "2. Sửa đổi khoản 2 Điều 4 như sau:\n“2. Nội dung.”\n"
        "3. Bổ sung Điều 4a như sau:\n“Điều 4a. Tên”\n"
        "Điều 2. Hiệu lực thi hành\n"
        "1. Luật này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2031, trừ quy định tại khoản 2 Điều này.\n"
        "2. Quy định tại khoản 2 và khoản 3 Điều 1 của Luật này có hiệu lực thi hành từ ngày 01 tháng 01 năm 2032.\n"
        "3. Quy định tại khoản 1 Điều 7 Luật Đo lường số 13/2030/QH16 có hiệu lực từ ngày 01 tháng 3 năm 2032.\n")
    assert [(c.article_no, c.effective_date) for c in target_of(text, "11/2030/QH16").changes] == [
        ("3", None), ("4", "2032-01-01"), ("4a", "2032-01-01")]
    trailing = text.replace("trừ quy định tại khoản 2 Điều này.", "trừ quy định tại khoản 1 Điều 1 có hiệu lực từ "
                                                                  "ngày 15/02/2032.")
    assert [c.effective_date for c in target_of(trailing, "11/2030/QH16").changes] == [
        "2032-02-15", "2032-01-01", "2032-01-01"]
    # A date for a part of the units ("Thẩm quyền … quy định tại …", "Quy định liên quan đến … tại …") is not theirs.
    for part in ("2. Thẩm quyền thẩm định quy định tại khoản 2 và khoản 3 Điều 1",
                 "2. Quy định liên quan đến thủ tục tại khoản 2 và khoản 3 Điều 1"):
        partial = text.replace("2. Quy định tại khoản 2 và khoản 3 Điều 1", part)
        assert [c.effective_date for c in target_of(partial, "11/2030/QH16").changes] == [None, None, None]


def test_nfc_and_the_latin_eth_read_like_the_vietnamese_d() -> None:
    text = ("Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n"
            "1. Bãi bỏ điểm đ khoản 2 Điều 5.\n2. Sửa đổi khoản 3 Điều 6 như sau:\n“3. Nội dung.”\n")
    expected = parse_document(text)
    variants = (unicodedata.normalize("NFD", text), text.replace("Đ", "\u00d0").replace("đ", "\u00f0"),
                unicodedata.normalize("NFD", text.replace("NĐ-CP", "N\u00d0-CP")))
    for variant in variants:
        assert parse_document(variant) == expected
    assert units(text) == [("5", "2", "đ", "repealed"), ("6", "3", None, "amended")]


def test_a_regulation_issued_with_a_document_keeps_its_own_numbering() -> None:
    # A regulation issued with a document ("Quy định … ban hành kèm theo Thông tư số …") is numbered as the
    # regulation, and the document's own Điều 1-3 share those numbers (O4). Every unit of the regulation is a change
    # of that document flagged ``attached``, whatever its number (decision D1: the reader decides what an attached
    # change at a low number may say); a unit of the document itself is not flagged. Nothing is left unparsed.
    text = (
        "Điều 1. Bãi bỏ một số điều của các văn bản\n"
        "1. Bãi bỏ Điều 2 và Điều 18 của Quy định về thử nghiệm ban hành kèm theo Thông tư số 8/2031/TT-BXX ngày 01 "
        "tháng 02 năm 2031.\n"
        "2. Bãi bỏ khoản 2 Điều 3 Thông tư số 8/2031/TT-BXX.\n")
    tp = target_of(text, "8/2031/TT-BXX")
    assert [(c.article_no, c.clause, c.op, c.attached) for c in tp.changes] == [
        ("2", None, "repealed", True), ("18", None, "repealed", True), ("3", "2", "repealed", False)]
    assert (tp.items_seen, tp.unparsed) == (2, ())
    # The same when the article heading, a chapter heading or the title names the regulation ("ban hành kèm (theo)").
    for head in ("Điều 1. Sửa đổi, bổ sung một số điều của Quy chế thử nghiệm ban hành kèm theo Quyết định số "
                 "9/2031/QĐ-BXX\n",
                 "Chương I\nSỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA ĐIỀU LỆ MẪU BAN HÀNH KÈM QUYẾT ĐỊNH SỐ 9/2031/QĐ-BXX\n"
                 "Điều 1. Sửa đổi, bổ sung một số điều\n",
                 "QUYẾT ĐỊNH\nSỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA QUY CHẾ THỬ NGHIỆM BAN HÀNH KÈM THEO QUYẾT ĐỊNH SỐ "
                 "9/2031/QĐ-BXX\nĐiều 1. Sửa đổi, bổ sung một số điều như sau:\n"):
        regulation = head + "1. Sửa đổi khoản 2 Điều 5 như sau:\n“2. Nội dung.”\n2. Bãi bỏ Điều 9.\n"
        tp = target_of(regulation, "9/2031/QĐ-BXX")
        assert [(c.article_no, c.clause, c.op, c.attached) for c in tp.changes] == [
            ("5", "2", "amended", True), ("9", None, "repealed", True)]
        assert (tp.items_seen, tp.unparsed) == (2, ())
    # The document itself, named without a regulation, keeps its low article numbers, unflagged.
    plain = "Điều 1. Sửa đổi, bổ sung một số điều của Quyết định số 9/2031/QĐ-BXX\n1. Bãi bỏ Điều 2.\n"
    assert [(c.article_no, c.op, c.attached) for c in target_of(plain, "9/2031/QĐ-BXX").changes] == [
        ("2", "repealed", False)]
    # A regulation issued with the acting text itself ("… kèm theo Quyết định này") is the acting text's: no change.
    own = ("Điều 1. Ban hành kèm theo Quyết định này Quy chế thử nghiệm.\n"
           "Điều 2. Bãi bỏ Điều 4 Quy chế thử nghiệm ban hành kèm theo Quyết định này.\n")
    assert all(not tp.changes for tp in parse_document(own).targets)


def test_sub_points_split_syllables_misspelt_verbs_and_digit_look_alikes() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2O31/NĐ-CP\n"
        "1. Bãi bỏ Điều 26; điểm b.5 khoản 2 Điều 83.\n"
        "2. S ửa đổi, bổ sung một số khoản của Điều 5 như sau:\n"
        "a) Sửa đổi khoản 1 như sau:\n“1. Nội dung.”\n"
        "3. Bổ xung khoản 4 vào Điều 9 như sau:\n“4. Nội dung.”\n"
        "4. Sủa đổi khoản 2 Điều 10 như sau:\n“2. Nội dung.”\n")
    assert units(text, "7/2031/NĐ-CP") == [("26", None, None, "repealed"), ("83", "2", "b", "amended"),
                                           ("5", "1", None, "amended"), ("9", "4", None, "added"),
                                           ("10", "2", None, "amended")]


def test_unknown_or_unclear_targets_and_units_are_reported_not_guessed() -> None:
    no_target = "Điều 1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:\n“2. Nội dung.”\n"
    (tp,) = parse_document(no_target).targets
    assert (tp.target, tp.changes, tp.items_seen, tp.unparsed) == (TargetRef(None, None, None, None), (), 1,
                                                                   ("no_target_doc",))
    no_article = ("Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 8/2031/TT-BXX\n"
                  "1. Bổ sung khoản 3b như sau:\n“3b. Nội dung.”\n")
    assert target_of(no_article, "8/2031/TT-BXX").unparsed == ("ambiguous",)


def test_bare_lists_under_a_repeal_or_wording_parent_and_whole_documents() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n"
        "1. Bãi bỏ các điều, khoản sau đây:\na) Điều 5;\nb) Khoản 2 Điều 7.\n"
        "2. Thay thế các cụm từ sau:\na) Cụm từ “A” tại khoản 1 Điều 3 bằng cụm từ “B”;\n"
        "3. Bãi bỏ các quy định về phí tại các điều sau:\na) Điều 11;\n"
        "4. Bãi bỏ Nghị định số 6/2030/NĐ-CP.\n")
    assert units(text) == [("5", None, None, "repealed"), ("7", "2", None, "repealed"), ("3", "1", None, "wording"),
                           ("11", None, None, "amended")]
    assert target_of(text, "7/2031/NĐ-CP").items_seen == 4
    # a whole document repealed changes no unit and is reported for its target (AO-6)
    assert (target_of(text, "6/2030/NĐ-CP").changes, target_of(text, "6/2030/NĐ-CP").unparsed) == ((), ("whole_document",))
    # A whole document whose description names an annex word or a section is still a whole document.
    whole = ("Điều 1. Bãi bỏ toàn bộ các văn bản sau đây:\n"
             "1. Thông tư số 12/2031/TT-BXX ngày 01 tháng 02 năm 2031 của Bộ trưởng về công bố danh mục dự án.\n"
             "2. Thông tư số 14/2031/TT-BXX ngày 01/3/2031 hướng dẫn Mục 2 Chương III và Phụ lục II của Luật Thử.\n"
             "Điều 2. Bãi bỏ Quyết định số 15/2031/QĐ-BXX ban hành Danh mục mẫu thử.\n")
    assert {tp.target.number: (tp.changes, tp.unparsed) for tp in parse_document(whole).targets} == {
        n: ((), ("whole_document",)) for n in ("12/2031/TT-BXX", "14/2031/TT-BXX", "15/2031/QĐ-BXX")}


def test_a_quoted_phrase_wrapped_before_a_structural_word_stays_one_line() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n"
        "1. Thay thế các cụm từ như sau:\n"
        "- Cụm từ “Điều 6 Nghị định này” bằng cụm từ “Mục I\nPhần II Phụ lục I Nghị định số 9/2032/NĐ-CP” tại điểm b\n"
        "khoản 2 Điều 14 ;\n"
        "- Cụm từ “cũ” bằng cụm từ “Chương\nmới” tại khoản 3 Điều 15.\n"
        "2. Bỏ cụm từ “thử tại Điều 16.\nĐiều 2. Hiệu lực thi hành\n")
    assert units(text) == [("14", "2", "b", "wording"), ("15", "3", None, "wording")]
    assert [tp.target.number for tp in parse_document(text).targets] == ["7/2031/NĐ-CP"]
    assert logical_lines(text)[-1] == "Điều 2. Hiệu lực thi hành"     # a quote never closed: the next article starts


def test_an_instruction_with_its_own_new_text_has_no_sub_instructions() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 8/2031/TT-BXX\n"
        "Điều 2. Sửa đổi, bổ sung khoản 1 Điều 9 Thông tư số 8/2031/TT-BXX như sau:\n“1. Nội dung mới.”\n"
        "Thay thế cụm từ “cục cũ” tại khoản 3 Điều 9 Thông tư số 8/2031/TT-BXX bằng cụm từ “cục mới”.\n")
    assert units(text, "8/2031/TT-BXX") == [("9", "1", None, "amended"), ("9", "3", None, "wording")]


@pytest.mark.parametrize("name", ["Luật phòng, chống thử nghiệm và kiểm định", "Luật Quản lý, sử dụng mẫu công",
                                  "Luật Chỉ số mẫu thử"])
def test_law_names_in_lower_case_with_commas_and_conjunctions(name: str) -> None:
    text = (f"Quốc hội ban hành Luật sửa đổi, bổ sung một số điều của {name} số 13/2030/QH16.\n"
            f"Điều 1. Sửa đổi, bổ sung một số điều của {name}\n1. Bãi bỏ Điều 4.\n")
    (tp,) = parse_document(text).targets
    assert tp.target == TargetRef("13/2030/QH16", None, "Luật", name)


def test_the_parse_is_deterministic_and_linear() -> None:
    items = "".join(f"{i}. Bãi bỏ khoản {i % 9 + 1} Điều {i}.\n" for i in range(1, 901))
    text = "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n" + items + "x " * 20000
    start = time.perf_counter()
    first = parse_document(text)
    assert time.perf_counter() - start < limit(5)
    assert first == parse_document(text)
    assert target_of(text, "7/2031/NĐ-CP").items_seen == 900


def test_partial_repeals_history_notes_and_references_in_sentences() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n"
        "1. Bãi bỏ các quy định sau:\na) Các Điều 43, 48 và Điều 49;\n"
        "2. Bãi bỏ phần chế độ đối với hạ sĩ quan quy định tại Điều 3, Điều 4.\n"
        "3. Bãi bỏ quy định Ban Mẫu là cơ quan thuộc Chính phủ tại Điều 1.\n"
        "5. Bãi bỏ nội dung sau tại điểm b khoản 9 Điều 34:\n“, trừ trường hợp mẫu”.\n"
        "6. Bãi bỏ nội dung tại khoản 12 Điều 11.\n"
        "4. Sửa đổi, bổ sung khoản 1 Điều 21 đã được sửa đổi tại khoản 3 Điều 1 Nghị định số 9/2032/NĐ-CP như sau:\n"
        "“1. Nội dung.”\n"
        "Điều 2. Hiệu lực thi hành\n"
        "Nghị định này có hiệu lực từ ngày 01 tháng 01 năm 2034; hủy bỏ hiệu lực giấy chứng nhận theo quy định tại "
        "khoản 1 Điều 51 của Luật Mẫu thử.\n")
    assert [(tp.target.number or tp.target.title) for tp in parse_document(text).targets] == ["7/2031/NĐ-CP"]
    assert units(text) == [("43", None, None, "repealed"), ("48", None, None, "repealed"),
                           ("49", None, None, "repealed"), ("3", None, None, "amended"), ("4", None, None, "amended"),
                           ("1", None, None, "amended"), ("34", "9", "b", "amended"), ("11", "12", None, "repealed"),
                           ("21", "1", None, "amended")]


def test_instructions_without_a_unit_take_their_parent_s_and_quoted_lists_under_wording() -> None:
    text = (
        "THÔNG TƯ\nSỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA THÔNG TƯ SỐ 8/2031/TT-BXX\n"
        "Điều 1. Sửa đổi, bổ sung khoản 4 Điều 19\n"
        "Thay thế cụm từ “cục cũ” bằng cụm từ “cục mới”.\n"
        "Điều 2. Sửa đổi, bổ sung tên Điều và khoản 2 Điều 22 như sau:\n"
        "1. Sửa đổi, bổ sung tên Điều như sau:\n“Điều 22. Tên mới”\n"
        "Điều 3. Sửa đổi, bổ sung Điều 6 như sau:\n1. Bổ sung vào khoản 2 nội dung sau:\n“Nội dung.”\n"
        "Điều 4. Sửa đổi một số từ ngữ như sau:\n"
        "a) Thay cụm từ “A” bằng cụm từ “B” tại các Điều 5, 9 và Điều 11;\n"
        "b) Bỏ các cụm từ:\n“huyện đảo” tại Điều 76 ;\n"
        "c) Bổ sung “Điều 9a. Tên điều mới” như sau:\n“Điều 9a. Tên điều mới\nNội dung.”\n")
    assert units(text, "8/2031/TT-BXX") == [
        ("19", "4", None, "wording"), ("22", None, None, "wording"), ("6", "2", None, "amended"),
        ("5", None, None, "wording"), ("9", None, None, "wording"), ("11", None, None, "wording"),
        ("76", None, None, "wording"), ("9a", None, None, "added")]


def test_a_clause_named_by_a_nearer_parent_and_an_article_by_a_farther_one() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n"
        "1. Sửa đổi, bổ sung một số khoản của Điều 24 như sau:\n"
        "a) Sửa đổi, bổ sung một số điểm của khoản 7 như sau:\n"
        "- Sửa đổi, bổ sung điểm d như sau:\n“d) Nội dung;”\n"
        "- Bổ sung điểm đ vào sau điểm d như sau:\n“đ) Nội dung.”\n")
    assert units(text) == [("24", "7", "d", "amended"), ("24", "7", "đ", "added")]


def test_a_document_named_as_the_basis_is_not_the_target() -> None:
    text = (
        "THÔNG TƯ\nSỬA ĐỔI, BỔ SUNG MỘT SỐ QUY ĐỊNH VỀ THỦ TỤC THỬ NGHIỆM THEO NGHỊ QUYẾT 57/NQ-CP NGÀY 15/12/2030\n"
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 8/2031/TT-BXX\n1. Bãi bỏ Điều 4.\n"
        "Điều 2. Sửa đổi Điều 7 Quy chế xét tặng thử nghiệm\n“Điều 7. Hồ sơ”\n")
    targets = parse_document(text).targets
    assert [(tp.target.number, [(c.article_no, c.op) for c in tp.changes], tp.unparsed) for tp in targets] == [
        ("8/2031/TT-BXX", [("4", "repealed")], ()), (None, [], ("no_target_doc",))]


def test_a_law_named_without_its_number_takes_the_number_the_preamble_gives() -> None:
    text = (
        "Quốc hội ban hành Luật sửa đổi, bổ sung một số điều của Luật Thử nghiệm số 11/2030/QH16, Luật Mẫu chuẩn "
        "số 12/2030/QH16 và Luật Đo lường mẫu.\n"
        "Điều 1. Sửa đổi, bổ sung một số điều của Luật Thử nghiệm\n1. Bãi bỏ Điều 9.\n"
        "Điều 2. Sửa đổi, bổ sung một số điều của Luật Đo lường mẫu\n1. Bãi bỏ Điều 3.\n"
        "Điều 3. Sửa đổi, bổ sung một số điều của Quy chế mẫu ban hành kèm Thông tư số 8/2031/TT-BXX\n"
        "1. Bãi bỏ Điều 5.\n")
    assert [(tp.target.number, tp.target.title, units(text, tp.target.number or tp.target.title), tp.unparsed)
            for tp in parse_document(text).targets] == [
        ("11/2030/QH16", "Luật Thử nghiệm", [("9", None, None, "repealed")], ()),
        (None, "Luật Đo lường mẫu", [("3", None, None, "repealed")], ()),
        ("8/2031/TT-BXX", None, [("5", None, None, "repealed")], ())]
    assert [c.attached for tp in parse_document(text).targets for c in tp.changes] == [False, False, True]


def test_short_forms_partial_content_and_technical_regulations() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của các Nghị định về thử nghiệm\n"
        "Nay sửa đổi, bổ sung khoản 5 Điều 11 Nghị định số 54/CP ngày 21 tháng 7 năm 1998 và Điều 13 của Nghị định "
        "số 16/CP ngày 20 tháng 3 năm 1996 (dưới đây gọi tắt là Nghị định 54 và Nghị định 16) như sau:\n"
        "1. Bổ sung điểm d vào khoản 5 Điều 11 Nghị định 54 như sau:\n“d) Nội dung.”\n"
        "2. Bãi bỏ khoản 2 Điều 7 Nghị định 99.\n"
        "Điều 2. Bãi bỏ một số quy định của Nghị định số 7/2031/NĐ-CP như sau:\n"
        "Bãi bỏ nội dung về phí thử nghiệm quy định tại: điểm b khoản 2 Điều 2; khoản 3 Điều 2.\n"
        "Thay thế cụm từ “A” bằng cụm từ “B” tại điểm 5.1 Điều 5; điểm 7.1 Điều 7 QCVN 9:2031/BXX ban hành kèm theo "
        "Thông tư số 8/2031/TT-BXX.\n")
    result = parse_document(text)
    got = {(tp.target.number or tp.target.title): [(c.article_no, c.clause, c.point, c.op) for c in tp.changes]
           for tp in result.targets}
    assert got["54/CP"] == [("11", "5", "d", "added")]
    assert got["Nghị định 99"] == [("7", "2", None, "repealed")]
    assert got["7/2031/NĐ-CP"] == [("2", "2", "b", "amended"), ("2", "3", None, "amended")]
    assert "8/2031/TT-BXX" not in got or got["8/2031/TT-BXX"] == []


def test_annex_scopes_and_expiry_sentences_that_do_not_start_with_their_units() -> None:
    text = (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị quyết số 31/2031/NQ-BXX\n"
        "1. Thay cụm từ tại một số điều, khoản, mẫu của Phụ lục sau đây:\n"
        "a) Thay cụm từ “A” bằng cụm từ “B” tại khoản 2 Điều 8;\n"
        "2. Bãi bỏ khoản 3 Điều 9.\n"
        "Điều 2. Điều khoản thi hành\n"
        "Trường hợp cấp theo khoản 1 Điều 20 của Nghị định số 7/2031/NĐ-CP thì trong 15 ngày, kể từ ngày giấy phép "
        "hết hiệu lực, người được cấp phải nộp lại.\n"
        "Khoản 4 Điều 20 của Nghị định số 7/2031/NĐ-CP hết hiệu lực kể từ ngày Nghị quyết này có hiệu lực.\n")
    got = {(tp.target.number or ""): ([(c.article_no, c.clause, c.op) for c in tp.changes], tp.unparsed)
           for tp in parse_document(text).targets}
    # (the parent names the annex's forms beside articles and clauses: the sub-item's clause is the document's own, ADJ-1)
    assert got == {"31/2031/NQ-BXX": ([("8", "2", "wording"), ("9", "3", "repealed")], ()),
                   "7/2031/NĐ-CP": ([("20", "4", "repealed")], ())}
