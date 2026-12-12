"""What the article level never decides alone (the index side): acts the data cannot show were issued (D8), changes
no document-level event links (D10), dates the sources disagree on (D11), and a narrowed change against the same act's
whole repeal (AO-5).

Everything is invented: the world of tests/synth_articles.py (Nghị định 801/2019/NĐ-CP = A801, articles 1-12, amended
by B802 from 2022-01-01 and C803 from 2025-01-01; Luật Mẫu Tổ chức 811/2017/QH14 = L811, articles 1-20, never
amended; G807, numbered, without any date), plus a draft law this file adds (no number, no issue date). The optional
article-event columns (``narrowed``, ``evidence_only``, ``uncertain_from``: docs/design.md §4) are written here as the
builder writes them.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from tests.synth_articles import amendment_parses, world_tables
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import read_manifest
from vn_legal_validity.types import CAUTION_FLAGS

ON = "2025-06-01"
A = "Nghị định 801/2019/NĐ-CP"
L = "Luật Mẫu Tổ chức 811/2017/QH14"
C = "Nghị định 803/2024/NĐ-CP"
EV_B = ("B802", "A801", "amended", "2022-01-01")
EV_C = ("C803", "A801", "amended", "2025-01-01")
OK_B = ("B802", "A801", "parsed")
OK_C = ("C803", "A801", "parsed")
# a draft law as ViLeOn holds some: no number, no issue date, an effective date (its validity column left empty, which
# reads as unknown)
DRAFT = {"doc_id": "DRAFT1", "number": None, "doc_type": "Luật",
         "title": "Luật sửa đổi, bổ sung một số điều của Luật Mẫu Tổ chức", "title_core": None,
         "vileon_issue_date": None, "vileon_effective_date": "2025-01-01"}
NOT_ISSUED = "chưa có số hiệu và ngày ban hành trong dữ liệu, có thể là dự thảo"
SCHEMA = {"change_id": pl.Utf8, "acting_doc_id": pl.Utf8, "affected_doc_id": pl.Utf8, "article_no": pl.Utf8,
          "clause": pl.Utf8, "point": pl.Utf8, "op": pl.Utf8, "effective_date": pl.Utf8, "acting_article_no": pl.Utf8,
          "method": pl.Utf8, "attached": pl.Boolean, "narrowed": pl.Boolean, "evidence_only": pl.Boolean,
          "uncertain_from": pl.Utf8}


def row(acting: str, affected: str, unit: Sequence[str | None], op: str, date: str | None, art: str | None = "1",
        **flags: Any) -> dict[str, Any]:
    """One article event with the optional columns: ``narrowed``, ``evidence_only`` (bools), ``uncertain_from``."""
    a, c, p = (*unit, None, None)[:3]
    return {"acting_doc_id": acting, "affected_doc_id": affected, "article_no": a, "clause": c, "point": p, "op": op,
            "effective_date": date, "acting_article_no": art, "method": "amend-parse-v2", "attached": False,
            "narrowed": False, "evidence_only": False, "uncertain_from": None, **flags}


def events_frame(rows: Iterable[dict[str, Any]]) -> pl.DataFrame:
    out, n = [], {}
    for r in rows:
        n[r["acting_doc_id"]] = n.get(r["acting_doc_id"], 0) + 1
        out.append({"change_id": f"{r['acting_doc_id']}:{n[r['acting_doc_id']]:04d}", **r})
    return pl.DataFrame(out, schema=SCHEMA)


def _docs(schema: dict[str, Any], rows: Iterable[dict[str, Any]]) -> pl.DataFrame:
    base = {"source": "vileon", "vbpl_id": None, "number_key": None, "vbpl_key": None, "issuer": None, "scope": None,
            "vileon_expiry_date": None, "vileon_status_text_conflict": False, "vbpl_issue_date": None,
            "vbpl_effective_date": None, "vbpl_end_date": None, "vbpl_status": None}
    return pl.DataFrame([{**base, **r, "vileon_id": r["doc_id"]} for r in rows], schema=schema)


def world(fused_pack: Path, rows: Iterable[dict[str, Any]], *, events: Iterable[Sequence[Any]] = (),
          parses: Iterable[Sequence[Any]] = (), docs: Sequence[dict[str, Any]] = (),
          profile: str = "vileon+vbpl") -> ValidityIndex:
    tables = world_tables(fused_pack, events=events)
    if docs:
        tables["documents"] = pl.concat([tables["documents"], _docs(tables["documents"].schema, docs)])
    tables["article_events"] = events_frame(rows)
    tables["amendment_parses"] = amendment_parses(parses)
    return ValidityIndex(fused_pack, read_manifest(fused_pack), tables, profile)


def cite(idx: ValidityIndex, text: str, on: str = ON):
    [c] = [c for c in idx.check_answer(text, on).citations if c.article]
    return c


# ----------------------------------------------------------------------------------------------- D8 (RC-5, RC-6)
@pytest.fixture(scope="module")
def drafted(fused_pack) -> ValidityIndex:
    """A draft law (no number, no issue date, effective 2025-01-01) repeals Điều 5 and adds Điều 25 of L811 (whose
    articles are 1-20) from 2025-01-01, and amends Điều 7 from 2027-03-01."""
    return world(fused_pack, [row("DRAFT1", "L811", ("5",), "repealed", "2025-01-01", "2"),
                              row("DRAFT1", "L811", ("25",), "added", "2025-01-01", "2"),
                              row("DRAFT1", "L811", ("7",), "amended", "2027-03-01", "3")],
                 events=[("DRAFT1", "L811", "amended", "2025-01-01")], parses=[("DRAFT1", "L811", "parsed")],
                 docs=[DRAFT])


def test_a_repeal_by_an_act_the_data_cannot_show_was_issued_is_a_caution_naming_it(drafted) -> None:
    av = drafted.article_state("L811", "5", on=ON)
    assert av.state == "unverified" and av.complete
    assert av.text == (f"Điều 5 {L} bị bãi bỏ từ 2025-01-01 (Điều 2 Luật sửa đổi, bổ sung một số điều của Luật Mẫu Tổ "
                       f"chức, {NOT_ISSUED}); dữ liệu chưa cho biết việc bãi bỏ đã có hiệu lực tại ngày {ON} chưa")
    rep = drafted.check_answer(f"Theo Điều 5 {L}, quy định như sau.", ON)
    [c] = rep.citations
    assert c.flag == "article_unverified" and rep.ok and drafted.repair_prompt(rep) is None     # never stale


def test_an_addition_by_such_an_act_is_never_a_phantom_nor_an_added_unit(drafted) -> None:
    before = drafted.article_state("L811", "25", on="2024-06-01")
    assert before.state == "unverified"                     # named by a change: never "absent", never "not_yet"
    # FIX4-CORE-1: a document no act changed by the date is never said to be partly changed
    assert before.text == (f"{L} không có Điều 25 trong văn bản gốc; dữ liệu chưa cho biết điều này có được bổ sung "
                           "không")
    after = drafted.article_state("L811", "25", on=ON)
    assert after.state == "unverified" and NOT_ISSUED in after.text and "được bổ sung" not in after.text
    assert cite(drafted, f"Theo Điều 25 {L}, quy định như sau.").flag in CAUTION_FLAGS


def test_its_later_changes_do_not_touch_the_unit_before_their_date(drafted) -> None:
    assert drafted.article_state("L811", "7", on=ON).state == "in_force"
    assert drafted.article_state("L811", "7", on="2027-06-01").state == "unverified"
    assert drafted.article_state("L811", "6", on=ON).state == "in_force"           # a unit it never names


def test_the_document_level_is_unchanged_by_it(drafted, fused_pack) -> None:
    plain = world(fused_pack, [], events=[("DRAFT1", "L811", "amended", "2025-01-01")],
                  parses=[("DRAFT1", "L811", "parsed")], docs=[DRAFT])
    for on in ("2024-06-01", ON):
        assert drafted.state("L811", on) == plain.state("L811", on)


def test_a_numbered_act_without_an_issue_date_says_only_that(fused_pack) -> None:
    idx = world(fused_pack, [row("C803", "A801", ("5",), "repealed", "2025-01-01"),
                             row("G807", "A801", ("5",), "amended", "2025-01-01")],
                events=[EV_C, ("G807", "A801", "amended", "2025-01-01")], parses=[OK_C, ("G807", "A801", "parsed")])
    av = idx.article_state("A801", "5", on=ON)
    assert av.state == "unverified"         # never ordered against the other act of its day (RC-6)
    assert "Nghị định 807/2024/NĐ-CP, chưa có ngày ban hành trong dữ liệu, có thể là dự thảo" in av.text


# ----------------------------------------------------------------------------------------------------- D10 (AO-7)
@pytest.fixture(scope="module")
def evidenced(fused_pack) -> ValidityIndex:
    """C803's text amends Điều 5 and khoản 2 Điều 9, and repeals Điều 8, of L811 from 2025-01-01, adds its Điều 25,
    and amends an Điều 99 L811 does not have from 2026-01-01; no document-level event links C803 to L811."""
    return world(fused_pack, [row("C803", "L811", ("5",), "amended", "2025-01-01", "4", evidence_only=True),
                              row("C803", "L811", ("9", "2"), "amended", "2025-01-01", "4", evidence_only=True),
                              row("C803", "L811", ("8",), "repealed", "2025-01-01", "4", evidence_only=True),
                              row("C803", "L811", ("25",), "added", "2025-01-01", "4", evidence_only=True)])


def test_evidence_withholds_a_verified_ok_and_names_the_act(evidenced) -> None:
    assert evidenced.article_state("L811", "5", on="2024-06-01").state == "in_force"         # before its date
    av = evidenced.article_state("L811", "5", on=ON)
    assert av.state == "unverified" and av.changes == ()
    assert av.text == (f"{C} có nội dung sửa đổi, bổ sung Điều 5 {L} từ 2025-01-01, nhưng dữ liệu chưa ghi nhận {C} là "
                       f"văn bản sửa đổi {L}")
    c = cite(evidenced, f"Theo Điều 5 {L}, quy định như sau.")
    assert c.flag == "article_unverified" and c.suggestion.endswith(": kiểm tra trước khi dẫn chiếu.")


def test_evidence_never_decides_a_repeal_an_amendment_or_an_addition(evidenced) -> None:
    assert evidenced.article_state("L811", "8", on=ON).state == "unverified"     # never "repealed"
    rep = evidenced.check_answer(f"Theo Điều 8 {L}, quy định như sau.", ON)
    assert rep.ok and not rep.stale
    assert evidenced.article_state("L811", "25", on=ON).state == "unverified"    # never "absent", never "amended"
    assert evidenced.article_state("L811", "9", on=ON).state == "unverified"     # a part of it
    assert evidenced.article_state("L811", "9", clause="3", on=ON).state == "in_force"   # another clause
    assert evidenced.article_state("L811", "6", on=ON).state == "in_force"


def test_evidence_is_no_change(evidenced) -> None:
    assert evidenced.article_changes("L811") == []
    assert evidenced.info()["article_events"] == 0 and evidenced._article_stats["evidence_rows"] == 4


def test_evidence_whose_unit_cannot_be_placed_withholds_every_verified_ok(fused_pack) -> None:
    idx = world(fused_pack, [row("C803", "L811", ("99",), "amended", "2026-01-01", "4", evidence_only=True)])
    assert idx.article_state("L811", "3", on=ON).state == "in_force"
    av = idx.article_state("L811", "3", on="2026-06-01")
    assert av.state == "unverified" and "có nội dung sửa đổi, bổ sung hoặc bãi bỏ một phần" in av.text


def test_an_answer_that_names_the_act_accounts_for_its_amendment_never_for_its_repeal(evidenced) -> None:
    ack = f"(được sửa đổi, bổ sung bởi {C})"
    assert cite(evidenced, f"Theo Điều 5 {L} {ack}, quy định như sau.").flag == "ok"
    assert cite(evidenced, f"Theo Điều 8 {L} {ack}, quy định như sau.").flag == "article_unverified"


def test_evidence_beside_linked_changes_changes_no_verdict(fused_pack) -> None:
    idx = world(fused_pack, [row("B802", "A801", ("6",), "repealed", "2022-01-01"),
                             row("C803", "A801", ("6",), "amended", "2025-01-01", evidence_only=True),
                             row("C803", "A801", ("7",), "amended", "2025-01-01", evidence_only=True)],
                events=[EV_B], parses=[OK_B])
    assert idx.article_state("A801", "6", on=ON).state == "repealed"     # the linked repeal decides, the evidence not
    assert idx.article_state("A801", "7", on=ON).state == "unverified"


# ----------------------------------------------------------------------------------------------- D11 (AS-6, AO-2)
@pytest.fixture(scope="module")
def windowed(fused_pack) -> ValidityIndex:
    """C803 repeals Điều 6 and amends Điều 7 and adds khoản 5 Điều 8 of A801: its text says from 2025-03-01, the
    metadata from 2025-01-01 (so certain from 2025-03-01, uncertain from 2025-01-01)."""
    return world(fused_pack, [row("C803", "A801", ("6",), "repealed", "2025-03-01", uncertain_from="2025-01-01"),
                              row("C803", "A801", ("7",), "amended", "2025-03-01", uncertain_from="2025-01-01"),
                              row("C803", "A801", ("8", "5"), "added", "2025-03-01", uncertain_from="2025-01-01")],
                 events=[EV_C], parses=[OK_C])


@pytest.mark.parametrize(("on", "repealed", "amended", "added"), [
    ("2024-12-31", "in_force", "in_force", "not_yet"),
    ("2025-01-01", "unverified", "unverified", "unverified"),
    ("2025-02-28", "unverified", "unverified", "unverified"),
    ("2025-03-01", "repealed", "amended", "amended"),
])
def test_between_the_two_dates_the_unit_is_a_caution(windowed, on, repealed, amended, added) -> None:
    states = (windowed.article_state("A801", "6", on=on).state, windowed.article_state("A801", "7", on=on).state,
              windowed.article_state("A801", "8", clause="5", on=on).state)
    assert states == (repealed, amended, added)


def test_the_window_names_both_dates(windowed) -> None:
    av = windowed.article_state("A801", "6", on="2025-02-01")
    assert av.text == (f"Điều 6 {A} bị bãi bỏ từ 2025-01-01 hoặc từ 2025-03-01 (Điều 1 {C}); dữ liệu chưa cho biết "
                       "việc bãi bỏ đã có hiệu lực tại ngày 2025-02-01 chưa")
    c = cite(windowed, f"Theo Điều 6 {A}, quy định như sau.", "2025-02-01")
    assert c.flag == "article_unverified" and "2025-01-01 hoặc từ 2025-03-01" in c.suggestion
    assert windowed.article_state("A801", "7", on="2025-02-01").text.startswith(
        f"Điều 7 {A} có thay đổi từ 2025-01-01 hoặc từ 2025-03-01 (Điều 1 {C})")


def test_a_window_that_does_not_precede_the_date_is_ignored(fused_pack) -> None:
    idx = world(fused_pack, [row("C803", "A801", ("6",), "repealed", "2025-01-01", uncertain_from="2025-02-01")],
                events=[EV_C], parses=[OK_C])
    assert idx.article_state("A801", "6", on="2025-01-15").state == "repealed"


# ---------------------------------------------------------------------------------------------- AO-5 (core side)
def test_a_narrowed_change_never_absorbs_the_same_acts_whole_repeal(fused_pack) -> None:
    idx = world(fused_pack, [row("B802", "A801", ("7",), "repealed", "2022-01-01", "1"),
                             row("B802", "A801", ("7",), "amended", "2022-01-01", "2", narrowed=True)],
                events=[EV_B], parses=[OK_B])
    assert idx.article_state("A801", "7", on=ON).state == "repealed"
    assert cite(idx, f"Theo Điều 7 {A}, lệ phí như sau.").flag == "article_repealed"


def test_a_rewrite_by_the_act_that_repeals_still_leaves_the_unit_amended(fused_pack) -> None:
    idx = world(fused_pack, [row("B802", "A801", ("7",), "repealed", "2022-01-01", "9"),
                             row("B802", "A801", ("7",), "amended", "2022-01-01", "2")],
                events=[EV_B], parses=[OK_B])
    assert idx.article_state("A801", "7", on=ON).state == "amended"          # REAL-1, unchanged


def test_a_narrowed_change_alone_says_part_of_the_unit_may_be_repealed(fused_pack) -> None:
    idx = world(fused_pack, [row("B802", "A801", ("7",), "amended", "2022-01-01", "2", narrowed=True)],
                events=[EV_B], parses=[OK_B])
    av = idx.article_state("A801", "7", on=ON)
    assert av.state == "amended" and av.text == (f"Điều 7 {A} đã được sửa đổi, bổ sung hoặc bãi bỏ một phần từ "
                                                 "2022-01-01 (Điều 2 Nghị định 802/2021/NĐ-CP)")


# ------------------------------------------------------------------------------------------------ packs before 2d
def test_a_pack_without_the_new_columns_reads_as_before(fused_pack) -> None:
    from tests.synth_articles import world_index

    changes = [("C803", "A801", "6", None, None, "repealed", "2025-01-01", "1"),
               ("C803", "A801", "7", None, None, "amended", "2025-01-01", "1")]
    old = world_index(fused_pack, events=[EV_C], changes=changes, parses=[OK_C])
    new = world(fused_pack, [row("C803", "A801", ("6",), "repealed", "2025-01-01"),
                             row("C803", "A801", ("7",), "amended", "2025-01-01")], events=[EV_C], parses=[OK_C])
    for unit in ("5", "6", "7"):
        a, b = old.article_state("A801", unit, on=ON), new.article_state("A801", unit, on=ON)
        assert (a.state, a.text, a.complete) == (b.state, b.text, b.complete)
