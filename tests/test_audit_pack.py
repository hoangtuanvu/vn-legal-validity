"""C3: the accuracy audit kit, a stratified sheet for a human reviewer and its score (synthetic pack)."""

from __future__ import annotations

import csv
import json

import pytest

from vn_legal_validity.audit_pack import SHEET_COLUMNS, sample_sheet, score_sheet, wilson
from vn_legal_validity.cli import main

ON = "2026-12-09"


def test_sample_is_stratified_deterministic_and_blank_for_the_reviewer(idx_f) -> None:
    rows = sample_sheet(idx_f, n=30, on=ON, stratify=("state", "source", "scope"), seed=7)
    assert rows == sample_sheet(idx_f, n=30, on=ON, stratify=("state", "source", "scope"), seed=7)
    assert rows != sample_sheet(idx_f, n=30, on=ON, stratify=("state", "source", "scope"), seed=8)
    assert len(rows) == 30 and len({r["id"] for r in rows}) == 30
    assert all(list(r) == list(SHEET_COLUMNS) for r in rows)
    states = {r["our_state"] for r in rows}
    assert {"in_force", "ended", "conflict", "suspended", "unknown"} <= states
    by_state = {s: sum(r["our_state"] == s for r in rows) for s in states}
    assert by_state["in_force"] >= 8 and by_state["ended"] >= 8               # the gated states get most rows
    assert all(r["verdict"] == "" and r["note"] == "" for r in rows)
    assert all(r["lookup_hint"] == f"tra cứu trên vbpl.vn: {r['number']}" for r in rows if r["number"])
    replaced = next(r for r in sample_sheet(idx_f, n=500, on=ON, stratify=("state",), seed=1) if r["id"] == "1012")
    assert "45/2019/QH14" in replaced["successors"] and "vileon" in replaced["sources"]


def test_sample_never_asks_for_more_than_the_pack_has(idx_f) -> None:
    assert len(sample_sheet(idx_f, n=10_000, on=ON, stratify=("state",), seed=1)) == len(idx_f.docs)


def test_wilson_interval() -> None:
    lo, hi = wilson(19, 20)
    assert round(lo, 3) == 0.764 and round(hi, 3) == 0.991
    assert wilson(0, 0) == (None, None)


def _sheet(tmp_path, verdicts: dict[str, list[str]]) -> str:
    path = tmp_path / "sheet.csv"
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SHEET_COLUMNS)
        w.writeheader()
        i = 0
        for state, vs in verdicts.items():
            for v in vs:
                i += 1
                w.writerow({c: "" for c in SHEET_COLUMNS} | {"id": f"d{i}", "number": f"{i}/2020/TT-X",
                                                               "our_state": state, "verdict": v})
    return str(path)


def test_score_gives_precision_with_intervals_and_the_gate(tmp_path) -> None:
    sheet = _sheet(tmp_path, {"ended": ["correct"] * 38 + ["đúng"] + ["sai"],
                              "in_force": ["correct"] * 30 + ["wrong"] * 4 + ["", "unclear", "không rõ"],
                              "conflict": ["correct", "wrong"]})
    s = score_sheet(sheet)
    e, f = s["states"]["ended"], s["states"]["in_force"]
    assert (e["correct"], e["wrong"], e["judged"]) == (39, 1, 40) and e["precision"] == pytest.approx(0.975)
    assert (f["correct"], f["wrong"], f["unclear"], f["blank"]) == (30, 4, 2, 1)
    assert f["precision"] == pytest.approx(30 / 34) and f["ci95"][0] < f["precision"] < f["ci95"][1]
    assert s["gate"]["ended"]["pass"] is True and s["gate"]["in_force"]["pass"] is False
    assert s["passed"] is False and "conflict" not in s["gate"]


def test_the_gate_needs_enough_judged_rows(tmp_path) -> None:
    s = score_sheet(_sheet(tmp_path, {"ended": ["correct"] * 10, "in_force": ["correct"] * 40}))
    assert s["gate"]["ended"]["pass"] is False and "30" in s["gate"]["ended"]["reason"]


def test_bad_verdicts_are_reported(tmp_path) -> None:
    with pytest.raises(ValueError, match="row 2.*maybe"):
        score_sheet(_sheet(tmp_path, {"ended": ["correct", "maybe"]}))


def test_cli_sample_and_score(fused_pack, tmp_path, capsys) -> None:
    out = tmp_path / "sheet.csv"
    assert main(["audit-pack", "sample", "--pack", str(fused_pack), "--n", "12", "--on", ON, "--seed", "3",
                 "--out", str(out)]) == 0
    with open(out, encoding="utf-8-sig") as f:              # UTF-8 with a BOM, so spreadsheet apps show Vietnamese
        rows = list(csv.DictReader(f))
    assert len(rows) == 12 and list(rows[0]) == list(SHEET_COLUMNS)
    capsys.readouterr()
    assert main(["audit-pack", "score", str(out), "--json"]) == 1           # nothing judged yet: the gate is closed
    assert json.loads(capsys.readouterr().out)["passed"] is False
