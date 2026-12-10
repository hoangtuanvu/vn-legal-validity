"""C2: `pack diff` shows what a rebuilt pack changes before it is rolled out (synthetic packs)."""

from __future__ import annotations

import json

from tests.test_metadata_source import ROWS, _write
from vn_legal_validity.cli import main
from vn_legal_validity.pack import build_pack, diff_markdown, diff_packs

ON = "2026-12-09"


def _with_metadata(inputs, tmp_path):
    kg, vb = inputs
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", metadata=_write(ROWS, tmp_path / "own.csv"),
                      metadata_as_of="2026-12-01", out_dir=tmp_path / "packs", count_on=ON)


def test_diff_counts_documents_events_flips_and_conflicts(fused_pack, inputs, tmp_path) -> None:
    new = _with_metadata(inputs, tmp_path)
    d = diff_packs(fused_pack, new, on=ON)
    assert d["on"] == ON and d["old"]["profile"] == "vileon+vbpl" and d["new"]["profile"] == "vileon+vbpl+metadata"
    assert d["documents"]["added"] == 2 and d["documents"]["removed"] == 0
    assert set(d["documents"]["added_examples"]) == {"99/2026/QĐ-ABC", "78/2016/QĐ-UBDT"}
    assert d["events"]["added_by_kind"] == {"metadata:replaced": 1} and d["events"]["removed"] == 0
    flips = d["states"]["flips"]
    assert flips["in_force→ended"] >= 2 and flips["unknown→ended"] == 1 and flips["in_force→conflict"] == 1
    assert flips["ended→conflict"] == 1 and flips["in_force→suspended"] == 1 and flips["unknown→forthcoming"] == 1
    assert d["states"]["changed"] == sum(flips.values()) and len(d["states"]["examples"]) == d["states"]["changed"]
    assert all(set(x) == {"doc_id", "number", "from", "to"} for x in d["states"]["examples"])
    assert d["conflicts"]["new"] - d["conflicts"]["old"] == d["conflicts"]["delta"] == 2
    md = diff_markdown(d)
    assert "| in_force → ended |" in md and "Conflicts" in md


def test_identical_packs_show_no_change(fused_pack) -> None:
    d = diff_packs(fused_pack, fused_pack, on=ON)
    assert d["documents"] == {"added": 0, "removed": 0, "added_examples": [], "removed_examples": []}
    assert d["events"]["added"] == d["events"]["removed"] == 0 and d["states"]["changed"] == 0


def test_cli_diff_writes_json(fused_pack, inputs, tmp_path, capsys) -> None:
    new = _with_metadata(inputs, tmp_path)
    assert main(["pack", "diff", str(fused_pack), str(new), "--on", ON, "--json", "--examples", "3"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["documents"]["added"] == 2 and len(out["states"]["examples"]) == 3


def test_cli_build_takes_metadata(inputs, tmp_path, capsys) -> None:
    kg, vb = inputs
    meta = _write(ROWS, tmp_path / "own.jsonl")
    assert main(["pack", "build", "--vileon", str(kg), "--vbpl", str(vb), "--vbpl-revision", "synthetic0",
                 "--metadata", str(meta), "--metadata-as-of", "2026-12-01", "--metadata-name", "corpus export",
                 "--out", str(tmp_path / "packs"), "--count-on", ON]) == 0
    pack = capsys.readouterr().out.strip().splitlines()[-1]
    manifest = json.loads((tmp_path / "packs" / pack.split("/")[-1] / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["default_profile"] == "vileon+vbpl+metadata"
    assert next(s for s in manifest["sources"] if s["name"] == "metadata")["dataset"] == "corpus export"


def test_cli_diff_reports_a_bad_date(fused_pack, capsys) -> None:
    assert main(["pack", "diff", str(fused_pack), str(fused_pack), "--on", "2026-13-45"]) == 1
    assert capsys.readouterr().err.startswith("vn-legal-validity pack:")
