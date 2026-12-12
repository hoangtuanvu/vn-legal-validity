"""Fixes of how the parser reads units: a change covers only what the reader read (D12), the main effect date
(D11), and the constructions the 24,010-text sweep of the fix turned up. Invented texts only (numbers, names and
wording are made up)."""

from __future__ import annotations

import dataclasses

import pytest

from vn_legal_validity.amendments import ParsedChange, ParseResult, parse_document

DECISION = ("ỦY BAN NHÂN DÂN TỈNH MẪU\nSố: 21/2039/QĐ-UBND\nTỉnh Mẫu, ngày 01 tháng 02 năm 2039\nQUYẾT ĐỊNH\n"
            "VỀ VIỆC SỬA ĐỔI MẪU\n")
DECREE = "CHÍNH PHỦ\nSố: 99/2039/NĐ-CP\nHà Nội, ngày 01 tháng 02 năm 2039\nNGHỊ ĐỊNH\nVỀ VIỆC THỬ NGHIỆM MẪU\n"
EFFECT = "Điều 2. Hiệu lực thi hành\nQuyết định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2039.\n"


def changes(text: str, number: str | None = None) -> list[tuple[str, str | None, str | None, str, bool]]:
    """(article, clause, point, op, narrowed) of one target's changes (all targets when ``number`` is None)."""
    return [(c.article_no, c.clause, c.point, c.op, c.narrowed)
            for tp in parse_document(text).targets if number is None or tp.target.number == number
            for c in tp.changes]


def target(text: str, number: str):
    return next((tp for tp in parse_document(text).targets if tp.target.number == number), None)


def amend(line: str, doc: str = "Thông tư số 12/2035/TT-BMA") -> str:
    """One instruction in an article that amends ``doc``."""
    return DECISION + f"Điều 1. Sửa đổi, bổ sung một số điều của {doc} như sau:\n1. {line}\n" + EFFECT


# --- the contract ------------------------------------------------------------------------------------------------
def test_the_new_fields_are_appended_with_defaults() -> None:
    change_fields = [f.name for f in dataclasses.fields(ParsedChange)]
    assert change_fields[-2:] == ["attached", "narrowed"]
    assert dataclasses.fields(ParsedChange)[-1].default is False
    result_fields = dataclasses.fields(ParseResult)
    assert result_fields[-1].name == "effective_from" and result_fields[-1].default is None


# --- D12: a repeal covers only units read in full ----------------------------------------------------------------
def test_a_repeal_of_content_at_a_unit_is_an_amendment_marked_narrowed() -> None:
    text = amend("Bãi bỏ nội dung về phí thẩm định tại khoản 2 Điều 5 và bãi bỏ khoản 3 Điều 6.")
    assert changes(text, "12/2035/TT-BMA") == [("5", "2", None, "amended", True), ("6", "3", None, "repealed", False)]


def test_one_line_item_markers_are_no_residue() -> None:
    text = DECISION + ("Điều 1. Bãi bỏ văn bản\nBãi bỏ: 1. Điều 5 Thông tư số 12/2035/TT-BMA. 2. Điều 7 Thông tư số "
                       "13/2035/TT-BMA.\n" + EFFECT)
    assert changes(text, "12/2035/TT-BMA") == [("5", None, None, "repealed", False)]
    assert changes(text, "13/2035/TT-BMA") == [("7", None, None, "repealed", False)]


def test_a_sub_point_list_ends_the_point_list_and_its_clause_is_amended() -> None:
    text = amend("Bãi bỏ các điểm a, b, e.3, e.4 khoản 2, khoản 7 Điều 26.")
    assert changes(text, "12/2035/TT-BMA") == [
        ("26", "2", "a", "repealed", False), ("26", "2", "b", "repealed", False), ("26", "2", None, "amended", True),
        ("26", "7", None, "repealed", False)]


def test_an_unread_decimal_clause_makes_its_article_amended() -> None:
    assert changes(amend("Bãi bỏ khoản 2.3 Điều 5."), "12/2035/TT-BMA") == [("5", None, None, "amended", True)]


def test_an_addition_of_content_to_a_unit_is_an_amendment() -> None:
    assert changes(amend("Bổ sung thêm đối tượng ưu tiên vào khoản 3 Điều 8 như sau:"), "12/2035/TT-BMA") == [
        ("8", "3", None, "amended", False)]


def test_a_new_point_the_reader_cannot_name_makes_its_clause_amended_and_leaves_the_place() -> None:
    text = amend("Bổ sung điểm ê, điểm g vào sau điểm e khoản 11 Điều 6 như sau:")
    assert changes(text, "12/2035/TT-BMA") == [("6", "11", "g", "added", False), ("6", "11", None, "amended", False)]


def test_a_part_repealed_in_a_list_intro_does_not_narrow_the_units_listed() -> None:
    text = DECISION + ("Điều 1. Bãi bỏ toàn bộ, một phần các Quyết định sau:\n1. Bãi bỏ một phần:\n"
                       "a) Khoản 6 Điều 2 Quyết định số 12/2035/QĐ-UBND ngày 07 tháng 7 năm 2035.\n" + EFFECT)
    assert changes(text, "12/2035/QĐ-UBND") == [("2", "6", None, "repealed", False)]


@pytest.mark.parametrize("intro", ["Bãi bỏ các chương, điều, khoản các Nghị định sau đây:",
                                   "Bãi bỏ các Chương, điều của các Nghị định sau đây:"])
def test_chapters_named_among_the_units_of_a_list_intro_are_glue(intro: str) -> None:
    text = DECREE + f"Điều 1. {intro}\n1. Khoản 1, 2 Điều 7 Nghị định số 13/2035/NĐ-CP ngày 05 tháng 10 năm 2035.\n" \
        + EFFECT
    assert changes(text, "13/2035/NĐ-CP") == [("7", "1", None, "repealed", False), ("7", "2", None, "repealed", False)]


# --- containers and ranges ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("line", [
    "Bãi bỏ Mục 3 Chương II - Tên mẫu gồm các Điều 32, 33 và 37 của Luật số 38/2035/QH15.",
    "Bãi bỏ Mục 4. Tên mẫu gồm các Điều: Điều 32, Điều 33, Điều 37 của Luật số 38/2035/QH15.",
])
def test_a_section_listed_with_its_articles_repeals_them_with_no_reason(line: str) -> None:
    tp = target(DECREE + f"Điều 1. {line}\n" + EFFECT, "38/2035/QH15")
    assert tp is not None and tp.unparsed == ()
    assert [(c.article_no, c.op, c.narrowed) for c in tp.changes] == [
        ("32", "repealed", False), ("33", "repealed", False), ("37", "repealed", False)]


@pytest.mark.parametrize("line", [
    "Bãi bỏ Chương IV “Tên chương mẫu” từ Điều 15 đến Điều 17 tại Nghị định số 32/2032/NĐ-CP.",
    "Nghị định này bãi bỏ Điều 15 đến Điều 17 Nghị định số 32/2032/NĐ-CP.",
])
def test_a_range_repeals_every_article_in_it(line: str) -> None:
    assert changes(DECREE + f"Điều 1. {line}\n" + EFFECT, "32/2032/NĐ-CP") == [
        ("15", None, None, "repealed", False), ("16", None, None, "repealed", False),
        ("17", None, None, "repealed", False)]


# --- titles of cited documents -----------------------------------------------------------------------------------
def test_units_a_cited_title_places_an_annex_in_are_no_change() -> None:
    text = DECISION + ("Điều 2. Quyết định này bãi bỏ Quyết định số 08/2036/QĐ-UBND ngày 06/01/2036 của UBND tỉnh về "
                       "việc sửa đổi, bổ sung một số nội dung quy định tại Phụ lục kèm theo khoản 1 Điều 2 Quyết định "
                       "số 44/2034/QĐ-UBND ngày 20/12/2034 của UBND tỉnh về việc ban hành bảng giá mẫu.\n")
    assert target(text, "44/2034/QĐ-UBND") is None
    assert target(text, "08/2036/QĐ-UBND").unparsed == ("whole_document",)


def test_units_after_a_title_whose_verb_has_its_own_object_are_this_text_s() -> None:
    text = DECREE + ("Điều 9. Hiệu lực thi hành\n1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2039.\n"
                     "2. Nghị định số 99/2036/NĐ-CP ngày 30 tháng 12 năm 2036 của Chính phủ quy định chi tiết một số "
                     "điều của Luật sửa đổi, bổ sung một số điều của Luật Mẫu (Nghị định số 99/2036/NĐ-CP) và Điều "
                     "104, Điều 105 Nghị định số 125/2037/NĐ-CP ngày 05 tháng 10 năm 2037 của Chính phủ hết hiệu lực "
                     "thi hành kể từ ngày Nghị định này có hiệu lực.\n")
    assert changes(text, "125/2037/NĐ-CP") == [("104", None, None, "repealed", False),
                                               ("105", None, None, "repealed", False)]


def test_a_cited_title_s_unit_list_goes_on_across_its_documents_but_never_to_a_later_one() -> None:
    title = DECREE + ("Điều 1. Bãi bỏ Nghị định số 49/2037/NĐ-CP ngày 24 tháng 4 năm 2037 của Chính phủ sửa đổi, bổ "
                      "sung Điều 15 của Nghị định số 25/2031/NĐ-CP ngày 06 tháng 4 năm 2031 của Chính phủ quy định chi "
                      "tiết Luật Mẫu và Điều 30 của Nghị định số 174/2033/NĐ-CP ngày 13 tháng 11 năm 2033 của Chính phủ "
                      "quy định xử phạt mẫu.\n" + EFFECT)
    assert target(title, "174/2033/NĐ-CP") is None and target(title, "25/2031/NĐ-CP") is None
    later = DECISION + ("Điều 1. Bãi bỏ Nghị quyết số 38/2031/NQ-HĐND ngày 05 tháng 12 năm 2031 của Hội đồng nhân dân "
                        "tỉnh về chính sách mẫu; Nghị quyết số 31/2033/NQ-HĐND ngày 11 tháng 12 năm 2033 của Hội đồng "
                        "nhân dân tỉnh về sửa đổi khoản 1 Điều 1 Nghị quyết số 38/2031/NQ-HĐND ngày 05 tháng 12 năm "
                        "2031 của Hội đồng nhân dân tỉnh và khoản 2 Điều 1 Nghị quyết số 25/2035/NQ-HĐND ngày 10 tháng "
                        "12 năm 2035 của Hội đồng nhân dân tỉnh về chủ trương mẫu.\n" + EFFECT)
    assert changes(later, "25/2035/NQ-HĐND") == [("1", "2", None, "repealed", False)]


@pytest.mark.parametrize("line", [
    "Nay sửa đổi điều 2 của quyết định số 787/2033/QĐ-UBND ngày 20-5-2033 của Ủy ban nhân dân thành phố và huỷ bỏ điểm "
    "b thuộc điều 4 của quyết định số 4070/2034/QĐ-UBND ngày 30-11-2034 của Ủy ban nhân dân thành phố.",
    "Bãi bỏ một phần đối với Quyết định số 4070/2034/QĐ-UBND ngày 30-11-2034 của Ủy ban nhân dân quận Mẫu, cụ thể bãi "
    "bỏ điểm b Điều 4 của Quyết định số 4070/2034/QĐ-UBND.",
])
def test_a_verb_joined_after_a_cited_issuer_is_this_text_s(line: str) -> None:
    text = DECISION + f"Điều 1. Sửa đổi, bãi bỏ một số nội dung\n{line}\n" + EFFECT
    assert ("4", None, "b", "repealed", False) in changes(text, "4070/2034/QĐ-UBND")


def test_units_a_cited_title_refers_to_are_no_change() -> None:
    text = DECISION + ("Điều 1. Thông tư số 25/2036/TT-BMA ngày 26 tháng 7 năm 2036 của Bộ trưởng Bộ Mẫu về việc hướng "
                       "dẫn xác định đối tượng theo quy định tại Khoản 4, Điều 1 Luật sửa đổi, bổ sung một số điều của "
                       "Luật Mẫu hết hiệu lực.\n" + EFFECT)
    tp = target(text, "25/2036/TT-BMA")
    assert tp is not None and tp.changes == ()


def test_units_after_the_verb_s_sentence_ended_are_references() -> None:
    text = amend("Bãi bỏ Điều 3, Điều 11. Mức hỗ trợ cho các nội dung: mẫu, thực hiện theo quy định tại các Điều 82, "
                 "Điều 83 Thông tư số 55/2033/TT-BTC.")
    assert target(text, "55/2033/TT-BTC") is None
    assert changes(text, "12/2035/TT-BMA") == [("3", None, None, "repealed", False),
                                               ("11", None, None, "repealed", False)]


# --- lines and items ---------------------------------------------------------------------------------------------
def test_a_wrapped_point_list_is_joined_to_its_clause() -> None:
    text = DECISION + ("Điều 1. Bãi bỏ các nội dung quy định tại Khoản 9 và các điểm a, b, e\n"
                       "Khoản 10 Điều 4; điểm c Khoản 5 Điều 6 của Quyết định số 60/2037/QĐ-UBND.\n" + EFFECT)
    assert changes(text, "60/2037/QĐ-UBND") == [
        ("4", "9", None, "repealed", False), ("4", "10", "a", "repealed", False), ("4", "10", "b", "repealed", False),
        ("4", "10", "e", "repealed", False), ("6", "5", "c", "repealed", False)]


def test_an_old_style_first_item_makes_an_unknown_heading_an_amending_one() -> None:
    text = DECREE + ("Điều 1.- Ngay sửa đổi, bổ sung một số điều của Quy chế mẫu ban hành kèm theo Nghị định số "
                     "87/2031/NĐ-CP ngày 12 tháng 12 năm 2031 của Chính phủ như sau:\n"
                     "1- Điều 23 được sửa đổi như sau:\n“Điều 23. Nội dung mẫu mới.”\n"
                     "2- Đoạn đầu của Điều 22 được sửa lại như sau:\n“Nội dung mẫu.”\n" + EFFECT)
    assert [c[:4] for c in changes(text, "87/2031/NĐ-CP")] == [("23", None, None, "amended"),
                                                              ("22", None, None, "amended")]


def test_the_children_of_an_item_the_reader_does_not_read_stay_with_its_document() -> None:
    text = DECREE + ("Điều 1. Sửa đổi, bổ sung một số văn bản như sau:\n"
                     "1. Bãi bỏ một số cụm từ, khoản tại Thông tư số 19/2035/TT-BMA như sau:\n"
                     "a) Bãi bỏ điểm c khoản 3 Điều 8.\n"
                     "2. Thay th ế, bãi bỏ một số cụm từ, khoản tại Thông tư số 24/2036/TT-BMA như sau:\n"
                     "a) Bãi bỏ khoản 1 Điều 5.\n" + EFFECT)
    assert changes(text, "19/2035/TT-BMA") == [("8", "3", "c", "repealed", False)]
    assert ("5", "1", None, "repealed", False) not in changes(text, "19/2035/TT-BMA")


# --- D11: the main effect date ------------------------------------------------------------------------------------
def test_the_main_effect_date_is_the_text_s_own() -> None:
    assert parse_document(amend("Bãi bỏ khoản 3 Điều 6.")).effective_from == "2039-07-01"


def test_no_effect_date_without_a_self_effect_sentence() -> None:
    text = DECISION + "Điều 1. Bãi bỏ khoản 3 Điều 6 Thông tư số 12/2035/TT-BMA.\n"
    assert parse_document(text).effective_from is None
