"""The amendment parser's fixes of normalization, document references, titles, targets, regulations issued
with a document (D1's ``attached``), headings and the article split (how targets are read), with the cases next to them: what each
fix reads, and what it must leave alone. Invented numbers, names and wording only (no real document text)."""

from __future__ import annotations

import unicodedata

import pytest

from vn_legal_validity.amendments import ParseResult, logical_lines, parse_document

DECREE = "CHÍNH PHỦ\nSố: 99/2033/NĐ-CP\nHà Nội, ngày 01 tháng 02 năm 2033\nNGHỊ ĐỊNH\nVỀ VIỆC THỬ NGHIỆM MẪU\n"
AMEND = DECREE + "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 15/2031/NĐ-CP\n"

Change = tuple[str, str | None, str | None, str, bool]


def changes(text: str, number: str | None = None) -> list[Change]:
    """(article, clause, point, op, attached) of one target's changes (all targets when ``number`` is None)."""
    return [(c.article_no, c.clause, c.point, c.op, c.attached)
            for tp in parse_document(text).targets if number is None or tp.target.number == number
            for c in tp.changes]


def parse(text: str) -> ParseResult:
    return parse_document(text)


# --- FZ-6: whitespace and invisible characters never change the parse ---------------------------------------------
CLEAN = AMEND + "1. Bãi bỏ khoản 2 Điều 8.\n2. Bãi bỏ Kho ả n 1, Điều 9.\n3. Sửa đổi điểm a khoản 3 Điều 10.\n"


@pytest.mark.parametrize("space", ["\u00a0", "\u1680", "\u2000", "\u2004", "\u2005", "\u2006", "\u2007", "\u2008",
                                   "\u200a", "\u202f", "\u205f", "\u3000", "\t", "\v", "\f"])
def test_every_unicode_space_reads_as_a_space(space: str) -> None:
    assert parse(CLEAN.replace(" ", space)) == parse(CLEAN)


@pytest.mark.parametrize("mark", ["\u00ad", "\u034f", "\u200b", "\u200c", "\u200d", "\u200e", "\u200f", "\u202a",
                                  "\u202c", "\u2060", "\u2066", "\u2069", "\u206a", "\ufeff"])
def test_an_invisible_character_inside_a_decomposed_letter_never_hides_its_word(mark: str) -> None:
    nfd = unicodedata.normalize("NFD", CLEAN)
    # after the base letter of "ả" (a + U+0309) in "khoản", "Điều" and "Bãi": the letter must still compose
    mutated = nfd.replace("a\u0309", "a" + mark + "\u0309").replace("e\u0302\u0300", "e" + mark + "\u0302\u0300")
    assert mutated != nfd
    assert parse(mutated) == parse(CLEAN)


def test_the_unicode_line_and_paragraph_separators_end_a_line() -> None:
    assert parse(CLEAN.replace("\n", "\u2028")) == parse(CLEAN)
    assert parse(CLEAN.replace("\n", "\u2029")) == parse(CLEAN)


def test_invisible_marks_inside_a_misspelt_verb_are_removed_before_it_is_read() -> None:
    # "Sủa\u00ad đổi" with a soft hyphen: the typo repair sees "Sủa đổi" once the mark is gone
    text = AMEND + "1. S\u00adủa đổi khoản 2 Điều 8 như sau:\n“2. Nội dung mẫu.”\n"
    assert changes(text, "15/2031/NĐ-CP") == [("8", "2", None, "amended", False)]


def test_normalization_leaves_ordinary_text_and_its_lines_alone() -> None:
    assert logical_lines(CLEAN)[-3:] == ["1. Bãi bỏ khoản 2 Điều 8.", "2. Bãi bỏ Khoản 1, Điều 9.",
                                         "3. Sửa đổi điểm a khoản 3 Điều 10."]
    assert changes(CLEAN, "15/2031/NĐ-CP") == [("8", "2", None, "repealed", False), ("9", "1", None, "repealed", False),
                                               ("10", "3", "a", "amended", False)]


# --- RP-7: items glued after closing quotes are split in linear work -------------------------------------------------
def _masked_chars(text: str, monkeypatch: pytest.MonkeyPatch) -> int:
    from vn_legal_validity import amendments as A
    seen = [0]
    real = A._mask_quotes

    def counting(t: str) -> str:
        seen[0] += len(t)
        return real(t)

    monkeypatch.setattr(A, "_mask_quotes", counting)
    A.parse_document(text)
    monkeypatch.setattr(A, "_mask_quotes", real)
    return seen[0]


@pytest.mark.parametrize("n", [500, 2000])
def test_many_items_glued_after_quotes_cost_work_in_proportion_to_the_text(n: int, monkeypatch) -> None:
    text = AMEND + "1. Sửa đổi khoản 1 Điều 3 như sau: “a” " + "” 2. Bãi bỏ Điều 6. “x" * n + "\n"
    assert _masked_chars(text, monkeypatch) <= 50 * len(text)


def test_glued_items_are_still_split_into_their_own_instructions() -> None:
    text = AMEND + ("1. Sửa đổi khoản 1 Điều 3 như sau: “1. Nội dung mẫu.” 2. Bãi bỏ Điều 6. 3. Sửa đổi khoản 2 Điều 7 "
                    "như sau: “2. Nội dung khác.” 4. Bãi bỏ khoản 4 Điều 9.\n")
    assert changes(text, "15/2031/NĐ-CP") == [("3", "1", None, "amended", False), ("6", None, None, "repealed", False),
                                               ("7", "2", None, "amended", False), ("9", "4", None, "repealed", False)]


def test_a_glued_item_inside_an_open_quote_stays_new_text() -> None:
    # the outer quote opened at "như sau: “" is still open at "” 2." (only the inner one closed): the depth is carried
    # from the start of the line, so the marker inside the new text is not an item
    text = AMEND + "1. Sửa đổi khoản 1 Điều 3 như sau: “1. Nội dung “mẫu” 2. Bãi bỏ Điều 6.”\n"
    assert changes(text, "15/2031/NĐ-CP") == [("3", "1", None, "amended", False)]


# --- AO-1 (parser side): a heading hard-wrapped inside a name, before "… ban hành kèm theo … số …" ---------------------
PROV = "ỦY BAN NHÂN DÂN TỈNH MẪU\nSố: {n}\nTỉnh Mẫu, ngày {d}\nQUYẾT ĐỊNH\n{t}\nQUYẾT ĐỊNH:\n"
WRAPPED = PROV.format(n="31/2035/QĐ-UBND", d="02 tháng 5 năm 2035", t="SỬA ĐỔI QUY ĐỊNH MẪU") + (
    "Điều 1. Sửa đổi khoản 2 Điều 6 Quy định quản lý mẫu trên địa bàn tỉnh Thừa\n"
    "Thiên Mẫu ban hành kèm theo Quyết định số 07/2032/QĐ-UBND ngày 11/3/2032 của Ủy ban nhân dân tỉnh như sau:\n"
    "“2. Nội dung mẫu đã sửa.”\n"
    "Điều 2. Quyết định này có hiệu lực thi hành kể từ ngày 15 tháng 5 năm 2035.\n")


@pytest.mark.parametrize("cut", ["tỉnh Thừa\nThiên Mẫu", "tỉnh\nThừa Thiên Mẫu", "tỉnh Thừa Thiên\nMẫu"])
def test_a_heading_cut_inside_a_name_before_the_issuing_formula_keeps_its_target(cut: str) -> None:
    text = WRAPPED.replace("tỉnh Thừa\nThiên Mẫu", cut)
    assert changes(text, "07/2032/QĐ-UBND") == [("6", "2", None, "amended", True)]
    assert [tp.target.number for tp in parse(text).targets] == ["07/2032/QĐ-UBND"]


def test_a_finished_heading_and_a_new_paragraph_stay_apart() -> None:
    # the heading ends with ":", so a capitalized line after it starts a paragraph whatever follows
    text = PROV.format(n="31/2035/QĐ-UBND", d="02 tháng 5 năm 2035", t="BAN HÀNH QUY CHẾ") + (
        "Điều 1. Ban hành kèm theo Quyết định này các văn bản sau:\n"
        "Quy chế Mẫu ban hành kèm theo Quyết định số 07/2032/QĐ-UBND được giữ nguyên.\n")
    lines = logical_lines(text)
    assert "Điều 1. Ban hành kèm theo Quyết định này các văn bản sau:" in lines


def test_a_heading_followed_by_a_line_that_is_no_name_stays_apart() -> None:
    # the next line starts with a capitalized word but goes on with words, not with the issuing formula
    text = PROV.format(n="31/2035/QĐ-UBND", d="02 tháng 5 năm 2035", t="SỬA ĐỔI QUY ĐỊNH MẪU") + (
        "Điều 1. Sửa đổi Quy định mẫu\nQuy định mẫu được sửa đổi như sau.\n")
    assert "Điều 1. Sửa đổi Quy định mẫu" in logical_lines(text)


# --- D1's attached flag: names with ";" or quotes, annexes listed with the units, decisions named as issuing ---------
DECISION = PROV.format(n="40/2035/QĐ-UBND", d="03 tháng 6 năm 2035", t="SỬA ĐỔI QUY ĐỊNH MẪU")
EFFECT = "Điều 9. Quyết định này có hiệu lực thi hành kể từ ngày 15 tháng 6 năm 2035.\n"


def one(body: str, number: str = "13/2031/QĐ-UBND") -> list[Change]:
    return changes(DECISION + body + EFFECT, number)


def test_a_semicolon_inside_the_regulation_s_name_keeps_its_units_attached() -> None:
    body = ("Điều 1. Bãi bỏ Điều 2 và Điều 8 Quy định hỗ trợ mẫu; hệ sinh thái mẫu ban hành kèm theo Quyết định số "
            "13/2031/QĐ-UBND ngày 09 tháng 4 năm 2031.\n")
    assert one(body) == [("2", None, None, "repealed", True), ("8", None, None, "repealed", True)]


@pytest.mark.parametrize("item", ["bãi bỏ Phụ lục 2", "thay thế Quy chế khác", "đồng thời bổ sung mẫu số 3",
                                  "Quyết định số 12/2030/QĐ-UBND"])
def test_a_semicolon_that_starts_another_item_still_ends_the_name(item: str) -> None:
    # under a heading that names the decision alone, the unit is attached only if its own words bind it to a regulation
    body = ("Điều 1. Sửa đổi, bổ sung một số điều của Quyết định số 13/2031/QĐ-UBND như sau:\n"
            f"1. Bãi bỏ Điều 3 Quy định mẫu A; {item} ban hành kèm theo Quyết định số 13/2031/QĐ-UBND.\n")
    assert ("3", None, None, "repealed", True) not in one(body) + one(body, "12/2030/QĐ-UBND")
    assert ("3", None, None, "repealed", False) in one(body)


@pytest.mark.parametrize("owner", ["của “Quy chế mẫu về hoạt động thử nghiệm”", "“Quy chế mẫu về hoạt động thử nghiệm”",
                                   "của “Quy chế mẫu về hoạt động thử nghiệm” đã được"])
def test_a_regulation_named_in_quotes_keeps_its_units_attached(owner: str) -> None:
    body = f"Điều 1. Bãi bỏ khoản 2 Điều 4 {owner} ban hành kèm theo Quyết định số 13/2031/QĐ-UBND.\n"
    assert one(body) == [("4", "2", None, "repealed", True)]


def test_a_long_quoted_name_in_an_amending_heading_marks_its_instructions_attached() -> None:
    name = "Quy chế mẫu về " + " ".join(["hoạt động thử nghiệm"] * 20)
    body = (f"Điều 1. Sửa đổi, bổ sung một số điều của “{name}” ban hành kèm theo Quyết định số 13/2031/QĐ-UBND như "
            "sau:\n1. Bãi bỏ Điều 3.\n2. Sửa đổi khoản 1 Điều 7 như sau:\n“1. Nội dung mẫu.”\n")
    assert one(body) == [("3", None, None, "repealed", True), ("7", "1", None, "amended", True)]


def test_quoted_words_that_name_no_regulation_attach_nothing() -> None:
    body = ("Điều 1. Thay thế cụm từ “cơ quan mẫu” bằng cụm từ “sở mẫu” tại khoản 2 Điều 4 Quyết định số 13/2031/QĐ-UBND.\n")
    assert one(body) == [("4", "2", None, "wording", False)]


@pytest.mark.parametrize(("units", "expected"), [
    ("Điều 4, Điều 5, Phụ lục 1 và Phụ lục 2 của Quy chế mẫu ban hành kèm theo",
     [("4", None, None, "repealed", True), ("5", None, None, "repealed", True)]),
    ("Điều 4, khoản 2 Điều 5 Quy định mẫu và Phụ lục I ban hành kèm theo",
     [("4", None, None, "repealed", True), ("5", "2", None, "repealed", True)]),
    ("Điều 4, Phụ lục I của", [("4", None, None, "repealed", False)]),
    ("Điều 4 và Phụ lục số 02 của", [("4", None, None, "repealed", False)]),
    ("Điều 4, Điều 5 và Chương III của", [("4", None, None, "repealed", False), ("5", None, None, "repealed", False)]),
])
def test_annexes_or_chapters_listed_with_the_units_leave_them_their_document(units: str, expected: list) -> None:
    # the text names another decision first, so a unit that loses its own document would go to that one
    body = ("Điều 1. Bãi bỏ Quyết định số 12/2030/QĐ-UBND ngày 05 tháng 3 năm 2030.\n"
            f"Điều 2. Bãi bỏ {units} Quyết định số 13/2031/QĐ-UBND ngày 09 tháng 4 năm 2031.\n")
    assert one(body) == expected
    assert one(body, "12/2030/QĐ-UBND") == []


def test_an_annex_right_after_a_unit_still_owns_it() -> None:
    body = "Điều 1. Bãi bỏ Điều 6 Phụ lục I ban hành kèm theo Quyết định số 13/2031/QĐ-UBND.\n"
    assert one(body) == []


@pytest.mark.parametrize("named", [
    "Quyết định số 13/2031/QĐ-UBND ngày 09 tháng 4 năm 2031 của Ủy ban nhân dân tỉnh ban hành Quy chế mẫu",
    "Quyết định số 13/2031/QĐ-UBND của Ủy ban nhân dân tỉnh Mẫu ngày 09/4/2031 về việc ban hành Quy định mẫu",
    "Quyết định số 13/2031/QĐ-UBND v/v ban hành quy định quản lý mẫu",
    "QUYẾT ĐỊNH SỐ 13/2031/QĐ-UBND NGÀY 09 THÁNG 4 NĂM 2031 CỦA ỦY BAN NHÂN DÂN TỈNH BAN HÀNH QUY ĐỊNH MẪU",
])
def test_units_of_a_decision_named_as_issuing_a_regulation_are_attached(named: str) -> None:
    body = f"Điều 1. Bãi bỏ điểm a khoản 3 Điều 2 {named}.\n"
    assert one(body) == [("2", "3", "a", "repealed", True)]


@pytest.mark.parametrize("named", [
    "Quyết định số 13/2031/QĐ-UBND ngày 09 tháng 4 năm 2031 của Ủy ban nhân dân tỉnh về giá dịch vụ mẫu",
    "Quyết định số 13/2031/QĐ-UBND ngày 09 tháng 4 năm 2031 của Ủy ban nhân dân tỉnh ban hành Bảng giá mẫu",
    "Quyết định số 13/2031/QĐ-UBND ngày 09 tháng 4 năm 2031 của Ủy ban nhân dân tỉnh",
])
def test_units_of_a_decision_that_issues_no_regulation_stay_its_own(named: str) -> None:
    body = f"Điều 1. Bãi bỏ điểm a khoản 3 Điều 2 {named}.\n"
    assert one(body) == [("2", "3", "a", "repealed", False)]


def test_an_amending_heading_or_title_that_names_the_issuing_decision_marks_its_instructions_attached() -> None:
    heading = ("Điều 1. Sửa đổi, bổ sung một số điều của Quyết định số 13/2031/QĐ-UBND ngày 09/4/2031 của Ủy ban nhân "
               "dân tỉnh ban hành Quy định mẫu như sau:\n1. Bãi bỏ khoản 3 Điều 4.\n")
    assert one(heading) == [("4", "3", None, "repealed", True)]
    titled = PROV.format(n="40/2035/QĐ-UBND", d="03 tháng 6 năm 2035",
                         t="SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA QUYẾT ĐỊNH SỐ 13/2031/QĐ-UBND NGÀY 09/4/2031 CỦA ỦY BAN NHÂN "
                           "DÂN TỈNH BAN HÀNH QUY CHẾ MẪU") + "Điều 1. Bãi bỏ khoản 3 Điều 4.\n" + EFFECT
    assert changes(titled, "13/2031/QĐ-UBND") == [("4", "3", None, "repealed", True)]


@pytest.mark.parametrize("forms", ["Mẫu số 15, Mẫu số 16 Phụ lục", "Mẫu số 01 của Phụ lục", "mục 3, mục 6 Phụ lục IV",
                                   "Mục V Phụ lục"])
def test_an_annex_after_a_list_of_its_forms_or_sections_does_not_take_the_units_before_them(forms: str) -> None:
    # "Bãi bỏ Điều 16; khoản 4 Điều 23; Mẫu số 15, Mẫu số 16 Phụ lục …": the annex owns its forms, the articles stay
    body = (f"Điều 1. Bãi bỏ Điều 16; khoản 4 Điều 23; {forms} ban hành kèm theo Nghị định số 79/2031/NĐ-CP.\n")
    assert changes(DECISION + body + EFFECT, "79/2031/NĐ-CP") == [("16", None, None, "repealed", False),
                                                                ("23", "4", None, "repealed", False)]


# --- FZ-4: the verbs and units of a cited document's title are no change -------------------------------------------
@pytest.mark.parametrize("title", [
    "của Hội đồng nhân dân tỉnh về sửa đổi, bổ sung, bãi bỏ một số nội dung tại Điều 1",
    "của Ủy ban nhân dân tỉnh Mẫu về việc bãi bỏ khoản 5 Điều 7 của",
    "cửa Hội đồng nhân dân tỉnh về sửa đổi, bổ sung, bãi bỏ một số nội dung tại Phụ lục số 01 ban hành kèm theo Điều 1",
    "v/v thay thế, bãi bỏ một số quy định tại Điều 2, Điều 3",
])
def test_a_cited_title_s_verbs_and_units_change_nothing(title: str) -> None:
    body = (f"Điều 1. Sửa đổi khoản 2 Điều 4 Nghị quyết số 34/2032/NQ-HĐND ngày 13/7/2032 {title} Nghị quyết số "
            "135/2030/NQ-HĐND ngày 31/7/2030 như sau:\n“2. Nội dung mẫu.”\n")
    assert one(body, "34/2032/NQ-HĐND") == [("4", "2", None, "amended", False)]
    assert one(body, "135/2030/NQ-HĐND") == []


def test_a_title_of_a_decision_issued_by_a_people_s_committee_is_read_as_a_title() -> None:
    # "của Ủy ban nhân dân tỉnh … về việc sửa đổi khoản 5 Điều 7 …": "ban" of "Ủy ban" no longer ends the issuer
    body = ("Điều 1. Sửa đổi, bổ sung Điều 1 Quyết định số 21/2030/QĐ-UBND ngày 29 tháng 7 năm 2030 của Ủy ban nhân dân "
            "tỉnh Mẫu về việc sửa đổi khoản 5 Điều 7 của Quy định mẫu ban hành kèm theo Quyết định số 15/2025/QĐ-UBND "
            "ngày 02/10/2025 của Ủy ban nhân dân tỉnh Mẫu, cụ thể như sau:\n“Điều 1. Nội dung mẫu.”\n")
    assert one(body, "21/2030/QĐ-UBND") == [("1", None, None, "amended", False)]
    assert one(body, "15/2025/QĐ-UBND") == []


def test_a_title_whose_regulation_name_holds_a_semicolon_is_still_one_title() -> None:
    body = ("Điều 2. Quyết định này thay thế Quyết định số 24/2031/QĐ-UBND ngày 02 tháng 11 năm 2031 của Ủy ban nhân dân "
            "tỉnh sửa đổi, bổ sung Điều 3 Quy định tiêu chí mẫu trên biển; đóng mới tàu mẫu trong nội địa ban hành kèm "
            "theo Quyết định số 18/2029/QĐ-UBND.\n")
    assert one(body, "18/2029/QĐ-UBND") == []
    assert one(body, "24/2031/QĐ-UBND") == []


def test_an_instruction_s_own_verb_after_a_document_is_still_read() -> None:
    body = "Điều 1. Điều 5 Quyết định số 13/2031/QĐ-UBND ngày 09/4/2031 của Ủy ban nhân dân tỉnh được sửa đổi như sau:\n"
    assert one(body) == [("5", None, None, "amended", False)]
    listed = ("Điều 1. Bãi bỏ Điều 5 Quyết định số 12/2030/QĐ-UBND về giá dịch vụ mẫu; Điều 7 Quyết định số "
              "13/2031/QĐ-UBND.\n")
    assert one(listed) == [("7", None, None, "repealed", False)]
    assert one(listed, "12/2030/QĐ-UBND") == [("5", None, None, "repealed", False)]


ISSUING_HEADING = ("Điều 1. Sửa đổi một số điều của Quyết định số 13/2031/QĐ-UBND ngày 09/4/2031 của Ủy ban nhân dân tỉnh "
                   "ban hành Quy định mẫu như sau:\n")


@pytest.mark.parametrize("own", ["1. Sửa đổi Điều 3 Quyết định, như sau:\n“Điều 3. Chánh Văn phòng mẫu chịu trách nhiệm.”\n",
                                 "1. Sửa đổi Điều 3 của Quyết định như sau:\n“Điều 3. Chánh Văn phòng mẫu.”\n"])
def test_the_decision_s_own_article_under_an_issuing_heading_is_its_own(own: str) -> None:
    body = ISSUING_HEADING + own + "2. Sửa đổi khoản 1 Điều 4 của Quy định ban hành kèm theo Quyết định như sau:\n“1. Mẫu.”\n"
    assert one(body) == [("3", None, None, "amended", False), ("4", "1", None, "amended", True)]


def test_a_decision_that_issues_a_regime_holds_its_articles_itself() -> None:
    body = ("Điều 1. Sửa đổi khoản 5 Điều 1 của Quyết định số 13/2031/QĐ-UBND ngày 09/4/2031 của Ủy ban nhân dân tỉnh về "
            "ban hành chế độ tiền thưởng mẫu như sau:\n“5. Nội dung mẫu.”\n")
    assert one(body) == [("1", "5", None, "amended", False)]


def test_a_replaced_decision_s_long_title_is_masked_whole() -> None:
    # the title "về việc sửa đổi … và Điều 5 Quy định …" runs past 300 characters before the document it names
    name = "Quy định chức năng, nhiệm vụ, quyền hạn và cơ cấu tổ chức của Sở Mẫu tỉnh Mẫu"
    body = (f"Điều 2. Quyết định này thay thế Quyết định số 04/2031/QĐ-UBND ngày 22/01/2031 của Ủy ban nhân dân tỉnh Mẫu về "
            f"việc sửa đổi bổ sung Khoản 2, Điều 5 {name} và Điều 5 {name} trong lĩnh vực thử nghiệm mẫu ban hành kèm theo "
            "Quyết định số 04/2028/QĐ-UBND ngày 02/02/2028 của Ủy ban nhân dân tỉnh Mẫu.\n")
    assert one(body, "04/2028/QĐ-UBND") == [] and one(body, "04/2031/QĐ-UBND") == []


# --- FZ-9: numbers written in lower case or split by spaces are read; one that can't be read takes its units along ----
@pytest.mark.parametrize("written", ["13/2031/qđ-ubnd", "13/2031/Q Đ -UBND", "13/2031/ Q Đ- U BND", "13/2031/Q Đ - U BND"])
def test_a_number_in_lower_case_or_split_by_spaces_is_read_whole(written: str) -> None:
    body = f"Điều 1. Bãi bỏ khoản 2 Điều 7 Quyết định số {written} ngày 09/4/2031 của Ủy ban nhân dân tỉnh.\n"
    assert one(body) == [("7", "2", None, "repealed", False)]


def test_units_of_a_number_that_can_t_be_read_go_to_no_other_document() -> None:
    # "13/2031/T T" can't be read as a number: its units are no change of the decision named before it
    body = ("Điều 1. Bãi bỏ Quyết định số 12/2030/QĐ-UBND ngày 05/3/2030 của Ủy ban nhân dân tỉnh và khoản 9 Điều 1 "
            "Quyết định số 13/2031/T T ngày 09/4/2031 của Ủy ban nhân dân tỉnh.\n")
    assert one(body, "12/2030/QĐ-UBND") == [] and one(body) == []


def test_a_word_after_the_year_is_no_code() -> None:
    body = "Điều 1. Bãi bỏ khoản 2 Điều 7 Quyết định số 13/2031/ ngày 09/4/2031 của Ủy ban nhân dân tỉnh.\n"
    assert all(tp.target.number is None or "NGÀY" not in tp.target.number
               for tp in parse(DECISION + body + EFFECT).targets)


# --- FZ-5, FZ-7: the acting text's own headings, glued, without their period, or behind a quote left open -------------
CIRCULAR = "BỘ MẪU\nSố: 9/2034/TT-BMA\nHà Nội, ngày 01 tháng 02 năm 2034\nTHÔNG TƯ\n"


def test_a_heading_glued_behind_a_wrapped_short_number_starts_its_article() -> None:
    text = CIRCULAR + ("SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA THÔNG TƯ LIÊN TỊCH SỐ 47/2031/TTLT-BMA-BMB\n"
                       "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư liên tịch số 47/2031/TTLT-BMA-BMB\n"
                       "1. Sửa đổi khoản 1 Điều 5 như sau:\n“1. Nội dung mẫu.”\n"
                       "Điều 2. Bãi bỏ khoản 2 Điều 3 Thông tư liên tịch\n47 . Điều 3. Hiệu lực thi hành\n"
                       "Thông tư này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n")
    assert changes(text, "47/2031/TTLT-BMA-BMB") == [("5", "1", None, "amended", False),
                                                      ("3", "2", None, "repealed", False)]


def test_a_list_that_goes_on_with_a_unit_after_va_keeps_it() -> None:
    # after "và" only a closing title makes "Điều 2." a heading: "… Điều 1 và Điều 2. Quyết định này …" is the list's
    text = CIRCULAR + ("Điều 1. Bãi bỏ Điều 1 và\nĐiều 2. Quyết định số 12/2030/QĐ-BMA không còn được áp dụng.\n"
                       "Điều 2. Hiệu lực thi hành\nThông tư này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n")
    assert [c.article_no for tp in parse(text).targets for c in tp.changes] != []
    assert logical_lines(text)[2].startswith("Điều 1. Bãi bỏ Điều 1 và Điều 2.")


@pytest.mark.parametrize("line", ["Điều 2 Quyết định số 12/2030/QĐ-BMA được sửa đổi như sau:",
                                  "Điều 2 Mẫu số 01 được thay thế như sau:"])
def test_a_unit_at_the_start_of_a_line_is_no_heading_without_a_heading_title(line: str) -> None:
    text = CIRCULAR + ("Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 09/2031/TT-BMA\n1. Bãi bỏ Điều 11.\n"
                       f"{line}\n“Nội dung mẫu.”\nĐiều 2. Hiệu lực thi hành\nThông tư này có hiệu lực từ ngày 01/9/2034.\n")
    from vn_legal_validity.amendments import _split_articles
    assert [n for n, *_rest in _split_articles(logical_lines(text))[1]] == ["1", "2"]


def test_a_quote_left_open_in_new_text_still_swallows_a_heading_of_the_new_text() -> None:
    # in an amending article, "Điều 6. Thông báo" after an open quote may be the new text's own: it stays there
    text = CIRCULAR + ("Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 09/2031/TT-BMA như sau:\n"
                       "1. Sửa đổi Điều 5 như sau:\n“Điều 5. Nội dung mẫu\nĐiều 6. Thông báo\nNội dung khác.\n"
                       "Điều 2. Hiệu lực thi hành\nThông tư này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n")
    from vn_legal_validity.amendments import _split_articles
    assert [n for n, *_rest in _split_articles(logical_lines(text))[1]] == ["1", "2"]
    assert changes(text, "09/2031/TT-BMA") == [("5", None, None, "amended", False)]


def test_a_quote_left_open_in_an_ordinary_article_ends_at_the_next_heading() -> None:
    text = CIRCULAR + ("Điều 1. Phạm vi điều chỉnh\nThông tư này quy định “mẫu thử.\n"
                       "Điều 2. Sửa đổi, bổ sung một số điều của Thông tư số 09/2031/TT-BMA\n1. Bãi bỏ chương IV.\n"
                       "2. Bãi bỏ khoản 2 Điều 8.\nĐiều 3. Hiệu lực thi hành\nThông tư này có hiệu lực từ ngày 01/9/2034.\n")
    tp = next(tp for tp in parse(text).targets if tp.target.number == "09/2031/TT-BMA")
    assert [(c.article_no, c.clause, c.op, c.acting_article_no) for c in tp.changes] == [("8", "2", "repealed", "2")]
    assert tp.unparsed == ("chapter",)


@pytest.mark.parametrize("written", ["13/2031-QĐ-UBND", "13/2031 QĐ-UBND", "13/2031 - QĐ-UBND"])
def test_a_hyphen_or_space_for_the_slash_after_the_year_reads_the_same_number(written: str) -> None:
    body = f"Điều 1. Bãi bỏ khoản 2 Điều 7 Quyết định số {written} ngày 09/4/2031 của Ủy ban nhân dân tỉnh.\n"
    assert one(body) == [("7", "2", None, "repealed", False)]


# --- ADJ-2: a section or chapter right after an article list only locates the articles --------------------------------
CLOSING = DECREE + "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định mẫu.\nĐiều 2. Hiệu lực thi hành\n"
OF_45 = ("của Nghị định số 45/2029/NĐ-CP ngày 14 tháng 9 năm 2029 của Chính phủ quy định chi tiết thi hành một số điều của "
         "Luật Mẫu")


@pytest.mark.parametrize("located", ["Điều 12, 13 và 14 Mục 3 Chương II", "Điều 12 , 13 và 14 Mục 3, Chương II",
                                     "Điều 12, 13 và 14 Chương II", "Điều 12, 13 và 14 Tiểu mục 2"])
def test_articles_located_by_section_and_chapter_are_read_for_their_document(located: str) -> None:
    text = CLOSING + f"2. {located} {OF_45} hết hiệu lực kể từ ngày Nghị định này có hiệu lực thi hành.\n"
    tp = next(tp for tp in parse(text).targets if tp.target.number == "45/2029/NĐ-CP")
    assert [(c.article_no, c.op) for c in tp.changes] == [("12", "repealed"), ("13", "repealed"), ("14", "repealed")]
    assert tp.unparsed == ()


def test_a_section_after_a_comma_is_no_locator_and_stays_an_object() -> None:
    # "…, Mục 1, Chương II" may name the section and the chapter themselves: their flags stay (no change is lost)
    text = AMEND + "1. Bãi bỏ Điều 4, Mục 1 của Nghị định số 15/2031/NĐ-CP.\n"
    from vn_legal_validity.amendments import _mask_locators
    assert _mask_locators("Bãi bỏ Điều 4, Mục 1 của Nghị định") == "Bãi bỏ Điều 4, Mục 1 của Nghị định"
    assert ("4", None, None, "repealed", False) in changes(text, "15/2031/NĐ-CP")


def test_a_section_named_before_its_article_is_still_a_part_of_it() -> None:
    text = AMEND + "1. Bãi bỏ Mục VII Điều 9.\n"
    assert changes(text, "15/2031/NĐ-CP") == [("9", None, None, "amended", False)]


@pytest.mark.parametrize(("closing", "expected"), [
    ("và thay thế Nghị quyết số 34/2032/NQ-HĐND ngày 13/7/2032 của Hội đồng nhân dân tỉnh về sửa đổi, bổ sung, bãi bỏ "
     "một số nội dung tại Điều 1 Nghị quyết số 135/2030/NQ-HĐND ngày 31/7/2030 của Hội đồng nhân dân tỉnh.", []),
    ("và bãi bỏ Điều 1 Nghị quyết số 135/2030/NQ-HĐND ngày 31/7/2030 của Hội đồng nhân dân tỉnh.",
     [("1", None, None, "repealed", False)]),
])
def test_a_cited_title_s_repeal_in_a_closing_sentence_repeals_nothing(closing: str, expected: list) -> None:
    text = ("HỘI ĐỒNG NHÂN DÂN TỈNH MẪU\nSố: 40/2035/NQ-HĐND\nNGHỊ QUYẾT\nQUY ĐỊNH MỨC THU MẪU\n"
            "Điều 1. Phạm vi điều chỉnh\nNghị quyết này quy định mức thu mẫu.\nĐiều 2. Hiệu lực thi hành\n"
            f"Nghị quyết này có hiệu lực từ ngày 01 tháng 9 năm 2035 {closing}\n")
    assert changes(text, "135/2030/NQ-HĐND") == expected


def test_a_section_followed_by_an_annex_is_a_path_into_the_annex_not_a_locator() -> None:
    from vn_legal_validity.amendments import _mask_locators
    assert _mask_locators("Bãi bỏ điểm a khoản 4 Điều 10 Mục I Phụ lục I") == "Bãi bỏ điểm a khoản 4 Điều 10 Mục I Phụ lục I"
    body = "Điều 1. Bãi bỏ Điều 8, Điều 9, điểm a khoản 4 Điều 10 Mục I Phụ lục I ban hành kèm theo Quyết định số 13/2031/QĐ-UBND.\n"
    assert {c[0] for c in one(body)} >= {"8", "9"}


# --- findings met while fixing these (strict xfails until fixed) ------------------------------------------------------
def test_a_law_named_inside_a_regulation_s_name_is_not_the_target() -> None:
    body = ("Điều 1. Sửa đổi, bổ sung Điều 6 của Quy định một số nội dung cụ thể của Luật Mẫu Nhà ở trên địa bàn tỉnh Mẫu "
            "ban hành kèm theo Quyết định số 22/2031/QĐ-UBND ngày 05/3/2031 của Ủy ban nhân dân tỉnh như sau:\n"
            "“Điều 6. Nội dung mẫu.”\n")
    assert one(body, "22/2031/QĐ-UBND") == [("6", None, None, "amended", True)]
    assert [tp.target.title for tp in parse(DECISION + body + EFFECT).targets if tp.target.number is None] == []


def test_units_a_replacement_excepts_in_mid_sentence_are_no_change() -> None:
    # FIX4-PT-2 (fixed here for whole-document repeals and replacements: the excepted units are masked)
    body = ("Điều 2. Quyết định này thay thế Quyết định số 22/2031/QĐ-UBND ngày 29 tháng 6 năm 2031 của Ủy ban nhân dân "
            "tỉnh Mẫu về chính sách mẫu trừ điểm d khoản 3 Điều 1 và Quyết định số 40/2034/QĐ-UBND ngày 11 tháng 9 năm "
            "2034 của Ủy ban nhân dân tỉnh Mẫu về việc sửa đổi, bổ sung khoản 3 Điều 1 Quyết định số 22/2031/QĐ-UBND ngày "
            "29 tháng 6 năm 2031 trừ điểm d Điều 1 Quyết định số 40/2034/QĐ-UBND.\n")
    assert changes(DECISION + body + EFFECT) == []


def test_a_regulation_named_at_length_keeps_its_units_attached() -> None:
    name = ("Quy định cơ quan tiếp nhận, giải quyết thủ tục hành chính mẫu; cơ chế phối hợp và thời gian thực hiện thủ tục "
            "đăng ký mẫu, tài sản gắn liền với mẫu, cấp giấy chứng nhận quyền sử dụng mẫu, quyền sở hữu mẫu và tài sản "
            "khác gắn liền với mẫu theo cơ chế một cửa trên địa bàn tỉnh Mẫu")
    assert len(name) > 250
    body = f"Điều 1. Sửa đổi, bổ sung một số điều của {name} ban hành kèm theo Quyết định số 13/2031/QĐ-UBND:\n" \
           "1. Bổ sung Điều 2a như sau:\n“Điều 2a. Nội dung mẫu.”\n"
    assert one(body) == [("2a", None, None, "added", True)]


def test_a_heading_glued_right_after_an_article_reference_with_a_period_is_still_found() -> None:
    # "… Điều 8. Điều 2. Hiệu lực thi hành": the candidate "Điều 8." must not hide "Điều 2." right after it
    text = CIRCULAR + ("Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 09/2031/TT-BMA\n1. Bãi bỏ Điều 6, Điều 8. "
                       "Điều 2. Hiệu lực thi hành Thông tư này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n")
    assert changes(text, "09/2031/TT-BMA") == [("6", None, None, "repealed", False), ("8", None, None, "repealed", False)]


def test_an_exception_at_the_end_of_a_whole_repeal_still_reports_what_goes_unsaid() -> None:
    body = "Điều 2. Bãi bỏ Quyết định số 22/2031/QĐ-UBND ngày 29/6/2031 của Ủy ban nhân dân tỉnh, trừ Điều 5.\n"
    tp = next(tp for tp in parse(DECISION + body + EFFECT).targets if tp.target.number == "22/2031/QĐ-UBND")
    assert tp.changes == () and tp.unparsed == ("whole_document",)


def test_units_repealed_beside_a_replaced_document_are_still_read() -> None:
    body = ("Điều 2. Quyết định này thay thế Quyết định số 22/2031/QĐ-UBND ngày 29/6/2031 của Ủy ban nhân dân tỉnh, trừ "
            "Điều 5; bãi bỏ Điều 7 Quyết định số 40/2034/QĐ-UBND ngày 11/9/2034 của Ủy ban nhân dân tỉnh.\n")
    assert changes(DECISION + body + EFFECT, "40/2034/QĐ-UBND") == [("7", None, None, "repealed", False)]
    assert changes(DECISION + body + EFFECT, "22/2031/QĐ-UBND") == []


@pytest.mark.parametrize("glued", ["” 2. x ", "” 2. Bãi bỏ Điều 6. “x"])
def test_the_heading_search_of_many_glued_items_is_linear_too(glued: str, monkeypatch) -> None:
    # the rest of a line cut at a glued item is not searched again for glued headings (RP-7's quadratic, second path)
    from vn_legal_validity import amendments as A
    seen = [0]
    real = A._quote_depth

    def counting(t: str, depth: int = 0) -> int:
        seen[0] += len(t)
        return real(t, depth)

    text = AMEND + "1. Sửa đổi khoản 1 Điều 3 như sau: “a” " + glued * 2000 + "\n"
    monkeypatch.setattr(A, "_quote_depth", counting)
    A.parse_document(text)
    monkeypatch.setattr(A, "_quote_depth", real)
    assert seen[0] <= 50 * len(text)
