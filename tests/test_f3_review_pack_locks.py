"""Locks of the pack review: pack-side behaviour checked and found correct, kept so it stays so. A rebuild from the
same inputs writes the same files; the texts never touch the base files; damaged article files fail closed in verify,
the publish guard, diff and gate, each with a message that names the file; the guard never echoes a value; a stray
article file never travels; an overlay that lost the article files is named; the parser survives token soup with
values the builder keeps; the registry download drops its token across origins. Synthetic packs only; every string
below is invented."""

from __future__ import annotations

import hashlib
import json
import random
import shutil
import tarfile
from pathlib import Path

import polars as pl
import pytest

from tests.synth_texts import write_group_inputs, write_texts
from tests.test_article_events_pack import ON, _build, _restamp, fake_parse
from tests.test_f3_review_pack_pack import TOKEN, _two_origins
from vn_legal_validity import amendments as A
from vn_legal_validity import article_events as AE
from vn_legal_validity import distribution as D
from vn_legal_validity.pack import (
    FILES,
    OPTIONAL_FILES,
    PackError,
    article_files_dropped,
    article_summary,
    diff_packs,
    gate_packs,
    read_manifest,
    read_table,
    verify,
)

INVENTED = "Điều 9 bị bãi bỏ theo văn bản mẫu số 7/2031/NĐ-CP"      # invented: a sentence where a code belongs


@pytest.fixture(scope="module")
def inputs(tmp_path_factory) -> tuple[tuple[Path, Path], Path]:
    return write_group_inputs(tmp_path_factory.mktemp("rpl-inputs")), write_texts(tmp_path_factory.mktemp("rpl-t"))


@pytest.fixture(scope="module")
def art(inputs, tmp_path_factory) -> Path:
    group, texts = inputs
    return _build(group, tmp_path_factory.mktemp("rpl-art"), texts_dir=texts, parse=fake_parse)


def _copy(pack: Path, tmp_path: Path) -> Path:
    dest = tmp_path / "copy" / pack.name
    shutil.copytree(pack, dest)
    return dest


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _check(g: dict, name: str) -> dict:
    return next(c for c in g["checks"] if c["check"] == name)


# ------------------------------------------------------------------------------------------------ determinism
def test_a_rebuild_from_the_same_inputs_writes_the_same_files(inputs, art, tmp_path) -> None:
    """Every parquet file byte for byte, and the manifest apart from its run-dependent value (built_at; the article
    step's stats.articles.seconds was one until RP-6 was fixed)."""
    group, texts = inputs
    again = _build(group, tmp_path / "again", texts_dir=texts, parse=fake_parse)
    assert again.name == art.name
    for f in (*FILES, *OPTIONAL_FILES):
        assert _sha(again / f) == _sha(art / f), f
    a, b = read_manifest(art), read_manifest(again)
    for m in (a, b):
        m.pop("built_at")
        m["stats"]["articles"].pop("seconds", None)
    assert a == b


def test_the_texts_never_touch_the_base_files(inputs, art, tmp_path) -> None:
    group, _ = inputs
    plain = _build(group, tmp_path / "plain")
    assert not any((plain / f).exists() for f in OPTIONAL_FILES)
    for f in FILES:
        assert _sha(plain / f) == _sha(art / f), f


# ------------------------------------------------------------------------------- damaged copies fail closed
@pytest.mark.parametrize("name", OPTIONAL_FILES)
def test_a_listed_article_file_that_is_missing_fails_closed_everywhere(art, tmp_path, name) -> None:
    pack = _copy(art, tmp_path)
    (pack / name).unlink()
    assert verify(pack) == [f"{name}: missing"]
    with pytest.raises(D.DistributionError, match=f"{name}: missing"):
        D.write_release(pack, tmp_path / "release")
    with pytest.raises(PackError, match=name):
        diff_packs(art, pack, on=ON)
    g = gate_packs(art, pack, on=ON)
    assert not g["passed"] and not _check(g, "checksums")["passed"]


def test_an_article_file_that_differs_from_its_manifest_fails_closed(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    f = pack / "article_events.parquet"
    f.write_bytes(f.read_bytes()[: f.stat().st_size // 2])         # truncated; the manifest is not restamped
    assert verify(pack) == ["article_events.parquet: checksum differs from the manifest"]
    with pytest.raises(D.DistributionError, match="checksum differs"):
        D.write_release(pack, tmp_path / "release")
    with pytest.raises(PackError, match="article_events.parquet"):
        diff_packs(art, pack, on=ON)                                 # it cannot be read
    g = gate_packs(art, pack, on=ON)
    assert not g["passed"] and not _check(g, "checksums")["passed"]


def test_a_manifest_that_lists_one_article_file_fails_closed(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    (pack / "amendment_parses.parquet").unlink()
    m = read_manifest(pack)
    del m["files"]["amendment_parses.parquet"]
    (pack / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    assert verify(pack) == []
    with pytest.raises(D.DistributionError, match="without the other article-level file"):
        D.write_release(pack, tmp_path / "release")
    with pytest.raises(PackError, match="come together"):
        diff_packs(art, pack, on=ON)
    g = gate_packs(art, pack, on=ON)
    assert not g["passed"] and not _check(g, "article level")["passed"]


def test_an_overlay_that_lost_the_article_files_is_named_and_stray_files_never_travel(art, tmp_path) -> None:
    """What a 0.3.2 overlay of a Layer-2 pack leaves (the texts source and stats, no article file listed), here with
    the two files still in the folder: never read, never archived, and the gate names the loss."""
    pack = _copy(art, tmp_path)
    m = read_manifest(pack)
    for f in OPTIONAL_FILES:
        del m["files"][f]
    (pack / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    m = read_manifest(pack)
    assert verify(pack) == [] and article_files_dropped(m) and article_summary(pack, m) is None
    archive = D.write_release(pack, tmp_path / "release")[0]
    with tarfile.open(archive) as tar:
        assert sorted(n.rsplit("/", 1)[-1] for n in tar.getnames()) == sorted(["manifest.json", *FILES])
    kept = _check(gate_packs(art, pack, on=ON), "article level")
    assert not kept["passed"] and "rebuild the overlay with this version" in kept["detail"]


STRING_COLUMNS = [("article_events", c) for c in AE.EVENT_COLUMNS] + [
    ("amendment_parses", c) for c in ("acting_doc_id", "affected_doc_id", "status", "method")]


@pytest.mark.parametrize(("table", "column"), STRING_COLUMNS)
def test_a_sentence_in_any_article_column_never_travels_and_is_never_echoed(art, tmp_path, table, column) -> None:
    pack = _copy(art, tmp_path)
    df = read_table(pack, table)
    df.with_columns(pl.when(pl.int_range(pl.len()) == 0).then(pl.lit(INVENTED)).otherwise(pl.col(column))
                    .alias(column)).write_parquet(pack / f"{table}.parquet")
    _restamp(pack)
    problems = AE.publish_problems(pack, OPTIONAL_FILES)
    assert problems and all(INVENTED not in p for p in problems)
    assert any(column in p for p in problems)
    with pytest.raises(D.DistributionError) as e:
        D.write_release(pack, tmp_path / "release")
    assert INVENTED not in str(e.value)


# ------------------------------------------------------------------------------------------------- the parser
_SOUP = ("Điều", "ĐIỀU", "điều", "khoản", "Khoản", "điểm", "các", "và", "hoặc", ",", ";", ":", ".", "(", ")", "“",
         "”", '"', "«", "»", "1", "2", "4a", "10", "a", "b", "đ", "a1", "IV", "thứ", "Chương", "Mục", "Phụ lục",
         "Mẫu", "Sửa đổi", "bổ sung", "Bãi bỏ", "Thay thế", "cụm từ", "bằng", "như sau", "tại", "của", "Nghị định",
         "Thông tư", "Luật", "Quyết định", "số", "7/2031/NĐ-CP", "5/2030/TT-BYY", "ngày", "tháng", "năm", "01/7/2031",
         "từ", "đến", "hết hiệu lực", "được sửa đổi", "Quy chế", "ban hành kèm theo", "này", "toàn bộ", "trừ", "\n",
         "\n", "1.", "2.", "a)", "-", "Đánh số lại", "thành", "Ð", " ", "​", "kể từ ngày", "có hiệu lực",
         "Hủy", "Điều 1.", "Điều 2.", "Chương I", "tên", "đoạn", "Nơi nhận:", "Căn cứ", "Điều 1 1 .", "Điều 5.a",
         "Điều 4A", "Số:", "Điều 9999", "khoản 0", "điểm z", "từ Điều 1 đến Điều 300", "từ điểm a đến điểm y")


def test_token_soup_never_crashes_the_parser_and_every_change_is_one_the_builder_keeps() -> None:
    rng = random.Random(20311211)
    for _ in range(400):
        text = " ".join(rng.choice(_SOUP) for _ in range(rng.randint(1, 150)))
        result = A.parse_document(text)
        assert result.method == A.METHOD
        for tp in result.targets:
            assert all(AE._normalized(c) is not None for c in tp.changes), text
            assert set(tp.unparsed) <= set(A.REASONS), text


# ------------------------------------------------------------------------------------------------- downloads
def test_the_registry_download_drops_its_token_across_origins(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(D.PACK_TOKEN_ENV, TOKEN)
    with _two_origins() as (base, received):
        D._download(f"{base}/pack.tar.gz", tmp_path / "pack.tar.gz", 1_000)
    assert received["/pack.tar.gz"] and "private-token" not in received["/pack.tar.gz"]
