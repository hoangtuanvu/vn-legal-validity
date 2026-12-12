"""Findings of the fuzzing runs, core area: transformed answers checked on the synthetic article world
(tests/synth_articles.py; every document, number and change is invented).

Every test is a strict xfail: it states what a meaning-preserving transform of an answer must keep and fails on the
base."""

from __future__ import annotations

import pytest

from tests.synth_articles import ON, world_index
from vn_legal_validity.index import ValidityIndex

A = "Nghị định 801/2019/NĐ-CP"
EV_B = ("B802", "A801", "amended", "2022-01-01")
OK_B = ("B802", "A801", "parsed")


def repealed_world(fused_pack) -> ValidityIndex:
    """Điều 6 of A801 repealed from 2022-01-01 by Điều 3 of B802, the only amending act, known article by article."""
    return world_index(fused_pack, events=[EV_B], parses=[OK_B],
                       changes=[("B802", "A801", "6", None, None, "repealed", "2022-01-01", "3")])


def flags(idx: ValidityIndex, answer: str) -> list[tuple[str | None, str]]:
    return [(c.article, c.flag) for c in idx.check_answer(answer, ON).citations]


# FZ-10: the fused reading drops the article when markup, a separator or a connector word stands between the unit
# and its law: Markdown emphasis or code around either part, the law in brackets after the unit, a dash, quotes around
# the law or the unit, "tại"/"thuộc"/"trong" (as natural as "của", which is read). The citation is then the bare
# document, `ok` while it is in force, so a repealed article passes and `check` exits 0. Real pack (final, profile
# vileon+vbpl): of 2,058 citations of 600 answers, 2,053 lose their article under each such form (44 article_repealed
# and 26 phantom_article become ok); 25 of the 600 reports turn from failing to ok.
@pytest.mark.parametrize("answer", [
    f"Theo Điều 6 **{A}**, người vi phạm bị xử phạt.",
    f"Theo **Điều 6** {A}, người vi phạm bị xử phạt.",
    f"Theo Điều 6 *{A}*, người vi phạm bị xử phạt.",
    f"Theo Điều 6 `{A}`, người vi phạm bị xử phạt.",
    f"Theo Điều 6 ({A}), người vi phạm bị xử phạt.",
    f"Theo Điều 6 - {A}, người vi phạm bị xử phạt.",
    f"Theo Điều 6 “{A}”, người vi phạm bị xử phạt.",
    f"Theo “Điều 6” {A}, người vi phạm bị xử phạt.",
    f"Theo Điều 6 tại {A}, người vi phạm bị xử phạt.",
    f"Theo Điều 6 thuộc {A}, người vi phạm bị xử phạt.",
    f"Theo Điều 6 trong {A}, người vi phạm bị xử phạt.",
], ids=["bold-law", "bold-unit", "italic-law", "code-law", "law-in-brackets", "dash", "quoted-law", "quoted-unit",
        "tai", "thuoc", "trong"])
def test_a_repealed_article_cited_with_markup_or_a_separator_stays_stale(fused_pack, answer: str) -> None:
    idx = repealed_world(fused_pack)
    assert flags(idx, f"Theo Điều 6 {A}, người vi phạm bị xử phạt.") == [("6", "article_repealed")]
    assert flags(idx, answer) == [("6", "article_repealed")]


# FZ-11: full-width digits are digits to the citation patterns but are never normalized: the number reaches the
# vendored docnum_key as "801８０１/２０１９/ND-CP" and resolves to nothing, so a repealed article is `not_found` and
# the report is ok. Real pack: every one of 2,058 citations is lost; 438 of 600 reports change.
def test_full_width_digits_cite_the_same_article(fused_pack) -> None:
    idx = repealed_world(fused_pack)
    wide = str.maketrans("0123456789", "０１２３４５６７８９")
    assert flags(idx, f"Theo Điều 6 {A}, quy định như sau.".translate(wide)) == [("6", "article_repealed")]


# FZ-12: profile vileon (D4: no article-level output anywhere, REST included; 0.3.2 had no such fields) reads and
# emits the clause and point of each citation: CitationCheck.clause/.point, REST /v1/check's per-citation "clause" and
# "point", and the LangChain report_to_dict carry them. Real: published pack, profile vileon, the 600 base answers:
# /v1/check gives 1,199 of 2,058 citations a clause and 348 a point (0.3.2's /v1/check had neither key).
def test_profile_vileon_emits_no_clause_or_point(fused_pack) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    idx = world_index(fused_pack, profile="vileon", events=[EV_B], changes=None, parses=None)
    answer = f"Theo điểm a khoản 2 Điều 6 {A}, người vi phạm bị xử phạt."
    body = TestClient(create_app(idx)).post("/v1/check", json={"answer": answer, "on": ON}).json()
    assert body["citations"][0]["article"] == "6"
    assert (body["citations"][0]["clause"], body["citations"][0]["point"]) == (None, None)
    c = idx.check_answer(answer, ON).citations[0]
    assert (c.article, c.clause, c.point) == ("6", None, None)
