"""Findings of the real-verdict audit, core area: article-level semantics behind wrong verdicts on
the real pack, reproduced on the synthetic article world (tests/synth_articles.py; invented documents only)."""

from __future__ import annotations

from tests.synth_articles import ARTICLES, ON, world_index

A = "Nghị định 801/2019/NĐ-CP"
EV_B = ("B802", "A801", "amended", "2022-01-01")
OK_B = ("B802", "A801", "parsed")


def ch(acting: str, unit: tuple, op: str, date: str | None, acting_article: str | None = None) -> tuple:
    return (acting, "A801", *unit, op, date, acting_article)


# REAL-1: fixed (strict xfail removed)
def test_an_act_that_rewrites_and_repeals_one_unit_leaves_it_amended(fused_pack) -> None:
    # Real drafting: Điều 1 "Khoản 2 Điều 5 … được sửa đổi như sau: “…”", and the closing article "Bãi bỏ khoản 2 Điều 5
    # Nghị định số …" (the replaced old text). The clause exists in its new wording.
    idx = world_index(fused_pack, events=[EV_B],
                      changes=[ch("B802", ("5", "2", None), "amended", "2022-01-01", "1"),
                               ch("B802", ("5", "2", None), "repealed", "2022-01-01", "2")],
                      parses=[OK_B])
    assert idx.article_state("A801", "5", clause="2", on=ON).state == "amended"
    (c,) = idx.check_answer(f"Theo khoản 2 Điều 5 {A}, quy định như sau.", ON).citations
    assert c.flag == "article_amended"


# REAL-8: fixed (strict xfail removed)
def test_an_act_issued_before_the_document_is_never_named_as_amending_it(fused_pack) -> None:
    # vbpl.vn sometimes links the two documents the wrong way round (210 of 26,503 amending events of the real pack):
    # H814 (issued 2015-05-01) cannot amend A801 (issued 2019-12-30)
    idx = world_index(fused_pack, events=[("H814", "A801", "amended", "2015-07-01", "vbpl")], changes=[], parses=[])
    av = idx.article_state("A801", "3", on=ON)
    assert "H814" not in av.unparsed
    assert "814/2015" not in av.text


# REAL-9: fixed (strict xfail removed)
def test_a_gap_in_the_article_list_is_never_absent(fused_pack) -> None:
    # The article list has Điều 2 to Điều 12 but no Điều 1 (a gap below the highest listed number: the list is wrong,
    # not the citation). Coverage is complete and no change names Điều 1.
    articles = {**ARTICLES, "A801": [str(i) for i in range(2, 13)]}
    idx = world_index(fused_pack, events=[EV_B], changes=[ch("B802", ("5", None, None), "amended", "2022-01-01")],
                      parses=[OK_B], articles=articles)
    assert idx.article_state("A801", "1", on=ON).state != "absent"
    (c,) = idx.check_answer(f"Theo Điều 1 {A}, quy định như sau.", ON).citations
    assert c.flag != "phantom_article"


# REAL-9: fixed (strict xfail removed)
def test_a_gap_in_the_article_list_is_not_worded_as_missing_from_the_original(fused_pack) -> None:
    articles = {**ARTICLES, "A801": [str(i) for i in range(2, 13)]}
    idx = world_index(fused_pack, events=[EV_B], changes=[], parses=[("B802", "A801", "no_text")], articles=articles)
    av = idx.article_state("A801", "1", on=ON)
    assert av.state == "unverified"
    assert "không có Điều 1" not in av.text
