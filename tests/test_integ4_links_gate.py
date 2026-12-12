"""The D9 document links (``document_links.parquet``) and the gate.

The gate runs the publish guard on the files a pack lists (RP-3: a pack the guard refuses never passes the
gate, nor becomes ``current``); the links file came after it, so the gate checks it too, with the guard's own
rule (``pack.link_problems``). Every document, number and date here is invented (tests/test_f3_audit_doc_pack.py's
inputs).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import polars as pl
import pytest

from tests.test_article_events_pack import _restamp
from tests.test_f3_audit_doc_pack import _inputs
from vn_legal_validity.pack import (
    LINKS_CHECK,
    LINKS_FILE,
    activation_gate,
    build_pack,
    gate_packs,
    read_manifest,
    verify,
)

ON = "2026-12-09"


@pytest.fixture(scope="module")
def packs(tmp_path_factory) -> tuple[Path, Path]:
    """The same inputs with and without vbpl.vn's 'Bãi bỏ' row that only the links file keeps."""
    kg, vb = _inputs(tmp_path_factory.mktemp("i4-inputs"))
    linked = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0",
                        out_dir=tmp_path_factory.mktemp("i4-linked"), count_on=ON)
    kg2, vb2 = _inputs(tmp_path_factory.mktemp("i4-inputs-u"))
    rel = pl.read_parquet(vb2 / "relationships.parquet")
    rel.filter(~((pl.col("doc_id") == "AD1R") & (pl.col("relationship") == "Bãi bỏ"))).write_parquet(
        vb2 / "relationships.parquet")
    unlinked = build_pack(vileon_dir=kg2, vbpl_dir=vb2, vbpl_revision="synthetic0",
                          out_dir=tmp_path_factory.mktemp("i4-unlinked"), count_on=ON)
    return linked, unlinked


def _check(report: dict, name: str) -> dict | None:
    return next((c for c in report["checks"] if c["check"] == name), None)


def test_the_gate_checks_the_links_a_pack_lists(packs) -> None:
    linked, unlinked = packs
    assert LINKS_FILE in read_manifest(linked)["files"]
    g = gate_packs(unlinked, linked, on=ON)
    c = _check(g, LINKS_CHECK)
    assert c is not None and c["passed"], c
    assert _check(gate_packs(linked, unlinked, on=ON), LINKS_CHECK) is None     # nothing listed, nothing checked


@pytest.mark.parametrize("frame", [
    {"acting_doc_id": ["vbpl:AD1R"], "affected_doc_id": ["vbpl:AD1a"], "relationship": ["Thay thế"]},
    {"acting_doc_id": ["vbpl:AD1R"], "affected_doc_id": ["một câu bịa đặt"], "relationship": ["Bãi bỏ"]},
    {"acting_doc_id": ["vbpl:AD1R"], "affected_doc_id": ["vbpl:AD1a"], "note": ["x"]},
])
def test_a_pack_whose_links_the_guard_refuses_never_passes_the_gate_nor_activates(packs, tmp_path, frame) -> None:
    linked, unlinked = packs
    bad = tmp_path / "bad" / linked.name
    shutil.copytree(linked, bad)
    pl.DataFrame(frame).write_parquet(bad / LINKS_FILE)
    _restamp(bad)                      # re-hashed: the checksums pass, only the guard's rule can refuse it
    assert verify(bad) == []
    g = gate_packs(unlinked, bad, on=ON)
    c = _check(g, LINKS_CHECK)
    assert c is not None and not c["passed"] and not g["passed"], c
    assert "bịa đặt" not in c["detail"] and "Thay thế" not in c["detail"]      # counts and columns, never a value
    assert not activation_gate(unlinked, bad, enforce_change=False, on=ON)["passed"]
