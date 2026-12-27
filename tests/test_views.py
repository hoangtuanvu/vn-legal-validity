"""build_views(): the validity pack as tables (docs/design.md §12.2). Synthetic data only (tests/synth.py,
synth_articles.py)."""

from __future__ import annotations

import datetime as dt
import re
import shutil

import polars as pl
import pytest

from tests.synth_articles import write_article_pack
from tests.test_article_validity import EV_C, OK_C, ch
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import PackError
from vn_legal_validity.types import OPEN_END, OPEN_START
from vn_legal_validity.views import VIEW_COLUMNS, VIEWS_VERSION, build_views


@pytest.fixture(scope="module")
def art_idx(fused_pack, tmp_path_factory) -> ValidityIndex:
    pack = write_article_pack(fused_pack, tmp_path_factory.mktemp("art") / "p", events=[EV_C], parses=[OK_C],
                              changes=[ch("C803", ("6", "2", "a"), "repealed", "2025-01-01", "52")])
    return ValidityIndex.load(pack, profile="vileon+vbpl")


@pytest.fixture(params=["vileon", "vileon+vbpl"])
def idx(request, idx_v, idx_f) -> ValidityIndex:
    return {"vileon": idx_v, "vileon+vbpl": idx_f}[request.param]


def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def test_tables_and_columns_are_exact(idx, art_idx) -> None:
    v = build_views(idx)
    assert set(v) == set(VIEW_COLUMNS) - {"article_events"}
    assert all(df.columns == list(VIEW_COLUMNS[t]) for t, df in v.items())
    va = build_views(art_idx)
    assert set(va) == set(VIEW_COLUMNS) and va["article_events"].columns == list(VIEW_COLUMNS["article_events"])


def test_column_types(art_idx) -> None:
    v = build_views(art_idx)
    for t, c in [("docs", "issued"), ("validity_segments", "valid_from"), ("validity_segments", "valid_to"),
                 ("successions", "effective_date"), ("events", "effective_date"), ("article_events", "effective_date"),
                 ("article_events", "uncertain_from"), ("kg_info", "data_as_of")]:
        assert v[t].schema[c] == pl.Date, (t, c)
    assert v["validity_segments"].schema["partial"] == pl.Boolean and v["successions"].schema["hops"] == pl.Int32
    assert v["kg_info"].schema["built_at"] == pl.Datetime("us", "UTC")


def test_no_raw_validity_columns(art_idx) -> None:
    bad = re.compile("effective|expiry|end|status|validity|in_force")
    allowed = {"effective_date", "uncertain_from"}
    for t, df in build_views(art_idx).items():
        if t != "validity_segments":
            assert [c for c in df.columns if bad.search(c) and c not in allowed] == [], t


def test_segments_equal_timeline_for_every_document(idx) -> None:
    seg = build_views(idx)["validity_segments"]
    for doc_id in idx.docs:
        want = [(_d(s.valid_from), _d(s.valid_to), s.state, s.partial) for s in idx.timeline(doc_id)]
        got = seg.filter(pl.col("doc_id") == doc_id).select("valid_from", "valid_to", "state", "partial").rows()
        assert got == want
        assert got[0][0] == _d(OPEN_START) and got[-1][1] == _d(OPEN_END)


def test_successions_equal_the_walk(idx) -> None:
    suc = build_views(idx)["successions"]
    want = {(d, s, k, h, None if e is None else _d(e)) for d in idx.docs for s, k, h, e in idx._successor_walk(d)}
    got = set(suc.select("doc_id", "successor_doc_id", "kind", "hops", "effective_date").rows())
    assert got == want and len(suc) == sum(len(idx._successor_walk(d)) for d in idx.docs) and want


def test_docs_label_and_issued_match_state(idx) -> None:
    docs = build_views(idx)["docs"]
    assert set(docs["doc_id"]) == set(idx.docs) and docs["doc_id"].is_unique().all()
    for doc_id, issued, label in docs.select("doc_id", "issued", "label").iter_rows():
        v = idx.state(doc_id)
        assert label == v.label and issued == (None if v.issued is None else _d(v.issued))


def test_events_match_index_without_evidence(idx) -> None:
    ev = build_views(idx)["events"]
    want = [(e.event_id, e.kind, e.acting_doc_id, e.affected_doc_id, None if e.effective_date is None else
             _d(e.effective_date), e.source) for e in idx.events]
    assert ev.rows() == want and want and "evidence" not in ev.columns


def test_articles_belong_to_the_profile(idx) -> None:
    arts = build_views(idx)["articles"]
    assert len(arts) and set(arts["doc_id"]) <= set(idx.docs)


def test_article_events_only_with_article_files(idx_f, art_idx) -> None:
    assert "article_events" not in build_views(idx_f)
    ae = build_views(art_idx)["article_events"]
    assert ae.rows() == [("C803:0001", "C803", "A801", "6", "2", "a", "repealed", _d("2025-01-01"), None)]


@pytest.mark.parametrize("column", ["op", "change_id", "article_no"])
def test_article_events_missing_column_raises(art_idx, tmp_path, column) -> None:
    pack = tmp_path / "p"
    shutil.copytree(art_idx.pack_dir, pack)
    f = pack / "article_events.parquet"
    pl.read_parquet(f).drop(column).write_parquet(f)
    moved = ValidityIndex.__new__(ValidityIndex)       # the loaded index, pointed at the damaged copy
    moved.__dict__.update(art_idx.__dict__, pack_dir=pack)
    with pytest.raises(PackError, match=column):
        build_views(moved)


def test_article_events_without_uncertain_from_builds_null(art_idx) -> None:
    ae = build_views(art_idx)["article_events"]
    assert "uncertain_from" not in pl.read_parquet(art_idx.pack_dir / "article_events.parquet").columns
    assert ae["uncertain_from"].null_count() == len(ae) > 0


def test_kg_info_one_row(idx) -> None:
    info = build_views(idx)["kg_info"]
    assert len(info) == 1
    row = info.row(0, named=True)
    assert (row["pack"], row["profile"], row["views_version"]) == (idx.name, idx.profile, VIEWS_VERSION)
    assert row["data_as_of"] == _d(idx.info()["data_as_of"])
    assert abs(dt.datetime.now(dt.UTC) - row["built_at"]) < dt.timedelta(minutes=5)
