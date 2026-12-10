"""The staleness estimate: documents that probably ended after a pack's data dates (freshness.py), and where it
shows: the manifest, `pack info`, `doctor` and the service's gauge."""

from __future__ import annotations

import json
import shutil

import polars as pl
import pytest

from vn_legal_validity import freshness as F

SNAPS = {"vileon": "2026-11-08", "vbpl": "2026-08-08"}


def _docs() -> pl.DataFrame:
    return pl.DataFrame({
        "doc_id": ["C1", "C2", "C3", "V1", "L1", "L2", "L3", "N1"],
        "source": ["vileon+vbpl", "vbpl", "vbpl", "vileon", "vbpl", "vbpl", "vbpl", "vbpl"],
        "scope": ["Trung ương", "Trung ương", "Trung ương", None, "Địa phương", "Tỉnh X", "Địa phương", None],
    })


def _events() -> pl.DataFrame:
    rows = [
        # in the window [2025-08-01, 2026-08-01): central C1, C2, V1 (a ViLeOn document without a scope is central)
        ("replaced", "C1", "2025-09-01"), ("repealed", "C1", "2026-01-01"),   # the same document twice: counted once
        ("superseded", "C2", "2026-07-31"), ("replaced", "V1", "2025-08-01"),
        # local L1, L2 and N1 (a vbpl document without a scope is local)
        ("replaced", "L1", "2026-03-01"), ("superseded", "L2", "2025-12-31"), ("repealed", "N1", "2026-02-02"),
        # not counted: an amendment, no date, outside the window
        ("amended", "C3", "2026-01-01"), ("replaced", "C3", None), ("replaced", "L3", "2025-07-31"),
        # known endings after the data dates (announced before the snapshots)
        ("replaced", "C3", "2026-12-01"), ("replaced", "L3", "2026-09-15"), ("replaced", "L3", "2027-01-01"),
    ]
    return pl.DataFrame(rows, schema=["kind", "affected_doc_id", "effective_date"], orient="row")


def test_scopes_window_and_rates() -> None:
    f = F.compute(_docs(), _events(), SNAPS)
    assert f["window"] == {"start": "2025-08-01", "end": "2026-08-01", "months": 12, "days": 365}
    c, loc = f["scopes"]["central"], f["scopes"]["local"]
    assert (c["data_date"], c["data_source"], loc["data_date"], loc["data_source"]) == \
        ("2026-11-08", "vileon", "2026-08-08", "vbpl")
    assert (c["documents"], loc["documents"]) == (4, 4)
    assert (c["ended_in_window"], loc["ended_in_window"]) == (3, 3)
    assert c["rate_per_day"] == round(3 / 365, 4) and loc["rate_per_day"] == round(3 / 365, 4)
    assert c["known_after_data_date"] == {"2026-12-01": 1}
    assert loc["known_after_data_date"] == {"2026-09-15": 1, "2027-01-01": 1}
    assert f["metadata"] is None


def test_estimate_subtracts_known_endings_and_never_goes_negative() -> None:
    f = F.compute(_docs(), _events(), SNAPS)
    f["scopes"]["central"]["rate_per_day"] = 2.0
    f["scopes"]["local"]["rate_per_day"] = 0.5
    e = F.estimate(f, "2026-12-09")
    c, loc = e["scopes"]["central"], e["scopes"]["local"]
    assert (c["days"], c["known"], c["unseen"]) == (31, 1, 61)              # 2.0 × 31 − 1
    assert (loc["days"], loc["known"], loc["unseen"]) == (123, 1, 60)       # round(0.5 × 123 − 1) = round(60.5) = 60
    assert e["total"] == 121 and e["window"] == "2025-08..2026-07"
    assert F.text(e) == ("estimated documents ended since then: ~121 (central ~61 since 2026-11-08, local ~60 since "
                         "2026-08-08) at the 2025-08..2026-07 rate")
    f["scopes"]["central"]["rate_per_day"] = 0.0
    assert F.estimate(f, "2026-12-09")["scopes"]["central"]["unseen"] == 0    # known > expected: never negative
    assert F.estimate(f, "2026-01-01")["scopes"]["local"]["days"] == 0        # asked before the data date


def test_a_pack_without_vbpl_has_only_central_and_its_own_window() -> None:
    docs = _docs().filter(pl.col("source").str.contains("vileon"))
    f = F.compute(docs, _events(), {"vileon": "2026-11-08"})
    assert list(f["scopes"]) == ["central"] and f["window"]["start"] == "2025-11-01"


def test_the_adopters_metadata_is_listed_not_used() -> None:
    f = F.compute(_docs(), _events(), {**SNAPS, "metadata": "2026-12-01"}, metadata_documents=7)
    assert f["metadata"] == {"as_of": "2026-12-01", "documents": 7, "used": False}
    assert set(F.estimate(f, "2026-12-09")["scopes"]) == {"central", "local"}


def test_build_writes_freshness_and_info_doctor_show_it(fused_pack, capsys) -> None:
    from vn_legal_validity.cli import main
    from vn_legal_validity.commands import doctor

    m = json.loads((fused_pack / "manifest.json").read_text(encoding="utf-8"))
    assert {"central", "local"} <= set(m["freshness"]["scopes"])
    assert main(["pack", "info", str(fused_pack)]) == 0
    out = capsys.readouterr().out
    assert "data age:" in out and "estimated documents ended since then: ~" in out
    assert main(["pack", "info", str(fused_pack), "--json"]) == 0
    j = json.loads(capsys.readouterr().out)
    assert j["freshness_estimate"]["total"] >= 0 and set(j["data_age_days"]) == set(m["snapshots"])
    report = doctor.diagnose(str(fused_pack), load=False)
    line = next(c for c in report["checks"] if c["check"] == "unseen endings")
    assert line["status"] == "info" and "~" in line["detail"]
    assert report["freshness"]["total"] >= 0


def test_an_older_pack_computes_it_on_load_and_doctor_no_load_skips_it(fused_pack, tmp_path) -> None:
    from vn_legal_validity.commands import doctor

    old = tmp_path / fused_pack.name
    shutil.copytree(fused_pack, old)
    m = json.loads((old / "manifest.json").read_text(encoding="utf-8"))
    expected = m.pop("freshness")
    (old / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    assert F.from_pack(old) == expected
    report = doctor.diagnose(str(old), load=False)
    assert next(c for c in report["checks"] if c["check"] == "unseen endings")["detail"].startswith("skipped")
    loaded = doctor.diagnose(str(old), load=True)
    assert "~" in next(c for c in loaded["checks"] if c["check"] == "unseen endings")["detail"]


def test_the_service_exposes_a_gauge_per_scope(fused_pack) -> None:
    from tests.fakes import FakeIndex
    from vn_legal_validity import service as S
    from vn_legal_validity.index import ValidityIndex

    holder = S.holder_for(ValidityIndex.load(fused_pack), str(fused_pack), None)
    text = S.Metrics("rest").render(holder)
    lines = [ln for ln in text.splitlines() if ln.startswith("vn_legal_validity_pack_estimated_unseen_endings{")]
    assert {ln.split('"')[1] for ln in lines} == {"central", "local"}
    assert "# TYPE vn_legal_validity_pack_estimated_unseen_endings gauge" in text
    no_pack = S.Metrics("rest").render(S.IndexHolder(FakeIndex()))
    assert "vn_legal_validity_pack_estimated_unseen_endings" not in no_pack


@pytest.mark.skipif(not __import__("os").environ.get("VN_LEGAL_VALIDITY_PACK"), reason="VN_LEGAL_VALIDITY_PACK not set")
def test_real_pack_estimate_is_plausible() -> None:
    """Sanity on the real pack: ~650 ending events a month in 2025-2026; ViLeOn 2026-11-08, vbpl.vn 2026-08-08."""
    import os

    from vn_legal_validity.pack import find_pack

    e = F.estimate(F.from_pack(find_pack(os.environ["VN_LEGAL_VALIDITY_PACK"])), "2026-12-09")
    assert 0 < e["scopes"]["central"]["rate_per_day"] < e["scopes"]["local"]["rate_per_day"] < 60
    assert e["total"] > 0
