"""Pack building, manifest, checksums and lookup (docs/design.md §4)."""

from __future__ import annotations

import json
import shutil

import polars as pl
import pytest

from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import PackError, build_pack, find_pack, read_manifest, verify


def test_manifest_records_sources_files_counts_and_the_relationship_mapping(fused_pack) -> None:
    m = read_manifest(fused_pack)
    assert m["name"] == "vileon-2.0.0+vbpl-synthet" and m["profiles"] == ["vileon", "vileon+vbpl"]
    assert m["snapshots"] == {"vileon": "2026-11-08", "vbpl": "2026-08-08"} and m["evidence_included"] is False
    assert [s["name"] for s in m["sources"]] == ["vileon", "vbpl"] and all(s["licence"] for s in m["sources"])
    assert verify(fused_pack) == []
    assert m["stats"]["crosswalk"]["total"] == 249 and m["stats"]["vbpl_events"] == 2
    assert m["stats"]["vbpl_event_rules"] == {"dropped_lower_rank": 1, "downgraded_to_amended": 1}
    kinds = {r["relationship"]: r for r in m["relationship_kinds"]}
    assert kinds["Thay thế"]["mapped_kind"] == "replaced" and kinds["Thay thế"]["actor"] == "doc"
    assert kinds["Văn bản quy định hết hiệu lực"]["actor"] == "other"
    assert kinds["Sửa đổi, bổ sung"]["mapped_kind"] == "amended"
    assert kinds["Bãi bỏ"]["accepted"] is False            # half repeals, half partial repeals: not one kind
    assert kinds["Văn bản liên quan khác"]["accepted"] is False  # no consistent direction
    assert kinds["Căn cứ"]["accepted"] is False and kinds["Căn cứ"]["support"] < 0.25   # a basis link is not a change
    assert kinds["Căn cứ"]["direction_share"] == 1.0 and kinds["Căn cứ"]["amending_share"] == 1.0
    counts = m["state_counts"]
    assert counts["on"] == "2026-12-09" and set(counts) >= {"vileon", "vileon+vbpl"}
    assert {e["number"] for e in m["conflict_examples"]} >= {"3/2015/TT-BFA", "5/2017/TT-BFA"}
    assert not any("evidence" in e for e in m["conflict_examples"])


def test_evidence_is_left_out_unless_asked(fused_pack, inputs, tmp_path) -> None:
    assert pl.read_parquet(fused_pack / "events.parquet")["evidence"].is_null().all()
    kg, vb = inputs
    p = build_pack(vileon_dir=kg, vbpl_dir=vb, out_dir=tmp_path, evidence=True, count_on="2026-12-09")
    ev = pl.read_parquet(p / "events.parquet").filter(pl.col("source") == "vileon")
    assert ev["evidence"].is_not_null().all() and read_manifest(p)["evidence_included"] is True


def test_vbpl_only_documents_are_prefixed_and_translations_left_out(fused_pack) -> None:
    docs = pl.read_parquet(fused_pack / "documents.parquet")
    only = docs.filter(pl.col("source") == "vbpl")["doc_id"].to_list()
    assert set(only) == {"vbpl:Q1", "vbpl:Q2", "vbpl:Q3", "vbpl:F15", "vbpl:F15B", "vbpl:L8", "vbpl:L10", "vbpl:N9",
                         "vbpl:X77"}
    assert docs.filter(pl.col("vbpl_id") == "TR1").height == 0
    both = docs.filter(pl.col("doc_id") == "4519").row(0, named=True)
    assert both["source"] == "vileon+vbpl" and both["vbpl_status"] == "Còn hiệu lực"


def test_a_changed_file_fails_verification(fused_pack, tmp_path) -> None:
    copy = tmp_path / "copy"
    shutil.copytree(fused_pack, copy)
    pl.read_parquet(copy / "events.parquet").head(3).write_parquet(copy / "events.parquet")
    assert verify(copy) == ["events.parquet: checksum differs from the manifest"]
    with pytest.raises(PackError, match="checksum"):
        ValidityIndex.load(copy, verify=True)


def test_find_pack_by_path_name_env_and_newest(fused_pack, monkeypatch, tmp_path) -> None:
    assert find_pack(fused_pack) == fused_pack
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACKS", str(fused_pack.parent))
    assert find_pack(fused_pack.name) == fused_pack
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACK", fused_pack.name)
    assert find_pack() == fused_pack and ValidityIndex.load().name == fused_pack.name
    monkeypatch.delenv("VN_LEGAL_VALIDITY_PACK")
    assert find_pack() == fused_pack
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACKS", str(tmp_path / "empty"))
    with pytest.raises(PackError, match="build one"):
        find_pack()
    with pytest.raises(PackError, match="no pack at"):
        find_pack("nope")


def test_a_vileon_only_pack_has_one_profile(vileon_pack) -> None:
    m = json.loads((vileon_pack / "manifest.json").read_text(encoding="utf-8"))
    assert m["profiles"] == ["vileon"] and m["name"] == "vileon-2.0.0"
    with pytest.raises(PackError, match="profile"):
        ValidityIndex.load(vileon_pack, profile="vileon+vbpl")


def test_vbpl_events_obey_rank_and_the_documents_own_status(idx_f) -> None:
    assert idx_f.successor_tuples("vbpl:L8") == []                      # N9 dropped, L10 only amended it
    assert [(e.acting_doc_id, e.kind) for e in idx_f.amendments("vbpl:L8")] == [("vbpl:L10", "amended")]
    assert idx_f.successor_tuples("vbpl:Q2") == [("vbpl:Q3", "replaced", 1)]


def test_the_unique_number_fallback_needs_the_same_issue_year(fused_pack) -> None:
    cw = read_manifest(fused_pack)["stats"]["crosswalk"]
    assert cw["rejected_year_mismatch"] == 1
    assert cw["rejected_examples"] == [{"number_key": "77/2005/QD-UBDT", "vileon_year": "2005", "vbpl_year": "2025"}]
    docs = pl.read_parquet(fused_pack / "documents.parquet")
    assert docs.filter(pl.col("vileon_id") == "1300")["vbpl_id"].item() is None        # 2005 vs 2025: not matched
    assert docs.filter(pl.col("vileon_id") == "1301")["vbpl_id"].item() == "X78"       # same year, another day
    assert docs.filter(pl.col("doc_id") == "vbpl:X77").height == 1
