"""The input contract (E2): a renamed column fails the build with a hint; new values are recorded as drift and read
safely (unknown, never "in force"; an unknown change kind never ends a document); off-form dates, emptied columns and
new values on many rows block. Synthetic "next version" inputs only (tests/synth.py)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import polars as pl
import pytest

from tests.synth import vbpl_tables, vileon_tables
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import PackError, build_pack, read_manifest

ON = "2026-12-09"


def _inputs(root: Path, vileon: Callable[[dict[str, pl.DataFrame]], dict[str, pl.DataFrame]] | None = None,
            vbpl: Callable[[pl.DataFrame, pl.DataFrame], tuple[pl.DataFrame, pl.DataFrame]] | None = None,
            ) -> tuple[Path, Path]:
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
    return kg, vb


def _build(root: Path, **kw) -> Path:
    kg, vb = _inputs(root, **kw)
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", out_dir=root / "packs", count_on=ON)


def test_unchanged_inputs_have_no_drift(fused_pack) -> None:
    d = read_manifest(fused_pack)["drift"]
    assert d["blocking"] == [] and d["warnings"] == [] and d["unknown_values"] == {} and d["bad_dates"] == {}
    assert d["contract"] == 1


@pytest.mark.parametrize(("source", "old", "new"), [("vileon", "validity", "validity_class"),
                                                    ("vbpl", "tinh_trang_hieu_luc", "trang_thai_hieu_luc")])
def test_a_renamed_column_fails_the_build_with_the_closest_name(tmp_path, source, old, new) -> None:
    if source == "vileon":
        kw = {"vileon": lambda vt: {**vt, "documents": vt["documents"].rename({old: new})}}
    else:
        kw = {"vbpl": lambda m, r: (m.rename({old: new}), r)}
    with pytest.raises(PackError) as e:
        _build(tmp_path, **kw)
    assert f"no column {old!r}" in str(e.value) and repr(new) in str(e.value)


def test_new_values_on_a_few_rows_are_warnings_and_read_safely(tmp_path, idx_v, idx_f) -> None:
    def vileon(vt):
        docs = vt["documents"].with_columns(
            pl.when(pl.col("doc_id") == "500").then(pl.lit("in_force_partially_v3")).otherwise(pl.col("validity"))
            .alias("validity"))
        extra = pl.DataFrame([{"change_id": "500-suspended-200", "acting_doc_id": "500", "affected_doc_id": "200",
                               "kind": "suspended_v3", "effective_date": "2025-01-01", "evidence": None}],
                             schema=vt["changes"].schema)
        return {**vt, "documents": docs, "changes": pl.concat([vt["changes"], extra])}

    def vbpl(meta, rels):
        return meta.with_columns(pl.when(pl.col("id") == "Q1").then(pl.lit("Tạm ngưng hiệu lực toàn bộ"))
                                 .otherwise(pl.col("tinh_trang_hieu_luc")).alias("tinh_trang_hieu_luc")), rels

    pack = _build(tmp_path, vileon=vileon, vbpl=vbpl)
    d = read_manifest(pack)["drift"]
    assert d["blocking"] == []
    assert d["unknown_values"] == {"vileon.documents.validity": {"in_force_partially_v3": 1},
                                   "vileon.changes.kind": {"suspended_v3": 1},
                                   "vbpl.metadata.tinh_trang_hieu_luc": {"Tạm ngưng hiệu lực toàn bộ": 1}}
    assert len(d["warnings"]) == 3
    v = ValidityIndex.load(pack, profile="vileon")
    f = ValidityIndex.load(pack, profile="vileon+vbpl")
    # an unknown validity class is unknown, never "in force" (the document was in force before)
    assert idx_v.doc_state("500", ON) == "in_force" and v.doc_state("500", ON) == "unknown"
    # an unknown change kind never ends a document, nor makes a successor
    assert v.doc_state("200", ON) == idx_v.doc_state("200", ON) == "in_force"
    assert "500" not in [s for s, _, _ in v.successors("200")]
    # an unknown vbpl status is unknown (the vbpl-only document was in force before)
    assert idx_f.doc_state("vbpl:Q1", ON) == "in_force" and f.doc_state("vbpl:Q1", ON) == "unknown"


def test_a_new_value_on_many_rows_blocks(tmp_path) -> None:
    def vileon(vt):
        docs = vt["documents"].with_row_index("i").with_columns(
            pl.when(pl.col("i") % 2 == 0).then(pl.lit("renamed_class_v3")).otherwise(pl.col("validity"))
            .alias("validity")).drop("i")
        return {**vt, "documents": docs}

    d = read_manifest(_build(tmp_path, vileon=vileon))["drift"]
    assert any(b.startswith("vileon.documents.validity:") for b in d["blocking"])


@pytest.mark.parametrize("change", ["dmy_dates", "datetime_dates", "empty_kind"])
def test_off_form_dates_and_emptied_columns_block(tmp_path, change) -> None:
    def vileon(vt):
        docs, changes = vt["documents"], vt["changes"]
        if change == "dmy_dates":   # an upstream export switching ViLeOn dates to DD/MM/YYYY
            docs = docs.with_columns(pl.col("issue_date").str.replace(r"^(\d{4})-(\d{2})-(\d{2})$", "$3/$2/$1"))
        elif change == "datetime_dates":
            docs = docs.with_columns(pl.col("effective_date").str.to_datetime("%Y-%m-%d", strict=False))
        else:
            changes = changes.with_columns(pl.lit(None, dtype=pl.String).alias("kind"))
        return {**vt, "documents": docs, "changes": changes}

    d = read_manifest(_build(tmp_path, vileon=vileon))["drift"]
    expect = {"dmy_dates": "vileon.documents.issue_date:", "datetime_dates": "vileon.documents.effective_date: type",
              "empty_kind": "vileon.changes.kind: every value is empty"}[change]
    assert any(b.startswith(expect) for b in d["blocking"]), d["blocking"]


def test_a_new_relationship_kind_the_data_accepts_blocks(tmp_path) -> None:
    def vbpl(meta, rels):
        return meta, rels.with_columns(pl.when(pl.col("relationship") == "Thay thế").then(pl.lit("Thay thế toàn bộ"))
                                       .otherwise(pl.col("relationship")).alias("relationship"))

    pack = _build(tmp_path, vbpl=vbpl)
    m = read_manifest(pack)
    accepted = {r["relationship"] for r in m["relationship_kinds"] if r["accepted"]}
    assert "Thay thế toàn bộ" in accepted
    assert any("a new kind 'Thay thế toàn bộ' was accepted" in b for b in m["drift"]["blocking"])
    assert m["drift"]["unknown_values"]["vbpl.relationships.relationship"]["Thay thế toàn bộ"] > 0


def test_a_column_the_contract_has_not_seen_is_a_warning(tmp_path) -> None:
    pack = _build(tmp_path, vileon=lambda vt: {**vt, "documents": vt["documents"].with_columns(
        pl.lit("toà án").alias("court_v3"))})
    d = read_manifest(pack)["drift"]
    assert d["blocking"] == [] and d["new_columns"] == {"vileon.documents": ["court_v3"]}
    assert d["warnings"] == ["vileon.documents: new column(s) upstream, not read by this build: court_v3"]


def test_a_pack_with_blocking_drift_is_never_published(tmp_path, capsys) -> None:
    from tests.test_distribution import Registry
    from vn_legal_validity import distribution as D
    from vn_legal_validity.cli import main

    def vileon(vt):
        return {**vt, "documents": vt["documents"].with_columns(pl.lit("renamed_class_v3").alias("validity"))}

    pack = _build(tmp_path, vileon=vileon)
    r = Registry()
    try:
        with pytest.raises(D.DistributionError, match="blocking drift"):
            D.publish(pack, base=r.base)
        assert not [x for x in r.requests if x[0] == "PUT"]
    finally:
        r.close()
    assert main(["pack", "info", str(pack)]) == 0
    assert "BLOCKING vileon.documents.validity" in capsys.readouterr().out
