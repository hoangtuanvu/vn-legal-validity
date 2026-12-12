"""The semantics review: findings in the core (index.py, citations.py, commands, adapters).

Each test is a confirmed defect, marked ``xfail(strict=True)`` with its finding id; a fix makes it pass and removes the
marker. Synthetic data only (tests/synth_articles.py's invented world: Nghị định 801/2019/NĐ-CP = A801, amended by
B802 (from 2022-01-01), C803 (from 2025-01-01), ...).
"""

from __future__ import annotations

import io
import json
import time

import polars as pl
import pytest

from tests.synth_articles import ON, amendment_parses, article_events, world_index, world_tables
from vn_legal_validity.citations import parse_contract, split_provision
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import read_manifest
from vn_legal_validity.types import ARTICLE_STALE_FLAGS, CitationCheck

A = "Nghị định 801/2019/NĐ-CP"
B = "Nghị định 802/2021/NĐ-CP"
C = "Nghị định 803/2024/NĐ-CP"
EV_B = ("B802", "A801", "amended", "2022-01-01")
EV_C = ("C803", "A801", "amended", "2025-01-01")
OK_B = ("B802", "A801", "parsed")
OK_C = ("C803", "A801", "parsed")


def ch(acting: str, unit: tuple, op: str, date: str | None, acting_article: str | None = None,
       affected: str = "A801") -> tuple:
    return (acting, affected, *unit, op, date, acting_article)


def cite(idx: ValidityIndex, text: str, on: str = ON) -> CitationCheck:
    """The first citation that names an article."""
    return next(c for c in idx.check_answer(text, on).citations if c.article)


# ------------------------------------------------------------------------------------------------- high
# SEM-1: fixed (strict xfail removed)
@pytest.mark.parametrize(("changes", "unit"), [
    ([ch("B802", ("5", None, None), "repealed", "2022-01-01", "1"),
      ch("C803", ("5", None, None), "added", "2025-01-01", "52")], "Điều 5"),          # repealed, re-added
    ([ch("B802", ("5", "2", None), "repealed", "2022-01-01", "1"),
      ch("C803", ("5", None, None), "amended", "2025-01-01", "52")], "khoản 2 Điều 5"),  # its article rewritten later
    ([ch("B802", ("5", None, None), "repealed", "2022-01-01", "1"),
      ch("C803", ("5", "3", None), "added", "2025-01-01", "52")], "Điều 5"),          # a clause of it re-added
], ids=["re-added", "article-rewritten", "clause-re-added"])
def test_sem1_acknowledging_the_act_that_brought_a_repealed_unit_back_is_never_stale(fused_pack, changes,
                                                                                     unit) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C], changes=changes)
    assert cite(idx, f"Theo {unit} {A}, quy định mẫu.").flag == "article_amended"      # without the acknowledgment
    text = f"Theo {unit} {A} (được sửa đổi, bổ sung bởi {C}), quy định mẫu."
    rep = idx.check_answer(text, ON)
    assert cite(idx, text).flag in ("ok", "article_amended")
    assert rep.ok and idx.repair_prompt(rep) is None


# SEM-2: fixed (strict xfail removed)
def test_sem2_an_article_the_original_lists_is_never_not_yet(fused_pack) -> None:
    # parser output seen on real data: "Bổ sung Điều 26 như sau: ..." (content added to an existing article), or a
    # re-add after a repeal the pack does not know: an 'added' change to an article A801's own text has
    only_add = world_index(fused_pack, events=[EV_C], parses=[OK_C],
                           changes=[ch("C803", ("7", None, None), "added", "2025-01-01", "52")])
    early = cite(only_add, f"Theo Điều 7 {A}, quy định mẫu.", "2021-06-01")        # before any amendment
    assert early.flag == "ok" and early.article_validity.state == "in_force"
    # the repeal before the re-add is by an act not known article by article: the data cannot tell
    readd = world_index(fused_pack, events=[EV_B, EV_C], parses=[("B802", "A801", "no_text"), OK_C],
                        changes=[ch("C803", ("5", None, None), "added", "2025-01-01", "52")])
    mid = cite(readd, f"Theo Điều 5 {A}, quy định mẫu.", "2023-01-01")
    assert mid.flag == "article_unverified" and mid.article_validity.state == "unverified"


# SEM-3: fixed (strict xfail removed)
def test_sem3_layer_one_never_calls_an_article_absent_when_the_act_was_partly_changed(fused_pack) -> None:
    # P812: its own status says partly amended, no amending event explains it (Layer 2 says unverified)
    for files in (True, False):
        idx = world_index(fused_pack, changes=[] if files else None, parses=[] if files else None)
        c = cite(idx, "Theo Điều 9 Nghị định 812/2018/NĐ-CP, quy định mẫu.")
        assert (c.flag, c.article_validity.state) == ("article_unverified", "unverified"), files
    # A801 and its vbpl.vn twin are one act; the amending event sits on the twin (Layer 2 says unverified)
    for files in (True, False):
        idx = world_index(fused_pack, twins=True, events=[("C803", "vbpl:T801", "amended", "2025-01-01", "vbpl")],
                          changes=[] if files else None, parses=[("C803", "vbpl:T801", "no_text")] if files else None)
        av = idx.article_state("A801", "13", on=ON)
        assert (av.state, av.complete) == ("unverified", False), files
        rep = idx.check_answer('```json\n{"citations": [{"document": "A801", "article": 13}]}\n```', ON)
        assert [c.flag for c in rep.citations] == ["article_unverified"] and rep.ok, files


# SEM-4: fixed (strict xfail removed)
def test_sem4_layer_one_never_verifies_an_unlisted_article_before_the_first_amendment(fused_pack) -> None:
    layer1 = world_index(fused_pack, events=[EV_B], changes=None, parses=None)
    layer2 = world_index(fused_pack, events=[EV_B], changes=[], parses=[OK_B])
    assert cite(layer2, f"Theo Điều 99 {A}.", "2021-06-01").flag == "phantom_article"
    av = layer1.article_state("A801", "99", on="2021-06-01")
    assert not (av.state == "in_force" and av.complete)
    assert cite(layer1, f"Theo Điều 99 {A}.", "2021-06-01").flag in ("phantom_article", "article_unverified")


# SEM-5: fixed (strict xfail removed)
@pytest.mark.parametrize("text", [
    f"Điều 6 {A} đã bị bãi bỏ từ ngày 01/01/2025 bởi {C}.",
    f"Điều 6 {A} (đã bị bãi bỏ) từng quy định mức phạt mẫu.",
    f"Điều 6 {A} hết hiệu lực từ ngày 01/01/2025.",
])
def test_sem5_a_repeal_the_answer_states_is_not_stale(fused_pack, text) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C],
                      changes=[ch("C803", ("6", None, None), "repealed", "2025-01-01", "52")])
    doc_level = idx.check_answer("Điều 35 Bộ luật Lao động 10/2012/QH13 đã hết hiệu lực.", ON)
    assert [c.flag for c in doc_level.citations] == ["superseded_mention"] and doc_level.ok
    rep = idx.check_answer(text, ON)
    assert cite(idx, text).flag not in ARTICLE_STALE_FLAGS
    assert rep.ok and idx.repair_prompt(rep) is None


# SEM-6: fixed (strict xfail removed)
def test_sem6_an_unplaceable_change_to_a_repealed_unit_degrades_the_repeal_to_a_caution(fused_pack) -> None:
    # G807 has no dates at all: its change to Điều 5 may come after B802's repeal and bring the article back
    idx = world_index(fused_pack, events=[EV_B, ("G807", "A801", "amended", None)],
                      parses=[OK_B, ("G807", "A801", "parsed")],
                      changes=[ch("B802", ("5", None, None), "repealed", "2022-01-01", "1"),
                               ch("G807", ("5", None, None), "amended", None, "2")])
    av = idx.article_state("A801", "5", on=ON)
    assert av.complete is False and av.state != "repealed"
    assert idx.check_answer(f"Theo Điều 5 {A}.", ON).ok


def _with_metadata(fused_pack, *, doc_id: str, effective: str, events, changes, parses) -> ValidityIndex:
    """The world plus an adopter's metadata overlay that gives ``doc_id`` an effective date."""
    t = world_tables(fused_pack, events=events)
    docs = t["documents"]
    for col in ("meta_id", "meta_issue_date", "meta_effective_date", "meta_end_date", "meta_status", "meta_as_of"):
        if col not in docs.columns:
            docs = docs.with_columns(pl.lit(None, dtype=pl.Utf8).alias(col))
    mine = pl.col("doc_id") == doc_id
    t["documents"] = docs.with_columns(*[pl.when(mine).then(pl.lit(v)).otherwise(pl.col(k)).alias(k) for k, v in (
        ("meta_id", "m-1"), ("meta_effective_date", effective), ("meta_status", "in_force"),
        ("meta_as_of", "2026-01-01"))])
    t["article_events"] = article_events(changes)
    t["amendment_parses"] = amendment_parses(parses)
    manifest = dict(read_manifest(fused_pack))
    manifest["profiles"] = [*manifest["profiles"], "vileon+vbpl+metadata"]
    return ValidityIndex(fused_pack, manifest, t, "vileon+vbpl+metadata")


# SEM-7: fixed (strict xfail removed)
def test_sem7_an_undated_change_waits_for_the_effective_date_the_pack_knows(fused_pack) -> None:
    # E805 was issued 2023-05-01 with no effective date in ViLeOn/vbpl.vn; the adopter's metadata says 2023-07-01
    idx = _with_metadata(fused_pack, doc_id="E805", effective="2023-07-01", events=[("E805", "A801", "amended", None)],
                         changes=[ch("E805", ("5", None, None), "repealed", None, "3")],
                         parses=[("E805", "A801", "parsed")])
    assert idx.doc_state("E805", "2023-06-01") == "forthcoming"
    assert cite(idx, f"Theo Điều 5 {A}.", "2023-06-01").flag not in ARTICLE_STALE_FLAGS
    assert cite(idx, f"Theo Điều 5 {A}.", "2023-07-01").flag == "article_repealed"


# SEM-8: fixed (citations.parse_contract: a nesting too deep to decode is no block)
@pytest.mark.parametrize("text", ['{"citations": ' + "[" * 100_000,
                                  '```json\n{"citations": ' + "[" * 100_000 + "\n```",
                                  '{"citations": [' * 5_000])
def test_sem8_a_deeply_nested_json_answer_does_not_crash(idx_f, text) -> None:
    rep = idx_f.check_answer(text, "2026-12-09")
    assert rep.ok
    assert parse_contract(text)[1] is False


# SEM-9: fixed (strict xfail removed)
def test_sem9_profile_vileon_state_has_no_article_level(fused_pack, capsys) -> None:
    # Thông tư 4/2024/TT-BMA (400) is amended by 5/2025/TT-BMA (500) from 2025-06-01 in the synthetic inputs
    ref = "Điều 1 Thông tư 4/2024/TT-BMA"
    assert main(["state", "--pack", str(fused_pack), "--profile", "vileon", "--on", "2026-12-09", ref]) == 0
    out = capsys.readouterr().out
    assert not any(line.startswith("article ") for line in out.splitlines())
    assert main(["state", "--pack", str(fused_pack), "--profile", "vileon", "--on", "2026-12-09", "--json", ref]) == 0
    assert json.loads(capsys.readouterr().out).get("article") is None
    v = ValidityIndex.load(fused_pack, profile="vileon")
    [c] = [c for c in v.check_answer(f"Theo {ref}.", "2026-12-09").citations if c.article]
    assert (c.flag, c.article_validity) == ("ok", None)        # check_answer in the same profile: no article level


# ------------------------------------------------------------------------------------------------- medium
# SEM-11: fixed (strict xfail removed)
def test_sem11_a_repealed_unit_is_named_with_the_repeal_that_ended_it(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5", "2", None), "repealed", "2022-01-01", "1"),
                               ch("C803", ("5", None, None), "repealed", "2025-01-01", "52")])
    rep = idx.check_answer(f"Theo khoản 2 Điều 5 {A}.", ON)
    [c] = rep.citations
    assert c.flag == "article_repealed"
    assert c.suggestion == f"Khoản 2 Điều 5 {A} bị bãi bỏ từ 2022-01-01 (Điều 1 {B})."
    assert f"- khoản 2 Điều 5 {A}: bị bãi bỏ từ 2022-01-01 (Điều 1 {B})." in (idx.repair_prompt(rep) or "")


# SEM-12: fixed (strict xfail removed)
@pytest.mark.parametrize("later", [("5", None, None), ("5", "3", None)], ids=["article-re-added", "clause-re-added"])
def test_sem12_a_repeal_is_never_worded_as_an_addition_or_amendment(fused_pack, later) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5", None, None), "repealed", "2022-01-01", "1"),
                               ch("C803", later, "added", "2025-01-01", "52")])
    av = idx.article_state("A801", "5", on=ON)
    assert av.state == "amended"
    assert "802/2021" not in av.text or "bãi bỏ" in av.text, av.text


# SEM-13: fixed (strict xfail removed)
def test_sem13_an_acknowledgment_changes_the_flag_not_the_article_facts(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, ("C803", "A801", "no_text")],
                      changes=[ch("B802", ("5", None, None), "amended", "2022-01-01", "1")])
    c = cite(idx, f"Theo Điều 5 {A} (được sửa đổi, bổ sung bởi {B}), quy định mẫu.")
    assert c.flag in ("ok", "article_unverified") and c.article_validity.changes
    assert c.article_validity.state != "in_force" and "không có sửa đổi" not in c.article_validity.text
    c = cite(idx, f"Theo Điều 9 {A} (được sửa đổi, bổ sung bởi {C}), quy định mẫu.")
    assert c.flag == "ok"                                     # the answer names the act: no caution (by design)
    assert c.article_validity.complete is False and c.article_validity.unparsed == ("C803",)


# SEM-14: fixed (strict xfail removed)
@pytest.mark.parametrize(("unit", "ack"), [
    ("Điều 6a", f" (được bổ sung bởi {C})"), ("Điều 6a", f" (được bổ sung theo {C})"),
    ("Điều 6a", f" (đã được bổ sung tại khoản 5 Điều 52 {C})"), ("Điều 6a", " (bổ sung năm 2024)"),
    ("Điều 5", f" (được bổ sung, sửa đổi bởi {B})"),
])
def test_sem14_an_addition_acknowledged_in_the_answer_is_not_a_caution(fused_pack, unit, ack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5", None, None), "amended", "2022-01-01", "1"),
                               ch("C803", ("6a", None, None), "added", "2025-01-01", "52")])
    assert cite(idx, f"Theo {unit} {A}{ack} thì mức phạt là mẫu.").flag == "ok"


# SEM-15: fixed (strict xfail removed)
def test_sem15_an_acknowledgment_after_a_name_with_nam_counts(fused_pack) -> None:
    idx = world_index(fused_pack, events=[("C803", "L811", "amended", "2025-01-01")],
                      parses=[("C803", "L811", "parsed")],
                      changes=[ch("C803", ("3", None, None), "amended", "2025-01-01", "52", affected="L811")])
    assert cite(idx, f"Theo Điều 3 Luật Mẫu Tổ chức 2017 (được sửa đổi, bổ sung bởi {C}), quy định mẫu.").flag == "ok"
    c = cite(idx, f"Theo Điều 3 Luật Mẫu Tổ chức năm 2017 (được sửa đổi, bổ sung bởi {C}), quy định mẫu.")
    assert c.start >= 0 and c.flag == "ok"


def _repealed_world(fused_pack) -> ValidityIndex:
    """Điều 5 and Điều 6 repealed, khoản 2 Điều 7 repealed, điểm a1 khoản 3 Điều 7 repealed, Điều 4a added then
    repealed; every act parsed."""
    return world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C], changes=[
        ch("B802", ("7", "2", None), "repealed", "2022-01-01", "1"),
        ch("B802", ("7", "3", "a1"), "repealed", "2022-01-01", "1"),
        ch("B802", ("4a", None, None), "added", "2022-01-01", "1"),
        ch("C803", ("4a", None, None), "repealed", "2025-01-01", "52"),
        ch("C803", ("5", None, None), "repealed", "2025-01-01", "52"),
        ch("C803", ("6", None, None), "repealed", "2025-01-01", "52")])


def _units(idx: ValidityIndex, text: str) -> dict[tuple, str]:
    return {(c.article, c.clause, c.point): c.flag for c in idx.check_answer(text, ON).citations if c.article}


# SEM-16: fixed (citations.fused_citations and split_provision read the article first)
def test_sem16_article_first_unit_order_is_read(fused_pack) -> None:
    idx = _repealed_world(fused_pack)
    assert _units(idx, f"Theo Điều 7 khoản 2 {A}, quy định mẫu.") == {("7", "2", None): "article_repealed"}
    assert split_provision(f"Điều 7 khoản 2 {A}") == (A, "7", "2", None)


# SEM-17: fixed (the fused reading and split_provision read an upper-case suffix)
def test_sem17_an_upper_case_article_suffix_is_read(fused_pack) -> None:
    idx = _repealed_world(fused_pack)
    assert _units(idx, f"Theo Điều 4A {A}, quy định mẫu.") == {("4a", None, None): "article_repealed"}
    assert split_provision(f"Điều 4A {A}") == (A, "4a", None, None)


# SEM-18: fixed (the fused reading reads a point with a digit)
def test_sem18_a_point_with_a_digit_is_read(fused_pack) -> None:
    idx = _repealed_world(fused_pack)
    assert _units(idx, f"Theo điểm a1 khoản 3 Điều 7 {A}, quy định mẫu.") == {("7", "3", "a1"): "article_repealed"}


# SEM-19: fixed (the fused reading expands lists and ranges, bounded)
def test_sem19_lists_and_ranges_keep_every_unit(fused_pack) -> None:
    idx = _repealed_world(fused_pack)
    for text in (f"Theo từ Điều 5 đến Điều 7 {A}.", f"Theo Điều 5 đến Điều 7 {A}.", f"Theo Điều 5, 6 và 7 {A}."):
        got = _units(idx, text)
        assert {("5", None, None), ("6", None, None), ("7", None, None)} <= set(got), text
        assert got[("5", None, None)] == got[("6", None, None)] == "article_repealed", text
    assert _units(idx, f"Theo Điều 5 và 6 {A}.") == {("5", None, None): "article_repealed",
                                                      ("6", None, None): "article_repealed"}
    assert _units(idx, f"Theo Điều 6 và khoản 2 Điều 7 {A}.") == {("6", None, None): "article_repealed",
                                                                   ("7", "2", None): "article_repealed"}
    assert {("7", "2", "a"), ("7", "2", "b")} <= set(_units(idx, f"Theo điểm a, b khoản 2 Điều 7 {A}."))


# SEM-20: fixed (strict xfail removed)
def test_sem20_a_same_day_contradiction_between_two_acts_is_a_caution(fused_pack) -> None:
    # F06 (6/2017/TT-BFA) and F06B (61/2017/TT-BFA) are both issued 2017-05-01 in the synthetic inputs; which one
    # repeals Điều 5 and which one amends it must not decide between stale and caution
    states = {}
    for repeals, amends in (("F06", "F06B"), ("F06B", "F06")):
        idx = world_index(fused_pack, events=[("F06", "A801", "amended", "2025-01-01"),
                                              ("F06B", "A801", "amended", "2025-01-01")],
                          parses=[("F06", "A801", "parsed"), ("F06B", "A801", "parsed")],
                          changes=[ch(repeals, ("5", None, None), "repealed", "2025-01-01", "1"),
                                   ch(amends, ("5", None, None), "amended", "2025-01-01", "1")])
        states[repeals] = idx.article_state("A801", "5", on=ON).state
    assert "repealed" not in states.values(), states


def _growth(run, small: int, large: int) -> float:
    """How much longer the large input takes than the small one (a linear check grows ~large/small)."""
    def timed(n: int) -> float:
        t0 = time.perf_counter()
        run(n)
        return time.perf_counter() - t0
    timed(small)                                      # warm caches
    return timed(large) / max(timed(small), 1e-4)


# SEM-21: fixed (citations._json_blocks finds fenced blocks in linear time)
def test_sem21_fenced_json_openers_are_linear(idx_f) -> None:
    ratio = _growth(lambda n: idx_f.check_answer("```{" * n, "2026-12-09"), 2_500, 10_000)
    assert ratio < 8, ratio


# SEM-22: fixed (strict xfail removed)
def test_sem22_many_citations_of_an_ended_document_are_linear(idx_f) -> None:
    def run(n: int) -> None:
        cits = [f"khoản {k} Điều {a} Bộ luật Lao động 10/2012/QH13" for a in range(1, 101) for k in range(1, 101)][:n]
        idx_f.check_answer("Theo " + "; ".join(cits) + ".", "2026-12-09")
    ratio = _growth(run, 1_000, 4_000)
    assert ratio < 8, ratio


# ------------------------------------------------------------------------------------------------- low
# SEM-23: fixed (check, MCP check_citations and the LangChain note name the article alone in profile vileon)
def test_sem23_profile_vileon_check_prints_the_article_as_v03(fused_pack, monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("Theo khoản 2 Điều 1 Thông tư 4/2024/TT-BMA, quy định mẫu."))
    assert main(["check", "--pack", str(fused_pack), "--profile", "vileon", "--on", "2026-12-09"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "ok                 Điều 1 Thông tư 4/2024/TT-BMA"


# SEM-24: fixed (citations.normalize_answer reads Ð as Đ in the fused profiles)
def test_sem24_eth_d_is_read_as_dieu(fused_pack) -> None:
    idx = _repealed_world(fused_pack)
    assert _units(idx, f"Theo Ðiều 6 {A}, quy định mẫu.") == {("6", None, None): "article_repealed"}


# SEM-25: fixed (strict xfail removed)
def test_sem25_the_line_of_a_document_in_conflict_is_grammatical(fused_pack) -> None:
    idx = world_index(fused_pack, changes=[], parses=[])
    av = idx.article_state("800", "1", on="2026-06-01")          # Luật Thuế Mẫu 8/2014/QH13: conflict on that date
    assert av.state == "not_applicable" and av.document.state == "conflict"
    assert "văn bản tình trạng" not in av.text, av.text
