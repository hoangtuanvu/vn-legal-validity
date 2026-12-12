"""Locks of the pack and operations review: behaviour of the pack build and its operations that was checked and found correct
(synthetic data only, tests/synth_texts.py; invented strings).

- the build is deterministic: two builds, in processes with different hash seeds, write the same bytes, and their
  manifests differ only in the build time; the texts never change the document-level files;
- the text guard (`pack publish`, `pack archive`) refuses the crafted packs of the brief, and a stray file beside a
  pack never travels;
- a broken texts dataset (missing folder or shard, a wrong revision, an unreadable shard) stops the build with a
  clear error and no traceback; an empty shard, empty texts and duplicate ids are counted, never fatal;
- the builder's manifest stats hold codes and numbers only;
- an overlay keeps the article-level verdicts of the pack it lies over; `pack upstream` compares texts revisions
  without regard to case or a 7-character prefix.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from tests.synth_texts import SHARDS, write_group_inputs, write_texts
from tests.test_article_events_pack import ON, _build, _restamp, fake_parse
from tests.test_metadata_source import ROWS, _write
from vn_legal_validity import article_events as AE
from vn_legal_validity import distribution as D
from vn_legal_validity import upstream as U
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import FILES, OPTIONAL_FILES, PackError, build_overlay, read_manifest, read_table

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


# ------------------------------------------------------------------------------------------- determinism
def _cli_build(g_inputs: tuple[Path, Path], texts: Path, out: Path, **env_vars: str) -> Path:
    kg, vb = g_inputs
    env = {k: v for k, v in os.environ.items() if not k.startswith("VN_LEGAL_VALIDITY_PACK")}
    p = subprocess.run([sys.executable, "-m", "vn_legal_validity.cli", "pack", "build", "--vileon", str(kg), "--vbpl",
                        str(vb), "--vbpl-revision", "synthetic0", "--texts", str(texts), "--out", str(out),
                        "--count-on", ON], capture_output=True, text=True, env={**env, **env_vars}, timeout=600)
    assert p.returncode == 0, p.stderr[-2000:]
    return Path(p.stdout.strip().splitlines()[-1])


def _without_build_time(m: dict[str, Any]) -> dict[str, Any]:
    m = json.loads(json.dumps(m))
    del m["built_at"]
    m["stats"]["articles"]["seconds"] = 0
    return m


def test_two_builds_with_different_hash_seeds_differ_only_in_the_build_time(g_inputs, g_texts,
                                                                            tmp_path) -> None:
    """The rules parser, the act groups, the resolver and the coverage rows depend on no set or dict order and on
    no thread count: the real build was rebuilt byte for byte too (five files identical; the manifest differed in
    built_at and stats.articles.seconds only)."""
    a = _cli_build(g_inputs, g_texts, tmp_path / "a", PYTHONHASHSEED="1")
    b = _cli_build(g_inputs, g_texts, tmp_path / "b", PYTHONHASHSEED="4242", POLARS_MAX_THREADS="1")
    for f in (*FILES, *OPTIONAL_FILES):
        assert (a / f).read_bytes() == (b / f).read_bytes(), f
    ma, mb = read_manifest(a), read_manifest(b)
    assert ma["built_at"] and ma["stats"]["articles"]["changes"] > 0
    assert _without_build_time(ma) == _without_build_time(mb)


def test_the_texts_never_change_the_document_level_files(art, plain) -> None:
    """Article events are a separate layer: a pack built with --texts has the same documents, events and articles
    files, byte for byte, as one built from the same inputs without them (the real build too)."""
    for f in FILES:
        assert (art / f).read_bytes() == (plain / f).read_bytes(), f


def test_rows_and_coverage_pairs_are_in_a_stable_order(art) -> None:
    ev = read_table(art, "article_events")
    pa = read_table(art, "amendment_parses")
    assert ev["change_id"].is_unique().all() and ev["change_id"].str.contains(r":[0-9]{4,}$").all()
    keys = pa.select("acting_doc_id", "affected_doc_id")
    assert keys.equals(keys.sort("acting_doc_id", "affected_doc_id")) and keys.is_unique().all()


# ------------------------------------------------------------------------------------------- the text guard
def _tamper(art: Path, tmp_path: Path, table: str, change) -> Path:
    copy = _copy(art, tmp_path)
    change(read_table(copy, table)).write_parquet(copy / f"{table}.parquet")
    _restamp(copy)
    return copy


def _first(col: str, value: Any):
    def change(t: pl.DataFrame) -> pl.DataFrame:
        return t.with_columns(pl.when(pl.int_range(pl.len()) == 0).then(pl.lit(value)).otherwise(pl.col(col))
                              .alias(col))
    return change


@pytest.mark.parametrize(("table", "change", "message"), [
    ("article_events", lambda t: t.with_columns(pl.lit(None, dtype=pl.Utf8).alias("note")),
     "column(s) outside the article-level contract: note"),                       # even an empty extra column
    ("article_events", _first("clause", INVENTED), "clause holds a value of"),     # a long string
    ("article_events", _first("point", "điểm"), "value(s) of point are not of the form"),
    ("article_events", lambda t: t.with_columns(pl.col("op").cast(pl.Categorical)), "op is Categorical"),
    ("amendment_parses", _first("acting_doc_id", "bãi bỏ"), "are not documents of this pack"),
    ("amendment_parses", _first("status", "đã phân tích"), "value(s) of status are not of the form"),
])
def test_the_text_guard_refuses_more_crafted_packs(art, tmp_path, table, change, message) -> None:
    pack = _tamper(art, tmp_path, table, change)
    with pytest.raises(D.DistributionError) as e:
        D.write_release(pack, tmp_path / "release")
    assert message in str(e.value) and "never text" in str(e.value)


def test_a_stray_file_beside_a_pack_never_travels(art, tmp_path) -> None:
    """Only the manifest and the files it lists go into the archive: a file left beside the pack stays there."""
    copy = _copy(art, tmp_path)
    (copy / "notes.txt").write_text(INVENTED + "\n", encoding="utf-8")
    pl.DataFrame({"vn_text": [INVENTED]}).write_parquet(copy / "texts.parquet")
    files = D.write_release(copy, tmp_path / "release")
    with tarfile.open(files[0]) as tar:
        members = sorted(m.name.split("/", 1)[1] for m in tar.getmembers())
    assert members == sorted(["manifest.json", *FILES, *OPTIONAL_FILES])


def test_a_re_encoded_but_clean_file_is_still_publishable(art, tmp_path) -> None:
    """The guard reads values and types, not the writer: large strings from another writer pass."""
    pa = pytest.importorskip("pyarrow")
    pq = pytest.importorskip("pyarrow.parquet")
    copy = _copy(art, tmp_path)
    t = pq.read_table(copy / "article_events.parquet")
    t = t.cast(pa.schema([pa.field(f.name, pa.large_string() if pa.types.is_string(f.type) else f.type)
                          for f in t.schema]))      # the string columns (D1's attached stays boolean)
    pq.write_table(t, copy / "article_events.parquet", use_dictionary=True)
    _restamp(copy)
    assert AE.publish_problems(copy, OPTIONAL_FILES) == []


def test_the_builders_article_stats_hold_codes_and_numbers_only(art) -> None:
    """stats.articles travels in the manifest: every key is a code, every string a code, a method, a shard name or
    "<doc id>: <exception class>" (no text from a body, whatever the parser returned)."""
    ids = set(read_table(art, "documents", ["doc_id"])["doc_id"].to_list())
    bad: list[str] = []

    def walk(x: Any, path: str) -> None:
        if isinstance(x, dict):
            for k, v in x.items():
                if not re.fullmatch(r"[a-z][a-z0-9_]{0,39}", str(k)):
                    bad.append(f"{path}: key {k!r}")
                walk(v, f"{path}.{k}")
        elif isinstance(x, list):
            for v in x:
                walk(v, path)
        elif isinstance(x, str):
            head, _, tail = x.partition(": ")
            if not (re.fullmatch(AE.FORMS["method"], x) or head in ids and re.fullmatch(r"[A-Za-z_]\w*", tail)):
                bad.append(f"{path}: {x!r}")
        elif not (x is None or isinstance(x, bool | int | float)):
            bad.append(f"{path}: {type(x).__name__}")

    walk(read_manifest(art)["stats"]["articles"], "stats.articles")
    assert bad == []


# ------------------------------------------------------------------------------------- build robustness
def _cli(g_inputs: tuple[Path, Path], out: Path, *args: str) -> subprocess.CompletedProcess:
    kg, vb = g_inputs
    env = {k: v for k, v in os.environ.items() if not k.startswith("VN_LEGAL_VALIDITY_PACK")}
    return subprocess.run([sys.executable, "-m", "vn_legal_validity.cli", "pack", "build", "--vileon", str(kg), "--vbpl",
                           str(vb), "--vbpl-revision", "synthetic0", "--count-on", ON, "--out", str(out), *args],
                          capture_output=True, text=True, env=env, timeout=600)


def _broken_texts(tmp_path: Path, how: str) -> tuple[Path, list[str]]:
    d = write_texts(tmp_path / "t")
    extra: list[str] = []
    if how == "missing_folder":
        d = tmp_path / "nowhere" / d.name
    elif how == "wrong_revision":
        extra = ["--texts-revision", "f" * 40]
    elif how == "missing_shard":
        (d / SHARDS[1]).unlink()
    elif how == "zero_bytes":
        (d / SHARDS[1]).write_bytes(b"")
    elif how == "garbage":
        (d / SHARDS[1]).write_bytes(bytes(range(256)) * 16)
    elif how == "truncated":
        data = (d / SHARDS[0]).read_bytes()
        (d / SHARDS[0]).write_bytes(data[: len(data) // 2])
    return d, extra


@pytest.mark.parametrize(("how", "code", "message"), [
    ("missing_folder", 1, "no such folder"),
    ("wrong_revision", 2, "differs from the revision the snapshot folder is named by"),
    ("missing_shard", 1, "1 of 2 shards"),
    ("zero_bytes", 1, "not a readable parquet file"),
    ("garbage", 1, "not a readable parquet file"),
    ("truncated", 1, "not a readable parquet file"),
])
def test_a_broken_texts_dataset_stops_the_build_with_a_clear_error(g_inputs, tmp_path, how, code,
                                                                   message) -> None:
    texts, extra = _broken_texts(tmp_path, how)
    p = _cli(g_inputs, tmp_path / "out", "--texts", str(texts), *extra)
    assert p.returncode == code and message in p.stderr and "Traceback" not in p.stderr
    assert not any((tmp_path / "out").glob("*/manifest.json"))          # no pack, not even a partial one


def test_an_empty_shard_empty_texts_and_duplicate_ids_are_counted_not_fatal(g_inputs, tmp_path) -> None:
    d = write_texts(tmp_path / "t")
    schema = {"id": pl.Utf8, "doc_number": pl.Utf8, "vn_text": pl.Utf8}
    pl.DataFrame([], schema=schema).write_parquet(d / SHARDS[1])            # a shard without rows
    rows = pl.read_parquet(d / SHARDS[0]).to_dicts()
    for r in rows:
        if r["id"] == "500":
            r["vn_text"] = "  \n\t "                                         # blank
        if r["id"] == "T18-1":
            r["vn_text"] = None                                              # null
    dup = next(r for r in rows if r["id"] == "T18-10")
    rows.append({**dup, "vn_text": dup["vn_text"] + "\n(bản trùng)"})        # the same id twice in one shard
    pl.DataFrame(rows, schema=schema).write_parquet(d / SHARDS[0])
    pack = _build(g_inputs, tmp_path / "out", texts_dir=d, parse=fake_parse)
    st = read_manifest(pack)["stats"]["articles"]
    texts = st["texts"]
    # The one scan of every shard counts the rows and the empty texts; rows_read counts the rows read for parsing
    # (the 16 texts and the duplicate; the empty ones are known from the scan and not read again).
    assert {k: texts[k] for k in ("shards", "rows_read", "duplicate_ids", "empty_texts")} == {
        "shards": 2, "rows_read": 17, "duplicate_ids": 1, "empty_texts": 3}
    assert texts["crosswalk"]["rows_scanned"] == 21 and texts["routes"]["by_id"] == 16
    parses = {(a, f): s for a, f, s, _, _ in read_table(pack, "amendment_parses").iter_rows()}
    assert parses[("500", "400")] == "no_text" and parses[("T18-1", "T16-1")] == "no_text"
    t10 = read_table(pack, "article_events").filter(pl.col("acting_doc_id") == "T18-10")
    assert t10["article_no"].to_list() == ["2"]                              # the first row of the id won


# --------------------------------------------------------------------------------- overlay and upstream
def test_an_overlay_keeps_the_article_verdicts_of_its_base(art, tmp_path) -> None:
    ov = build_overlay(art, _write(ROWS, tmp_path / "own.csv"), metadata_as_of="2026-12-01",
                       out_dir=tmp_path / "ov", count_on=ON)
    base = ValidityIndex.load(art)
    over = ValidityIndex.load(ov.path)
    assert over.profile.endswith("+metadata") and base.article_level and over.article_level
    for doc_id, article, clause, point in (("400", "1", "3", "b"), ("400", "1", "2", None), ("400", "1a", None, None),
                                           ("400", "7", None, None)):
        a = base.article_state(doc_id, article, clause=clause, point=point, on=ON)
        b = over.article_state(doc_id, article, clause=clause, point=point, on=ON)
        assert (a.state, a.complete, [c.change_id for c in a.changes]) == (
            b.state, b.complete, [c.change_id for c in b.changes]), (doc_id, article, clause, point)
    assert base.article_state("400", "1", clause="3", point="b", on=ON).state == "repealed"


def test_upstream_compares_texts_revisions_without_case_and_by_a_prefix() -> None:
    full = "705ade585384108ded5fc30f40a06fe110bdff22"

    def hf(dataset: str, revision: str = "main") -> dict[str, Any]:
        return {"sha": full, "last_modified": None}

    for recorded in (full.upper(), full[:7], full):
        m = {"name": "p", "sources": [{"name": "texts", "dataset": U.TEXTS_DATASET, "revision": recorded}]}
        assert not U.check(m, git=lambda url: {}, hf=hf)["rebuild_due"], recorded
    for recorded in ("unknown", None, "", "705ade6"):
        m = {"name": "p", "sources": [{"name": "texts", "dataset": U.TEXTS_DATASET, "revision": recorded}]}
        assert U.check(m, git=lambda url: {}, hf=hf)["rebuild_due"], recorded


def test_a_bad_texts_revision_is_refused_before_anything_is_read(tmp_path) -> None:
    plain = write_texts(tmp_path, folder="texts")
    for bad in ("../x", "a b", "x" * 65, "-x"):
        with pytest.raises(PackError, match="letters, digits"):
            AE.texts_revision(plain, bad)
