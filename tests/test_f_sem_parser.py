"""The semantics review: findings in the parser (amendments.py) that the article-level verdicts expose.

Marked ``xfail(strict=True)`` with the finding id; invented numbers and wording only (no real document text).
"""

from __future__ import annotations

import pytest

from tests.synth_articles import ON, world_index
from vn_legal_validity.amendments import parse_document

HEAD = ("CHÍNH PHỦ\nSố: 99/2033/NĐ-CP\nHà Nội, ngày 01 tháng 02 năm 2033\nNGHỊ ĐỊNH\nVỀ VIỆC THỬ NGHIỆM MẪU\n"
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP ngày 15 tháng 3 năm 2031 của Chính phủ\n")


def units(text: str) -> list[tuple[str, str | None, str | None, str]]:
    return [(c.article_no, c.clause, c.point, c.op) for tp in parse_document(text).targets for c in tp.changes]


# SEM-10 (an added article written 'Điều 11.a', 'Điều 1 a' or 'Điều 4A' read as Điều 11 / 1 / 4): fixed in the parser,
# which reads the letter as the article's ("11a", "1a", "4a"; the spaced form only where the text adds that article)
@pytest.mark.parametrize(("written", "quoted", "new"), [
    ("Điều 11.a", "Điều 11.a.", "11a"), ("Điều 1 a", "Điều 1a.", "1a"), ("Điều 4A", "Điều 4A.", "4a")])
def test_sem10_an_added_article_keeps_its_letter_however_it_is_written(fused_pack, written, quoted, new) -> None:
    base = new.rstrip("a")
    text = HEAD + f"1. Bổ sung {written} vào sau Điều {base} như sau:\n“{quoted} Quy định mẫu bổ sung\n1. Nội dung.”\n"
    assert units(text) == [(new, None, None, "added")]
    # what the misreading does to a check: the base article (in the original text) turns 'added', and the new
    # article, cited by its own number once its act is in force and fully parsed, is phantom
    misread = world_index(fused_pack, events=[("C803", "A801", "amended", "2025-01-01")],
                          parses=[("C803", "A801", "parsed")],
                          changes=[(("C803", "A801", u[0], u[1], u[2], u[3], "2025-01-01", "1")) for u in units(text)])
    assert misread.article_state("A801", new, on=ON).state == "amended"


# SEM-26 (an instruction's own date written inline, 'Bãi bỏ … kể từ ngày …', was not read: O5): fixed by the parser
@pytest.mark.parametrize("date", ["ngày 01 tháng 01 năm 2035", "ngày 01/01/2035"])
def test_sem26_an_inline_date_of_an_instruction_is_its_effective_date(date) -> None:
    text = HEAD + (f"1. Bãi bỏ điểm b khoản 3 Điều 4 kể từ {date}.\n2. Bãi bỏ Điều 6.\n"
                   "Điều 2. Hiệu lực thi hành\nNghị định này có hiệu lực từ ngày 01 tháng 3 năm 2033.\n")
    got = {(c.article_no, c.clause, c.point, c.op): c.effective_date
           for tp in parse_document(text).targets for c in tp.changes}
    assert got == {("4", "3", "b", "repealed"): "2035-01-01", ("6", None, None, "repealed"): None}
