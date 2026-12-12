"""Article-level validity (v0.4): the rules of the evaluation, case by case, around the findings it fixes (the
fate of a unit from all its changes, one existence rule for both layers, a regulation issued with the document, the
answer's own words, the texts). Invented world only (tests/synth_articles.py)."""

from __future__ import annotations

import json

import polars as pl
import pytest

import tests.synth_articles as SA
from tests.synth_articles import (
    ON,
    amendment_parses,
    article_events,
    world_index,
    world_tables,
    write_article_pack,
)
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import read_manifest
from vn_legal_validity.types import ArticleIndexProtocol, CitationCheck, ValidityIndexProtocol

A = "Nghị định 801/2019/NĐ-CP"
B = "Nghị định 802/2021/NĐ-CP"
C = "Nghị định 803/2024/NĐ-CP"
EV_B = ("B802", "A801", "amended", "2022-01-01")
EV_C = ("C803", "A801", "amended", "2025-01-01")
OK_B = ("B802", "A801", "parsed")
OK_C = ("C803", "A801", "parsed")


def ch(acting: str, unit: tuple, op: str, date: str | None, acting_article: str | None = None,
       affected: str = "A801", attached: bool | None = None) -> tuple:
    row = (acting, affected, *(*unit, None, None)[:3], op, date, acting_article)
    return row if attached is None else (*row, attached)


def state(idx: ValidityIndex, unit: tuple, on: str = ON, doc: str = "A801") -> str:
    a, c, p = (*unit, None, None)[:3]
    return idx.article_state(doc, a, clause=c, point=p, on=on).state


def cite(idx: ValidityIndex, text: str, on: str = ON) -> CitationCheck:
    return next(c for c in idx.check_answer(text, on).citations if c.article)


# --------------------------------------------------------------------------------- one act repeals what it rewrites
@pytest.mark.parametrize("order", ["rewrite-first", "repeal-first"])
def test_an_act_that_rewrites_and_repeals_one_clause_leaves_it_amended_in_either_order(fused_pack, order) -> None:
    rows = [ch("B802", ("5", "2"), "amended", "2022-01-01", "1"), ch("B802", ("5", "2"), "repealed", "2022-01-01", "2")]
    idx = world_index(fused_pack, events=[EV_B], parses=[OK_B], changes=rows if order == "rewrite-first" else rows[::-1])
    av = idx.article_state("A801", "5", clause="2", on=ON)
    assert av.state == "amended" and [x.op for x in av.changes] == [x[5] for x in (rows if order == "rewrite-first"
                                                                                  else rows[::-1])]
    # the repeal of the replaced text is part of the rewrite: the line names the rewrite only
    assert av.text == f"khoản 2 Điều 5 {A} đã được sửa đổi, bổ sung từ 2022-01-01 (Điều 1 {B})"
    assert state(idx, ("5", "2"), "2021-12-31") == "in_force"


def test_one_act_that_repeals_an_article_and_rewrites_a_clause_of_it(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B], parses=[OK_B], changes=[
        ch("B802", ("5",), "repealed", "2022-01-01", "9"), ch("B802", ("5", "3"), "amended", "2022-01-01", "1")])
    # the act keeps khoản 3 in a new wording: the article exists in part (a caution), its other clauses are gone
    assert [state(idx, u) for u in (("5",), ("5", "3"), ("5", "2"))] == ["amended", "amended", "repealed"]


def test_one_act_that_repeals_an_article_and_a_clause_of_it_is_a_caution_for_the_article(fused_pack) -> None:
    # never plain drafting: an instruction read for the wrong target, or a renumbering read as a repeal (both seen in
    # real texts); the clause itself is repealed either way
    idx = world_index(fused_pack, events=[EV_B], parses=[OK_B], changes=[
        ch("B802", ("5", "3"), "repealed", "2022-01-01", "1"), ch("B802", ("5",), "repealed", "2022-01-01", "9")])
    assert [state(idx, u) for u in (("5",), ("5", "3"), ("5", "2"))] == ["unverified", "repealed", "repealed"]
    assert idx.article_state("A801", "5", clause="3", on=ON).text == (
        f"khoản 3 Điều 5 {A} bị bãi bỏ từ 2022-01-01 (Điều 1 {B})")      # the first repeal of the unit's stretch
    assert idx.article_state("A801", "5", on=ON).text == (
        f"Điều 5 {A} bị bãi bỏ từ 2022-01-01 (Điều 9 {B}), nhưng cũng có thay đổi khác từ 2022-01-01 (Điều 1 {B}); "
        "dữ liệu chưa cho biết Điều 5 còn hiệu lực không")


def test_a_blanket_rewording_by_the_repealing_act_brings_nothing_back(fused_pack) -> None:
    # "Thay thế cụm từ … tại … khoản 2 Điều 8; …" and "Bãi bỏ … Điều 8" in one act (a renaming sweep lists units the act
    # repeals): the repeal stands; a later act's rewording of the unit itself is a caution (the data contradicts it)
    same = world_index(fused_pack, events=[EV_B], parses=[OK_B], changes=[
        ch("B802", ("8", "2"), "wording", "2022-01-01", "1"), ch("B802", ("8",), "repealed", "2022-01-01", "2")])
    assert [state(same, u) for u in (("8",), ("8", "2"))] == ["repealed", "repealed"]
    later = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C], changes=[
        ch("B802", ("8",), "repealed", "2022-01-01", "2"), ch("C803", ("8", "2"), "wording", "2025-01-01", "1")])
    assert [state(later, u) for u in (("8",), ("8", "2"))] == ["amended", "amended"]


def test_an_own_later_date_separates_the_rewrite_from_the_repeal(fused_pack) -> None:
    # the act rewrites khoản 2 from 2022 and repeals it from a date of its own, 2024: two moments, the repeal stands
    idx = world_index(fused_pack, events=[EV_B], parses=[OK_B], changes=[
        ch("B802", ("5", "2"), "amended", "2022-01-01", "1"), ch("B802", ("5", "2"), "repealed", "2024-01-01", "2")])
    assert [state(idx, ("5", "2"), on) for on in ("2023-01-01", ON)] == ["amended", "repealed"]


# --------------------------------------------------------------------------------- acts with no order between them
def _tied(fused_pack, changes, acts=("F06", "F06B")) -> ValidityIndex:
    """F06, F06B (and F06C when named): issued on one day in the synthetic inputs, all in force from 2025-01-01."""
    return world_index(fused_pack, events=[(x, "A801", "amended", "2025-01-01") for x in acts],
                       parses=[(x, "A801", "parsed") for x in acts], changes=changes)


def test_a_tie_with_a_change_to_a_part_of_the_repealed_unit_is_a_caution(fused_pack) -> None:
    idx = _tied(fused_pack, [ch("F06", ("5",), "repealed", "2025-01-01", "1"),
                             ch("F06B", ("5", "3"), "amended", "2025-01-01", "2")])
    av = idx.article_state("A801", "5", on=ON)
    assert (av.state, av.complete) == ("unverified", True)
    assert av.text == (f"Điều 5 {A} bị bãi bỏ từ 2025-01-01 (Điều 1 Thông tư 6/2017/TT-BFA), nhưng cũng có thay đổi "
                       "khác từ 2025-01-01 (Điều 2 Thông tư 61/2017/TT-BFA); dữ liệu chưa cho biết Điều 5 còn hiệu lực "
                       "không")
    assert state(idx, ("5", "2")) == "repealed"            # a sibling clause: nothing can bring it back
    rep = idx.check_answer(f"Theo Điều 5 {A}.", ON)
    assert [c.flag for c in rep.citations] == ["article_unverified"] and rep.ok


def test_two_acts_that_repeal_on_the_same_day_repeal(fused_pack) -> None:
    idx = _tied(fused_pack, [ch("F06", ("5",), "repealed", "2025-01-01", "1"),
                             ch("F06B", ("5", "2"), "repealed", "2025-01-01", "2")])
    assert state(idx, ("5", "2")) == "repealed"


def test_three_tied_acts_and_a_later_repeal_that_settles_them(fused_pack) -> None:
    tie = [ch("F06", ("5",), "repealed", "2025-01-01", "1"), ch("F06B", ("5",), "amended", "2025-01-01", "2"),
           ch("F06C", ("5",), "repealed", "2025-01-01", "3")]
    acts = ("F06", "F06B", "F06C")
    t = world_tables(fused_pack, events=[(x, "A801", "amended", "2025-01-01") for x in acts] + [EV_B])
    docs = t["documents"]
    f06 = docs.filter(pl.col("doc_id") == "F06").with_columns(pl.lit("F06C").alias("doc_id"),
                                                              pl.lit("F06C").alias("vileon_id"),
                                                              pl.lit("62/2017/TT-BFA").alias("number"),
                                                              pl.lit("622017ttbfa").alias("number_key"))
    t["documents"] = pl.concat([docs, f06])
    for changes, want in ((tie, "unverified"), (tie + [ch("B802", ("5",), "repealed", "2025-03-01", "1")], "repealed")):
        t["article_events"] = article_events(changes)
        t["amendment_parses"] = amendment_parses([(x, "A801", "parsed") for x in (*acts, "B802")])
        idx = ValidityIndex(fused_pack, read_manifest(fused_pack), t, "vileon+vbpl")
        assert state(idx, ("5",), "2025-06-01") == want


# --------------------------------------------------------------------------------- changes the data cannot place
@pytest.mark.parametrize(("changes", "want"), [
    # a repeal, then a change to a part of the unit at an unknown date: may come after it
    ([ch("B802", ("5",), "repealed", "2022-01-01", "1"), ch("G807", ("5", "3"), "amended", None, "2")], "unverified"),
    # an amendment, and a repeal at an unknown date: may be in force, may come after
    ([ch("B802", ("5",), "amended", "2022-01-01", "1"), ch("G807", ("5",), "repealed", None, "2")], "unverified"),
    # a repeal, and another repeal at an unknown date: repealed either way
    ([ch("B802", ("5",), "repealed", "2022-01-01", "1"), ch("G807", ("5",), "repealed", None, "2")], "repealed"),
    # a repealed clause, and a rewording of its article at an unknown date: rewording brings nothing back
    ([ch("B802", ("5", "2"), "repealed", "2022-01-01", "1"), ch("G807", ("5",), "wording", None, "2")], "repealed"),
], ids=["repeal+unplaced-part", "amend+unplaced-repeal", "repeal+unplaced-repeal", "repeal+unplaced-wording"])
def test_a_change_that_cannot_be_placed(fused_pack, changes, want) -> None:
    idx = world_index(fused_pack, events=[EV_B, ("G807", "A801", "amended", None)], changes=changes,
                      parses=[OK_B, ("G807", "A801", "parsed")])
    unit = (changes[0][2], changes[0][3])
    av = idx.article_state("A801", unit[0], clause=unit[1], on=ON)
    assert (av.state, av.complete) == (want, False)


def test_an_untouched_unit_with_a_repeal_of_unknown_date(fused_pack) -> None:
    idx = world_index(fused_pack, events=[("G807", "A801", "amended", None)], parses=[("G807", "A801", "parsed")],
                      changes=[ch("G807", ("5",), "repealed", None, "2")])
    av = idx.article_state("A801", "5", on=ON)
    # G807 has no issue date in any source: the line says so (D8)
    assert av.state == "unverified" and av.text == (f"Điều 5 {A} bị bãi bỏ (Điều 2 Nghị định 807/2024/NĐ-CP, chưa rõ "
                                                    f"ngày hiệu lực, chưa có ngày ban hành trong dữ liệu, có thể là dự "
                                                    f"thảo); dữ liệu chưa cho biết việc bãi bỏ đã có hiệu lực tại ngày "
                                                    f"{ON} chưa")


# --------------------------------------------------------------------------------- undated changes and their act's date
def test_an_undated_act_counts_for_coverage_from_its_effective_date(fused_pack) -> None:
    from tests.test_f_sem_core import _with_metadata

    # E805 (issued 2023-05-01) has no effective date but the adopter's metadata gives 2023-07-01; it is not known
    # article by article: Điều 9 is verified until then, unverified from then on
    idx = _with_metadata(fused_pack, doc_id="E805", effective="2023-07-01", events=[("E805", "A801", "amended", None)],
                         changes=[ch("E805", ("5",), "amended", None, "3")], parses=[("E805", "A801", "no_text")])
    assert [state(idx, ("9",), on) for on in ("2023-06-01", "2023-07-01")] == ["in_force", "unverified"]
    assert idx.article_changes("A801", until="2023-06-30") == []
    assert [c.change_id for c in idx.article_changes("A801", until="2023-07-01")] == ["E805:0001"]


# --------------------------------------------------------------------------------- acts issued before the document
def test_an_act_issued_and_in_force_before_the_document_never_amends_it(fused_pack) -> None:
    # H814 (issued 2015-05-01, in force 2015-07-01) cannot amend A801 (issued 2019-12-30): its event and its article
    # changes are left out at the article level; the document-level history still lists the event
    idx = world_index(fused_pack, events=[("H814", "A801", "amended", "2015-07-01", "vbpl"), EV_B],
                      changes=[ch("H814", ("3",), "repealed", "2015-07-01", "1")], parses=[OK_B])
    av = idx.article_state("A801", "3", on=ON)
    assert (av.state, av.complete, av.unparsed, av.changes) == ("in_force", True, (), ())
    assert idx.article_changes("A801") == []
    assert [e.acting_doc_id for e in idx.amendments("A801")] == ["H814", "B802"]
    # a document with no partial status of its own: verified unchanged
    plain = world_index(fused_pack, events=[("H814", "L811", "amended", "2015-07-01", "vbpl")], changes=[], parses=[])
    assert plain.article_state("L811", "3", on=ON).state == "in_force"


def test_an_act_whose_issue_date_precedes_the_document_but_its_date_does_not_is_kept(fused_pack) -> None:
    # a record whose issue date is a typo (vbpl.vn: a 2025 decision "issued" 2001-01-01) still amends: its date counts
    idx = world_index(fused_pack, events=[("H814", "A801", "amended", "2022-01-01", "vbpl")], changes=[],
                      parses=[("H814", "A801", "no_text")])
    assert idx.article_state("A801", "3", on=ON).unparsed == ("H814",)


# --------------------------------------------------------------------------------- the article list and its gaps
@pytest.mark.parametrize(("listed", "cited", "want"), [
    ([1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12], "5", "in_force"),          # a gap in the middle: the text has it
    ([2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12], "1", "in_force"),          # the list starts at Điều 2 (1,715 real documents)
    (list(range(1, 13)), "13", "absent"),                            # above the highest: absent
    (list(range(1, 13)), "0", "absent"),                             # no Điều 0
    (list(range(1, 13)), "13a", "absent"),                           # a letter on a number the list does not have
    (list(range(1, 13)), "9a", "unverified"),                        # a letter on a listed number: never absent (D2)
])
def test_existence_from_the_article_list(fused_pack, listed, cited, want) -> None:
    articles = {**SA.ARTICLES, "A801": [str(i) for i in listed]}
    for files in (True, False):           # one rule for both layers (Layer 1: no amending act by the date here)
        idx = world_index(fused_pack, events=[EV_B], changes=[] if files else None, parses=[OK_B] if files else None,
                          articles=articles)
        av = idx.article_state("A801", cited, on="2021-06-01" if not files else ON)
        assert av.state == want, files
        assert ("không có Điều" not in av.text) is (want != "absent")
        assert (cite(idx, f"Theo Điều {cited} {A}.", av.on).flag == "phantom_article") is (want == "absent")


def test_a_gap_in_an_attachment_list(fused_pack, monkeypatch) -> None:
    # the regulation issued with the decision has its own list (Điều 1-20, Điều 17 missing): Điều 17 is a gap there
    monkeypatch.setattr(SA, "ANNEX", {"A801": [str(i) for i in range(1, 21) if i != 17]})
    idx = world_index(fused_pack, events=[EV_B], changes=[], parses=[OK_B])
    assert [state(idx, (a,)) for a in ("17", "21")] == ["in_force", "absent"]


def test_a_lettered_article_is_never_worded_as_missing_from_the_original(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], changes=[], parses=[OK_B, ("C803", "A801", "no_text")])
    av = idx.article_state("A801", "9a", on=ON)
    assert av.state == "unverified" and av.text == (f"Văn bản đã được sửa đổi một phần ({B} từ 2022-01-01; {C} từ "
                                                    f"2025-01-01); dữ liệu chưa cho biết {A} có Điều 9a không")
    plain = world_index(fused_pack, changes=[], parses=[])
    assert plain.article_state("L811", "3a", on=ON).text == ("Dữ liệu chưa cho biết Luật Mẫu Tổ chức 811/2017/QH14 có "
                                                             "Điều 3a không")


def test_a_listed_article_added_later_is_never_not_yet_but_a_clause_is(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C], changes=[
        ch("C803", ("7",), "added", "2025-01-01", "52"), ch("C803", ("7", "9"), "added", "2025-01-01", "52")])
    assert [state(idx, u, "2023-01-01") for u in (("7",), ("7", "2"), ("7", "9"))] == ["in_force", "in_force",
                                                                                         "not_yet"]


# --------------------------------------------------------------------------------- a regulation issued with the document
def test_a_change_to_a_low_article_of_the_attached_regulation_is_a_caution(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C], changes=[
        ch("C803", ("2",), "repealed", "2025-01-01", "1", attached=True),
        ch("C803", ("3", "1"), "amended", "2025-01-01", "1", attached=True),
        ch("C803", ("7",), "repealed", "2025-01-01", "1", attached=True)])
    two = idx.article_state("A801", "2", on=ON)
    assert (two.state, two.complete) == ("unverified", True) and [c.attached for c in two.changes] == [True]
    assert two.text == (f"Điều 2 của văn bản ban hành kèm theo {A} bị bãi bỏ từ 2025-01-01 (Điều 1 {C}); cần xác "
                        f"định Điều 2 được dẫn chiếu là của chính {A} hay của văn bản ban hành kèm theo")
    assert state(idx, ("3",)) == "unverified" and state(idx, ("7",)) == "repealed"     # above Điều 5: as any other
    rep = idx.check_answer(f"Theo Điều 2 {A}, quy định mẫu.", ON)
    [c] = rep.citations
    assert c.flag == "article_unverified" and rep.ok and c.suggestion.endswith(": kiểm tra trước khi dẫn chiếu.")


def test_an_attached_article_added_later_is_never_a_phantom(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C],
                      changes=[ch("C803", ("4a",), "added", "2025-01-01", "1", attached=True)])
    early = cite(idx, f"Theo Điều 4a {A}.", "2023-01-01")
    assert early.flag == "article_unverified" and early.article_validity.state == "unverified"


def test_the_documents_own_change_and_the_regulations_on_one_number(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C], changes=[
        ch("B802", ("2",), "amended", "2022-01-01", "1"),
        ch("C803", ("2",), "repealed", "2025-01-01", "1", attached=True)])
    av = idx.article_state("A801", "2", on=ON)
    assert av.state == "unverified" and av.text == (
        f"Điều 2 {A} đã được sửa đổi, bổ sung từ 2022-01-01 (Điều 1 {B}); Điều 2 của văn bản ban hành kèm theo {A} bị "
        f"bãi bỏ từ 2025-01-01 (Điều 1 {C}); cần xác định Điều 2 được dẫn chiếu là của chính {A} hay của văn bản "
        "ban hành kèm theo")


def test_the_attached_column_is_optional_and_read_leniently(fused_pack) -> None:
    t = world_tables(fused_pack, events=[EV_C])
    t["article_events"] = article_events([ch("C803", ("2",), "repealed", "2025-01-01", "1")]).with_columns(
        pl.lit("TRUE").alias("attached"))
    t["amendment_parses"] = amendment_parses([OK_C])
    idx = ValidityIndex(fused_pack, read_manifest(fused_pack), t, "vileon+vbpl")
    assert state(idx, ("2",)) == "unverified"
    t["article_events"] = t["article_events"].drop("attached")
    assert state(ValidityIndex(fused_pack, read_manifest(fused_pack), t, "vileon+vbpl"), ("2",)) == "repealed"


# --------------------------------------------------------------------------------- the answer's own words
@pytest.mark.parametrize(("text", "flag"), [
    (f"Điều 6 {A} bị bãi bỏ bởi {C}.", "superseded_mention"),
    (f"Điều 6 {A}, nay đã bị bãi bỏ, từng quy định mức phạt mẫu.", "superseded_mention"),
    (f"Điều 6 {A} không còn hiệu lực.", "superseded_mention"),
    (f"Trước đây Điều 6 {A} quy định mức phạt mẫu, nay thay thế bằng Điều 52 {C}.", "superseded_mention"),
    (f"Điều 6 {A} chưa bị bãi bỏ.", "article_repealed"),
    (f"Điều 6 {A} bị bãi bỏ một phần.", "article_repealed"),
    (f"Theo Điều 6 {A}, mức phạt là mẫu; Điều 7 {A} đã bị bãi bỏ.", "article_repealed"),
], ids=["bi-bai-bo-boi", "nay-da", "khong-con", "transition-to-the-repealing-act", "negated", "partly", "elsewhere"])
def test_a_repeal_the_answer_states(fused_pack, text, flag) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C],
                      changes=[ch("C803", ("6",), "repealed", "2025-01-01", "52")])
    c = cite(idx, text)
    assert (c.article, c.flag) == ("6", flag)
    assert c.article_validity.state == "repealed"          # the data's verdict is kept either way


# --------------------------------------------------------------------------------- acknowledgments
def test_an_acknowledgment_keeps_the_article_facts(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C], changes=[
        ch("B802", ("5",), "repealed", "2022-01-01", "1"), ch("C803", ("5",), "added", "2025-01-01", "52")])
    plain = cite(idx, f"Theo Điều 5 {A}, quy định mẫu.").article_validity
    acked = cite(idx, f"Theo Điều 5 {A} (được bổ sung bởi {C}), quy định mẫu.")
    assert acked.article_validity == plain
    assert acked.flag == "article_amended"                 # a repeal in the unit's history is never excused


def test_prose_after_a_citation_is_no_acknowledgment(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B], parses=[OK_B], changes=[ch("B802", ("5",), "amended", "2022-01-01")])
    assert cite(idx, f"Theo Điều 5 {A} bổ sung thêm quy định về {B}.").flag == "article_amended"


def test_a_name_with_nam_is_found_in_the_fused_profiles_only(fused_pack) -> None:
    text = "Theo Điều 3 Luật Mẫu Tổ chức năm 2017, quy định mẫu."
    fused = world_index(fused_pack, changes=[], parses=[])
    vileon = world_index(fused_pack, profile="vileon", changes=None, parses=None)
    assert cite(fused, text).start == text.index("Điều 3")
    assert cite(vileon, text).start == -1                   # profile vileon keeps v0.3's spans


# --------------------------------------------------------------------------------- the texts
@pytest.mark.parametrize(("doc", "on", "unit", "line"), [
    ("A801", "2019-12-31", ("5", "2"), "văn bản chưa có hiệu lực tại ngày 2019-12-31, nên khoản này cũng theo hiệu lực "
                                       "của văn bản"),
    ("A801", "2019-06-01", ("5", "2", "a"), "văn bản chưa được ban hành tại ngày 2019-06-01, nên điểm này cũng theo "
                                            "hiệu lực của văn bản"),
    ("X813", ON, ("1",), "chưa xác định được hiệu lực của văn bản tại ngày 2025-06-01, nên điều này cũng theo hiệu lực "
                         "của văn bản"),
    ("H814", ON, ("1",), "văn bản không còn hiệu lực tại ngày 2025-06-01, nên điều này cũng theo hiệu lực của văn bản"),
])
def test_the_line_of_a_document_not_in_force(fused_pack, doc, on, unit, line) -> None:
    idx = world_index(fused_pack, changes=[], parses=[])
    av = idx.article_state(doc, unit[0], clause=(unit + (None, None))[1], point=(unit + (None, None))[2], on=on)
    assert av.state == "not_applicable" and av.text.endswith(line)


def test_a_repealed_unit_brought_back_by_a_rewrite_of_its_article(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C], changes=[
        ch("B802", ("5", "2"), "repealed", "2022-01-01", "1"), ch("C803", ("5",), "amended", "2025-01-01", "52")])
    assert idx.article_state("A801", "5", clause="2", on=ON).text == (
        f"khoản 2 Điều 5 {A} bị bãi bỏ từ 2022-01-01 (Điều 1 {B}), sau đó Điều 5 được sửa đổi, bổ sung từ 2025-01-01 "
        f"(Điều 52 {C})")


def test_an_act_listed_under_two_records_is_named_once() -> None:
    items = [("Nghị định 22/2033/NĐ-CP", "2033-05-12"), ("Nghị định 22/2033/NĐ-CP (1)", "2033-05-12"),
             ("Nghị định 39/2036/NĐ-CP", "2036-01-25")]
    assert ValidityIndex._acts_list(items, by_number=True) == (
        "(Nghị định 22/2033/NĐ-CP từ 2033-05-12; Nghị định 39/2036/NĐ-CP từ 2036-01-25)")
    assert ValidityIndex._acts_list(items).count("22/2033") == 2       # a unit's own changes: as written


# --------------------------------------------------------------------------------- annotate (O14)
def test_annotate_gives_a_hit_naming_an_article_its_verdict(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C], changes=[ch("C803", ("6",), "repealed", "2025-01-01",
                                                                            "52")])
    hits = [{"ref": f"Điều 6 {A}", "id": 1}, {"ref": A, "id": 2}, {"ref": f"khoản 2 Điều 9 {A}", "id": 3}]
    six, doc, nine = idx.annotate(hits, ON)
    assert six.article_validity.state == "repealed" and six.resolution.doc_id == "A801"
    assert six.badge == (f"[Hiệu lực tại {ON}: {six.validity.text}; Điều 6 {A} bị bãi bỏ từ 2025-01-01 (Điều 52 "
                         f"{C})]")
    assert doc.article_validity is None and doc.badge == f"[Hiệu lực tại {ON}: {doc.validity.text}]"
    assert nine.article_validity.state == "in_force" and nine.validity.state == "in_force"
    assert [h.hit["id"] for h in idx.annotate(hits, ON, policy="filter")] == [1, 2, 3]   # the policy: documents
    for other in (world_index(fused_pack, events=[EV_C], changes=None, parses=None),
                  world_index(fused_pack, profile="vileon", events=[EV_C], changes=None, parses=None)):
        [hit] = other.annotate([f"Điều 6 {A}"], ON)                  # Layer 1, profile vileon: the document alone
        assert hit.article_validity is None and hit.badge == f"[Hiệu lực tại {ON}: {hit.validity.text}]"


# --------------------------------------------------------------------------------- profile vileon and the protocol
def test_profile_vileon_has_no_article_level_anywhere(fused_pack, tmp_path, capsys) -> None:
    from vn_legal_validity.adapters._common import article_of
    from vn_legal_validity.cli import main

    pack = write_article_pack(fused_pack, tmp_path / "p", events=[EV_C], parses=[OK_C],
                              changes=[ch("C803", ("6",), "repealed", "2025-01-01", "52")])
    v = ValidityIndex.load(pack, profile="vileon")
    with pytest.raises(ValueError, match="no article level"):
        v.article_state("A801", "6", on=ON)
    assert article_of(v, "A801", "6", None, None, ON) is None
    assert main(["state", "--pack", str(pack), "--profile", "vileon", "--on", ON, "--json", f"Điều 6 {A}"]) == 0
    assert "article" not in json.loads(capsys.readouterr().out)            # v0.3's output
    fused = ValidityIndex.load(pack)
    assert article_of(fused, "A801", "6", None, None, ON).state == "repealed"


def test_the_protocols() -> None:
    from tests.test_f_cons_core import Index032

    idx_like = Index032()
    assert isinstance(idx_like, ValidityIndexProtocol) and not isinstance(idx_like, ArticleIndexProtocol)


def test_the_index_is_an_article_index(fused_pack) -> None:
    idx = world_index(fused_pack, changes=[], parses=[])
    assert isinstance(idx, ValidityIndexProtocol) and isinstance(idx, ArticleIndexProtocol)
