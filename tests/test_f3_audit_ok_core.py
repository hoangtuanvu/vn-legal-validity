"""The audit of verified `ok` verdicts, core area (index.py): AO-5. One act repeals an article outright and, in another instruction, repeals
the provisions on a subject "được quy định tại Điều N" of the same document. The parser reads the second as `amended`
(a narrowed repeal is never a whole repeal), and the index's REAL-1 rule (an act that rewrites what it repeals leaves the
unit amended) then absorbs the outright repeal: the article reads `amended` and `check` exits 0. Real case: a
resolution repealed Điều 1 of a regulation both ways, and the D1 caution said "đã được sửa đổi, bổ sung".

Invented documents only (tests/synth_articles.py's world: Nghị định 801/2019/NĐ-CP and 802/2021/NĐ-CP).
"""

from __future__ import annotations

from tests.synth_articles import world_index
from vn_legal_validity.amendments import parse_document

ACTING = ("CHÍNH PHỦ\nSố: 802/2021/NĐ-CP\nHà Nội, ngày 28 tháng 12 năm 2021\nNGHỊ ĐỊNH\nSỬA ĐỔI NGHỊ ĐỊNH MẪU\n"
          "Điều 1. Bãi bỏ Điều 7 Nghị định số 801/2019/NĐ-CP ngày 30 tháng 12 năm 2019 của Chính phủ.\n"
          "Điều 2. Bãi bỏ quy định về lệ phí mẫu được quy định tại Điều 7 của Nghị định số 801/2019/NĐ-CP ngày 30 tháng "
          "12 năm 2019 của Chính phủ.\n"
          "Điều 3. Nghị định này có hiệu lực từ ngày 01 tháng 01 năm 2022.\n")
ON = "2023-01-01"


def _changes() -> list[tuple]:
    out = []
    for tp in parse_document(ACTING).targets:
        if tp.target.number == "801/2019/NĐ-CP":
            out += [("B802", "A801", c.article_no, c.clause, c.point, c.op, c.effective_date, c.acting_article_no,
                     c.attached, c.narrowed) for c in tp.changes]      # the parser's flags travel as the pack keeps them
    return out


def test_the_parser_reads_one_repeal_and_one_narrowed_repeal() -> None:
    assert sorted((c[2], c[5], c[7]) for c in _changes()) == [("7", "amended", "2"), ("7", "repealed", "1")]


def test_an_article_one_act_repeals_twice_is_repealed(fused_pack) -> None:
    idx = world_index(fused_pack, events=[("B802", "A801", "amended", "2022-01-01")], changes=_changes(),
                      parses=[("B802", "A801", "parsed")])
    assert idx.article_state("A801", "7", on=ON).state == "repealed"
    (c,) = idx.check_answer("Theo Điều 7 Nghị định 801/2019/NĐ-CP, lệ phí như sau.", ON).citations
    assert c.flag == "article_repealed"
