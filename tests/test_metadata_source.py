"""C2: an adopter's own validity metadata as a third source (docs/metadata-source.md); synthetic data only.

Snapshots: ViLeOn 2026-11-08, vbpl 2026-08-08, the adopter's metadata 2026-12-01 unless a row says otherwise.
"""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl
import pytest

from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import PackError, build_pack

ON = "2026-12-09"
ROWS = [  # number, issue_date, issuer, doc_type, status, effective_date, end_date, successor_numbers, as_of, id
    ("12/2019/TT-BFA", None, None, "Thông tư", "in_force", None, None, None, None, "m-f12"),        # (control)
    ("13/2019/TT-BFA", "2019-05-01", None, "Thông tư", "ended", None, "2026-11-01", "41/2026/TT-BFA", None, "m-f13"),
    ("10/2019/TT-BFA", None, None, "Thông tư", "ended", None, "2026-10-01", None, None, "m-f10"),
    ("45/2019/QH14", "2019-11-20", None, "Bộ luật", "ended", None, "2026-10-01", None, None, "m-4519"),
    ("9/2025/QH15", None, None, "Luật", "ended", None, "2026-10-01", None, None, "m-900"),
    ("6/2017/TT-BFA", None, None, "Thông tư", "in_force", None, None, None, None, "m-f06"),
    ("61/2017/TT-BFA", None, None, "Thông tư", "in_force", None, None, None, "2023-06-01", "m-f06b"),
    ("3/2015/TT-BFA", None, None, "Thông tư", "ended", None, "2021-01-01", None, None, "m-f03"),
    ("16/2025/NQ-HĐND", "2025-10-01", None, "Nghị quyết", "not_yet_effective", "2027-01-01", None, None, None, "m-f15b"),
    ("99/2026/QĐ-ABC", "2026-03-01", "Ủy ban nhân dân tỉnh Mẫu", "Quyết định", "in_force", "2026-04-01", None, None,
     None, "m-new"),
    ("77/2005/QĐ-UBDT", "2025-05-01", None, "Quyết định", "suspended", None, None, None, None, "m-x77"),
    ("78/2016/QĐ-UBDT", "2015-01-01", None, "Quyết định", "in_force", None, None, None, None, "m-x78-year"),
    ("", None, None, None, "in_force", None, None, None, None, "m-no-number"),
]
COLUMNS = ["number", "issue_date", "issuer", "doc_type", "status", "effective_date", "end_date", "successor_numbers",
           "as_of", "id"]


def _write(rows: list[tuple], path: Path) -> Path:
    df = pl.DataFrame([dict(zip(COLUMNS, r, strict=True)) for r in rows], schema={c: pl.Utf8 for c in COLUMNS})
    if path.suffix == ".csv":
        df.write_csv(path)
    elif path.suffix == ".parquet":
        df.write_parquet(path)
    else:
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in df.to_dicts()), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def meta_pack(inputs, tmp_path_factory) -> Path:
    kg, vb = inputs
    d = tmp_path_factory.mktemp("meta")
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", metadata=_write(ROWS, d / "own.csv"),
                      metadata_as_of="2026-12-01", out_dir=d / "packs", count_on=ON)


@pytest.fixture(scope="module")
def idx_m(meta_pack) -> ValidityIndex:
    return ValidityIndex.load(meta_pack)


def _state(idx: ValidityIndex, ref: str, on: str = ON) -> str:
    r = idx.resolve(ref)
    assert r.doc_id, (ref, r)
    return idx.doc_state(r.doc_id, on)


def test_manifest_names_the_third_source(meta_pack, idx_m) -> None:
    m = json.loads((meta_pack / "manifest.json").read_text(encoding="utf-8"))
    assert m["profiles"] == ["vileon", "vileon+vbpl+metadata"] and m["default_profile"] == "vileon+vbpl+metadata"
    assert m["snapshots"]["metadata"] == "2026-12-01" and m["format_version"] == 2
    src = next(s for s in m["sources"] if s["name"] == "metadata")
    assert src["as_of"] == "2026-12-01" and "own.csv" in src["inputs"]
    st = m["stats"]["metadata"]
    assert st["rows"] == len(ROWS) and st["rows_without_number"] == 1
    assert st["crosswalk"]["rejected_year_mismatch"] >= 1 and st["metadata_only_documents"] >= 2
    assert idx_m.profile == "vileon+vbpl+metadata" and idx_m.fused


def test_fills_what_the_other_sources_cannot_tell(idx_m) -> None:
    assert _state(idx_m, "13/2019/TT-BFA", "2026-10-15") == "in_force"      # unknown before; in force until its end
    assert _state(idx_m, "13/2019/TT-BFA") == "ended"
    successors = idx_m.successors(idx_m.resolve("13/2019/TT-BFA").doc_id)
    assert successors and "41/2026/TT-BFA" in successors[0].label    # from the row's successor_numbers


def test_a_newer_end_beats_an_older_in_force_claim(idx_m) -> None:
    assert _state(idx_m, "10/2019/TT-BFA") == "ended"                        # vbpl said in force on 2026-08-08


def test_an_end_contradicted_by_a_later_explicit_claim_is_a_conflict(idx_m) -> None:
    assert _state(idx_m, "45/2019/QH14") == "conflict"                       # ViLeOn: in force on 2026-11-08
    v = idx_m.state(idx_m.resolve("45/2019/QH14").doc_id, ON)
    assert {s.source for s in v.sources} >= {"vileon", "vbpl", "metadata"}
    assert "dữ liệu bổ sung" in v.text


def test_a_presumption_never_beats_an_explicit_status(idx_m) -> None:
    assert _state(idx_m, "9/2025/QH15") == "ended"                           # ViLeOn only presumed it in force


def test_an_older_end_against_a_newer_in_force_claim(idx_m) -> None:
    assert _state(idx_m, "6/2017/TT-BFA") == "conflict"                      # vbpl: ended 2024; metadata: in force
    assert _state(idx_m, "61/2017/TT-BFA") == "ended"                         # the claim (2023-06-01) predates the end


def test_a_conflict_is_never_resolved_silently(idx_m) -> None:
    assert _state(idx_m, "3/2015/TT-BFA") == "conflict"


def test_dates_fill_gaps(idx_m) -> None:
    assert _state(idx_m, "16/2025/NQ-HĐND") == "forthcoming"
    assert _state(idx_m, "16/2025/NQ-HĐND", "2027-02-01") == "in_force"


def test_metadata_only_documents_resolve_and_carry_their_issuer(idx_m) -> None:
    r = idx_m.resolve("Quyết định 99/2026/QĐ-ABC")
    assert r.doc_id and r.doc_id.startswith("meta:")
    assert idx_m.doc_state(r.doc_id, ON) == "in_force" and idx_m.doc(r.doc_id).issuer == "Ủy ban nhân dân tỉnh Mẫu"
    assert idx_m.doc_state(r.doc_id, "2026-03-15") == "forthcoming"


def test_crosswalk_uses_number_and_date_and_never_matches_across_years(idx_m) -> None:
    x77 = idx_m.resolve("77/2005/QĐ-UBDT", on=ON, issuer=None)
    assert x77.doc_id is None and len(x77.candidates) == 2                 # 1300 (2005) and vbpl:X77 (2025)
    assert idx_m.doc_state("vbpl:X77", ON) == "suspended"                   # matched by number + issue date
    assert idx_m.doc_state("1300", ON) == "unknown"
    year = [d for d in idx_m.docs if d.startswith("meta:") and idx_m.docs[d].number == "78/2016/QĐ-UBDT"]
    assert len(year) == 1                                                  # a different issue year: kept apart


def test_partly_ended_is_in_force_and_partial(inputs, tmp_path) -> None:
    kg, vb = inputs
    rows = [("13/2019/TT-BFA", None, None, None, "partly_ended", None, None, None, None, "p")]
    pack = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="s", metadata=_write(rows, tmp_path / "m.jsonl"),
                      metadata_as_of="2026-12-01", out_dir=tmp_path / "packs", count_on=ON)
    idx = ValidityIndex.load(pack)
    v = idx.state(idx.resolve("13/2019/TT-BFA").doc_id, ON)
    assert v.state == "in_force" and v.partial


def test_profile_vileon_and_packs_without_metadata_are_unchanged(meta_pack, fused_pack, idx_f) -> None:
    plain_v = ValidityIndex.load(fused_pack, profile="vileon")
    meta_v = ValidityIndex.load(meta_pack, profile="vileon")
    for d in plain_v.docs:
        for on in ("2015-06-30", "2021-06-01", ON):
            assert meta_v.doc_state(d, on) == plain_v.doc_state(d, on), (d, on)
    m_idx = ValidityIndex.load(meta_pack)
    untouched = [d for d in idx_f.docs if d not in m_idx._meta]
    assert untouched and all(m_idx.doc_state(d, ON) == idx_f.doc_state(d, ON) for d in untouched)


def test_bad_rows_are_reported(inputs, tmp_path) -> None:
    kg, vb = inputs
    bad = [("1/2020/TT-X", None, None, None, "valid", None, None, None, None, "b1"),
           ("2/2020/TT-X", "31/02/2020", None, None, "ended", None, None, None, None, "b2")]
    with pytest.raises(PackError, match=r"row 1.*status|row 2.*date"):
        build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="s", metadata=_write(bad, tmp_path / "bad.parquet"),
                   metadata_as_of="2026-12-01", out_dir=tmp_path / "packs")
    with pytest.raises(PackError, match="as_of"):
        build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="s", out_dir=tmp_path / "packs2",
                   metadata=_write(ROWS[:2], tmp_path / "noasof.csv"))


def test_a_build_name_covers_the_metadata_options(inputs, tmp_path) -> None:
    kg, vb = inputs
    meta = _write(ROWS[:4], tmp_path / "m.csv")

    def name(**options) -> str:
        return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="s", metadata=meta, out_dir=tmp_path / "packs",
                          count_on=ON, **options).name

    first = name(metadata_as_of="2026-12-01")
    assert name(metadata_as_of="1/12/2026") == first                     # the same date, written another way
    assert len({first, name(metadata_as_of="2026-12-02"), name(metadata_as_of="2026-12-01", metadata_name="crawl")}) == 3
