"""pack diff --id-map / --changed-ids (E3): which document each old id became, and which ids a downstream index must
refresh. Synthetic "next version" inputs (tests/synth.py)."""

from __future__ import annotations

import csv
from pathlib import Path

import polars as pl

from tests.synth import vbpl_tables, vileon_tables
from vn_legal_validity.cli import main
from vn_legal_validity.pack import build_pack, diff_packs, id_map

ON = "2026-12-09"
RENAMED = {"4519": "v3-4519", "1012": "v3-1012"}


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


def _rename_ids(vt: dict[str, pl.DataFrame]) -> dict[str, pl.DataFrame]:
    """ViLeOn renumbering two documents between releases."""
    def ren(col: str) -> pl.Expr:
        return pl.col(col).replace(RENAMED)

    arts = vt["articles"].with_columns(ren("doc_id"), pl.col("article_id").str.replace(r"^4519::", "v3-4519::")
                                       .str.replace(r"^1012::", "v3-1012::"))
    return {**vt, "documents": vt["documents"].with_columns(ren("doc_id")),
            "changes": vt["changes"].with_columns(ren("acting_doc_id"), ren("affected_doc_id")), "articles": arts}


def _rows(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_identical_packs_keep_every_id_and_refresh_nothing(fused_pack, tmp_path) -> None:
    d = diff_packs(fused_pack, fused_pack, on=ON, id_map_path=tmp_path / "map.csv",
                   changed_ids_path=tmp_path / "changed.csv")
    assert d["ids"]["remapped"] == 0 and d["ids"]["to_refresh"] == 0 and d["ids"]["same_id"] == d["old"]["documents"]
    assert _rows(tmp_path / "changed.csv") == []
    assert {r["method"] for r in _rows(tmp_path / "map.csv")} == {"same_id"}


def test_renumbered_documents_are_mapped_not_removed(fused_pack, tmp_path) -> None:
    new = _build(tmp_path, vileon=_rename_ids)
    m = id_map(fused_pack, new)
    assert m["map"]["4519"] == ("v3-4519", "number+date+issuer") and m["map"]["1012"][0] == "v3-1012"
    assert "4519" not in m["removed"] and "v3-4519" not in m["added"]
    d = diff_packs(fused_pack, new, on=ON, changed_ids_path=tmp_path / "changed.csv")
    assert d["documents"]["added"] == d["documents"]["removed"] == 0 and d["states"]["changed"] == 0
    assert d["ids"]["remapped"] == 2
    rows = _rows(tmp_path / "changed.csv")
    assert {(r["old_id"], r["new_id"], r["change"]) for r in rows} == {("4519", "v3-4519", "remapped"),
                                                                       ("1012", "v3-1012", "remapped")}


def test_a_state_change_on_a_renumbered_document_is_compared(fused_pack, tmp_path) -> None:
    def vileon(vt):
        vt = _rename_ids(vt)
        docs = vt["documents"].with_columns(   # the new Labour Code ends in the next release
            pl.when(pl.col("doc_id") == "v3-4519").then(pl.lit("2026-07-01")).otherwise(pl.col("expiry_date"))
            .alias("expiry_date"),
            pl.when(pl.col("doc_id") == "v3-4519").then(pl.lit("expired")).otherwise(pl.col("validity"))
            .alias("validity"))
        return {**vt, "documents": docs}

    new = _build(tmp_path, vileon=vileon)
    d = diff_packs(fused_pack, new, on=ON, changed_ids_path=tmp_path / "changed.csv")
    row = next(r for r in _rows(tmp_path / "changed.csv") if r["old_id"] == "4519")
    assert row["new_id"] == "v3-4519" and row["change"] == "state_changed" and row["old_state"] != row["new_state"]
    assert d["states"]["changed"] >= 1


def test_removed_and_added_documents_and_no_guess_on_duplicates(fused_pack, tmp_path) -> None:
    def vbpl(meta, rels):
        meta = meta.filter(pl.col("id") != "Q3")                       # removed upstream
        twin = meta.filter(pl.col("id") == "Q1").with_columns(pl.lit("Q1-twin").alias("id"))
        new = meta.filter(pl.col("id") == "L10").with_columns(         # a new document
            pl.lit("L11").alias("id"), pl.lit("11/2026/QH15").alias("so_ky_hieu"))
        rels = rels.filter((pl.col("doc_id") != "Q3") & (pl.col("other_doc_id") != "Q3"))
        return pl.concat([meta, twin, new]), rels

    new = _build(tmp_path, vbpl=vbpl)
    m = id_map(fused_pack, new)
    assert "vbpl:Q3" in m["removed"] and "vbpl:L11" in m["added"]
    # vbpl:Q1 keeps its id; its twin (same number, date and issuer) is new, never guessed to be anything old
    assert m["map"]["vbpl:Q1"] == ("vbpl:Q1", "same_id") and "vbpl:Q1-twin" in m["added"]


def test_cli_writes_both_files(fused_pack, tmp_path, capsys) -> None:
    new = _build(tmp_path, vileon=_rename_ids)
    assert main(["pack", "diff", str(fused_pack), str(new), "--on", ON, "--id-map", str(tmp_path / "m.csv"),
                 "--changed-ids", str(tmp_path / "c.csv")]) == 0
    out = capsys.readouterr().out
    assert "Ids: " in out and "2 remapped" in out and "2 to refresh downstream" in out
    assert _rows(tmp_path / "m.csv")[0].keys() == {"old_id", "new_id", "method"}
    assert len(_rows(tmp_path / "c.csv")) == 2
