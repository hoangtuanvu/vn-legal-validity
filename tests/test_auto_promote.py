"""Auto-promotion: latest -> stable without a person when the gate passed and the new pack brings no more than a few
weeks' normal change; anything else exits 4 ("needs a person") and changes nothing. A local registry, no network."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tests.test_channels import _index, _pack, registry, token  # noqa: F401  (fixtures)
from vn_legal_validity import distribution as D
from vn_legal_validity.cli import main
from vn_legal_validity.pack import auto_promotion_problems, gate_packs

GOOD = {"passed": True, "on": "2026-12-09", "new": "pack-b", "checks": [{"check": "format", "passed": True}],
        "warnings": [], "drift": {"blocking": 0, "warnings": 0},
        "diff": {"old": {"documents": 170_000}, "documents": {"added": 12, "removed": 0},
                 "conflicts": {"old": 1168, "new": 1170, "delta": 2},
                 "states": {"compared": 170_000, "changed": 140, "flips": {}}}}


def _with(**changes) -> dict:
    g = copy.deepcopy(GOOD)
    for path, value in changes.items():
        node = g
        *head, last = path.split("__")
        for k in head:
            node = node[k]
        node[last] = value
    return g


def test_a_normal_update_needs_no_person() -> None:
    assert auto_promotion_problems(GOOD, name="pack-b") == []


@pytest.mark.parametrize(("change", "words"), [
    ({"passed": False, "checks": [{"check": "state flips", "passed": False}]}, "the gate failed (state flips)"),
    ({"new": "pack-a"}, "is for 'pack-a', not 'pack-b'"),
    ({"diff__states__changed": 900}, "state flips 900 of 170,000 (0.53%) > 0.50%"),
    ({"diff__conflicts__delta": 21}, "new conflicts +21 > +20"),
    ({"diff__documents__removed": 1}, "removed documents 1"),
    ({"drift__warnings": 2}, "2 drift warning(s)"),
    ({"drift": None}, "does not count drift warnings"),
    ({"warnings": ["vbpl data as of 2026-08-01 is older than the current pack's 2026-08-08"]}, "gate warning: vbpl"),
    ({"diff": None}, "no diff"),
])
def test_anything_more_needs_a_person(change, words) -> None:
    g = _with(**change)
    got = auto_promotion_problems(g, name="pack-b")
    assert any(words in p for p in got), got


def test_drift_warnings_may_be_accepted_and_thresholds_tuned() -> None:
    assert auto_promotion_problems(_with(drift__warnings=2), name="pack-b", allow_drift_warnings=True) == []
    assert auto_promotion_problems(_with(diff__states__changed=900), name="pack-b", max_flip_share=0.01) == []
    assert auto_promotion_problems(_with(diff__conflicts__delta=30), name="pack-b", max_new_conflicts=50) == []
    assert auto_promotion_problems({"not": "a gate report"}, name="pack-b") == ["the file is not a `pack gate --out` report"]


def test_the_gate_report_counts_drift(inputs, tmp_path) -> None:
    a, b = _pack(inputs, tmp_path, "pack-a"), _pack(inputs, tmp_path, "pack-b")
    g = gate_packs(a, b, on="2026-12-09")
    assert set(g["drift"]) == {"blocking", "warnings"} and all(isinstance(v, int) for v in g["drift"].values())


def _published(inputs, registry, tmp_path) -> tuple[Path, Path, Path]:  # noqa: F811
    a, b = _pack(inputs, tmp_path, "pack-a"), _pack(inputs, tmp_path, "pack-b")
    D.publish(a, base=registry.base, channel="latest")
    D.promote("pack-a", "stable", base=registry.base)
    report = tmp_path / "gate.json"
    report.write_text(json.dumps(gate_packs(a, b, on="2026-12-09")), encoding="utf-8")
    D.publish(b, base=registry.base, channel="latest", gate=json.loads(report.read_text(encoding="utf-8")))
    return a, b, report


def test_cli_auto_promotes_a_clean_update(inputs, registry, token, tmp_path, capsys) -> None:  # noqa: F811
    _, _, report = _published(inputs, registry, tmp_path)
    assert main(["pack", "promote", "pack-b", "--channel", "stable", "--auto", "--gate-report", str(report),
                 "--url", registry.base]) == 0
    assert _index(registry)["channels"]["stable"] == "pack-b"
    assert "auto" in capsys.readouterr().out
    assert _index(registry)["history"][-1]["by"] == "auto-promote"


def test_cli_exits_4_and_changes_nothing_when_a_person_is_needed(inputs, registry, token, tmp_path, capsys) -> None:  # noqa: F811
    _, _, report = _published(inputs, registry, tmp_path)
    g = json.loads(report.read_text(encoding="utf-8"))
    g["diff"]["states"]["changed"] = g["diff"]["states"]["compared"]          # every document flipped
    report.write_text(json.dumps(g), encoding="utf-8")
    assert main(["pack", "promote", "--from-channel", "latest", "--channel", "stable", "--auto", "--gate-report",
                 str(report), "--url", registry.base]) == 4
    assert _index(registry)["channels"]["stable"] == "pack-a"
    assert "needs a person: state flips" in capsys.readouterr().err
    assert main(["pack", "promote", "pack-b", "--channel", "stable", "--auto", "--url", registry.base]) == 2
