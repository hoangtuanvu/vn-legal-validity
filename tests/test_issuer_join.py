"""The metadata join weighs the issuer for local documents (docs/metadata-source.md, "How rows join the pack").
Numbers such as 25/2024/QĐ-UBND exist in many provinces, so a row joins a document only when their issuers do not
name two bodies, and the unique-number rule needs an issuer on both sides. Central numbers join exactly as before.
Synthetic data only.

The synthetic world (tests/synth.py): vbpl Q1 25/2024/QĐ-UBND (An Giang, 2024-10-30), Q2 25/2024/QĐ-UBND (Bình
Phước, 2024-03-02), Q3 40/2026/QĐ-UBND (Bình Phước, 2026-05-20), F15 15/2025/NQ-HĐND and F15B 16/2025/NQ-HĐND (An
Giang, 2025-10-01); ViLeOn's 700 and 701 (7/2024/QĐ-UBND, provinces A and B) carry no issuer.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from tests.test_metadata_source import ROWS, _write
from vn_legal_validity.cli import main as cli
from vn_legal_validity.issuers import bodies, same_body
from vn_legal_validity.pack import (
    _match,
    _match_metadata,
    build_pack,
    overlay_pack,
    read_manifest,
    read_metadata,
    read_table,
)

ON = "2026-12-09"


def _row(number: str, issue_date: str | None, issuer: str | None, rid: str) -> tuple:
    return (number, issue_date, issuer, "Quyết định", "in_force", None, None, None, None, rid)


def _doc(pack: Path, number: str, vbpl_id: str | None = None, vileon_id: str | None = None) -> str:
    docs = read_table(pack, "documents").filter(pl.col("number") == number)
    if vbpl_id:
        docs = docs.filter(pl.col("vbpl_id") == vbpl_id)
    if vileon_id:
        docs = docs.filter(pl.col("vileon_id") == vileon_id)
    assert docs.height == 1, (number, docs)
    return docs["doc_id"].item()


def _join(base: Path, rows: list[tuple], tmp_path: Path) -> tuple[dict[str, str | None], dict]:
    """Which pack document each row joined (None: kept as a new document ``meta:``) and the metadata stats."""
    out = overlay_pack(base, _write(rows, tmp_path / "own.csv"), metadata_as_of="2026-12-01", out_dir=tmp_path / "o")
    docs = read_table(out, "documents").filter(pl.col("meta_id").is_not_null())
    joined = {m: (None if d.startswith("meta:") else d) for m, d in docs.select("meta_id", "doc_id").iter_rows()}
    return joined, read_manifest(out)["stats"]["metadata"]


# --------------------------------------------------------------------------------------- the rules
def test_same_number_and_year_from_another_province_stays_a_new_document(fused_pack, tmp_path) -> None:
    # 40/2026/QĐ-UBND is Bình Phước's only document with that number: before, a unique number and the same year joined
    joined, st = _join(fused_pack, [_row("40/2026/QĐ-UBND", "2026-08-01", "UBND tỉnh Hưng Yên", "hy")], tmp_path)
    assert joined == {"hy": None}
    assert st["kept_apart_issuer_differs"] == 1 and st["kept_apart_no_issuer"] == 0
    ex = st["crosswalk"]["issuer_differs_examples"]
    assert ex == [{"number_key": "40/2026/QD-UBND", "pack_issuer": "Ủy ban nhân dân tỉnh Bình Phước",
                   "metadata_issuer": "UBND tỉnh Hưng Yên"}]


def test_the_same_body_spelled_another_way_joins(fused_pack, tmp_path) -> None:
    rows = [_row("16/2025/NQ-HĐND", None, "Hội đồng nhân dân An Giang", "council"),
            _row("40/2026/QĐ-UBND", "2026-05-20", "UBND Bình Phước", "bp")]
    joined, st = _join(fused_pack, rows, tmp_path)
    assert joined == {"council": _doc(fused_pack, "16/2025/NQ-HĐND"), "bp": _doc(fused_pack, "40/2026/QĐ-UBND")}
    assert st["kept_apart_issuer_differs"] == st["kept_apart_no_issuer"] == 0


def test_a_local_row_without_an_issuer_and_another_date_stays_apart(fused_pack, tmp_path) -> None:
    joined, st = _join(fused_pack, [_row("15/2025/NQ-HĐND", "2025-11-15", None, "no-issuer")], tmp_path)
    assert joined == {"no-issuer": None}
    assert st["kept_apart_no_issuer"] == 1 and st["kept_apart_issuer_differs"] == 0
    assert st["crosswalk"]["no_issuer_examples"][0]["metadata_issuer"] is None


def test_the_exact_date_joins_without_an_issuer_when_one_to_one(fused_pack, tmp_path) -> None:
    joined, _ = _join(fused_pack, [_row("25/2024/QĐ-UBND", "2024-03-02", None, "q2-date")], tmp_path)
    assert joined == {"q2-date": _doc(fused_pack, "25/2024/QĐ-UBND", vbpl_id="Q2")}


def test_a_row_from_one_province_joins_that_province_beside_another(fused_pack, tmp_path) -> None:
    # the pack holds An Giang's and Bình Phước's 25/2024/QĐ-UBND: the number is not unique, the issuer decides
    joined, st = _join(fused_pack, [_row("25/2024/QĐ-UBND", None, "Ủy ban nhân dân tỉnh An Giang", "ag")], tmp_path)
    assert joined == {"ag": _doc(fused_pack, "25/2024/QĐ-UBND", vbpl_id="Q1")}
    assert st["crosswalk"]["issuer_mismatch_pairs"] == 1                     # Bình Phước's, set aside


def test_a_pack_document_without_an_issuer_needs_the_exact_date(fused_pack, tmp_path) -> None:
    rows = [_row("7/2024/QĐ-UBND", None, "UBND tỉnh A", "a-nodate"), _row("7/2024/QĐ-UBND", "2024-05-01", "UBND tỉnh B", "b-date")]
    joined, st = _join(fused_pack, rows, tmp_path)
    assert joined == {"a-nodate": None, "b-date": _doc(fused_pack, "7/2024/QĐ-UBND", vileon_id="701")}
    assert st["kept_apart_no_issuer"] == 1


def test_central_numbers_join_exactly_as_before(fused_pack, tmp_path) -> None:
    """The fixture export of test_metadata_source (central numbers, and local ones joined by their exact date):
    the issuer-aware join gives the very pairs the old one gave."""
    docs = read_table(fused_pack, "documents")
    mdf, _ = read_metadata(_write(ROWS, tmp_path / "own.csv"), "2026-12-01")
    new, _ = _match_metadata(docs, mdf)
    old, _ = _match(
        docs.select(pl.col("doc_id").alias("lid"), pl.coalesce("number_key", "vbpl_key").alias("key"),
                    pl.coalesce("vileon_issue_date", "vbpl_issue_date").alias("issued")),
        mdf.select(pl.col("meta_row").cast(pl.Utf8).alias("rid"), pl.col("meta_key").alias("key"),
                   pl.col("meta_issue_date").alias("issued")),
        ("pack", "metadata"))
    assert_frame_equal(new.sort("rid"), old.sort("rid"))
    assert new.height >= 8


def test_an_overlay_still_equals_a_build_with_local_rows(inputs, fused_pack, tmp_path) -> None:
    rows = [_row("40/2026/QĐ-UBND", "2026-08-01", "UBND tỉnh Hưng Yên", "hy"),
            _row("25/2024/QĐ-UBND", None, "UBND An Giang", "ag"),
            _row("15/2025/NQ-HĐND", "2025-11-15", None, "no-issuer")]
    f = _write(rows, tmp_path / "own.csv")
    kg, vb = inputs
    built = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", metadata=f,
                       metadata_as_of="2026-12-01", out_dir=tmp_path / "built")
    over = overlay_pack(fused_pack, f, metadata_as_of="2026-12-01", out_dir=tmp_path / "over")
    for table in ("documents", "events", "articles"):
        assert_frame_equal(read_table(over, table), read_table(built, table))
    assert read_manifest(over)["files"] == read_manifest(built)["files"]
    assert read_manifest(over)["stats"]["metadata"] == read_manifest(built)["stats"]["metadata"]


def test_the_summary_says_what_was_kept_apart(fused_pack, tmp_path, monkeypatch, capsys) -> None:
    import shutil

    packs = tmp_path / "packs"
    packs.mkdir()
    shutil.copytree(fused_pack, packs / fused_pack.name)
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACKS", str(packs))
    f = _write([_row("40/2026/QĐ-UBND", "2026-08-01", "UBND tỉnh Hưng Yên", "hy"),
                _row("15/2025/NQ-HĐND", "2025-11-15", None, "no-issuer")], tmp_path / "own.csv")
    assert cli(["pack", "overlay", fused_pack.name, "--metadata", str(f), "--metadata-as-of", "2026-12-01"]) == 0
    out = capsys.readouterr().out
    assert "kept apart: 1 issuer differs, 1 issuer missing (local numbers join only the same issuer)" in out


# --------------------------------------------------------------------------------------- issuer names
@pytest.mark.parametrize(("a", "b", "same"), [
    ("UBND An Giang", "UBND tỉnh An Giang", True),
    ("Ủy ban nhân dân tỉnh An Giang", "UBND An Giang", True),
    ("UỶ BAN NHÂN DÂN TỈNH QUẢNG TRỊ", "UBND Quảng Trị", True),
    ("Chủ tịch UBND tỉnh An Giang", "UBND An Giang", True),
    ("An Giang", "Hội đồng nhân dân tỉnh An Giang", True),
    ("UBND TP.HCM", "Ủy ban nhân dân Thành phố Hồ Chí Minh", True),
    ("UBND tỉnh Đắk Lắk", "UBND tỉnh Đắc Lắc", True),
    ("UBND tỉnh Quảng Bình, Sở Tư pháp", "UBND Quảng Bình", True),
    ("Bộ Tài chính, Bộ Y tế", "Bộ Y tế - Bộ Tài chính", True),
    ("UBND tỉnh Hưng Yên", "UBND TP Đà Nẵng", False),
    ("UBND tỉnh Hà Tĩnh", "UBND tỉnh Hà Giang", False),          # "Tĩnh" is the place's name, not a level
    ("UBND tỉnh Hưng Yên", "UBND thành phố Hưng Yên", False),     # a province and a city
    ("HĐND tỉnh An Giang", "UBND tỉnh An Giang", False),
    ("UBND", "UBND tỉnh An Giang", None),                         # names no body
    ("UBND tỉnh", "UBND tỉnh An Giang", None),
    (None, "UBND tỉnh An Giang", None),
])
def test_same_body(a, b, same) -> None:
    assert same_body(a, b) is same
    assert same_body(b, a) is same


def test_bodies_keep_the_place_and_set_the_level_aside() -> None:
    assert bodies("UBND tỉnh Hà Tĩnh") == (("tinh", "ubnd ha tinh"),)
    assert bodies("Ủy ban nhân dân Thành phố Hà Nội") == (("tp", "ubnd ha noi"),)
    assert bodies("UBND tỉnh Quảng Bình, Sở Tư pháp") == (("tinh", "ubnd quang binh"), (None, "so tu phap"))
    assert bodies("") == () and bodies(None) == ()
