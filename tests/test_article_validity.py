"""Article-level validity (v0.4): the semantics on a synthetic world (tests/synth_articles.py) - units x relations x
operations x dates x sequences x coverage x existence x act groups -, Layer 1 without the article files, the texts,
and every consumer: the check, state and audit commands, selftest, MCP, REST and the LangChain middleware."""

from __future__ import annotations

import io
import json

import polars as pl
import pytest

from tests.synth_articles import ON, world_index, world_tables, write_article_pack
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import PackError, read_manifest
from vn_legal_validity.types import (
    ARTICLE_STALE_FLAGS,
    CAUTION_FLAGS,
    STALE_FLAGS,
    CitationCheck,
    CitationReport,
    Resolution,
)

A = "Nghị định 801/2019/NĐ-CP"
EV_B = ("B802", "A801", "amended", "2022-01-01")
EV_C = ("C803", "A801", "amended", "2025-01-01")
OK_B = ("B802", "A801", "parsed")
OK_C = ("C803", "A801", "parsed")


def ch(acting: str, unit: tuple, op: str, date: str | None, acting_article: str | None = None,
       affected: str = "A801") -> tuple:
    return (acting, affected, *unit, op, date, acting_article)


def cite(idx: ValidityIndex, text: str, on: str = ON) -> CitationCheck:
    (c,) = idx.check_answer(text, on).citations
    return c


# --------------------------------------------------------------------------------------------- units x relations x ops
CITED = {"article": ("5", None, None), "clause": ("5", "2", None), "point": ("5", "2", "a"),
         "point_under_article": ("5", None, "a")}
# how each change unit relates to each cited unit: "a" ancestor or self, "d" descendant, "-" disjoint (written out by
# hand, independently of the code)
RELATION = {
    ("5", None, None): {"article": "a", "clause": "a", "point": "a", "point_under_article": "a"},
    ("5", "2", None): {"article": "d", "clause": "a", "point": "a", "point_under_article": "-"},
    ("5", "2", "a"): {"article": "d", "clause": "d", "point": "a", "point_under_article": "-"},
    ("5", None, "a"): {"article": "d", "clause": "-", "point": "-", "point_under_article": "a"},
    ("5", "3", None): {"article": "d", "clause": "-", "point": "-", "point_under_article": "-"},
    ("5", "2", "b"): {"article": "d", "clause": "d", "point": "-", "point_under_article": "-"},
    ("5", None, "b"): {"article": "d", "clause": "-", "point": "-", "point_under_article": "-"},
    ("6", None, None): {"article": "-", "clause": "-", "point": "-", "point_under_article": "-"},
    ("6", "2", None): {"article": "-", "clause": "-", "point": "-", "point_under_article": "-"},
}


@pytest.mark.parametrize("op", ["amended", "added", "repealed", "wording"])
@pytest.mark.parametrize("unit", list(RELATION), ids=lambda u: "-".join(x or "_" for x in u))
def test_units_relations_and_operations(fused_pack, unit, op) -> None:
    idx = world_index(fused_pack, events=[EV_B], changes=[ch("B802", unit, op, "2022-01-01", "1")], parses=[OK_B])
    for name, (a, c, p) in CITED.items():
        av = idx.article_state("A801", a, clause=c, point=p, on=ON)
        rel = RELATION[unit][name]
        want = {"a": "repealed" if op == "repealed" else "amended", "d": "amended", "-": "in_force"}[rel]
        assert (av.state, av.complete, av.unparsed) == (want, True, ()), (name, rel)
        assert [x.change_id for x in av.changes] == ([] if rel == "-" else ["B802:0001"])
        # the citation's flag follows the state; a descendant change never repeals the cited unit
        text = f"Theo {' '.join(x for x in (f'điểm {p}' if p else '', f'khoản {c}' if c else '') if x)} Điều {a} {A}."
        flag = cite(idx, " ".join(text.split())).flag
        assert flag == {"repealed": "article_repealed", "amended": "article_amended", "in_force": "ok"}[want], name


def test_a_point_directly_under_an_article_is_contained_only_by_the_article(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B], changes=[ch("B802", ("5", "1", "a"), "repealed", "2022-01-01")],
                      parses=[OK_B])
    assert idx.article_state("A801", "5", point="a", on=ON).state == "in_force"   # (5, -, a) vs (5, 1, a): disjoint
    assert idx.article_state("A801", "5", clause="1", point="a", on=ON).state == "repealed"


# --------------------------------------------------------------------------------------------- dates
@pytest.mark.parametrize(("acting", "event_date", "change_date", "want"), [
    ("C803", "2025-05-31", "2025-05-31", "repealed"),     # effective before the date
    ("C803", ON, ON, "repealed"),                         # effective on the date
    ("C803", "2025-06-02", "2025-06-02", "in_force"),     # effective after: not yet
    ("E805", None, None, "repealed"),                     # undated; its act was issued 2023-05-01, before the date
    ("F806", None, None, "in_force"),                     # undated; its act was issued 2026-02-01, after the date
    ("G807", None, None, "unverified"),                   # undated, and its act has no issue date: cannot be placed
])
def test_dates_before_on_and_after_the_date_and_undated_changes(fused_pack, acting, event_date, change_date,
                                                                 want) -> None:
    idx = world_index(fused_pack, events=[(acting, "A801", "amended", event_date)],
                      changes=[ch(acting, ("5", None, None), "repealed", change_date, "3")],
                      parses=[(acting, "A801", "parsed")])
    av = idx.article_state("A801", "5", on=ON)
    assert av.state == want
    assert av.complete is (want != "unverified")
    if acting == "E805":    # an undated change is named without a date, and never makes a verified ok
        assert av.text == f"Điều 5 {A} bị bãi bỏ (Điều 3 Nghị định 805/2023/NĐ-CP, chưa rõ ngày hiệu lực)"
    if acting == "G807":
        assert av.unparsed == ("G807",) and "chưa rõ ngày hiệu lực" in av.text


def test_an_undated_amending_act_issued_by_the_date_counts_for_coverage(fused_pack) -> None:
    # E805 (undated, issued 2023-05-01) amends the document but is not known article by article: Điều 9 unverified
    idx = world_index(fused_pack, events=[EV_B, ("E805", "A801", "amended", None)],
                      changes=[ch("B802", ("5", None, None), "amended", "2022-01-01")], parses=[OK_B])
    av = idx.article_state("A801", "9", on=ON)
    assert (av.state, av.unparsed) == ("unverified", ("E805",))
    assert av.text == ("Văn bản đã được sửa đổi một phần (Nghị định 805/2023/NĐ-CP, chưa rõ ngày hiệu lực); dữ liệu "
                       "chưa cho biết Điều 9 có bị thay đổi không")
    assert idx.article_state("A801", "9", on="2023-01-01").state == "in_force"    # E805 not issued yet


# --------------------------------------------------------------------------------------------- sequences
def test_repeal_then_re_add(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5", None, None), "repealed", "2022-01-01", "1"),
                               ch("C803", ("5", None, None), "added", "2025-01-01", "52")])
    assert idx.article_state("A801", "5", on="2021-06-01").state == "in_force"
    assert idx.article_state("A801", "5", on="2023-01-01").state == "repealed"
    av = idx.article_state("A801", "5", on=ON)
    assert av.state == "amended" and [x.op for x in av.changes] == ["repealed", "added"]
    # SEM-12: the repeal is named as a repeal, the re-add after it
    assert av.text == (f"Điều 5 {A} bị bãi bỏ từ 2022-01-01 (Điều 1 Nghị định 802/2021/NĐ-CP), sau đó được bổ sung "
                       "lại từ 2025-01-01 (Điều 52 Nghị định 803/2024/NĐ-CP)")


def test_amend_twice(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5", None, None), "amended", "2022-01-01", "1"),
                               ch("C803", ("5", None, None), "amended", "2025-01-01", "52")])
    c = cite(idx, f"Theo Điều 5 {A}, quy định mẫu được áp dụng.")
    assert c.flag == "article_amended" and len(c.article_validity.changes) == 2
    assert c.suggestion == (f"Điều 5 {A} đã được sửa đổi, bổ sung (Điều 1 Nghị định 802/2021/NĐ-CP từ 2022-01-01; "
                            "Điều 52 Nghị định 803/2024/NĐ-CP từ 2025-01-01): dẫn chiếu nội dung đã sửa đổi.")
    assert cite(idx, f"Theo Điều 5 {A}.", "2023-01-01").suggestion == (
        f"Điều 5 {A} đã được sửa đổi, bổ sung từ 2022-01-01 (Điều 1 Nghị định 802/2021/NĐ-CP): dẫn chiếu nội dung đã "
        "sửa đổi.")


def test_amend_then_the_document_ended(fused_pack) -> None:
    idx = world_index(fused_pack, events=[("B802", "H814", "amended", "2022-01-01")],
                      changes=[ch("B802", ("5", None, None), "amended", "2022-01-01", affected="H814")],
                      parses=[("B802", "H814", "parsed")])
    assert cite(idx, "Theo Điều 5 Nghị định 814/2015/NĐ-CP.", "2023-01-01").flag == "article_amended"
    c = cite(idx, "Theo Điều 5 Nghị định 814/2015/NĐ-CP.")
    assert c.flag == "ended" and c.article_validity.state == "not_applicable"    # the document decides
    assert c.article_validity.document.state == "ended" and "không còn hiệu lực" in c.article_validity.text
    assert idx.article_state("H814", "5", on=ON).state == "not_applicable"


def test_a_later_change_to_a_part_of_a_repealed_article_brings_that_part_back(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5", None, None), "repealed", "2022-01-01"),
                               ch("C803", ("5", "3", None), "added", "2025-01-01")])
    assert idx.article_state("A801", "5", on=ON).state == "amended"
    assert idx.article_state("A801", "5", clause="2", on=ON).state == "repealed"
    assert idx.article_state("A801", "5", clause="3", on=ON).state == "amended"
    assert idx.article_state("A801", "5", on="2023-01-01").state == "repealed"


def test_a_repealed_clause_whose_article_is_later_rewritten_is_amended(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5", "2", None), "repealed", "2022-01-01"),
                               ch("C803", ("5", None, None), "amended", "2025-01-01")])
    assert idx.article_state("A801", "5", clause="2", on="2023-01-01").state == "repealed"
    assert idx.article_state("A801", "5", clause="2", on=ON).state == "amended"


def test_rewording_the_article_or_the_repealing_acts_own_change_keeps_a_repealed_clause_repealed(fused_pack) -> None:
    """A wording change replaces words in a unit's text and adds no unit; and an act that repeals a clause and also
    changes the article holding it does both: neither brings the clause back (a later act's rewrite of the article
    does, as above). The suggestion and the repair prompt name the repeal, not the later change."""
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5", "2", None), "repealed", "2022-01-01", "3"),
                               ch("B802", ("5", None, None), "amended", "2022-01-01", "4"),
                               ch("C803", ("5", None, None), "wording", "2025-01-01", "9")])
    av = idx.article_state("A801", "5", clause="2", on=ON)
    assert av.state == "repealed" and [c.op for c in av.changes] == ["repealed", "amended", "wording"]
    rep = idx.check_answer(f"Theo khoản 2 Điều 5 {A}.", ON)
    [c] = rep.citations
    assert c.flag == "article_repealed"
    assert c.suggestion == f"Khoản 2 Điều 5 {A} bị bãi bỏ từ 2022-01-01 (Điều 3 Nghị định 802/2021/NĐ-CP)."
    assert "- khoản 2 Điều 5 Nghị định 801/2019/NĐ-CP: bị bãi bỏ từ 2022-01-01 (Điều 3 Nghị định 802/2021/NĐ-CP)." \
        in (idx.repair_prompt(rep) or "")
    # the clause itself reworded later: the data contradicts the repeal, so it is a caution, never stale
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5", "2", None), "repealed", "2022-01-01"),
                               ch("C803", ("5", "2", None), "wording", "2025-01-01")])
    assert idx.article_state("A801", "5", clause="2", on=ON).state == "amended"


# --------------------------------------------------------------------------------------------- coverage
@pytest.mark.parametrize(("status_c", "want", "unparsed"), [
    ("parsed", "in_force", ()), ("partial", "unverified", ("C803",)), ("no_text", "unverified", ("C803",)),
    ("no_items", "unverified", ("C803",)), ("unresolved", "unverified", ("C803",)), (None, "unverified", ("C803",)),
    ("something_new", "unverified", ("C803",)),
])
def test_coverage(fused_pack, status_c, want, unparsed) -> None:
    parses = [OK_B] + ([("C803", "A801", status_c)] if status_c else [])
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=parses,
                      changes=[ch("B802", ("5", None, None), "amended", "2022-01-01")])
    av = idx.article_state("A801", "9", on=ON)
    assert (av.state, av.complete, av.unparsed) == (want, want == "in_force", unparsed)
    if want == "unverified":     # only the act not known article by article is named
        assert av.text == ("Văn bản đã được sửa đổi một phần (Nghị định 803/2024/NĐ-CP từ 2025-01-01); dữ liệu chưa "
                           "cho biết Điều 9 có bị thay đổi không")
    # a relevant change found is the verdict whatever the coverage
    assert idx.article_state("A801", "5", on=ON).state == "amended"


def test_a_pair_listed_twice_keeps_the_less_certain_status(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B], changes=[], parses=[OK_B, ("B802", "A801", "partial")])
    assert idx.article_state("A801", "9", on=ON).state == "unverified"


def test_a_partial_status_without_any_amending_event_is_incomplete(fused_pack) -> None:
    for files in (True, False):
        idx = world_index(fused_pack, changes=[] if files else None, parses=[] if files else None)
        av = idx.article_state("P812", "1", on=ON)
        assert (av.state, av.complete, av.unparsed) == ("unverified", False, ())
        assert av.text == ("Văn bản đã được sửa đổi một phần (không rõ văn bản sửa đổi); dữ liệu chưa cho biết Điều 1 "
                           "có bị thay đổi không")       # O9: says that no amending act is known
        # a document that is not partial at all: in force, verified
        assert idx.article_state("L811", "3", on=ON).state == "in_force"
        assert cite(idx, "Theo Điều 3 Luật Mẫu Tổ chức 811/2017/QH14.").flag == "ok"


def test_events_after_the_date_explain_a_partial_status(fused_pack) -> None:
    """A801's status says partly amended; on a date before its first amending act nothing had changed yet."""
    for files in (True, False):
        idx = world_index(fused_pack, events=[EV_B], changes=[] if files else None, parses=[] if files else None)
        av = idx.article_state("A801", "5", on="2021-06-01")
        assert (av.state, av.complete) == ("in_force", True)


# --------------------------------------------------------------------------------------------- existence
def test_an_article_added_by_an_amendment(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C],
                      changes=[ch("C803", ("6a", None, None), "added", "2025-01-01", "52")])
    av = idx.article_state("A801", "6a", on=ON)                   # added before the date: it exists
    assert av.state == "amended" and av.text == f"Điều 6a {A} được bổ sung từ 2025-01-01 (Điều 52 Nghị định 803/2024/NĐ-CP)"
    early = cite(idx, f"Theo Điều 6a {A}, quy định mẫu được áp dụng.", "2023-01-01")   # added after the date
    assert early.flag == "phantom_article" and early.article_validity.state == "not_yet"
    assert early.suggestion == (f"Điều 6a {A} chưa có tại ngày 2023-01-01: được bổ sung từ 2025-01-01 (Điều 52 Nghị "
                                "định 803/2024/NĐ-CP).")
    assert [x.effective_date for x in early.article_validity.changes] == ["2025-01-01"]
    assert not idx.check_answer(f"Theo Điều 6a {A}.", "2023-01-01").ok


def test_an_absent_article_is_phantom_only_when_every_amendment_is_known(fused_pack) -> None:
    complete = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C], changes=[])
    c = cite(complete, f"Theo Điều 13 {A}, quy định mẫu được áp dụng.")
    assert (c.flag, c.article_validity.state) == ("phantom_article", "absent")
    assert c.suggestion == f"{A} quy định mẫu không có Điều 13."
    incomplete = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, ("C803", "A801", "no_text")], changes=[])
    c = cite(incomplete, f"Theo Điều 13 {A}, quy định mẫu được áp dụng.")
    assert (c.flag, c.article_validity.state) == ("article_unverified", "unverified")
    assert c.suggestion == (f"{A} không có Điều 13 trong văn bản gốc và đã được sửa đổi một phần (Nghị định "
                            "803/2024/NĐ-CP từ 2025-01-01); dữ liệu chưa cho biết điều này có được bổ sung không: "
                            "kiểm tra trước khi dẫn chiếu.")
    assert cite(complete, f"Theo Điều 50 {A}.").flag == "ok"            # an annex article counts as listed


def test_an_unlisted_article_the_data_names_is_never_absent(fused_pack) -> None:
    # a change to clause 3 of an unlisted article 14, after the date: the article exists somewhere in the data
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("C803", ("14", "3", None), "amended", "2025-01-01")])
    assert idx.article_state("A801", "14", on="2023-01-01").state == "unverified"


def test_a_clause_added_after_the_date_is_not_yet_and_a_re_add_is_not(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C],
                      changes=[ch("C803", ("5", "4", None), "added", "2025-01-01")])
    assert idx.article_state("A801", "5", clause="4", on="2023-01-01").state == "not_yet"
    assert idx.article_state("A801", "5", on="2023-01-01").state == "in_force"
    again = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                        changes=[ch("B802", ("5", None, None), "repealed", "2022-01-01"),
                                 ch("C803", ("5", None, None), "added", "2025-01-01")])
    assert again.article_state("A801", "5", on="2021-06-01").state == "in_force"   # the original existed


def test_without_an_article_list_existence_is_not_judged(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C], changes=[], articles={})
    assert idx.article_state("A801", "13", on=ON).state == "in_force"


# --------------------------------------------------------------------------------------------- act groups
def test_an_act_with_two_documents_shares_its_changes_and_coverage(fused_pack) -> None:
    # the article events and the document-level event sit on the vbpl.vn twin; the ViLeOn document is cited
    idx = world_index(fused_pack, twins=True, events=[("C803", "vbpl:T801", "amended", "2025-01-01", "vbpl")],
                      changes=[ch("C803", ("6", None, None), "repealed", "2025-01-01", "52", affected="vbpl:T801")],
                      parses=[("C803", "vbpl:T801", "parsed")])
    assert idx.act_group("A801") == ("A801", "vbpl:T801") and idx.act_group("vbpl:T801") == ("vbpl:T801", "A801")
    for doc in ("A801", "vbpl:T801"):
        assert idx.article_state(doc, "6", on=ON).state == "repealed"
        assert idx.article_state(doc, "7", on=ON).state == "in_force"
    c = cite(idx, f"Theo Điều 6 {A}.")             # the number names one act: its canonical (ViLeOn) document
    assert (c.flag, c.resolution.doc_id, c.resolution.method) == ("article_repealed", "A801", "number_act_group")


def test_twin_amending_documents_count_once(fused_pack) -> None:
    # B802 and its vbpl.vn twin both amend A801; the twin has no text, B802 was parsed: covered
    idx = world_index(fused_pack, twins=True, events=[EV_B, ("vbpl:T802", "A801", "amended", "2022-01-01", "vbpl")],
                      changes=[ch("B802", ("5", None, None), "amended", "2022-01-01")],
                      parses=[OK_B, ("vbpl:T802", "A801", "no_text")])
    av = idx.article_state("A801", "9", on=ON)
    assert (av.state, av.complete) == ("in_force", True)
    partly = world_index(fused_pack, twins=True, events=[EV_B, ("vbpl:T802", "A801", "amended", "2022-01-01", "vbpl")],
                         changes=[], parses=[OK_B, ("vbpl:T802", "A801", "partial")])
    assert partly.article_state("A801", "9", on=ON).state == "unverified"
    assert partly.article_coverage("A801", "vbpl:T802") == "partial"


def test_local_documents_of_two_provinces_are_never_one_act(fused_pack) -> None:
    idx = world_index(fused_pack)
    assert idx.act_group("vbpl:Q901") == ("vbpl:Q901",) and idx.act_group("vbpl:Q902") == ("vbpl:Q902",)
    assert idx.act_group("vbpl:Q1") == ("vbpl:Q1",)                # same number, another date and province
    assert idx.act_group("nope") == ("nope",)


def test_layer_one_finds_the_amending_acts_on_a_twin(fused_pack) -> None:
    idx = world_index(fused_pack, twins=True, events=[("C803", "vbpl:T801", "amended", "2025-01-01", "vbpl")],
                      changes=None, parses=None)
    av = idx.article_state("A801", "6", on=ON)
    assert av.state == "unverified" and av.unparsed == ("C803",)


# --------------------------------------------------------------------------------------------- profiles and states
def test_profile_vileon_ignores_the_article_files(fused_pack) -> None:
    changes = [ch("C803", ("6", None, None), "repealed", "2025-01-01", "52")]
    with_files = world_index(fused_pack, profile="vileon", events=[EV_C], changes=changes, parses=[OK_C])
    without = world_index(fused_pack, profile="vileon", events=[EV_C], changes=None, parses=None)
    assert with_files.article_level is False and with_files.info()["article_events"] is None
    text = f"Theo Điều 6 {A} và Điều 13 {A}; Điều 35 Bộ luật Lao động 10/2012/QH13."
    a, b = with_files.check_answer(text, ON), without.check_answer(text, ON)
    assert [(c.flag, c.suggestion, c.article_validity) for c in a.citations] == \
        [(c.flag, c.suggestion, c.article_validity) for c in b.citations]
    assert [c.flag for c in a.citations] == ["ok", "ok", "ended"]   # v0.3: an amended document is never judged


def test_a_document_in_an_unknown_state_is_still_checked_for_an_article_it_lacks(fused_pack) -> None:
    idx = world_index(fused_pack, events=[("B802", "X813", "amended", "2022-01-01")], changes=[],
                      parses=[("B802", "X813", "parsed")])
    c = cite(idx, "Theo Điều 9 Nghị định 813/2016/NĐ-CP, quy định mẫu được áp dụng.")
    assert c.validity.state == "unknown" and c.flag == "phantom_article"
    assert c.article_validity.state == "not_applicable"
    assert cite(idx, "Theo Điều 2 Nghị định 813/2016/NĐ-CP.").flag == "unknown"
    layer1 = world_index(fused_pack, events=[("B802", "X813", "amended", "2022-01-01")], changes=None, parses=None)
    assert cite(layer1, "Theo Điều 9 Nghị định 813/2016/NĐ-CP.").flag == "unknown"   # v0.3's rule: amended, spared


def test_article_state_reads_numbers_as_written_and_refuses_the_rest(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B], changes=[ch("B802", ("6a", "2", "đ"), "repealed", "2022-01-01")],
                      parses=[OK_B])
    for art, cl, pt in (("6A", 2, "Đ"), ("Điều 6a", "khoản 2", "điểm đ"), ("6a", "2", "ð")):
        assert idx.article_state("A801", art, clause=cl, point=pt, on=ON).state == "repealed"
    for bad in ({"article": "abc"}, {"article": "6", "clause": "x"}, {"article": "6", "point": "12"}):
        with pytest.raises(ValueError):
            idx.article_state("A801", bad.pop("article"), on=ON, **bad)
    with pytest.raises(KeyError):
        idx.article_state("nope", "1")


# --------------------------------------------------------------------------------------------- Layer 1 (no files)
def test_layer_one_cautions_a_citation_into_a_partly_changed_document(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], changes=None, parses=None)
    assert idx.article_level is False and idx.info()["article_level"] is False
    c = cite(idx, f"Theo Điều 6 {A}, người vi phạm bị xử phạt.")
    assert c.flag == "article_unverified" and c.flag in CAUTION_FLAGS
    assert c.suggestion == ("Văn bản đã được sửa đổi một phần (Nghị định 802/2021/NĐ-CP từ 2022-01-01; Nghị định "
                            "803/2024/NĐ-CP từ 2025-01-01); dữ liệu chưa cho biết Điều 6 có bị thay đổi không: kiểm tra "
                            "trước khi dẫn chiếu.")
    av = c.article_validity
    assert (av.state, av.complete, av.unparsed, av.changes) == ("unverified", False, ("B802", "C803"), ())
    assert cite(idx, f"Theo Điều 6 {A}.", "2023-01-01").suggestion.startswith(
        "Văn bản đã được sửa đổi một phần (Nghị định 802/2021/NĐ-CP từ 2022-01-01); ")
    assert cite(idx, f"Theo Điều 6 {A}.", "2021-06-01").flag == "ok"        # before its first amendment
    assert cite(idx, f"Theo {A}, người vi phạm bị xử phạt.").flag == "ok"    # a document without an article
    rep = idx.check_answer(f"Theo Điều 6 {A}.", ON)
    assert rep.ok and rep.cautions == rep.citations and rep.stale == () and idx.repair_prompt(rep) is None


def test_layer_one_has_the_existence_rule_of_layer_two(fused_pack) -> None:
    """SEM-3, SEM-4: one existence rule for both layers in the fused profiles (at Layer 1 every amending act is a
    gap): an unlisted article is absent when no amending act took effect by the date and no partial status is left
    unexplained, else unverified."""
    idx = world_index(fused_pack, events=[EV_B], changes=None, parses=None)
    assert cite(idx, "Theo Điều 99 Luật Mẫu Tổ chức 811/2017/QH14.").flag == "phantom_article"   # no amendment
    c = cite(idx, f"Theo Điều 99 {A}.")
    assert c.flag == "article_unverified"                       # amended: may be inserted, never phantom
    assert c.suggestion == (f"{A} không có Điều 99 trong văn bản gốc và đã được sửa đổi một phần (Nghị định "
                            "802/2021/NĐ-CP từ 2022-01-01); dữ liệu chưa cho biết điều này có được bổ sung không: "
                            "kiểm tra trước khi dẫn chiếu.")
    early = cite(idx, f"Theo Điều 99 {A}.", "2021-06-01")      # before any amendment: nothing could have added it
    assert (early.flag, early.article_validity.state, early.article_validity.complete) == ("phantom_article", "absent",
                                                                                           True)


def test_layer_one_names_the_five_latest_acts(fused_pack) -> None:
    # O9: the latest acts say what the text is now; the earlier ones are counted (2020 decrees, issued 2020-05-01)
    acts = [(f"D20-{i}", "A801", "amended", f"202{i % 5}-0{i % 9 + 1}-01") for i in range(1, 8)]
    idx = world_index(fused_pack, events=acts, changes=None, parses=None)
    s = cite(idx, f"Theo Điều 6 {A}.", "2026-12-01").suggestion
    assert s.count(" từ 20") == 5 and "; và 2 văn bản khác trước đó)" in s
    assert s.index("Nghị định 6/2020/NĐ-CP từ 2021-07-01") < s.index("Nghị định 4/2020/NĐ-CP từ 2024-05-01")
    assert "2020-06-01" not in s and "2021-02-01" not in s       # the two earliest


def test_profile_vileon_has_no_layer_one(fused_pack) -> None:
    idx = world_index(fused_pack, profile="vileon", events=[EV_B, EV_C], changes=None, parses=None)
    c = cite(idx, f"Theo Điều 6 {A}.")
    assert (c.flag, c.article_validity, c.clause, c.point) == ("ok", None, None, None)


# --------------------------------------------------------------------------------------------- texts and the report
@pytest.fixture(scope="module")
def world(fused_pack):
    """Layer 2 on 2025-06-01: Điều 6 repealed by C803 (its Điều 52), Điều 5 amended by B802 (its Điều 1), khoản 1 Điều 8
    amended by C803, every act parsed; Điều 9 untouched."""
    return world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C], changes=[
        ch("B802", ("5", None, None), "amended", "2022-01-01", "1"),
        ch("C803", ("6", None, None), "repealed", "2025-01-01", "52"),
        ch("C803", ("8", "1", "b"), "amended", "2025-01-01", "52")])


def test_flags_suggestions_and_the_repair_prompt(world) -> None:
    text = (f"Theo Điều 6 {A}, người vi phạm bị phạt; Điều 5 {A} quy định mức phạt; Điều 8 {A} quy định thẩm quyền; "
            f"Điều 9 {A} quy định thủ tục.")
    rep = world.check_answer(text, ON)
    got = [(c.article, c.flag) for c in rep.citations]
    assert got == [("6", "article_repealed"), ("5", "article_amended"), ("8", "article_amended"), ("9", "ok")]
    six, five, eight, nine = rep.citations
    assert six.suggestion == f"Điều 6 {A} bị bãi bỏ từ 2025-01-01 (Điều 52 Nghị định 803/2024/NĐ-CP)."
    assert five.suggestion == (f"Điều 5 {A} đã được sửa đổi, bổ sung từ 2022-01-01 (Điều 1 Nghị định 802/2021/NĐ-CP): "
                               "dẫn chiếu nội dung đã sửa đổi.")
    assert eight.suggestion == (f"Điều 8 {A} có điểm b khoản 1 đã được sửa đổi, bổ sung hoặc bãi bỏ từ 2025-01-01 "
                                "(Điều 52 Nghị định 803/2024/NĐ-CP): dẫn chiếu nội dung đã sửa đổi.")
    assert nine.suggestion is None and nine.article_validity.state == "in_force"
    assert nine.article_validity.text == (f"Điều 9 {A} còn hiệu lực tại ngày {ON}; không có sửa đổi, bổ sung hay bãi "
                                          "bỏ nào đối với Điều 9 trong dữ liệu")
    assert six.start == text.index("Điều 6") and six.text == A
    assert rep.stale == (six,) and rep.cautions == (five, eight) and not rep.ok
    prompt = world.repair_prompt(rep)
    assert prompt.splitlines() == [
        f"Kiểm tra hiệu lực tại ngày {ON}: câu trả lời dẫn chiếu văn bản hoặc điều, khoản không còn áp dụng được.",
        f"- Điều 6 {A}: bị bãi bỏ từ 2025-01-01 (Điều 52 Nghị định 803/2024/NĐ-CP).",
        f"Hãy sửa câu trả lời: dẫn chiếu văn bản còn hiệu lực tại ngày {ON}. Nếu sự việc xảy ra khi văn bản cũ còn "
        "hiệu lực, hãy nói rõ vì sao văn bản cũ vẫn được áp dụng.",
        "Điều, khoản đã bị bãi bỏ: bỏ dẫn chiếu đó, hoặc dẫn chiếu quy định thay thế nếu có."]
    cautions_only = world.check_answer(f"Theo Điều 5 {A}.", ON)
    assert cautions_only.ok and world.repair_prompt(cautions_only) is None    # a caution never asks for a repair


def test_clauses_and_points_are_carried_and_named(world) -> None:
    c = cite(world, f"Theo điểm b khoản 1 Điều 8 {A}, thẩm quyền thuộc cơ quan mẫu.")
    assert (c.article, c.clause, c.point, c.flag) == ("8", "1", "b", "article_amended")
    assert c.suggestion.startswith(f"Điểm b khoản 1 Điều 8 {A} đã được sửa đổi, bổ sung từ 2025-01-01")
    assert cite(world, f"Theo khoản 2 Điều 8 {A}.").flag == "ok"            # another clause: untouched
    contract = world.check_answer('Trả lời.\n```json\n{"citations": [{"document": "801/2019/NĐ-CP", "article": 6, '
                                  '"clause": 2}]}\n```', ON)
    assert [(c.article, c.clause, c.flag) for c in contract.citations] == [("6", "2", "article_repealed")]


def test_the_report_properties() -> None:
    def c(flag: str) -> CitationCheck:
        return CitationCheck("x", 0, 1, "1", Resolution("d", "doc_id"), None, flag, None)  # type: ignore[arg-type]

    rep = CitationReport(ON, tuple(c(f) for f in ("ok", "ended", "article_repealed", "article_amended",
                                                  "article_unverified", "superseded_mention")))
    assert [x.flag for x in rep.stale] == ["ended", "article_repealed"] and not rep.ok
    assert [x.flag for x in rep.cautions] == ["article_amended", "article_unverified"]
    assert CitationReport(ON, (c("article_amended"), c("ok"))).ok
    assert not CitationReport(ON, (c("phantom_article"),)).ok
    assert {"ended", "not_issued", "suspended"} == STALE_FLAGS     # the document-level metric is unchanged
    assert {"article_repealed"} == ARTICLE_STALE_FLAGS and {"article_amended", "article_unverified"} == CAUTION_FLAGS
    old = CitationCheck("x", 0, 1, None, Resolution(None, "no_number"), None, "not_found", None)   # positional, v0.3
    assert (old.clause, old.point, old.article_validity) == (None, None, None)


# --------------------------------------------------------------------------------------------- acknowledged amendments
@pytest.mark.parametrize("ack", [
    " (được sửa đổi, bổ sung bởi Nghị định 802/2021/NĐ-CP)", ", đã được sửa đổi theo Nghị định số 802/2021/NĐ-CP,",
    " (sửa đổi, bổ sung năm 2021)", " (được sửa đổi, bổ sung bởi khoản 3 Điều 1 Nghị định 802/2021/NĐ-CP)",
    " (đã được sửa đổi, bổ sung bởi Nghị định 802/2021/NĐ-CP và Nghị định 803/2024/NĐ-CP)",
])
def test_an_acknowledged_amendment_is_not_a_caution(world, ack) -> None:
    c = next(c for c in world.check_answer(f"Theo Điều 5 {A}{ack} thì mức phạt là mẫu.", ON).citations
             if c.article == "5")
    assert c.flag == "ok", ack
    assert c.article_validity.changes      # the change is still reported


def test_acknowledging_another_act_or_far_away_does_not_count(world) -> None:
    for text in (f"Theo Điều 5 {A} (được sửa đổi, bổ sung bởi Nghị định 803/2024/NĐ-CP) thì mức phạt là mẫu.",
                 f"Theo Điều 5 {A} quy định mẫu, được sửa đổi bởi Nghị định 802/2021/NĐ-CP.",
                 f"Theo Điều 5 {A} (sửa đổi, bổ sung năm 2025) thì mức phạt là mẫu."):
        c = next(c for c in world.check_answer(text, ON).citations if c.article == "5")
        assert c.flag == "article_amended", text


def test_a_repeal_is_never_excused(world) -> None:
    c = cite_article(world, f"Theo Điều 6 {A} (được sửa đổi, bổ sung bởi Nghị định 803/2024/NĐ-CP).")
    assert c.flag == "article_repealed"


def test_acknowledging_every_amending_act_settles_layer_one(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], changes=None, parses=None)
    both = f"Theo Điều 6 {A} (được sửa đổi, bổ sung bởi Nghị định 802/2021/NĐ-CP và Nghị định 803/2024/NĐ-CP)."
    one = f"Theo Điều 6 {A} (được sửa đổi, bổ sung bởi Nghị định 802/2021/NĐ-CP)."
    assert cite_article(idx, both).flag == "ok"
    c = cite_article(idx, one)
    # SEM-13: the article facts are the data's (both acts unknown article by article); the caution names the act the
    # answer did not acknowledge
    assert c.flag == "article_unverified" and c.article_validity.unparsed == ("B802", "C803")
    assert c.suggestion == ("Văn bản đã được sửa đổi một phần (Nghị định 803/2024/NĐ-CP từ 2025-01-01); dữ liệu chưa "
                            "cho biết Điều 6 có bị thay đổi không: kiểm tra trước khi dẫn chiếu.")


def cite_article(idx: ValidityIndex, text: str, on: str = ON) -> CitationCheck:
    return next(c for c in idx.check_answer(text, on).citations if c.article)


# --------------------------------------------------------------------------------------------- loading the files
def _tables(fused_pack, **kw):
    from tests.synth_articles import amendment_parses, article_events

    t = world_tables(fused_pack, events=[EV_B])
    t["article_events"] = article_events(kw.get("changes", [ch("B802", ("5", None, None), "amended", "2022-01-01")]))
    t["amendment_parses"] = amendment_parses(kw.get("parses", [OK_B]))
    return t


def test_the_two_files_come_together_and_their_columns_are_checked(fused_pack) -> None:
    manifest = read_manifest(fused_pack)
    for drop in ("article_events", "amendment_parses"):
        t = _tables(fused_pack)
        del t[drop]
        with pytest.raises(PackError, match="come together"):
            ValidityIndex(fused_pack, manifest, t, "vileon+vbpl")
    t = _tables(fused_pack)
    t["article_events"] = t["article_events"].drop("op")
    with pytest.raises(PackError, match="lacks column"):
        ValidityIndex(fused_pack, manifest, t, "vileon+vbpl")
    t = _tables(fused_pack)
    t["amendment_parses"] = t["amendment_parses"].drop("status")
    with pytest.raises(PackError, match="lacks column"):
        ValidityIndex(fused_pack, manifest, t, "vileon+vbpl")
    t = _tables(fused_pack)
    t["article_events"] = t["article_events"].drop("method")        # informational: may be missing
    assert ValidityIndex(fused_pack, manifest, t, "vileon+vbpl").article_level


def test_unknown_operations_and_bad_values_are_cautious(fused_pack) -> None:
    changes = [ch("B802", ("5", None, None), "renumbered", "2022-01-01"),       # an operation this build does not know
               ch("B802", (" Điều 7 ", "Khoản 2", "a)"), "REPEALED", "01/01/2022"),   # prefixes, case, a bad date
               ch("B802", (None, None, None), "repealed", "2022-01-01"),          # no article: dropped
               ch("B802", ("4", None, None), "repealed", "2022-01-01", affected="nope")]  # unknown document: dropped
    idx = ValidityIndex(fused_pack, read_manifest(fused_pack), _tables(fused_pack, changes=changes), "vileon+vbpl")
    stats = idx._article_stats
    assert (stats["unknown_ops"], stats["bad_dates"], stats["dropped_rows"], stats["article_events"]) == (1, 1, 2, 2)
    assert idx.article_state("A801", "5", on=ON).state == "amended"      # never ok, never repealed
    # the bad date is treated as undated: its act (issued 2021-12-28) is before the date
    assert idx.article_state("A801", "7", clause="2", point="a", on=ON).state == "repealed"
    assert idx.info()["article_events"] == 2 and stats["methods"] == ["amend-parse-v1"]


def test_files_on_disk_load_verify_and_feed_every_profile(fused_pack, tmp_path) -> None:
    pack = write_article_pack(fused_pack, tmp_path / "p", events=[EV_C], parses=[OK_C],
                              changes=[ch("C803", ("6", None, None), "repealed", "2025-01-01", "52")])
    idx = ValidityIndex.load(pack, verify=True)
    assert idx.article_level and idx.info()["article_events"] == 1
    assert idx.article_state("A801", "6", on=ON).state == "repealed"
    assert ValidityIndex.load(pack, profile="vileon").article_level is False
    (pack / "amendment_parses.parquet").unlink()
    with pytest.raises(PackError, match="amendment_parses.parquet missing .the manifest lists it"):
        ValidityIndex.load(pack)
    (pack / "amendment_parses.parquet").write_bytes(b"not parquet")
    with pytest.raises(PackError, match="cannot be read"):
        ValidityIndex.load(pack)
    # the manifest decides: a listed file that is gone is an error (above); an unlisted one is never read, so a pack
    # whose manifest lists only one of the two is refused, and a stray file beside a Layer 1 pack changes nothing
    manifest = json.loads((pack / "manifest.json").read_text(encoding="utf-8"))
    del manifest["files"]["amendment_parses.parquet"]
    (pack / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(PackError, match="come together"):
        ValidityIndex.load(pack)
    del manifest["files"]["article_events.parquet"]
    (pack / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert ValidityIndex.load(pack).article_level is False


def test_rows_become_python_objects_only_for_the_documents_asked_about(world) -> None:
    world._rows_cache.clear()
    world.article_state("A801", "6", on=ON)
    assert list(world._rows_cache) == [("A801",)]
    assert type(world._ae).__name__ == "_Events" and not any(isinstance(v, (pl.DataFrame, pl.LazyFrame, pl.Series))
                                                             for v in vars(world).values())    # no polars object stays


# --------------------------------------------------------------------------------------------- consumers
WORLD_CHANGES = [ch("B802", ("5", None, None), "amended", "2022-01-01", "1"),
                 ch("C803", ("6", None, None), "repealed", "2025-01-01", "52"),
                 ch("C803", ("8", "1", "b"), "amended", "2025-01-01", "52")]


@pytest.fixture(scope="module")
def world_pack(fused_pack, tmp_path_factory):
    return write_article_pack(fused_pack, tmp_path_factory.mktemp("art") / "p", events=[EV_B, EV_C],
                              parses=[OK_B, OK_C], changes=WORLD_CHANGES)


def test_cli_check_exits_1_on_a_repealed_article_and_0_on_a_caution(world_pack, monkeypatch, capsys, tmp_path) -> None:
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACK", str(world_pack))
    f = tmp_path / "answer.txt"
    f.write_text(f"Theo Điều 6 {A}, người vi phạm bị phạt.", encoding="utf-8")
    assert main(["check", str(f), "--on", ON]) == 1
    out = capsys.readouterr().out
    assert out.startswith(f"article_repealed   Điều 6 {A}\n{'':<19}Điều 6 {A} bị bãi bỏ từ 2025-01-01 (Điều 52 Nghị định "
                          "803/2024/NĐ-CP).")
    assert "Hãy sửa câu trả lời" in out and "caution" not in out
    f.write_text(f"Theo Điều 5 {A}, mức phạt là mẫu.", encoding="utf-8")
    assert main(["check", str(f), "--on", ON]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"article_amended    Điều 5 {A}\n") and "dẫn chiếu nội dung đã sửa đổi." in out
    assert "1 caution(s)" in out and "Hãy sửa" not in out
    monkeypatch.setattr("sys.stdin", io.StringIO(f"Theo khoản 2 Điều 6 {A}."))
    assert main(["check", "--json", "--on", ON]) == 1
    body = json.loads(capsys.readouterr().out)
    c = body["report"]["citations"][0]
    assert (c["flag"], c["clause"], c["article_validity"]["state"], body["cautions"], body["ok"]) == \
        ("article_repealed", "2", "repealed", 0, False)


def test_cli_check_on_a_pack_without_article_files(fused_pack, monkeypatch, capsys) -> None:
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACK", str(fused_pack))
    monkeypatch.setattr("sys.stdin", io.StringIO("Theo Điều 1 Thông tư 4/2024/TT-BMA, quy định mẫu được áp dụng."))
    assert main(["check", "--on", "2026-12-09"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("article_unverified Điều 1 Thông tư 4/2024/TT-BMA\n")
    assert "Văn bản đã được sửa đổi một phần (Thông tư 5/2025/TT-BMA từ 2025-06-01)" in out


def test_cli_state_with_an_article(world_pack, monkeypatch, capsys) -> None:
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACK", str(world_pack))
    assert main(["state", f"Điều 6 {A}", "--on", ON]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == f"{A} quy định mẫu" and out[1].startswith(f"còn hiệu lực tại ngày {ON}")
    assert out[-1] == f"article repealed: Điều 6 {A} bị bãi bỏ từ 2025-01-01 (Điều 52 Nghị định 803/2024/NĐ-CP)"
    assert main(["state", f"điểm b khoản 1 Điều 8 {A}", "--json", "--on", ON]) == 0
    body = json.loads(capsys.readouterr().out)
    assert (body["article"]["state"], body["article"]["clause"], body["article"]["point"]) == ("amended", "1", "b")
    assert body["validity"]["state"] == "in_force" and body["resolution"]["doc_id"] == "A801"
    assert main(["state", A, "--json", "--on", ON]) == 0
    assert "article" not in json.loads(capsys.readouterr().out)          # no article named: the v0.3 output
    assert main(["state", "Điều 3 Luật Mẫu Tổ chức", "--on", ON]) == 0     # a law's name: resolved once split
    assert capsys.readouterr().out.splitlines()[-1].startswith("article in_force: Điều 3 Luật Mẫu Tổ chức 811/2017/QH14")
    assert main(["resolve", f"Điều 6 {A}"]) == 0 and capsys.readouterr().out.startswith("A801\t")


def test_audit_keeps_the_stale_rate_and_adds_article_columns(world) -> None:
    from vn_legal_validity.commands.audit import audit_rows, summary_markdown

    rows = [{"id": 1, "answer": f"Theo Điều 6 {A}."}, {"id": 2, "answer": f"Theo Điều 5 {A}."},
            {"id": 3, "answer": "Theo Điều 35 Bộ luật Lao động 10/2012/QH13."}, {"id": 4, "answer": f"Theo Điều 9 {A}."}]
    per, s = audit_rows(world, rows, text_field="answer", id_field="id", date_field=None, on=ON)
    assert (s["answers_stale"], s["stale_citations"], s["stale_rate"]) == (1, 1, 0.25)   # the ended Code only
    assert (s["answers_article_repealed"], s["article_repealed_citations"], s["article_repealed_rate"]) == (1, 1, 0.25)
    assert (s["answers_with_caution"], s["caution_citations"], s["article_level"]) == (1, 1, True)
    assert per[0]["stale"] is False and per[0]["article_repealed"][0]["suggestion"].startswith(f"Điều 6 {A} bị bãi bỏ")
    assert per[1]["cautions"] == 1 and per[2]["stale"] is True
    md = summary_markdown(s)
    assert "| Article-repealed rate (answers citing a repealed article) | 1 / 4 = 25.0% |" in md
    assert "| Citations with a caution (article amended or unverified) | 1 / 4 = 25.0% in 1 answer |" in md
    assert "Layer 1" not in md


def test_selftest_checks_the_known_article_answer_only_with_article_events(fused_pack, tmp_path, monkeypatch,
                                                                         capsys) -> None:
    from vn_legal_validity.commands import selftest

    pack = write_article_pack(fused_pack, tmp_path / "p", events=[EV_C], parses=[OK_C],
                              changes=[ch("C803", ("6", None, None), "repealed", "2025-01-01", "52")])
    monkeypatch.setattr(selftest, "KNOWN_ARTICLE", (f"Theo Điều 6 {A}, người vi phạm bị phạt.", ON, "6",
                                                    ("803/2024/NĐ-CP", "2025-01-01")))
    assert main(["selftest", "--pack", str(pack)]) == 0
    out = capsys.readouterr().out
    assert out.count("PASS") == 6 and f"PASS Điều 6 {A} repealed on {ON}: article_repealed" in out
    monkeypatch.setattr(selftest, "KNOWN_ARTICLE", (f"Theo Điều 7 {A}.", ON, "7", ("803/2024/NĐ-CP",)))
    assert main(["selftest", "--pack", str(pack)]) == 1
    assert f"FAIL Điều 7 {A}." in capsys.readouterr().out
    plain = write_article_pack(fused_pack, tmp_path / "q", changes=None, parses=None)
    assert main(["selftest", "--pack", str(plain)]) == 0 and capsys.readouterr().out.count("PASS") == 5
    # article events, but not the document the known answer cites (a pack built from other sources): skipped too
    monkeypatch.setattr(selftest, "KNOWN_ARTICLE", ("Theo Điều 6 Nghị định 999/2031/NĐ-CP.", ON, "6", ("x",)))
    assert main(["selftest", "--pack", str(pack)]) == 0 and capsys.readouterr().out.count("PASS") == 5


def _mcp(index, name: str, args: dict) -> str:
    pytest.importorskip("mcp")
    import anyio
    from mcp import Client

    from vn_legal_validity.adapters.mcp import build_server

    async def go() -> str:
        async with Client(build_server(index)) as client:
            if name == "_tools":
                return json.dumps({t.name: t.description for t in (await client.list_tools()).tools},
                                  ensure_ascii=False)
            res = await client.call_tool(name, args)
            assert not res.is_error
            return "\n".join(c.text for c in res.content if getattr(c, "text", None))

    return anyio.run(go)


def test_mcp_tools_give_the_article_level(world) -> None:
    text = _mcp(world, "check_validity", {"reference": f"Điều 6 {A}", "date": ON})
    assert f"còn hiệu lực tại ngày {ON}" in text
    assert (f"Chi tiết theo điều, khoản: Điều 6 {A} bị bãi bỏ từ 2025-01-01 (Điều 52 Nghị định 803/2024/NĐ-CP).\nKhông dẫn "
            "chiếu quy định đã bị bãi bỏ") in text
    assert "theo điều, khoản" not in _mcp(world, "check_validity", {"reference": A, "date": ON})
    history = _mcp(world, "amendment_history", {"reference": f"Điều 6 {A}", "date": ON}).splitlines()
    assert history[1].startswith("- 2022-01-01: sửa đổi, bổ sung bởi Nghị định 802/2021/NĐ-CP")
    assert history[2] == "  Chi tiết theo điều, khoản: sửa đổi, bổ sung: Điều 5"
    assert history[4] == "  Chi tiết theo điều, khoản: bãi bỏ: Điều 6; sửa đổi, bổ sung: điểm b khoản 1 Điều 8"
    early = _mcp(world, "amendment_history", {"reference": A, "date": "2023-01-01"})
    assert "Điều 6" not in early and "Điều 5" in early
    report = _mcp(world, "check_citations", {"answer": f"Theo Điều 6 {A}; Điều 5 {A}.", "date": ON})
    assert f"- Điều 6 {A}: điều, khoản này đã bị bãi bỏ. Điều 6 {A} bị bãi bỏ từ 2025-01-01" in report
    assert "Cần lưu ý 1 trích dẫn" in report and "Gợi ý sửa câu trả lời" in report
    tools = json.loads(_mcp(world, "_tools", {}))
    assert all("điều, khoản" in " ".join(tools[t].split())
               for t in ("check_validity", "amendment_history", "check_citations"))


def test_mcp_amendment_history_says_when_an_act_is_not_known_article_by_article(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], changes=[], parses=[OK_B, ("C803", "A801", "no_text")])
    lines = _mcp(idx, "amendment_history", {"reference": A, "date": ON}).splitlines()
    assert lines[2] == "  Chi tiết theo điều, khoản: không thay đổi điều, khoản nào của văn bản này."
    assert lines[4] == "  Chi tiết theo điều, khoản: chưa có dữ liệu."
    layer1 = world_index(fused_pack, events=[EV_B], changes=None, parses=None)
    assert "Theo điều, khoản" not in _mcp(layer1, "amendment_history", {"reference": A, "date": ON})


def test_rest_check_and_state_carry_the_article_level(world) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    client = TestClient(create_app(world))
    body = client.post("/v1/check", json={"answer": f"Theo Điều 6 {A}; khoản 1 Điều 5 {A}.", "on": ON}).json()
    six, five = body["citations"]
    assert (six["flag"], six["article_validity"]["state"], six["article_validity"]["changes"][0]["acting_article_no"]) \
        == ("article_repealed", "repealed", "52")
    assert six["article_validity"]["document"]["in_force"] is True and six["clause"] is None
    assert (five["flag"], five["clause"]) == ("article_amended", "1")
    assert (body["ok"], body["stale_count"], body["caution_count"]) == (False, 1, 1) and "bị bãi bỏ" in body["repair_prompt"]
    st = client.get("/v1/state", params={"ref": f"Điều 6 {A}", "on": ON}).json()
    assert (st["resolution"]["doc_id"], st["validity"]["state"], st["article"]["state"]) == ("A801", "in_force", "repealed")
    st = client.get("/v1/state", params={"doc_id": "A801", "article": "8", "clause": "1", "point": "b", "on": ON}).json()
    assert (st["article"]["state"], st["article"]["point"]) == ("amended", "b")
    assert client.get("/v1/state", params={"ref": A, "on": ON}).json()["article"] is None
    assert client.get("/v1/state", params={"ref": "Điều 6 Nghị định 99/2099/NĐ-CP", "on": ON}).json()["article"] is None
    assert client.get("/v1/state", params={"doc_id": "A801", "article": "x", "on": ON}).status_code == 400


def test_langchain_notes_cautions_and_repairs_only_stale_answers(world) -> None:
    pytest.importorskip("langchain")
    from langchain_core.messages import HumanMessage

    from tests.test_langchain_middleware import answers, run, search_law
    from vn_legal_validity.adapters.langchain import REPAIR_ID_PREFIX, ValidityMiddleware

    caution, repealed, fixed = (f"Theo Điều 5 {A}, mức phạt là mẫu.", f"Theo Điều 6 {A}, người vi phạm bị phạt.",
                                f"Theo Điều 9 {A}, thủ tục là mẫu.")
    noted = run([caution], [search_law], ValidityMiddleware(world, search_tools=set(), fail_open=False,
                                                           on_stale="append_note"), as_of=ON)
    (final,) = answers(noted)
    assert final.content.startswith(caution) and "cần lưu ý: điều, khoản này đã được sửa đổi, bổ sung" in final.content
    assert "dẫn chiếu nội dung đã sửa đổi." in final.content and ".." not in final.content
    report = noted["validity_report"]
    assert report["ok"] is True and report["cautions"] == [A] and report["note_appended"] is True
    assert report["citations"][0]["article_state"] == "amended"
    repair = ValidityMiddleware(world, search_tools=set(), fail_open=False, on_stale="repair")
    out = run([repealed, fixed], [search_law], repair, as_of=ON)
    turns = [m for m in out["messages"] if isinstance(m, HumanMessage) and (m.id or "").startswith(REPAIR_ID_PREFIX)]
    assert len(turns) == 1 and "bị bãi bỏ từ 2025-01-01" in turns[0].content
    assert [a.content for a in answers(out)] == [repealed, fixed] and out["validity_report"]["ok"] is True
    out = run([caution], [search_law], repair, as_of=ON)       # a caution alone: no repair turn, the note instead
    assert len(answers(out)) == 1 and "cần lưu ý" in answers(out)[0].content
    out = run([caution], [search_law], ValidityMiddleware(world, search_tools=set(), on_stale="report"), as_of=ON)
    assert [a.content for a in answers(out)] == [caution]


def test_a_relevant_change_that_cannot_be_placed_is_never_verified(fused_pack) -> None:
    # L811 is not partial at all (no amending event, status in force); an undated change by G807 (no issue date) to
    # its Điều 5 cannot be placed before or after the date: unverified, never ok
    idx = world_index(fused_pack, changes=[ch("G807", ("5", None, None), "amended", None, affected="L811")],
                      parses=[("G807", "L811", "parsed")])
    av = idx.article_state("L811", "5", on=ON)
    assert (av.state, av.complete) == ("unverified", False)
    assert idx.article_state("L811", "6", on=ON).state == "in_force"


def test_a_document_never_amends_itself(fused_pack) -> None:
    idx = world_index(fused_pack, events=[("A801", "A801", "amended", "2022-01-01"), EV_B], changes=[], parses=[OK_B])
    av = idx.article_state("A801", "9", on=ON)
    assert (av.state, av.unparsed) == ("in_force", ())


def test_a_change_listed_under_both_documents_of_an_act_counts_once(fused_pack) -> None:
    from tests.synth_articles import amendment_parses, article_events

    t = world_tables(fused_pack, twins=True, events=[EV_C])
    ev = article_events([ch("C803", ("6", None, None), "repealed", "2025-01-01", "52"),
                         ch("C803", ("6", None, None), "repealed", "2025-01-01", "52", affected="vbpl:T801")])
    t["article_events"] = ev.with_columns(pl.lit("C803:0001").alias("change_id"))      # the same change twice
    t["amendment_parses"] = amendment_parses([OK_C, ("", "A801", "parsed"), ("C803", None, "parsed")])  # blanks skipped
    idx = ValidityIndex(fused_pack, read_manifest(fused_pack), t, "vileon+vbpl")
    av = idx.article_state("A801", "6", on=ON)
    assert av.state == "repealed" and [x.change_id for x in av.changes] == ["C803:0001"]
    assert len(idx.article_changes("vbpl:T801")) == 1 and idx.article_changes("A801", until="2024-12-31") == []


def test_short_labels_and_the_bounded_row_cache(world, monkeypatch) -> None:
    import vn_legal_validity.index as index_module

    assert world.short_label("A801") == A and world.short_label("L811") == "Luật Mẫu Tổ chức 811/2017/QH14"
    assert world.short_label("nope") == "nope" and world.short_label("vbpl:Q1").startswith("Quyết định 25/2024/QĐ-UBND")
    assert world.short_label("4519") == "Bộ luật Lao động 45/2019/QH14"
    monkeypatch.setattr(index_module, "ROWS_CACHE", 3)        # rows, across groups
    world._rows_cache.clear()
    world._rows_cached = 0
    world.article_state("A801", "6", on=ON)                    # A801 has 3 rows: kept
    world.article_state("L811", "6", on=ON)                    # none: kept
    assert list(world._rows_cache) == [("A801",), ("L811",)] and world._rows_cached == 3
    monkeypatch.setattr(index_module, "ROWS_CACHE", 2)
    world.article_state("vbpl:Q1", "1", on=ON)                 # 3 rows cached already pass the cap: cleared first
    assert list(world._rows_cache) == [("vbpl:Q1",)] and world._rows_cached == 0
    assert world.article_state("A801", "6", on=ON).state == "repealed"


def test_profile_vileon_repair_prompts_are_those_of_v03(fused_pack) -> None:
    text = "Theo khoản 2 Điều 35 Bộ luật Lao động 10/2012/QH13, người lao động được nghỉ."
    vileon = world_index(fused_pack, profile="vileon", changes=None, parses=None)
    fused = world_index(fused_pack, changes=None, parses=None)
    assert "- Điều 35 Bộ luật Lao động 10/2012/QH13: " in vileon.repair_prompt(vileon.check_answer(text, ON))
    assert "- khoản 2 Điều 35 Bộ luật Lao động 10/2012/QH13: " in fused.repair_prompt(fused.check_answer(text, ON))
