"""C1: the compact in-memory layout gives every answer the per-row layout gave (synthetic data)."""

from __future__ import annotations

import polars as pl

from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import read_manifest, read_tables


def _reference(arts: pl.DataFrame) -> tuple[dict, dict, dict]:
    """The per-row layout of the first core (the reference evaluation semantics): first main article wins per (doc, no)."""
    ids: dict[tuple[str, str], str] = {}
    per_doc: dict[str, list[tuple[str, str]]] = {}
    nos_all: dict[str, set[str]] = {}
    arts = arts.sort(["doc_id", "position"])
    for aid, did, no, seg in zip(arts["article_id"].to_list(), arts["doc_id"].to_list(), arts["article_no"].to_list(),
                                 arts["segment"].to_list(), strict=True):
        nos_all.setdefault(str(did), set()).add(str(no).lower())
        if seg == "main":
            ids.setdefault((str(did), str(no).lower()), aid)
            per_doc.setdefault(str(did), []).append((str(no), aid))
    return ids, per_doc, nos_all


def _with_odd_articles(pack_dir) -> tuple[ValidityIndex, pl.DataFrame]:
    """The fused pack plus articles that break the id pattern, repeat a number, or use an upper-case suffix."""
    tables = read_tables(pack_dir)
    extra = pl.DataFrame([
        {"article_id": "4519::dieu-50-51", "doc_id": "4519", "article_no": "50", "segment": "main", "heading": "x",
         "position": 500},                                                 # id outside the pattern
        {"article_id": "4519::dieu-50", "doc_id": "4519", "article_no": "50", "segment": "main", "heading": "x",
         "position": 501},                                                 # same number later: the first one wins
        {"article_id": "4519::dieu-10A", "doc_id": "4519", "article_no": "10A", "segment": "main", "heading": "x",
         "position": 502},                                                 # upper-case suffix, looked up lower-case
    ]).select(tables["articles"].columns).cast(tables["articles"].schema)
    tables["articles"] = pl.concat([tables["articles"], extra])
    return ValidityIndex(pack_dir, read_manifest(pack_dir), tables, "vileon+vbpl"), tables["articles"]


def test_article_index_matches_the_per_row_layout(fused_pack) -> None:
    idx, arts = _with_odd_articles(fused_pack)
    ids, per_doc, nos_all = _reference(arts)
    assert idx.article_ids == ids and len(idx.article_ids) == len(ids)
    assert idx.doc_articles == per_doc
    for doc, pairs in per_doc.items():
        assert idx.articles_of(doc) == pairs
        for no, _ in pairs:
            assert idx.article_id(doc, no) == ids[(doc, no.lower())]
    assert idx.article_id("4519", "50") == "4519::dieu-50-51"
    assert idx.article_id("4519", "10a") == "4519::dieu-10A"
    assert idx.articles_of("no-such-doc") == [] and idx.article_id("4519", None) is None
    assert idx.article_id("no-such-doc", "1") is None
    for doc, nos in nos_all.items():
        assert all(not idx._article_missing(doc, no) for no in nos)
    assert idx._article_missing("300", "999")                 # listed document, unknown article, no amendment
    assert idx.info()["articles"] == arts.height


def test_low_cardinality_strings_are_shared(idx_f) -> None:
    """One object per distinct value for types, statuses, scopes, issuers and dates (memory)."""
    seen: dict[str, str] = {}
    for d in idx_f.docs.values():
        for value in (d.doc_type, d.validity, d.b_status, d.scope, d.issuer, d.v_issue, d.v_effective, d.v_expiry,
                      d.b_issue, d.b_effective, d.b_end):
            if value is not None:
                assert seen.setdefault(value, value) is value, value
    for e in idx_f.events:
        for value in (e.kind, e.source, e.effective_date):
            if value is not None:
                assert seen.setdefault(value, value) is value, value
        if e.affected_doc_id in idx_f.docs:
            assert e.affected_doc_id is idx_f.docs[e.affected_doc_id].doc_id


def test_tables_are_read_on_access_with_only_the_columns_asked(fused_pack, tmp_path) -> None:
    import shutil

    import pytest

    from vn_legal_validity.pack import LazyTables, PackError

    lazy = LazyTables(fused_pack, {"articles": ["article_id", "doc_id", "no_such_column"]})
    assert set(lazy) == {"documents", "events", "articles"} and len(lazy) == 3
    arts = lazy["articles"]
    assert arts.columns == ["article_id", "doc_id"]          # missing columns are skipped
    assert lazy["articles"] is not arts                       # never cached: each table is freed after use
    with pytest.raises(KeyError):
        lazy["nope"]
    broken = tmp_path / "broken"
    shutil.copytree(fused_pack, broken)
    (broken / "events.parquet").unlink()
    with pytest.raises(PackError):
        LazyTables(broken)


def test_a_built_pack_keeps_no_article_headings(fused_pack) -> None:
    """Headings are text from the documents' bodies: the column stays, always empty, though the inputs have them."""
    arts = pl.read_parquet(fused_pack / "articles.parquet")
    assert "heading" in arts.columns and arts.height > 0 and arts["heading"].null_count() == arts.height


def test_the_index_reads_no_headings_and_evidence_only_when_the_pack_has_it() -> None:
    used = ValidityIndex.columns_used({"evidence_included": False})
    assert "heading" not in used["articles"] and "evidence" not in used["events"]
    assert "evidence" in ValidityIndex.columns_used({"evidence_included": True})["events"]
