"""Locks from the real-verdict audit: tricky drafting the hand-checked real sample showed the parser
and the article level getting right, kept right. Invented texts and documents only."""

from __future__ import annotations

from tests.synth_articles import ON, world_index
from vn_legal_validity.amendments import parse_document

DECREE = "CHÍNH PHỦ\nSố: 99/2033/NĐ-CP\nHà Nội, ngày 19 tháng 10 năm 2033\nNGHỊ ĐỊNH\nVỀ VIỆC THỬ NGHIỆM MẪU\n"
CIRCULAR = "BỘ MẪU\nSố: 9/2034/TT-BMA\nHà Nội, ngày 01 tháng 02 năm 2034\nTHÔNG TƯ\nSỬA ĐỔI MẪU\n"
A = "Nghị định 801/2019/NĐ-CP"
EV_B = ("B802", "A801", "amended", "2022-01-01")
OK_B = ("B802", "A801", "parsed")


def changes(text: str, number: str) -> list[tuple[str, str | None, str | None, str, str | None]]:
    return [(c.article_no, c.clause, c.point, c.op, c.effective_date)
            for tp in parse_document(text).targets if tp.target.number == number for c in tp.changes]


def test_an_inline_date_at_the_end_of_a_closing_article_repeal_is_its_own_date() -> None:
    text = DECREE + (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định mẫu.\n"
        "Điều 2. Hiệu lực thi hành\n1. Nghị định này có hiệu lực thi hành từ ngày 10 tháng 4 năm 2034.\n"
        "2. Bãi bỏ quy định tại khoản 1 Điều 8 và điểm a, điểm b khoản 3 Điều 14 Nghị định số 138/2031/NĐ-CP kể từ "
        "ngày 01 tháng 8 năm 2035.\n")
    assert changes(text, "138/2031/NĐ-CP") == [("8", "1", None, "repealed", "2035-08-01"),
                                              ("14", "3", "a", "repealed", "2035-08-01"),
                                              ("14", "3", "b", "repealed", "2035-08-01")]


def test_an_own_date_before_the_act_takes_effect_is_kept() -> None:
    # the act is issued 2033-10-19 and in force from 2035-07-01; its repeal of another decree's clauses runs from an
    # earlier date of its own
    text = DECREE + (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định mẫu.\n"
        "Điều 2. Hiệu lực thi hành\n1. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2035.\n"
        "2. Bãi bỏ khoản 2 và khoản 4 Điều 35 Nghị định số 119/2031/NĐ-CP ngày 12 tháng 9 năm 2031 của Chính phủ quy "
        "định về hóa đơn mẫu kể từ ngày 01 tháng 11 năm 2033.\n")
    assert changes(text, "119/2031/NĐ-CP") == [("35", "2", None, "repealed", "2033-11-01"),
                                              ("35", "4", None, "repealed", "2033-11-01")]


def test_a_repeal_with_its_own_later_date_does_not_count_before_it(fused_pack) -> None:
    # the change's own date (2024-08-01), not the act's (2022-01-01), decides: before it the clause is verified
    # unchanged, after it repealed
    idx = world_index(fused_pack, events=[EV_B], changes=[("B802", "A801", "8", "1", None, "repealed", "2024-08-01", "2")],
                      parses=[OK_B])
    assert idx.article_state("A801", "8", clause="1", on="2023-06-01").state == "in_force"
    assert idx.article_state("A801", "8", clause="1", on="2024-09-01").state == "repealed"
    (c,) = idx.check_answer(f"Theo khoản 1 Điều 8 {A}, quy định như sau.", "2024-09-01").citations
    assert c.flag == "article_repealed" and "2024-08-01" in (c.suggestion or "")


def test_a_closing_list_gives_each_document_its_own_units() -> None:
    # two circulars share a number but not a year, and both lose an Điều 21: each keeps its own
    text = DECREE + (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 72/2031/NĐ-CP\n1. Bổ sung Điều 12a như sau:\n"
        "“Điều 12a. Quy định mẫu”\n"
        "Điều 2. Hiệu lực thi hành\n1. Nghị định này có hiệu lực thi hành từ ngày 15 tháng 4 năm 2034.\n"
        "2. Kể từ ngày Nghị định này có hiệu lực, các quy định sau sẽ hết hiệu lực, bao gồm:\n"
        "a) Khoản 6 Điều 2; Điều 21 Thông tư số 24/2033/TT-BMA ngày 18 tháng 8 năm 2033 của Bộ trưởng Bộ Mẫu quy định "
        "về tài nguyên mẫu;\n"
        "b) Điều 13; Điều 21; Điều 22 Thông tư số 24/2032/TT-BMA ngày 29 tháng 12 năm 2032 của Bộ trưởng Bộ Mẫu quy "
        "định về dịch vụ mẫu.\n")
    assert changes(text, "24/2033/TT-BMA") == [("2", "6", None, "repealed", None), ("21", None, None, "repealed", None)]
    assert changes(text, "24/2032/TT-BMA") == [("13", None, None, "repealed", None), ("21", None, None, "repealed", None),
                                              ("22", None, None, "repealed", None)]


def test_one_instruction_that_amends_a_clause_and_repeals_another() -> None:
    text = DECREE + (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 132/2028/NĐ-CP ngày 31 tháng 12 năm 2028 của Chính phủ\n"
        "1. Sửa đổi khoản 2 và bãi bỏ khoản 3 Điều 22 quy định về kiểm soát viên mẫu như sau:\n“2. Nội dung mẫu.”\n")
    assert changes(text, "132/2028/NĐ-CP") == [("22", "3", None, "repealed", None), ("22", "2", None, "amended", None)] \
        or changes(text, "132/2028/NĐ-CP") == [("22", "2", None, "amended", None), ("22", "3", None, "repealed", None)]


def test_a_repeal_naming_its_target_with_an_amendment_history_targets_that_document_only() -> None:
    text = CIRCULAR + (
        "Điều 1. Phạm vi điều chỉnh\nThông tư này quy định mẫu.\n"
        "Điều 2. Hiệu lực thi hành và điều khoản chuyển tiếp\n1. Thông tư này có hiệu lực từ ngày 01 tháng 02 năm 2035.\n"
        "2. Bãi bỏ điểm a khoản 3 Điều 4 và khoản 3 Điều 19 Thông tư số 18/2031/TT-BMA ngày 30 tháng 9 năm 2031 của "
        "Bộ trưởng Bộ Mẫu quy định về hoạt động mẫu đã được sửa đổi, bổ sung một số điều theo quy định tại Thông tư số "
        "54/2032/TT-BMA ngày 31 tháng 12 năm 2032 của Bộ trưởng Bộ Mẫu.\n")
    assert changes(text, "18/2031/TT-BMA") == [("4", "3", "a", "repealed", None), ("19", "3", None, "repealed", None)]
    assert changes(text, "54/2032/TT-BMA") == []


def test_an_article_whose_heading_is_the_instruction_takes_the_chapter_s_target() -> None:
    text = DECREE + (
        "Chương I SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 37/2031/NĐ-CP NGÀY 04 THÁNG 4 NĂM 2031 CỦA CHÍNH PHỦ VỀ "
        "ĐIỀU KIỆN KINH DOANH MẪU\n"
        "Điều 1. Sửa đổi, bổ sung Điều 7\n“Điều 7. Điều kiện mẫu”.\n"
        "Điều 2. Bãi bỏ Điều 6, Điều 10, Điều 11, Điều 12.\n"
        "Chương II SỬA ĐỔI, BỔ SUNG MỘT SỐ ĐIỀU CỦA NGHỊ ĐỊNH SỐ 143/2031/NĐ-CP NGÀY 14 THÁNG 12 NĂM 2031 CỦA CHÍNH PHỦ "
        "QUY ĐỊNH BẢO VỆ CÔNG TRÌNH MẪU\n"
        "Điều 3. Sửa đổi, bổ sung Điều 7\n“Điều 7. Nội dung mẫu”.\n")
    assert changes(text, "37/2031/NĐ-CP") == [("7", None, None, "amended", None), ("6", None, None, "repealed", None),
                                             ("10", None, None, "repealed", None), ("11", None, None, "repealed", None),
                                             ("12", None, None, "repealed", None)]
    assert changes(text, "143/2031/NĐ-CP") == [("7", None, None, "amended", None)]


def test_an_article_added_to_one_target_is_not_added_to_another_target_of_the_same_act() -> None:
    # absent verdicts rest on this: the act adds Điều 4a to one decree only
    text = DECREE + (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 62/2031/NĐ-CP ngày 18 tháng 6 năm 2031 của Chính phủ\n"
        "1. Bổ sung Điều 4a vào sau Điều 4 như sau:\n“Điều 4a. Quy định mẫu”\n"
        "Điều 2. Sửa đổi, bổ sung một số điều của Nghị định số 63/2031/NĐ-CP ngày 19 tháng 6 năm 2031 của Chính phủ\n"
        "1. Sửa đổi khoản 2 Điều 5 như sau:\n“2. Nội dung mẫu.”\n")
    assert changes(text, "62/2031/NĐ-CP") == [("4a", None, None, "added", None)]
    assert changes(text, "63/2031/NĐ-CP") == [("5", "2", None, "amended", None)]


def test_adding_words_into_a_clause_is_wording() -> None:
    text = DECREE + (
        "Điều 1. Sửa đổi, bổ sung một số điều của Luật Mẫu Tần số số 42/2029/QH12\n"
        "1. Bổ sung, thay thế, bãi bỏ từ, cụm từ tại một số điều sau đây:\n"
        "a) Bổ sung cụm từ “mẫu mới” vào sau từ “mẫu” tại khoản 8 Điều 30;\n")
    assert changes(text, "42/2029/QH12") == [("30", "8", None, "wording", None)]


def test_a_phantom_unit_added_later_says_from_when_it_exists(fused_pack) -> None:
    # Bổ sung khoản 2a vào sau khoản 2 Điều 7 from 2025-01-01: cited before that day it is not_yet (phantom_article)
    idx = world_index(fused_pack, events=[("C803", "A801", "amended", "2025-01-01")],
                      changes=[("C803", "A801", "7", "2a", None, "added", "2025-01-01", "1")],
                      parses=[("C803", "A801", "parsed")])
    assert idx.article_state("A801", "7", clause="2a", on="2024-06-01").state == "not_yet"
    assert idx.article_state("A801", "7", clause="2a", on=ON).state == "amended"
