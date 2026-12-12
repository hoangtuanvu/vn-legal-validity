"""The publish guard's text checks (distribution._check_publishable, article_events.publish_problems) beyond the
article-level values: D1's optional `attached` flag travels and nothing else new does; the base files keep their
contract's columns; the parquet footers and Arrow schemas carry no metadata text; the manifest's stats.articles holds
codes. Synthetic packs only (tests/synth_texts.py); every string below is invented."""

from __future__ import annotations

import base64
import json
import shutil
from pathlib import Path

import polars as pl
import pytest

from tests.synth_texts import write_group_inputs, write_texts
from tests.test_article_events_pack import _build, _restamp, fake_parse
from vn_legal_validity import article_events as AE
from vn_legal_validity import distribution as D
from vn_legal_validity.pack import OPTIONAL_FILES, read_manifest, read_table, verify

INVENTED = "Điều 9 bị bãi bỏ theo văn bản mẫu số 7/2031/NĐ-CP"      # invented: a sentence where a code belongs


@pytest.fixture(scope="module")
def art(tmp_path_factory) -> Path:
    inputs = write_group_inputs(tmp_path_factory.mktemp("guard-inputs"))
    return _build(inputs, tmp_path_factory.mktemp("guard-art"), texts_dir=write_texts(tmp_path_factory.mktemp("t")),
                  parse=fake_parse)


def _copy(pack: Path, tmp_path: Path) -> Path:
    dest = tmp_path / "copy" / pack.name
    shutil.copytree(pack, dest)
    return dest


def _with_attached(pack: Path, values) -> None:
    ev = read_table(pack, "article_events")
    ev.with_columns(pl.Series("attached", values(ev.height))).write_parquet(pack / "article_events.parquet")
    _restamp(pack)


# ------------------------------------------------------------------------------------- D1's `attached` flag
@pytest.mark.parametrize("values", [
    lambda n: [i % 3 == 0 for i in range(n)],                                  # a Boolean flag
    lambda n: pl.Series([None] * n, dtype=pl.Boolean),                         # nulls read as false
    lambda n: pl.Series([None] * n),                                           # all null, written as Null
])
def test_the_attached_flag_travels(art, tmp_path, values) -> None:
    pack = _copy(art, tmp_path)
    _with_attached(pack, values)
    assert "attached" in pl.read_parquet_schema(pack / "article_events.parquet")
    assert AE.publish_problems(pack, OPTIONAL_FILES) == []
    files = D.write_release(pack, tmp_path / "release")
    D.pull(pack.name, base=(tmp_path / "release").as_uri(), packs_dir=tmp_path / "pulled")
    assert files[0].is_file() and verify(tmp_path / "pulled" / pack.name) == []


@pytest.mark.parametrize(("values", "words"), [
    (lambda n: [INVENTED] * n, "attached is String, expected Boolean"),
    (lambda n: list(range(n)), "attached is Int64, expected Boolean"),
])
def test_an_attached_column_of_another_type_never_travels(art, tmp_path, values, words) -> None:
    pack = _copy(art, tmp_path)
    _with_attached(pack, values)
    assert any(words in p for p in AE.publish_problems(pack, OPTIONAL_FILES))
    with pytest.raises(D.DistributionError, match=words):
        D.write_release(pack, tmp_path / "release")


def test_a_pack_without_the_flag_still_travels(art, tmp_path) -> None:
    # the builder writes the flag (all false here); a pack made before D1 has no such column: missing reads as false
    assert pl.read_parquet_schema(art / "article_events.parquet")["attached"] == pl.Boolean
    pack = _copy(art, tmp_path)
    read_table(pack, "article_events").drop("attached").write_parquet(pack / "article_events.parquet")
    _restamp(pack)
    assert "attached" not in pl.read_parquet_schema(pack / "article_events.parquet")
    assert AE.publish_problems(pack, OPTIONAL_FILES) == []
    D.write_release(pack, tmp_path / "release")


# -------------------------------------------------------------------------------------- the base files
def test_a_column_outside_a_base_files_contract_never_travels(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    docs = read_table(pack, "documents")
    docs.with_columns(pl.lit(INVENTED).alias("vn_text")).write_parquet(pack / "documents.parquet")
    _restamp(pack)
    with pytest.raises(D.DistributionError, match="documents.parquet: column\\(s\\) outside the pack's contract: "
                                                  "vn_text") as e:
        D.write_release(pack, tmp_path / "release")
    assert INVENTED not in str(e.value)


def test_a_manifest_that_leaves_a_base_file_out_never_travels(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    m = read_manifest(pack)
    del m["files"]["articles.parquet"]
    (pack / "manifest.json").write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    assert verify(pack) == []
    with pytest.raises(D.DistributionError, match="does not list articles.parquet"):
        D.write_release(pack, tmp_path / "release")


@pytest.mark.parametrize("table", ["documents", "events", "articles", "amendment_parses"])
def test_footer_metadata_on_any_file_never_travels(art, tmp_path, table) -> None:
    pack = _copy(art, tmp_path)
    read_table(pack, table).write_parquet(pack / f"{table}.parquet", metadata={"ghi_chú": INVENTED})
    _restamp(pack)
    with pytest.raises(D.DistributionError, match=f"{table}.parquet: 1 footer metadata key"):
        D.write_release(pack, tmp_path / "release")


def test_metadata_on_the_schema_or_a_nested_field_is_found() -> None:
    pa = pytest.importorskip("pyarrow")
    schema = pa.schema([pa.field("op", pa.string()),
                        pa.field("s", pa.struct([pa.field("inner", pa.string(), metadata={"deep": INVENTED})]))],
                       metadata={"top": INVENTED})
    encoded = base64.b64encode(schema.serialize().to_pybytes()).decode()
    assert sorted(D.arrow_schema_metadata(encoded)) == [("field inner", "deep"), ("the schema", "top")]
    plain = pa.schema([pa.field("op", pa.string()), pa.field("n", pa.int64())])
    assert D.arrow_schema_metadata(base64.b64encode(plain.serialize().to_pybytes()).decode()) == []


@pytest.mark.parametrize("encoded", ["not base64 at all!", base64.b64encode(b"\xff\xff\xff\xff" + b"\x10\x00\x00\x00"
                                                                            + b"\x00" * 4).decode(),
                                     base64.b64encode(b"\x00" * 3).decode()])
def test_an_unreadable_arrow_schema_is_an_error_never_a_pass(encoded) -> None:
    with pytest.raises(ValueError):
        D.arrow_schema_metadata(encoded)


def test_a_clean_files_footers_and_schemas_hold_nothing(art) -> None:
    for f in read_manifest(art)["files"]:
        assert D.parquet_metadata_problems(art / f, f) == [], f
    assert D.base_file_problems(art) == [] and D.article_stats_problems(read_manifest(art)) == []


# ---------------------------------------------------------------------------------- the manifest's stats
@pytest.mark.parametrize(("example", "ok"), [
    ("vbpl:0000aaaa-1111-2222-3333-444455556666: UnicodeDecodeError", True),     # the builder's form, a vbpl.vn id
    ("500: ValueError", True),
    (f"500: {INVENTED}", False),
    ("500:ValueError but with words", False),
])
def test_parse_error_examples_hold_an_id_and_a_class_only(art, tmp_path, example, ok) -> None:
    m = read_manifest(art)
    m["stats"]["articles"]["parse_error_examples"] = [example]
    assert (D.article_stats_problems(m) == []) is ok
    m["stats"]["articles"]["seconds"] = 3.5                    # numbers, flags and empty values pass
    m["stats"]["articles"]["texts"]["flag"] = True
    m["stats"]["articles"]["texts"]["none"] = None
    assert (D.article_stats_problems(m) == []) is ok


def test_a_message_that_is_not_a_schema_or_points_outside_itself_is_an_error() -> None:
    pa = pytest.importorskip("pyarrow")
    batch = pa.record_batch([pa.array([1, 2])], names=["n"])
    with pytest.raises(ValueError, match="not a schema message"):
        D.arrow_schema_metadata(base64.b64encode(batch.serialize().to_pybytes()).decode())
    raw = bytearray(pa.schema([pa.field("op", pa.string())]).serialize().to_pybytes())
    raw[8:12] = (len(raw) * 4).to_bytes(4, "little")          # the root table's offset points past the end
    with pytest.raises(ValueError, match="out of range"):
        D.arrow_schema_metadata(base64.b64encode(bytes(raw)).decode())


def test_an_unreadable_file_or_footer_is_a_problem_never_a_pass(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    (pack / "articles.parquet").write_bytes(b"not parquet")
    problems = D.base_file_problems(pack)
    assert len(problems) == 1 and problems[0].startswith("articles.parquet: cannot be read (")
    assert D.parquet_metadata_problems(pack / "articles.parquet", "articles.parquet")[0].startswith(
        "articles.parquet: its footer cannot be read (")
    assert D.parquet_metadata_problems(pack / "manifest.json", "manifest.json") == []      # not a parquet file


def test_a_parquet_footer_whose_arrow_schema_cannot_be_read_never_travels(art, monkeypatch) -> None:
    monkeypatch.setattr(pl, "read_parquet_metadata", lambda path: {"ARROW:schema": "bm90IGFuIGFycm93IHNjaGVtYQ=="})
    problems = D.parquet_metadata_problems(art / "amendment_parses.parquet", "amendment_parses.parquet")
    assert problems == ["amendment_parses.parquet: its Arrow schema cannot be read to check it (bad message length)"]


def test_a_manifest_stats_value_of_another_kind_is_named() -> None:
    m = {"stats": {"articles": {"texts": {"routes": {"by_id": 3}}, "odd": {"nested": [1, 2.5, None, True]}}}}
    assert D.article_stats_problems(m) == []
    m["stats"]["articles"]["odd"]["nested"].append({"deeper": object()})
    assert D.article_stats_problems(m) == ["manifest stats.articles: stats.articles.odd.nested.deeper holds a object"]
