"""A parser finding met while checking the article verdicts on real data (area: parser, amendments.py), since
fixed. Invented text only."""

from __future__ import annotations

import pytest

from vn_legal_validity.amendments import parse_document

CIRCULAR = "BỘ MẪU\nSố: 7/2035/TT-BMA\nHà Nội, ngày 26 tháng 01 năm 2035\nTHÔNG TƯ\nSỬA ĐỔI MẪU\n"


# FIX-VERD-1 fixed: a renumbering written as the instruction's last sentence is reported (renumbered);
# its articles are not the instruction's units, and the number the repeal frees is reused, so no repeal stands there.
def test_articles_renumbered_after_a_repeal_are_not_repealed() -> None:
    target = _target(NOTE)
    assert not {c.article_no for c in target.changes if c.op == "repealed"}      # 4's number now holds the old 5
    assert {(c.article_no, c.clause, c.op) for c in target.changes} == {("3", "2", "amended"), ("4", None, "amended")}
    assert target.unparsed == ("renumbered",) and target.items_seen == 3          # the pair is partial: a caution


NOTE = "2. Bãi bỏ Điều 4 và Phụ lục IV (từ biểu 4.01 đến 4.06). Đánh số lại tương ứng Điều 5 và Điều 6.\n"


def _target(item: str, number: str = "80/2031/TT-BMA"):
    text = CIRCULAR + (
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 80/2031/TT-BMA ngày 13 tháng 9 năm 2031 của Bộ Mẫu:\n"
        "1. Sửa đổi khoản 2 Điều 3 như sau:\n“2. Nội dung mẫu.”\n" + item +
        "Điều 2. Điều khoản thi hành\nThông tư này có hiệu lực từ ngày 01 tháng 4 năm 2035.\n")
    [target] = [tp for tp in parse_document(text).targets if tp.target.number == number]
    return target


@pytest.mark.parametrize(("item", "moved"), [
    ("2. Bãi bỏ khoản 3 Điều 5. Đánh số lại các khoản tiếp theo.\n", {("5", "3", "amended")}),
    ("2. Bãi bỏ Điều 7; đồng thời đánh số lại các Điều 8, 9 và 10.\n", {("7", None, "amended")}),
    ("2. Bãi bỏ Điều 4. Đánh số lại từ Điều 5 đến Điều 9.\n", {("4", None, "amended")}),
])
def test_a_renumbering_note_leaves_no_repeal_where_numbers_move(item, moved) -> None:
    target = _target(item)
    assert {(c.article_no, c.clause, c.op) for c in target.changes} == {("3", "2", "amended"), *moved}
    assert target.unparsed == ("renumbered",)


@pytest.mark.parametrize("item", [
    "2. Bãi bỏ Điều 4. Thông tư này đánh số lại tương ứng các mẫu biểu.\n",      # not a sentence of its own: no note
    "2. Bãi bỏ Điều 4 và Điều 5.\n",
])
def test_a_repeal_without_a_renumbering_note_stands(item) -> None:
    target = _target(item)
    assert "4" in {c.article_no for c in target.changes if c.op == "repealed"} and "renumbered" not in target.unparsed


def test_a_note_that_renumbers_into_a_named_number_is_the_renumbering_instruction() -> None:
    """"… thành …" is the renumbering instruction itself (FIX-PARS-6), reported whole."""
    target = _target("2. Bãi bỏ khoản 3 Điều 5. Đánh số lại khoản 4 thành khoản 3.\n")
    assert target.unparsed == ("renumbered",) and not [c for c in target.changes if c.op == "repealed"]


DECREE = "CHÍNH PHỦ\nSố: 65/2035/NĐ-CP\nHà Nội, ngày 02 tháng 4 năm 2035\nNGHỊ ĐỊNH\nSỬA ĐỔI MẪU\n"


def _two_targets(item_two: str) -> dict[str, set[tuple[str, str | None, str]]]:
    text = DECREE + (
        "Điều 3. Bổ sung, thay thế, bãi bỏ một số quy định của Nghị định số 40/2031/NĐ-CP ngày 15 tháng 5 năm 2031 của "
        "Chính phủ quy định chi tiết mẫu và Nghị định số 11/2032/NĐ-CP ngày 10 tháng 02 năm 2032 của Chính phủ quy định "
        "việc giao mẫu\n"
        "1. Bổ sung, thay thế, bãi bỏ một số quy định của Nghị định số 40/2031/NĐ-CP ngày 15 tháng 5 năm 2031 của Chính "
        "phủ quy định chi tiết mẫu\n"
        "a) Thay thế cụm từ “Bộ Mẫu Một” bằng cụm từ “Bộ Mẫu Hai” tại khoản 1 Điều 3;\n"
        "Thay thế cụm từ “Sở Mẫu Một” bằng cụm từ “Sở Mẫu Hai” tại khoản 1 Điều 31;\n"
        "b) Bãi bỏ Điều 9, Điều 10;\n"
        "2. Bổ sung, thay thế, bãi bỏ một số quy định của Nghị định số 11/2032/NĐ-CP ngày 10 tháng 02 năm 2032 của Chính "
        "phủ quy định việc giao mẫu\n" + item_two +
        "Điều 4. Hiệu lực thi hành\nNghị định này có hiệu lực từ ngày 02 tháng 5 năm 2035.\n")
    return {tp.target.number: {(c.article_no, c.clause, c.op) for c in tp.changes} for tp in parse_document(text).targets}


# FIX-VERD-2 fixed: unmarked lines among a numbered item's lettered items are lines of that item's
# list, so the lettered items after them keep the item's document (they went to the heading's first document).
def test_an_items_lettered_list_keeps_its_document_past_unmarked_lines() -> None:
    got = _two_targets("a) Thay thế cụm từ “sơ đồ mẫu” bằng cụm từ “bản đồ mẫu” tại khoản 2 Điều 2;\n"
                       "Thay thế cụm từ “bản chính” bằng cụm từ “bản sao” tại khoản 2 Điều 19.\n"
                       "b) Bãi bỏ khoản 4 Điều 6, khoản 4 Điều 9;\n")
    assert got["40/2031/NĐ-CP"] == {("3", "1", "wording"), ("31", "1", "wording"), ("9", None, "repealed"),
                                    ("10", None, "repealed")}
    assert got["11/2032/NĐ-CP"] == {("2", "2", "wording"), ("19", "2", "wording"), ("6", "4", "repealed"),
                                    ("9", "4", "repealed")}


def test_an_unmarked_line_that_names_its_own_document_keeps_it() -> None:
    got = _two_targets("a) Thay thế cụm từ “sơ đồ mẫu” bằng cụm từ “bản đồ mẫu” tại khoản 2 Điều 2;\n"
                       "Bãi bỏ khoản 3 Điều 7 của Nghị định số 40/2031/NĐ-CP;\n"
                       "b) Bãi bỏ khoản 4 Điều 6;\n")
    assert ("7", "3", "repealed") in got["40/2031/NĐ-CP"] and ("7", "3", "repealed") not in got["11/2032/NĐ-CP"]
    assert ("6", "4", "repealed") in got["11/2032/NĐ-CP"] and ("6", "4", "repealed") not in got["40/2031/NĐ-CP"]


def test_an_item_whose_number_was_glued_to_the_line_before_keeps_its_own_document() -> None:
    """"… Phụ lục số 03. 5." then "Thay thế một số cụm từ tại Nghị định số B" then "a) …": the unmarked line is an
    item's heading (its number lost to the line before), not a line of the previous item's list."""
    text = DECREE + (
        "Điều 3. Thay thế, bãi bỏ một số cụm từ tại các nghị định\n"
        "1. Thay thế một số cụm từ tại Nghị định số 40/2031/NĐ-CP\n"
        "a) Cụm từ “Bộ Mẫu Một” bằng cụm từ “Bộ Mẫu Hai” tại khoản 1 Điều 3;\n"
        "b) Bãi bỏ khoản 2 Điều 38, Hình 5 Phụ lục số 03. 2.\n"
        "Thay thế một số cụm từ tại Nghị định số 11/2032/NĐ-CP\n"
        "a) Cụm từ “cấp mẫu” bằng cụm từ “cấp xã” tại điểm b khoản 1 Điều 5;\n"
        "Điều 4. Hiệu lực thi hành\nNghị định này có hiệu lực từ ngày 02 tháng 5 năm 2035.\n")
    got = {tp.target.number: {(c.article_no, c.clause, c.point, c.op) for c in tp.changes}
           for tp in parse_document(text).targets}
    assert ("5", "1", "b", "wording") in got["11/2032/NĐ-CP"]
    assert ("5", "1", "b", "wording") not in got.get("40/2031/NĐ-CP", set())
