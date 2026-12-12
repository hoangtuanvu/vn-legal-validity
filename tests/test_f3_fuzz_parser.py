"""Findings of the fuzzing runs, parser area: mutation and real-text sweeps of
``amendments.parse_document`` reduced to minimal invented texts (numbers, names and wording are made up).

Every test is a strict xfail: it states the behaviour precision first asks for and fails on the base."""

from __future__ import annotations

import unicodedata

import pytest

from vn_legal_validity.amendments import parse_document

DECREE = "CHÍNH PHỦ\nSố: 99/2033/NĐ-CP\nHà Nội, ngày 01 tháng 02 năm 2033\nNGHỊ ĐỊNH\nVỀ VIỆC THỬ NGHIỆM MẪU\n"
DECISION = ("ỦY BAN NHÂN DÂN TỈNH MẪU\nSố: 21/2034/QĐ-UBND\nTỉnh Mẫu, ngày 01 tháng 02 năm 2034\nQUYẾT ĐỊNH\n"
            "VỀ VIỆC SỬA ĐỔI MẪU\n")


def changes(text: str, number: str | None = None) -> list[tuple[str, str | None, str | None, str, bool]]:
    """(article, clause, point, op, attached) of one target's changes (all targets when ``number`` is None)."""
    return [(c.article_no, c.clause, c.point, c.op, c.attached)
            for tp in parse_document(text).targets if number is None or tp.target.number == number
            for c in tp.changes]


# FZ-1: a lower unit the reader cannot read (a clause numbered in Roman numerals, a numbered point, a decimal
# sub-clause, a list without a space, "l" for "1", a provision of an annex the article issues) is dropped, and the
# repeal is read as a repeal of the whole article. Real: Điều 1 Quyết định 25/2008/QĐ-BTTTT ("khoản 2.3.1 Điều 1")
# and Điều 1 of three provincial resolutions ("khoản I", "Điểm 4, Khoản III", "khoản IV") are article_repealed.
@pytest.mark.parametrize("unit", [
    "khoản II Điều 5",
    "điểm 3, 4 khoản I Điều 5",
    "Điểm 4, Khoản III, Điều 5",
    "khoản 2.3.1 Điều 5",
    "khoản 5.2 Điều 5",
    "Khoản 3,4 Điều 5",
    "khoản l Điều 5",
    "khoản 1.1, mục 1, Phụ lục số 02 ban hành kèm theo Điều 5",
])
def test_a_repeal_of_an_unread_lower_unit_never_repeals_the_whole_article(unit: str) -> None:
    text = DECREE + (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 15/2031/NĐ-CP ngày 10 tháng 3 năm 2031 của Chính phủ\n"
        f"1. Bãi bỏ {unit} của Nghị định số 15/2031/NĐ-CP.\n"
        "2. Sửa đổi khoản 1 Điều 6 như sau:\n“1. Nội dung mẫu mới.”\n"
        "Điều 2. Hiệu lực thi hành\nNghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2033.\n")
    found = changes(text, "15/2031/NĐ-CP")
    assert ("6", "1", None, "amended", False) in found
    assert ("5", None, None, "repealed", False) not in found


# FZ-2: lettered items whose numbered item the walk drops (a verb it does not know: "Thay đổi một số cụm từ sau:")
# hang under the item before, a complete repeal: the wording changes become repeals and that item's own repeal is
# lost (a parent yields nothing). Real: khoản 1 Điều 13, khoản 1 and 2 Điều 3, khoản 7 Điều 5 and khoản 2 Điều 7 of a
# provincial decision are article_repealed (they were rewordings).
def test_rewordings_under_an_unknown_verb_never_inherit_the_previous_item_s_repeal() -> None:
    text = DECISION + (
        "Điều 2. Bãi bỏ một số điều, khoản và thay đổi một số cụm từ\n"
        "1. Bãi bỏ khoản 1 Điều 4 của Quyết định số 74/2031/QĐ-UBND ngày 15 tháng 3 năm 2031.\n"
        "2. Thay đổi một số cụm từ sau:\n"
        "a) Khoản 1 Điều 3 từ “không” thành “không nên”.\n"
        "b) Khoản 1 Điều 13 thay đổi cụm từ “chỉ mời” thành “chỉ nên mời”.\n"
        "Điều 3. Hiệu lực thi hành\nQuyết định này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n")
    found = changes(text, "74/2031/QĐ-UBND")
    assert ("4", "1", None, "repealed", False) in found
    assert not [c for c in found if c[3] == "repealed" and c[0] in ("3", "13")]


# FZ-3: a hard wrap inside a repeal ("… Khoản 3,\nĐiều 12. Quyết định số …", "… điểm a\nKhoản 1 Điều 7 …", "Bãi
# bỏ Điều 5 và sửa đổi\nĐiều 6 …") is not joined, so the second line is read as a bare unit under the first and
# inherits the repeal: a point becomes its clause or article, an amendment a repeal. Real: Điều 12 of one provincial
# decision and Điều 6 of a regulation issued with another are article_repealed.
@pytest.mark.parametrize(("body", "wrong"), [
    ("Điều 1. Bãi bỏ Điểm b, Khoản 3,\nĐiều 12. Quyết định số 33/2031/QĐ-UBND ngày 13/9/2031 của Ủy ban nhân dân "
     "tỉnh Mẫu.\n", ("12", None, None, "repealed")),
    ("Điều 1. Bãi bỏ điểm a\nKhoản 1 Điều 7 Quyết định số 33/2031/QĐ-UBND ngày 13/9/2031 của Ủy ban nhân dân tỉnh "
     "Mẫu.\n", ("7", "1", None, "repealed")),
    ("Điều 1. Bãi bỏ Điều 5 và sửa đổi\nĐiều 6 của Quy chế mẫu ban hành kèm theo Quyết định số 33/2031/QĐ-UBND ngày "
     "13/9/2031 của Ủy ban nhân dân tỉnh Mẫu như sau:\n“Điều 6. Thẩm quyền\nNội dung mẫu mới.”\n",
     ("6", None, None, "repealed")),
])
def test_a_wrapped_repeal_line_never_hands_its_repeal_to_its_continuation(body: str, wrong: tuple) -> None:
    text = DECISION + body + "Điều 2. Hiệu lực thi hành\nQuyết định này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n"
    assert wrong not in [c[:4] for c in changes(text, "33/2031/QĐ-UBND")]


# FZ-4: a cited document's title that describes changes to a third document ("… Nghị quyết số 34/2032/NQ-HĐND … về
# sửa đổi, bổ sung, bãi bỏ một số nội dung tại Điều 1 Nghị quyết số 135/2030/NQ-HĐND …") is read as an instruction:
# a repeal of that article. Real: Điều 1 of a provincial resolution is article_repealed (check exits 1).
def test_a_cited_title_s_verbs_repeal_nothing() -> None:
    text = DECISION + (
        "Điều 1. Bổ sung khoản 3 vào Điều 1 Nghị quyết số 34/2032/NQ-HĐND ngày 13/7/2032 của Hội đồng nhân dân tỉnh "
        "về sửa đổi, bổ sung, bãi bỏ một số nội dung tại Điều 1 Nghị quyết số 135/2030/NQ-HĐND ngày 31/7/2030 của "
        "Hội đồng nhân dân tỉnh như sau:\n“3. Nội dung mẫu mới.”\n"
        "Điều 2. Hiệu lực thi hành\nQuyết định này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n")
    assert changes(text, "34/2032/NQ-HĐND") == [("1", "3", None, "added", False)]
    assert changes(text, "135/2030/NQ-HĐND") == []


# FZ-5: the acting text's own next article heading joined to a repeal line (after "và", or on the same line), written
# without its period, or behind an opening quote that never closes, is read as a unit of that repeal: the target's
# article of that number is repealed. Mutations of real texts (merged lines, a deleted line, an inserted quote).
@pytest.mark.parametrize(("body", "wrong"), [
    ("Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 09/2031/TT-BMA\n1. Bãi bỏ Điều 6, Điều 8, điểm b "
     "khoản 2 Điều 11 và\nĐiều 2. Hiệu lực thi hành\nThông tư này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n", "2"),
    ("Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 09/2031/TT-BMA\n1. Bãi bỏ Điều 6, Điều 8. Điều 2. Hiệu lực "
     "thi hành\nThông tư này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n", "2"),
    ("Điều 1. Bãi bỏ Điều 11 của Thông tư số 09/2031/TT-BMA\nBãi bỏ Điều 11 .\nĐiều 2 Thay thế Phụ lục I\nThay thế "
     "Phụ lục I ban hành kèm theo Thông tư số 09/2031/TT-BMA bằng Phụ lục I ban hành kèm theo Thông tư này.\n"
     "Điều 3. Trách nhiệm tổ chức thực hiện\nThông tư này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n", "2"),
    ("Điều 1. Bãi bỏ Điều 11 của Thông tư số 09/2031/TT-BMA\nBãi bỏ Điều 11 .\n“Điều 2. Thay thế Phụ lục I\nThay "
     "thế Phụ lục I ban hành kèm theo Thông tư số 09/2031/TT-BMA bằng Phụ lục I ban hành kèm theo Thông tư này.\n"
     "Điều 3. Trách nhiệm tổ chức thực hiện\nThông tư này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n", "3"),
])
def test_the_acting_text_s_own_heading_is_never_a_repealed_unit(body: str, wrong: str) -> None:
    found = changes("BỘ MẪU\nSố: 9/2034/TT-BMA\nHà Nội, ngày 01 tháng 02 năm 2034\nTHÔNG TƯ\n" + body,
                    "09/2031/TT-BMA")
    assert (wrong, None, None, "repealed", False) not in found


# FZ-6: whitespace-only and normalization-only changes alter the parse: U+2007 FIGURE SPACE (a no-break space, like
# U+00A0) is not a space to the hard-wrap and split-syllable repair, and invisible characters are removed after NFC,
# so in a decomposed text a zero-width space or soft hyphen inside a unit word leaves it unread. Either way a clause
# repeal can become a whole-article repeal (FZ-1's widening).
CLEAN = DECREE + ("Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 15/2031/NĐ-CP\n"
                  "1. Bãi bỏ Kho ả n 2, Điều 8.\n2. Bãi bỏ khoản 1 Điều 9.\n")


@pytest.mark.parametrize("mutated", [
    CLEAN.replace("Kho ả n 2", "Kho ả n 2"),
    unicodedata.normalize("NFD", CLEAN).replace("khoản 1", "khoa​̉n 1"),
    unicodedata.normalize("NFD", CLEAN).replace("khoản 1", "khoa­̉n 1"),
], ids=["figure-space", "nfd-zwsp", "nfd-soft-hyphen"])
def test_whitespace_and_invisible_characters_never_change_the_parse(mutated: str) -> None:
    assert parse_document(mutated) == parse_document(CLEAN)


# FZ-7: an opening quote that never closes in an ordinary (not amending) article swallows the later article headings:
# the amending article's instructions take the wrong acting article, and an instruction that yields a reason code
# (here a chapter) is dropped silently, so the pair reads as fully parsed. Mutation of a real law (one inserted quote
# moved the items of one code under another code's article).
def test_an_unclosed_quote_in_an_ordinary_article_loses_no_instruction() -> None:
    text = ("QUỐC HỘI\nLuật số: 70/2033/QH15\nLUẬT\nMẪU\n"
            "Điều 1. Lựa chọn người giám sát\n1. Người giám sát do cơ quan có thẩm quyền chỉ định.\n"
            "2. Nếu người giám sát không có điều kiện thì phải đề xuất người “khác thay thế.\n"
            "Điều 2. Thông báo\nViệc thông báo được lập thành biên bản.\n"
            "Điều 3. Sửa đổi, bổ sung, bãi bỏ một số điều của luật có liên quan\n"
            "1. Sửa đổi, bổ sung, bãi bỏ một số chương, điều của Bộ luật Mẫu số 100/2031/QH15 như sau:\n"
            "a) Bãi bỏ chương XII;\nb) Bỏ từ “tư pháp” tại điểm g khoản 1 Điều 134.\n"
            "Điều 4. Hiệu lực thi hành\nLuật này có hiệu lực thi hành từ ngày 01 tháng 01 năm 2034.\n")
    tp = next(tp for tp in parse_document(text).targets if tp.target.number == "100/2031/QH15")
    assert "chapter" in tp.unparsed
    assert {c.acting_article_no for c in tp.changes} == {"3"}


# FZ-8: a regulation issued with the document whose name is in quotes ("của “Quy chế …” ban hành kèm theo Quyết định
# số …") is not seen, so its units lose the D1 flag: at Điều 1-5 they speak of the decision's own articles. Real: 36
# changes in 16 texts (17 at Điều 1-5, one a repeal).
def test_a_quoted_regulation_name_keeps_the_attached_flag() -> None:
    text = DECISION + (
        "Điều 1. Bãi bỏ Điều 2 của “Quy chế mẫu về tổ chức và hoạt động của Phòng Mẫu” ban hành kèm theo Quyết định "
        "số 10/2031/QĐ-UBND ngày 05 tháng 3 năm 2031 của Ủy ban nhân dân tỉnh.\n"
        "Điều 2. Hiệu lực thi hành\nQuyết định này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n")
    assert changes(text, "10/2031/QĐ-UBND") == [("2", None, None, "repealed", True)]


# FZ-9: a document number the reader cannot read (here written in lower case) leaves its units to another document
# of the sentence: the document named before it, or a law named in its own title. Mutation of real texts.
@pytest.mark.parametrize("body", [
    "Thông tư số 14/2031/TT-BMA ngày 25 tháng 6 năm 2031 của Bộ trưởng Bộ Mẫu về quản lý mẫu và khoản 9 Điều 1 "
    "Thông tư số 29/2032/tt-bma ngày 31 tháng 12 năm 2032 của Bộ trưởng Bộ Mẫu sửa đổi, bổ sung một số văn bản hết "
    "hiệu lực kể từ ngày Thông tư này có hiệu lực thi hành.",
    "Bãi bỏ Điều 56 và Điều 57 Nghị định số 86/2031/nđ-cp ngày 22 tháng 9 năm 2031 của Chính phủ quy định chi tiết "
    "và hướng dẫn thi hành một số điều của Luật Mẫu Tổ chức.",
])
def test_units_of_an_unread_document_number_go_to_no_other_document(body: str) -> None:
    text ="BỘ MẪU\nSố: 9/2034/TT-BMA\nTHÔNG TƯ\nĐiều 1. Phạm vi điều chỉnh\nThông tư này quy định mẫu.\n" \
           "Điều 2. Hiệu lực thi hành\n" + body + "\n"
    found = [(tp.target.number, tp.target.title, c.article_no) for tp in parse_document(text).targets
             for c in tp.changes]
    assert all(number not in ("14/2031/TT-BMA",) and title is None for number, title, _ in found)


# FZ-13: an instruction that extends or rewrites a unit the target already has is read as an addition of that unit:
# "Bổ sung cuối khoản 1 …" (at the end of; "Bổ sung vào cuối …" is read right), a split syllable hiding "sửa đổi"
# ("sửa đổ i, bổ sung khoản 4"). An added clause or point is `not_yet` before the act takes effect, so a citation of
# the existing unit on any earlier date is phantom_article and check exits 1. Real (final pack): of 2,230 additions on
# ViLeOn documents from a bare "Bổ sung <unit>", 112 name a unit the original text already has (89 clauses or
# points); 10 of 10 sampled are rewrites, e.g. khoản 1 Điều 16 of a 2009 decree is phantom_article on 2011-01-01.
@pytest.mark.parametrize(("instruction", "unit"), [
    ("1. Bổ sung cuối khoản 1 Điều 25 như sau:\n“Nội dung mẫu bổ sung.”\n", ("25", "1", None)),
    ("1. Bổ sung cuối điểm b khoản 2 Điều 7 như sau:\n“Nội dung mẫu bổ sung.”\n", ("7", "2", "b")),
    ("1. Bổ sung điểm đ khoản 2, sửa đổ i, bổ sung khoản 4 Điều 28 như sau:\n“4. Nội dung mẫu.”\n", ("28", "4", None)),
], ids=["end-of-clause", "end-of-point", "split-sua-doi"])
def test_a_supplement_of_an_existing_unit_is_never_its_addition(instruction: str, unit: tuple) -> None:
    text = DECREE + (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 15/2031/NĐ-CP ngày 10 tháng 3 năm 2031 của Chính phủ\n"
        + instruction + "Điều 2. Hiệu lực thi hành\nNghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2033.\n")
    found = {c[:3]: c[3] for c in changes(text, "15/2031/NĐ-CP")}
    assert found.get(unit) == "amended"


# FZ-14: annexes listed with the units ("Bãi bỏ từ Điều 4 đến Điều 13, …, Phụ lục 1 và Phụ lục 2 của Quy chế … ban
# hành kèm theo Quyết định số Y") hide the regulation and the instruction's own document: the units lose D1's flag
# (at Điều 4-5 a repeal of the regulation's articles becomes a repeal of the decision's own), and when the context
# names another document (here a heading line lost, so an earlier "Bãi bỏ Quyết định số X" joins the enacting line),
# every unit goes to X. Real: one text's Điều 2 (Điều 4-13 of a regulation) loses the flag; deleting one heading line
# of it moves its 14 repeals to another decision.
REG_TEXT = ("BỘ MẪU\nSố: 9/2034/TT-BMA\nHà Nội, ngày 01 tháng 02 năm 2034\nTHÔNG TƯ\nSỬA ĐỔI MẪU\nBộ trưởng Bộ Mẫu ban hành "
            "Thông tư sửa đổi, bổ sung một số điều và bãi bỏ toàn bộ hoặc một phần văn bản.{between}"
            "Bãi bỏ Quyết định số 11/2031/QĐ-BMA ngày 12/5/2031 của Bộ trưởng Bộ Mẫu.\n"
            "Điều 2. Bãi bỏ một phần văn bản\nBãi bỏ từ Điều 4 đến Điều 13, Điều 17, Phụ lục 1, Phụ lục 2 và Phụ lục 3 của "
            "Quy chế mẫu ban hành kèm theo Quyết định số 12/2032/QĐ-BMA ngày 01/7/2032 của Bộ trưởng Bộ Mẫu.\n"
            "Điều 3. Hiệu lực thi hành\nThông tư này có hiệu lực từ ngày 01 tháng 9 năm 2034.\n")


@pytest.mark.parametrize("between", ["\nĐiều 1. Bãi bỏ toàn bộ văn bản\n", " "], ids=["intact", "heading-lost"])
def test_annexes_listed_with_the_units_keep_the_regulation_and_its_document(between: str) -> None:
    text = REG_TEXT.format(between=between)
    own = changes(text, "12/2032/QĐ-BMA")
    assert ("4", None, None, "repealed", True) in own
    assert [c for c in changes(text) if c[3] == "repealed" and c not in own] == []
