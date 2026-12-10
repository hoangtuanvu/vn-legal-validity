"""`pack overlay` and `pack activate`: an adopter's metadata laid over a built pack (docs/adopter-guide.vi.md).
Synthetic data only.

The cornerstone: an overlay equals `pack build --metadata` from the same sources, table for table and verdict for
verdict, without the sources. Then: one export replaces the previous one (never stacks), the same inputs give the same
pack, `current` moves atomically with a relative link, a routine refresh goes live by itself and a broken export does
not (exit 4, `current` unchanged).
"""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from tests.test_metadata_source import ROWS, _write
from vn_legal_validity.cli import main as cli
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import (
    CURRENT,
    FILES,
    PackError,
    activate,
    activation_gate,
    active_pack,
    build_overlay,
    build_pack,
    diff_packs,
    find_pack,
    overlay_pack,
    prune_overlays,
    read_manifest,
    read_table,
)

ON = "2026-12-09"
DATES = ("2015-06-30", "2021-06-01", "2026-10-15", ON, "2027-02-01")
SAME_MANIFEST_KEYS = ("format_version", "profiles", "default_profile", "snapshots", "sources", "stats", "freshness",
                      "evidence_included", "drift", "relationship_kinds", "state_counts", "conflict_examples")


def _rows(changes: dict[str, tuple] | None = None, *, ended: bool = False) -> list[tuple]:
    """An adopter's export: 20 decrees in force (what the pack already says) and 10 circulars, as one status table.
    ``changes`` replaces rows by number; ``ended`` is a broken export that marks every row ended."""
    rows = [(f"{i}/2020/NĐ-CP", "2020-05-01", None, "Nghị định", "in_force", None, None, None, None, f"d{i}")
            for i in range(1, 21)]
    rows += [(f"{i}/2016/TT-BYY", "2016-01-01", None, "Thông tư", "in_force", None, None, None, None, f"t{i}")
             for i in range(1, 11)]
    if ended:
        rows = [(*r[:4], "ended", None, "2026-11-01", None, None, r[9]) for r in rows]
    for number, row in (changes or {}).items():
        rows = [row if r[0] == number else r for r in rows]
    return rows


@pytest.fixture(scope="module")
def own_file(tmp_path_factory) -> Path:
    return _write(ROWS, tmp_path_factory.mktemp("own") / "own.csv")


@pytest.fixture(scope="module")
def built(inputs, own_file, tmp_path_factory) -> Path:
    kg, vb = inputs
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", metadata=own_file,
                      metadata_as_of="2026-12-01", out_dir=tmp_path_factory.mktemp("built"), count_on=ON)


@pytest.fixture(scope="module")
def overlaid(fused_pack, own_file, tmp_path_factory) -> Path:
    return overlay_pack(fused_pack, own_file, metadata_as_of="2026-12-01",
                        out_dir=tmp_path_factory.mktemp("overlaid"), count_on=ON)


@pytest.fixture
def packs(fused_pack, tmp_path, monkeypatch) -> Path:
    """A packs directory holding a copy of the base pack (current lives beside the packs it points to)."""
    import shutil

    d = tmp_path / "packs"
    d.mkdir()
    shutil.copytree(fused_pack, d / fused_pack.name)
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACKS", str(d))
    return d


# --------------------------------------------------------------------------------------- the cornerstone
def test_an_overlay_equals_a_build_with_the_same_metadata(built, overlaid) -> None:
    for table in ("documents", "events", "articles"):
        assert_frame_equal(read_table(overlaid, table), read_table(built, table))
    mb, mo = read_manifest(built), read_manifest(overlaid)
    for key in SAME_MANIFEST_KEYS:
        assert mo[key] == mb[key], key
    assert mo["files"] == mb["files"]                       # byte for byte
    assert mo["base"]["name"] == "vileon-2.0.0+vbpl-synthet" and mo["overlay_digest"]


@pytest.mark.parametrize("profile", ["vileon", None])
def test_every_verdict_is_the_same(built, overlaid, profile) -> None:
    a, b = ValidityIndex.load(built, profile=profile), ValidityIndex.load(overlaid, profile=profile)
    assert a.profile == b.profile and set(a.docs) == set(b.docs)
    for d in a.docs:
        for on in DATES:
            assert dataclasses.replace(b.state(d, on), pack="") == dataclasses.replace(a.state(d, on), pack=""), (d, on)


# --------------------------------------------------------------------------------------- the overlay itself
def test_the_same_inputs_give_the_same_pack(fused_pack, own_file, tmp_path) -> None:
    first = build_overlay(fused_pack, own_file, metadata_as_of="2026-12-01", out_dir=tmp_path, count_on=ON)
    again = build_overlay(fused_pack, own_file, metadata_as_of="1/12/2026", out_dir=tmp_path, count_on=ON)
    assert not first.reused and again.reused and again.path == first.path
    other = build_overlay(fused_pack, own_file, metadata_as_of="2026-12-02", out_dir=tmp_path, count_on=ON)
    assert other.path != first.path and other.path.name.startswith(f"{first.base_name}+meta-")
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".")]        # no staging left behind


def test_another_builder_version_builds_anew_instead_of_reusing(fused_pack, own_file, tmp_path, monkeypatch) -> None:
    import vn_legal_validity

    first = build_overlay(fused_pack, own_file, metadata_as_of="2026-12-01", out_dir=tmp_path, count_on=ON)
    monkeypatch.setattr(vn_legal_validity, "__version__", "99.0.0")   # an upgrade may join rows differently
    after = build_overlay(fused_pack, own_file, metadata_as_of="2026-12-01", out_dir=tmp_path, count_on=ON)
    assert not after.reused and after.path != first.path and first.path.is_dir()
    again = build_overlay(fused_pack, own_file, metadata_as_of="2026-12-01", out_dir=tmp_path, count_on=ON)
    assert again.reused and again.path == after.path


def test_a_new_export_replaces_the_previous_one_and_never_stacks(packs, tmp_path) -> None:
    base = next(packs.iterdir())
    one = _write(_rows(), tmp_path / "one.csv")
    two = _write([r for r in _rows() if not r[0].endswith("2016/TT-BYY")], tmp_path / "two.csv")
    first = build_overlay(base, one, metadata_as_of="2026-12-01")
    over_first = build_overlay(first.path, two, metadata_as_of="2026-12-02")
    over_base = build_overlay(base, two, metadata_as_of="2026-12-02")
    assert over_first.base_name == first.base_name == base.name
    assert over_base.reused and over_base.path == over_first.path       # the very same pack: nothing stacked
    docs = read_table(over_first.path, "documents", ["number", "meta_status"])
    assert docs.filter(pl.col("number") == "1/2016/TT-BYY")["meta_status"].to_list() == [None]


def test_a_pack_built_with_metadata_has_no_base_to_use(built, own_file, tmp_path) -> None:
    with pytest.raises(PackError, match="records no base pack"):
        build_overlay(built, own_file, metadata_as_of="2026-12-01", out_dir=tmp_path)


def test_an_overlay_whose_base_is_gone_says_so(packs, own_file) -> None:
    import shutil

    base = packs / next(p.name for p in packs.iterdir())
    ov = build_overlay(base, own_file, metadata_as_of="2026-12-01")
    shutil.rmtree(base)
    with pytest.raises(PackError, match="neither beside it nor among the local packs"):
        build_overlay(ov.path, own_file, metadata_as_of="2026-12-02")


def test_a_killed_run_leaves_nothing_the_next_run_keeps(fused_pack, own_file, tmp_path) -> None:
    stale, fresh = tmp_path / ".overlay-staging-1-dead", tmp_path / ".overlay-staging-2-busy"
    for d in (stale, fresh):
        (d / "half-built").mkdir(parents=True)
    os.utime(stale, (0, 0))                                     # an out-of-memory kill long ago
    build_overlay(fused_pack, own_file, metadata_as_of="2026-12-01", out_dir=tmp_path, count_on=ON)
    assert not stale.exists() and fresh.exists()                # a run in progress elsewhere is left alone


def test_a_broken_export_fails_with_its_row_numbers_and_leaves_nothing(fused_pack, tmp_path) -> None:
    bad = _write([("1/2020/NĐ-CP", None, None, None, "valid", None, None, None, None, "x")] + _rows()[1:3],
                 tmp_path / "bad.csv")
    out = tmp_path / "out"
    with pytest.raises(PackError, match=r"row 1: status 'valid'"):
        build_overlay(fused_pack, bad, metadata_as_of="2026-12-01", out_dir=out)
    assert not out.exists() or not list(out.iterdir())


def test_an_existing_pack_that_is_not_this_overlay_is_never_overwritten(fused_pack, own_file, tmp_path) -> None:
    (tmp_path / "taken").mkdir()
    (tmp_path / "taken" / "manifest.json").write_text("{}", encoding="utf-8")
    with pytest.raises(PackError, match="exists and is not this overlay"):
        build_overlay(fused_pack, own_file, metadata_as_of="2026-12-01", out_dir=tmp_path, name="taken")


# --------------------------------------------------------------------------------------- activation
def test_activate_points_current_with_a_relative_link_and_rolls_back(packs, tmp_path) -> None:
    base = next(packs.iterdir())
    a = overlay_pack(base, _write(_rows(), tmp_path / "a.csv"), metadata_as_of="2026-12-01")
    b = overlay_pack(base, _write(_rows(), tmp_path / "b.csv"), metadata_as_of="2026-12-02")
    first = activate(a)
    assert first["previous"] is None and os.readlink(packs / CURRENT) == a.name    # relative: the name only
    assert activate(b)["previous"] == a.name and active_pack(packs) == b.resolve()
    assert activate(a.name)["previous"] == b.name and active_pack(packs) == a.resolve()    # rollback
    assert find_pack(None) == packs / CURRENT                                      # the pack in use, not the newest
    assert ValidityIndex.load(CURRENT).name == a.name


def test_current_that_is_not_a_link_is_refused(packs) -> None:
    (packs / CURRENT).mkdir()
    with pytest.raises(PackError, match="is not a link"):
        activate(next(p for p in packs.iterdir() if p.name != CURRENT))


def test_a_pack_that_fails_its_checksums_is_never_activated(packs, tmp_path) -> None:
    ov = overlay_pack(next(packs.iterdir()), _write(_rows(), tmp_path / "a.csv"), metadata_as_of="2026-12-01")
    with open(ov / "events.parquet", "ab") as f:
        f.write(b"x")
    with pytest.raises(PackError, match="checksum"):
        activate(ov)
    assert not (packs / CURRENT).is_symlink()


def test_prune_keeps_the_newest_the_active_the_previous_and_every_base(packs, tmp_path) -> None:
    base = next(packs.iterdir())
    made = [overlay_pack(base, _write(_rows(), tmp_path / f"{i}.csv"), metadata_as_of=f"2026-12-0{i}")
            for i in range(1, 6)]
    for i, p in enumerate(made):          # build times one second apart, oldest first
        m = read_manifest(p)
        m["built_at"] = f"2026-12-10T00:00:0{i}+00:00"
        (p / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    removed = prune_overlays(packs, base.name, 2, protect=(made[0].name,))
    assert sorted(removed) == sorted(p.name for p in made[1:3])
    assert base.is_dir() and made[0].is_dir() and made[3].is_dir() and made[4].is_dir()


# --------------------------------------------------------------------------------------- the activation gate
def test_the_gate_counts_the_share_of_your_documents_that_change(packs, tmp_path) -> None:
    base = next(packs.iterdir())
    a = overlay_pack(base, _write(_rows(), tmp_path / "a.csv"), metadata_as_of="2026-12-01")
    broken = overlay_pack(base, _write(_rows(ended=True), tmp_path / "b.csv"), metadata_as_of="2026-12-07")
    d = diff_packs(a, broken, on=ON)
    assert d["states"]["metadata_documents"] == 30 and d["states"]["metadata_changed"] >= 20
    g = activation_gate(a, broken, enforce_change=True, on=ON)
    failed = {c["check"] for c in g["checks"] if not c["passed"]}
    assert not g["passed"] and "your data's documents" in failed
    first = activation_gate(base, broken, enforce_change=False, on=ON)       # nothing of yours live yet
    assert first["passed"] and all(c.get("enforced") is False for c in first["checks"]
                                   if c["check"] in ("state flips", "your data's documents"))


# --------------------------------------------------------------------------------------- the command
def _overlay(base: Path, export: Path, *extra: str) -> int:
    return cli(["pack", "overlay", str(base), "--metadata", str(export), "--activate", "--on", ON, *extra])


def test_the_daily_refresh_end_to_end(packs, tmp_path, capsys) -> None:
    base = next(packs.iterdir())
    one = _write(_rows(), tmp_path / "one.csv")
    assert _overlay(base, one, "--metadata-as-of", "2026-12-01") == 0
    out = capsys.readouterr().out
    first = active_pack(packs)
    assert first is not None and "first activation" in out and f"current   -> {first.name}" in out

    assert _overlay(base, one, "--metadata-as-of", "2026-12-01") == 0             # the same export again: nothing
    assert "(already)" in capsys.readouterr().out and active_pack(packs) == first

    ended = ("1/2020/NĐ-CP", "2020-05-01", None, "Nghị định", "ended", None, "2026-12-05", None, None, "d1")
    two = _write(_rows({"1/2020/NĐ-CP": ended}), tmp_path / "two.csv")
    assert _overlay(CURRENT, two, "--metadata-as-of", "2026-12-06", "--keep", "1") == 0    # a routine day
    out = capsys.readouterr().out
    second = active_pack(packs)
    assert second is not None and second != first and f"rollback  vn-legal-validity pack activate {first.name}" in out
    assert first.is_dir()                                                   # the previous pack is never pruned
    idx = ValidityIndex.load(CURRENT)
    assert idx.doc_state(idx.resolve("1/2020/NĐ-CP").doc_id, ON) == "ended"

    broken = _write(_rows(ended=True), tmp_path / "broken.csv")
    assert _overlay(CURRENT, broken, "--metadata-as-of", "2026-12-07") == 4                 # a broken export
    out = capsys.readouterr().out
    assert "NOT ACTIVATED" in out and "FAIL  your data's documents" in out and active_pack(packs) == second
    refused = next(p for p in packs.iterdir() if p.is_dir() and not p.is_symlink() and p.resolve() not in
                   (first, second, base.resolve()))
    assert f"vn-legal-validity pack activate {refused.name}" in out

    assert cli(["pack", "activate", first.name]) == 0                                       # rollback by hand
    assert active_pack(packs) == first and "was " + second.name in capsys.readouterr().out


def test_json_report_and_usage_errors(packs, tmp_path, capsys) -> None:
    base = next(packs.iterdir())
    export = _write(_rows(), tmp_path / "e.csv")
    assert _overlay(base, export, "--metadata-as-of", "2026-12-01", "--json") == 0
    r = json.loads(capsys.readouterr().out)
    assert r["base"] == base.name and r["activation"]["activated"] and r["gate"]["change_enforced"] is False
    assert r["metadata"]["rows_used"] == 30
    assert cli(["pack", "overlay", str(base), "--metadata", str(export), "--keep", "2"]) == 2   # --keep needs --activate
    assert cli(["pack", "overlay", "no-such-pack", "--metadata", str(export)]) == 1
    assert cli(["pack", "overlay", str(base), "--metadata", str(tmp_path / "missing.csv")]) == 1
    assert cli(["pack", "activate", "no-such-pack"]) == 1
    assert "no pack at 'no-such-pack'" in capsys.readouterr().err


def test_without_activate_nothing_moves(packs, tmp_path, capsys) -> None:
    base = next(packs.iterdir())
    assert cli(["pack", "overlay", str(base), "--metadata", str(_write(_rows(), tmp_path / "e.csv")),
                "--metadata-as-of", "2026-12-01"]) == 0
    assert "your data 30 rows used" in capsys.readouterr().out and not (packs / CURRENT).is_symlink()


def test_files_listed_in_the_manifest_are_the_pack_files(overlaid) -> None:
    assert set(read_manifest(overlaid)["files"]) == set(FILES)
