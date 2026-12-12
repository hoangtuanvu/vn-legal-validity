"""Findings of the pack and operations review in the pack area (pack.py, article_events.py, distribution.py, footprint.py, upstream.py,
ci/): each test fails today and is marked xfail(strict) with its finding id; the records are the review's findings
(PACK-<n>). Synthetic data only (tests/synth_texts.py); every string below is invented.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import polars as pl
import pytest

from tests.synth_texts import SHARDS, write_group_inputs, write_texts
from tests.test_article_events_pack import ON, _build, _restamp, fake_parse
from vn_legal_validity import distribution as D
from vn_legal_validity import footprint
from vn_legal_validity import upstream as U
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import (
    PackError,
    auto_promotion_problems,
    diff_packs,
    gate_packs,
    gate_text,
    read_manifest,
    read_table,
    verify,
)

ROOT = Path(__file__).resolve().parents[1]
INVENTED = "Điều 9 bị bãi bỏ theo văn bản mẫu số 7/2031/NĐ-CP"      # invented: a sentence where a code belongs


# Module fixtures (the same synthetic packs as tests/test_article_events_pack.py builds, under names of their own).
@pytest.fixture(scope="module")
def g_inputs(tmp_path_factory) -> tuple[Path, Path]:
    return write_group_inputs(tmp_path_factory.mktemp("group-inputs"))


@pytest.fixture(scope="module")
def g_texts(tmp_path_factory) -> Path:
    return write_texts(tmp_path_factory.mktemp("texts"))


@pytest.fixture(scope="module")
def art(g_inputs, g_texts, tmp_path_factory) -> Path:
    """A pack built with --texts and the stand-in parser."""
    return _build(g_inputs, tmp_path_factory.mktemp("art"), texts_dir=g_texts, parse=fake_parse)


@pytest.fixture(scope="module")
def plain(g_inputs, tmp_path_factory) -> Path:
    """The same inputs without --texts."""
    return _build(g_inputs, tmp_path_factory.mktemp("plain"))


def _copy(pack: Path, tmp_path: Path, name: str = "copy") -> Path:
    dest = tmp_path / name / pack.name
    shutil.copytree(pack, dest)
    return dest


def _write_manifest(pack: Path, m: dict) -> None:
    (pack / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")


# ------------------------------------------------------------------------------------- the scheduled refresh
def test_the_scheduled_refresh_keeps_the_article_level_of_a_layer2_stable_pack() -> None:
    """PACK-1 (fixed, O7): `pack upstream` checks the texts dataset of a Layer-2 pack, and `pack gate` refuses a pack
    that drops the article level (tests/test_article_validity_e2e.py). The refresh now fetches the texts at the
    revision upstream pinned, each shard checked against its sha256, and builds with them when the stable pack has a
    texts source; tests/test_ci_refresh.py runs the whole refresh against local stand-ins."""
    run = (ROOT / "ci" / "run.sh").read_text(encoding="utf-8")
    refresh = run[run.index("\n  refresh)"):run.index("\n  promote)")]
    build = refresh[refresh.index("vn-legal-validity pack build"):refresh.index("> artifacts/built.txt")]
    fetch = (ROOT / "ci" / "fetch_inputs.py").read_text(encoding="utf-8")
    assert "--texts" in build
    assert "thuvienphapluat-vn-vbpl" in fetch or "texts" in fetch.lower()


# ------------------------------------------------------------------------------------------- gate and diff
def test_a_rebuild_that_loses_most_of_the_article_level_needs_a_person(art, tmp_path) -> None:
    """PACK-2 (fixed): a rebuild that loses most article events and every parsed pair passed the gate and was
    auto-promoted. The gate now bounds both (5%), auto-promotion more tightly (0.5%)."""
    lossy = _copy(art, tmp_path)
    read_table(lossy, "article_events").head(1).write_parquet(lossy / "article_events.parquet")       # 15 -> 1
    parses = read_table(lossy, "amendment_parses")
    parses.with_columns(pl.when(pl.col("status") == "parsed").then(pl.lit("no_text")).otherwise(pl.col("status"))
                        .alias("status")).write_parquet(lossy / "amendment_parses.parquet")          # 9 parsed -> 0
    _restamp(lossy)
    gate = gate_packs(art, lossy, on=ON)
    assert gate["diff"]["article_events"]["removed"] == 14                   # the diff saw it
    problems = auto_promotion_problems(gate, name=gate["new"])
    assert problems != []
    assert any(p.startswith("article events removed 14 of 15") for p in problems), problems
    assert any(p.startswith("parsed pairs lost 9 of 9") for p in problems), problems
    checks = {c["check"]: c for c in gate["checks"]}
    assert not gate["passed"] and not checks["article events removed"]["passed"]
    assert not checks["parsed pairs lost"]["passed"] and checks["article level"]["passed"]


def test_pack_diff_shows_an_article_event_whose_date_moved(art, tmp_path) -> None:
    """PACK-3 (fixed): the diff keyed article events without their date and counted distinct keys; it now counts
    rows by the builder's key (a moved date is one removed, one added), as the manifest and `pack info` count."""
    moved = _copy(art, tmp_path)
    ev = read_table(moved, "article_events")
    assert ev.filter(pl.col("change_id") == "500:0003")["op"].to_list() == ["repealed"]
    ev = ev.with_columns(pl.when(pl.col("change_id") == "500:0003").then(pl.lit("2027-01-01"))
                         .otherwise(pl.col("effective_date")).alias("effective_date"))
    # and one more row of a unit the act changes twice, from two dates (the real pack has 105 such rows)
    again = ev.filter(pl.col("change_id") == "500:0001").with_columns(pl.lit("500:0005").alias("change_id"),
                                                                     pl.lit("2027-01-01").alias("effective_date"))
    ev = pl.concat([ev, again])
    ev.write_parquet(moved / "article_events.parquet")
    _restamp(moved)
    day = "2026-06-01"          # between the old date (2026-01-01) and the new one: the verdict changes
    before = ValidityIndex.load(art).article_state("400", "1", clause="3", point="b", on=day)
    after = ValidityIndex.load(moved).article_state("400", "1", clause="3", point="b", on=day)
    assert before.state == "repealed" and after.state != "repealed"
    a = diff_packs(art, moved, on=ON)["article_events"]
    assert a["added"] + a["removed"] + a.get("changed", 0) > 0
    # the manifest's and info's count: rows, not distinct units, and changes only (D10's evidence rows are none)
    assert a["new"] == ev.filter(~pl.col("evidence_only")).height == 16


def test_the_gate_text_shows_the_article_events_change(art, plain) -> None:
    """PACK-12 (fixed, O12): the gate's text showed the article events' change only in --json."""
    gate = gate_packs(plain, art, on=ON)
    assert gate["passed"] and gate["diff"]["article_events"]["added"] == 15
    assert re.search(r"(?i)article events?\b.*\b15\b", gate_text(gate))


# ------------------------------------------------------------------------------------------ the text guard
def test_the_publish_guard_refuses_a_listed_file_that_is_not_a_pack_file(art, tmp_path) -> None:
    """PACK-4 (fixed): a file the manifest lists beyond the pack's own (a texts shard) travelled whole."""
    pack = _copy(art, tmp_path)
    stray = "documents-00000-of-00001.parquet"
    pl.DataFrame({"id": ["500"], "vn_text": [INVENTED]}).write_parquet(pack / stray)
    m = read_manifest(pack)
    m["files"][stray] = ""
    _write_manifest(pack, m)
    _restamp(pack)
    assert verify(pack) == []
    with pytest.raises(D.DistributionError, match="not pack files: documents-00000-of-00001.parquet"):
        D.write_release(pack, tmp_path / "release")
    assert not (tmp_path / "release").exists() or not any((tmp_path / "release").iterdir())


def test_the_publish_guard_refuses_a_pack_with_one_article_file(art, tmp_path) -> None:
    """PACK-5 (fixed): a manifest listing one article file was publishable, and no fused profile loads it."""
    pack = _copy(art, tmp_path)
    m = read_manifest(pack)
    del m["files"]["amendment_parses.parquet"]
    (pack / "amendment_parses.parquet").unlink()
    _write_manifest(pack, m)
    assert verify(pack) == []
    with pytest.raises(PackError, match="come together"):
        ValidityIndex.load(pack)
    with pytest.raises(D.DistributionError, match="without the other article-level file"):
        D.write_release(pack, tmp_path / "release")


@pytest.mark.parametrize(("table", "column"), [("events", "evidence"), ("articles", "heading")])
def test_the_publish_guard_reads_the_text_columns_it_trusts_a_flag_for(art, tmp_path, table, column) -> None:
    """PACK-6 (fixed): with evidence_included false the guard never read the evidence and heading columns."""
    pack = _copy(art, tmp_path)
    df = read_table(pack, table)
    df.with_columns(pl.lit(INVENTED).alias(column)).write_parquet(pack / f"{table}.parquet")
    _restamp(pack)
    assert read_manifest(pack)["evidence_included"] is False
    with pytest.raises(D.DistributionError, match=f"value\\(s\\) in {column}, which a published pack keeps empty"):
        D.write_release(pack, tmp_path / "release")


@pytest.mark.parametrize("where", ["footer", "field"])
def test_the_text_guard_reads_the_parquet_metadata_too(art, tmp_path, where) -> None:
    """PACK-10 (fixed): text in a parquet footer's key-value metadata or in a field's metadata travelled."""
    pack = _copy(art, tmp_path)
    ev = read_table(pack, "article_events")
    if where == "footer":
        ev.write_parquet(pack / "article_events.parquet", metadata={"note": INVENTED})
    else:
        pa = pytest.importorskip("pyarrow")
        pq = pytest.importorskip("pyarrow.parquet")
        t = pq.read_table(pack / "article_events.parquet")
        fields = [f.with_metadata({b"doc": INVENTED.encode("utf-8")}) if f.name == "op" else f for f in t.schema]
        pq.write_table(t.cast(pa.schema(fields)), pack / "article_events.parquet")
    _restamp(pack)
    words = "footer metadata key" if where == "footer" else "metadata in its Arrow schema (1 key(s), on field op)"
    with pytest.raises(D.DistributionError, match=re.escape(words)):
        D.write_release(pack, tmp_path / "release")


def test_the_text_guard_checks_the_manifests_article_stats(art, tmp_path) -> None:
    """PACK-11 (fixed): stats.articles travels in the manifest and was never checked."""
    pack = _copy(art, tmp_path)
    m = read_manifest(pack)
    m["stats"]["articles"]["unparsed_by_reason"][INVENTED] = 1
    m["stats"]["articles"]["parse_error_examples"] = [INVENTED]
    _write_manifest(pack, m)
    with pytest.raises(D.DistributionError) as e:
        D.write_release(pack, tmp_path / "release")
    assert "a key of stats.articles.unparsed_by_reason is not a code" in str(e.value)
    assert "stats.articles.parse_error_examples holds a string that is not a code" in str(e.value)
    assert INVENTED not in str(e.value)                         # the message names the path, never the value


# ------------------------------------------------------------------------------------------------ the build
def _damage(d: Path, damage: str) -> None:
    if damage == "invalid_utf8_in_a_text":
        f = d / SHARDS[0]
        pl.read_parquet(f).write_parquet(f, compression="uncompressed", statistics=False)
        data = bytearray(f.read_bytes())
        at = data.find("Nội dung mẫu đã được sửa đổi".encode())       # inside the text of acting document 500
        assert at > 0
        data[at + 1] = 0xFF                                              # no longer UTF-8
        f.write_bytes(bytes(data))
    else:
        pl.DataFrame({"id": ["1201"], "doc_number": [None], "vn_text": [b"\xff\xfe"]},
                     schema={"id": pl.Utf8, "doc_number": pl.Utf8, "vn_text": pl.Binary}).write_parquet(d / SHARDS[1])


# PACK-7 (fixed): a shard polars cannot decode stops the build with a PackError naming it (no traceback, no pack).
@pytest.mark.parametrize(("damage", "shard"), [("invalid_utf8_in_a_text", SHARDS[0]),
                                              ("undecodable_binary_text", SHARDS[1])])
def test_a_damaged_texts_shard_is_a_clear_error(g_inputs, tmp_path, damage, shard) -> None:
    d = write_texts(tmp_path / "t")
    _damage(d, damage)
    with pytest.raises(PackError, match=re.escape(shard)) as e:
        _build(g_inputs, tmp_path / "out", texts_dir=d, parse=fake_parse)
    assert "cannot be read" in str(e.value) and "download it again" in str(e.value)
    assert not (tmp_path / "out").exists() or not any((tmp_path / "out").iterdir())     # nothing written


# ------------------------------------------------------------------------------------ manifest and doctor
# PACK-8 (fixed, D7): the card licenses its metadata under CC BY 4.0; the bodies are © thuvienphapluat.vn.
def test_the_texts_source_says_whose_the_bodies_are(art) -> None:
    src = next(s for s in read_manifest(art)["sources"] if s["name"] == "texts")
    assert src["licence"] != "CC BY 4.0"
    assert "metadata" in src["licence"] and "thuvienphapluat.vn" in src["licence"]


def test_doctor_never_sizes_the_measured_pack_below_its_measured_minimum() -> None:
    """footprint.py measured vileon-2.0.0+vbpl-8977887 (169,632 documents): 448 MiB was the smallest container limit
    that loaded and served. 0.3.2 and 0.4.0 write the same documents in 14.56 MiB, 15.07 MiB with the article files
    (which add ~30 MiB resident on macOS), and doctor then says a lower limit suffices.
    Fixed (PACK-9, the memory fixes): calibrated on the pack as now written and counted by rows (footprint.PackSize); the
    Layer 2 pack's 82,595 article events add their measured resident cost."""
    for pack_mib in (14.56, 15.07):
        assert footprint.needs(pack_mib)["minimum_limit_mib"] >= footprint.MIN_LIMIT_MIB, pack_mib
    rows = footprint.PackSize(15.25, footprint.MEASURED_DOCUMENTS, 82_595)
    assert footprint.needs(rows)["minimum_limit_mib"] > footprint.MIN_LIMIT_MIB


def test_a_texts_revision_too_short_to_pin_never_reads_as_up_to_date() -> None:
    """PACK-13 (fixed): a recorded revision of 1 to 6 characters was read as a prefix ("7" pinned 1 commit in 16)."""
    m = {"name": "p", "sources": [{"name": "texts", "dataset": U.TEXTS_DATASET, "revision": "7"}]}
    shard = {"type": "file", "path": "documents-00000-of-00001.parquet", "lfs": {"oid": "0" * 64}}
    up = U.check(m, git=lambda url: {}, hf=lambda dataset, revision="main": {"sha": "7" + "0" * 39,
                                                                                "last_modified": None},
                 tree=lambda dataset, revision, path="": [shard])
    assert up["rebuild_due"]
