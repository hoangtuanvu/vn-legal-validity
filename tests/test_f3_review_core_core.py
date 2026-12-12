"""Findings of the core review: index.py, citations.py, the adapters, the commands and _allocator.py.

Each finding is a strict xfail until it is fixed (its record: the review's findings file, id RC-n). Everything here is
invented: the world of tests/synth_articles.py (Nghị định 801/2019/NĐ-CP = A801, articles 1-12, amended by B802 and
C803; Luật Mẫu Tổ chức 811/2017/QH14 = L811, articles 1-20, never amended), plus one document this file adds (a draft
law without a number or an issue date). Profile ``vileon``'s expected answers are those of 0.3.2 (main), computed on
the same invented world with 0.3.2's code.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from tests.synth_articles import (
    amendment_parses,
    article_events,
    world_index,
    world_tables,
    write_article_pack,
)
from vn_legal_validity.adapters._common import describe_report, resolve_provision
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import read_manifest
from vn_legal_validity.types import CAUTION_FLAGS

ON = "2025-06-01"
A = "Nghị định 801/2019/NĐ-CP"
L = "Luật Mẫu Tổ chức 811/2017/QH14"
EV_B = ("B802", "A801", "amended", "2022-01-01")
EV_C = ("C803", "A801", "amended", "2025-01-01")
EV_G = ("G807", "A801", "amended", "2025-01-01")


def _cites(idx: ValidityIndex, text: str, on: str = ON) -> list:
    return [c for c in idx.check_answer(text, on).citations if c.article]


def _contract(*citations: dict[str, Any]) -> str:
    return "Trả lời.\n```json\n" + json.dumps({"citations": list(citations)}, ensure_ascii=False) + "\n```"


# ----------------------------------------------------------------------------------- RC-1: D4, a contract's points
@pytest.mark.parametrize("points", [("a1", "a2"), ("ð", None), ("Ð", None)], ids=["a1-a2", "eth", "capital-eth"])
def test_rc1_profile_vileon_reads_a_contracts_points_as_0_3_2(fused_pack, points) -> None:
    idx = world_index(fused_pack, profile="vileon", events=[EV_B], changes=None, parses=None)
    answer = _contract(*({"document": A, "article": "5", **({"point": p} if p else {})} for p in points))
    report = idx.check_answer(answer, ON)
    # 0.3.2 reads neither point (one letter, a-z or đ, only), so both citations are Điều 5 and dedupe to one
    assert [(c.text, c.article) for c in report.citations] == [(A, "5")]


# ------------------------------------------------------------------------------- RC-2: D4, the phantom line's text
def test_rc2_profile_vileon_reports_a_missing_article_in_0_3_2s_words(fused_pack) -> None:
    idx = world_index(fused_pack, profile="vileon", changes=None, parses=None)
    report = idx.check_answer(f"Theo Điều 99 {L}, quy định như sau.", ON)
    assert describe_report(report, idx).splitlines()[1] == (
        f"- Điều 99 {L}: văn bản không có điều này. Luật Mẫu Tổ chức (811/2017/QH14) không có Điều 99.")


# ------------------------------------------------------------------------- RC-3: D4, references on the surfaces
REFS_0_3_2 = [("Điều 5 Luật Mẫu Tổ chức 2017", None, "no_number_no_name"),
              ("Nghị định 801/2019/NÐ-CP", None, "no_number_no_name")]


@pytest.mark.parametrize(("ref", "doc", "method"), REFS_0_3_2, ids=["article-then-name", "eth-in-number"])
def test_rc3_profile_vileon_surfaces_resolve_a_reference_as_0_3_2(fused_pack, ref, doc, method) -> None:
    idx = world_index(fused_pack, profile="vileon", changes=None, parses=None)
    assert (idx.resolve(ref, on=ON).doc_id, idx.resolve(ref, on=ON).method) == (doc, method)     # the library: 0.3.2's
    r = resolve_provision(idx, ref, ON)[0]          # what MCP check_validity, resolve_reference, ... and /v1/state use
    assert (r.doc_id, r.method) == (doc, method)


@pytest.mark.parametrize(("ref", "doc", "method"), REFS_0_3_2, ids=["article-then-name", "eth-in-number"])
def test_rc3_profile_vileon_cli_resolves_a_reference_as_0_3_2(fused_pack, tmp_path, capsys, ref, doc, method) -> None:
    pack = write_article_pack(fused_pack, tmp_path / "pack", changes=None, parses=None)
    for command in ("resolve", "state"):
        assert main([command, ref, "--pack", str(pack), "--profile", "vileon", "--on", ON]) == 1
        assert capsys.readouterr().out.strip() == f"not resolved ({method})"


# ------------------------------------------------------------------------------ RC-4: D4, audit's article rows
def test_rc4_audit_in_profile_vileon_prints_no_article_level_rows(vileon_pack, tmp_path, capsys) -> None:
    bank = tmp_path / "answers.jsonl"
    bank.write_text(json.dumps({"id": 1, "answer": "Theo Điều 3 Bộ luật Mẫu 2/2019/QH14, quy định như sau."},
                               ensure_ascii=False) + "\n", encoding="utf-8")
    assert main(["audit", str(bank), "--pack", str(vileon_pack), "--on", "2026-12-09"]) == 0
    out = capsys.readouterr().out
    assert "Article-repealed" not in out and "article-level" not in out.lower()


# ----------------------------------------------------- RC-5: an act without a number or an issue date (a draft law)
def _docs_like(schema: dict[str, Any], rows: Iterable[dict[str, Any]]) -> pl.DataFrame:
    base = {"source": "vileon", "vbpl_id": None, "number_key": None, "vbpl_key": None, "issuer": None, "scope": None,
            "vileon_expiry_date": None, "vileon_status_text_conflict": False, "vbpl_issue_date": None,
            "vbpl_effective_date": None, "vbpl_end_date": None, "vbpl_status": None}
    return pl.DataFrame([{**base, **r, "vileon_id": r["doc_id"]} for r in rows], schema=schema)


def _world_with(fused_pack: Path, docs: Sequence[dict[str, Any]], *, events: Iterable[Sequence[Any]],
                changes: Iterable[Sequence[Any]], parses: Iterable[Sequence[Any]]) -> ValidityIndex:
    tables = world_tables(fused_pack, events=events)
    tables["documents"] = pl.concat([tables["documents"], _docs_like(tables["documents"].schema, docs)])
    tables["article_events"] = article_events(changes)
    tables["amendment_parses"] = amendment_parses(parses)
    return ValidityIndex(fused_pack, read_manifest(fused_pack), tables, "vileon+vbpl")


# ViLeOn holds draft laws ("DỰ THẢO"): no number, no issue date, an effective date, status unknown (11 of the 13 amending
# documents without an issue date in the 2026-12 pack)
DRAFT = {"doc_id": "DRAFT1", "number": None, "doc_type": "Luật",
         "title": "Luật sửa đổi, bổ sung một số điều của Luật Mẫu Tổ chức", "title_core": None,
         "vileon_issue_date": None, "vileon_effective_date": "2025-01-01", "vileon_validity": "unknown"}


def test_rc5_a_repeal_by_an_act_without_a_number_or_an_issue_date_is_no_stale_verdict(fused_pack) -> None:
    idx = _world_with(fused_pack, [DRAFT], events=[("DRAFT1", "L811", "amended", "2025-01-01")],
                      changes=[("DRAFT1", "L811", "5", None, None, "repealed", "2025-01-01", "2")],
                      parses=[("DRAFT1", "L811", "parsed")])
    assert idx.article_state("L811", "5", on=ON).state != "repealed"
    (c,) = _cites(idx, f"Theo Điều 5 {L}, quy định như sau.")
    assert c.flag in CAUTION_FLAGS            # the data cannot show the act was ever issued: a caution, never stale


# --------------------------------------------------- RC-6: a same-day tie ordered by a missing issue date
def test_rc6_a_tie_with_an_act_whose_issue_date_is_unknown_is_uncertain(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C, EV_G],
                      changes=[("C803", "A801", "5", None, None, "repealed", "2025-01-01", "1"),     # issued 2024-12-26
                               ("G807", "A801", "5", None, None, "amended", "2025-01-01", "1")],    # no issue date
                      parses=[("C803", "A801", "parsed"), ("G807", "A801", "parsed")])
    # the same two acts with one issue date are uncertain (SEM-20); an unknown issue date cannot order them either
    assert idx.article_state("A801", "5", on=ON).state == "unverified"
    (c,) = _cites(idx, f"Theo Điều 5 {A}, quy định như sau.")
    assert c.flag == "article_unverified"


# --------------------------------------------------------------- RC-7: one unit number written several ways
@pytest.fixture(scope="module")
def repealed(fused_pack) -> ValidityIndex:
    """B802 repeals Điều 6 and khoản 2 Điều 7 of A801 from 2022-01-01; B802 is known article by article."""
    return world_index(fused_pack, events=[EV_B], parses=[("B802", "A801", "parsed")],
                       changes=[("B802", "A801", "6", None, None, "repealed", "2022-01-01", "1"),
                                ("B802", "A801", "7", "2", None, "repealed", "2022-01-01", "1")])


@pytest.mark.parametrize("answer", [
    f"Theo Điều 06 {A}, quy định như sau.", f"Theo Điều ６ {A}, quy định như sau.",
    f"Theo Điều ٦ {A}, quy định như sau.", f"Theo khoản 02 Điều 7 {A}, quy định như sau.",
    _contract({"document": A, "article": "06"}),
], ids=["leading-zero", "fullwidth", "arabic-indic", "clause-leading-zero", "contract-leading-zero"])
def test_rc7_a_repealed_unit_written_another_way_is_never_a_verified_ok(repealed, answer) -> None:
    assert repealed.check_answer(f"Theo Điều 6 {A}.", ON).citations[0].flag == "article_repealed"    # as written
    cited = _cites(repealed, answer)
    assert all(c.flag == "article_repealed" for c in cited), [(c.article, c.clause, c.flag) for c in cited]


@pytest.mark.parametrize(("article", "clause"), [("06", None), ("7", "02")])
def test_rc7_article_state_reads_a_number_with_a_leading_zero_as_the_number(repealed, article, clause) -> None:
    assert repealed.article_state("A801", article, clause=clause, on=ON).state == "repealed"


# ------------------------------------------------------------- RC-8: the allocator and an empty environment value
def test_rc8_an_empty_allocator_setting_is_not_counted_as_tuned() -> None:
    env = {**os.environ, "_RJEM_MALLOC_CONF": ""}
    code = ("import vn_legal_validity._allocator as a; "
            "print(a.STATE, a.tuned(), a.service_tuned(), a.gives_back(''), 'keeps freed memory' in a.describe())")
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True).stdout
    state, tuned, service, empty, untuned_text = out.split()
    assert (state, empty, untuned_text) == ("operator", "False", "True")    # the module's own reading of the value
    assert (tuned, service) == ("False", "False")


# ------------------------------------------------------------------- RC-9: REST /v1/resolve against /v1/state
@pytest.mark.parametrize("ref", ["Điều 5 Luật Mẫu Tổ chức 2017", "Nghị định 801/2019/NÐ-CP"],
                         ids=["article-then-name", "eth-in-number"])
def test_rc9_rest_resolve_and_state_resolve_a_reference_alike(fused_pack, ref) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    client = TestClient(create_app(world_index(fused_pack, changes=None, parses=None)))
    resolved = client.get("/v1/resolve", params={"ref": ref, "on": ON}).json()
    state = client.get("/v1/state", params={"ref": ref, "on": ON}).json()["resolution"]
    assert (resolved["doc_id"], resolved["method"]) == (state["doc_id"], state["method"])
