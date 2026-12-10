"""pack gate (E4): may a rebuilt pack replace the one in use? Synthetic "next version" inputs (tests/synth.py)."""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl

from tests.synth import vbpl_tables, vileon_tables
from vn_legal_validity.cli import main
from vn_legal_validity.pack import build_pack, gate_packs, gate_text

ON = "2026-12-09"


def _build(root: Path, vileon=None, vbpl=None) -> Path:
    vt = vileon_tables()
    meta, rels = vbpl_tables()
    if vileon:
        vt = vileon(vt)
    if vbpl:
        meta, rels = vbpl(meta, rels)
    kg, vb = root / "kg", root / "vbpl"
    kg.mkdir(parents=True)
    vb.mkdir(parents=True)
    for name, df in vt.items():
        df.write_parquet(kg / f"{name}.parquet")
    meta.write_parquet(vb / "metadata.parquet")
    rels.write_parquet(vb / "relationships.parquet")
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic1", out_dir=root / "packs", count_on=ON)


def _check(g: dict, name: str) -> dict:
    return next(c for c in g["checks"] if c["check"] == name)


def test_a_rebuild_from_unchanged_inputs_passes(fused_pack, tmp_path) -> None:
    g = gate_packs(fused_pack, _build(tmp_path), on=ON)
    assert g["passed"], gate_text(g)


def test_each_limit_prints_as_set(fused_pack, tmp_path) -> None:
    """The activation gate's 0.5% once printed as "at most 0%"."""
    g = gate_packs(fused_pack, _build(tmp_path / "a"), on=ON, max_flip_share=0.005, max_removed_share=0.0)
    assert _check(g, "state flips")["detail"].endswith("at most 0.5%)")
    assert _check(g, "removed documents")["detail"].endswith("at most 0%)")
    d = gate_packs(fused_pack, _build(tmp_path / "b"), on=ON)
    assert _check(d, "state flips")["detail"].endswith("at most 5%)")
    assert _check(d, "removed documents")["detail"].endswith("at most 1%)")
    assert _check(g, "state flips")["detail"].startswith("0 of ")
    assert _check(g, "10/2012/QH13 ended 2021-01-01, replaced by 45/2019/QH14")["passed"]
    assert g["diff"]["states"]["changed"] == 0 and g["diff"]["conflicts"]["delta"] == 0


def test_a_mass_change_fails_on_flips(fused_pack, tmp_path) -> None:
    def vbpl(meta, rels):   # an export that marks everything ended
        return meta.with_columns(pl.lit("Hết hiệu lực toàn bộ").alias("tinh_trang_hieu_luc")), rels

    g = gate_packs(fused_pack, _build(tmp_path, vbpl=vbpl), on=ON)
    assert not g["passed"] and not _check(g, "state flips")["passed"]


def test_removed_documents_and_blocking_drift_fail(fused_pack, tmp_path) -> None:
    def vbpl(meta, rels):   # a truncated export
        return meta.head(meta.height // 2), rels

    g = gate_packs(fused_pack, _build(tmp_path / "a", vbpl=vbpl), on=ON)
    assert not _check(g, "removed documents")["passed"]

    def vileon(vt):
        return {**vt, "documents": vt["documents"].with_columns(pl.lit("renamed_class_v3").alias("validity"))}

    g = gate_packs(fused_pack, _build(tmp_path / "b", vileon=vileon), on=ON)
    assert not _check(g, "drift")["passed"] and "vileon.documents.validity" in _check(g, "drift")["detail"]


def test_a_wrong_known_answer_fails(fused_pack, tmp_path) -> None:
    def vileon(vt):   # a release that lost the 2021 replacement of the Labour Code
        docs = vt["documents"].with_columns(
            pl.when(pl.col("doc_id") == "1012").then(None).otherwise(pl.col("expiry_date")).alias("expiry_date"),
            pl.when(pl.col("doc_id") == "1012").then(pl.lit("in_force")).otherwise(pl.col("validity")).alias("validity"))
        changes = vt["changes"].filter(pl.col("affected_doc_id") != "1012")
        return {**vt, "documents": docs, "changes": changes}

    def vbpl(meta, rels):
        return meta.filter(pl.col("id") != "b-1012"), rels.filter(pl.col("other_doc_id") != "b-1012")

    g = gate_packs(fused_pack, _build(tmp_path, vileon=vileon, vbpl=vbpl), on=ON, max_removed_share=1.0)
    assert not _check(g, "10/2012/QH13 ended 2021-01-01, replaced by 45/2019/QH14")["passed"]


def test_new_conflicts_over_the_limit_fail(fused_pack, tmp_path) -> None:
    def vbpl(meta, rels):   # vbpl now says the replaced Labour Code is in force: a new conflict
        return meta.with_columns(pl.when(pl.col("id") == "b-1012").then(pl.lit("Còn hiệu lực"))
                                 .otherwise(pl.col("tinh_trang_hieu_luc")).alias("tinh_trang_hieu_luc")), rels

    new = _build(tmp_path, vbpl=vbpl)
    assert gate_packs(fused_pack, new, on=ON)["passed"] is not None
    g = gate_packs(fused_pack, new, on=ON, max_new_conflicts=0, max_flip_share=1.0)
    assert not _check(g, "new conflicts")["passed"]


def test_cli_exit_codes_and_report(fused_pack, tmp_path, capsys) -> None:
    same = _build(tmp_path / "same")
    assert main(["pack", "gate", str(fused_pack), str(same), "--on", ON, "--out", str(tmp_path / "g.json")]) == 0
    assert "PASSED" in capsys.readouterr().out
    assert json.loads((tmp_path / "g.json").read_text(encoding="utf-8"))["passed"] is True

    def vbpl(meta, rels):
        return meta.head(meta.height // 2), rels

    broken = _build(tmp_path / "broken", vbpl=vbpl)
    assert main(["pack", "gate", str(fused_pack), str(broken), "--on", ON, "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["passed"] is False and any(not c["passed"] for c in report["checks"])
