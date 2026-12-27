"""The validity pack as tables (v0.5): what `query_kg` mounts in a read-only DuckDB file. Pure polars: the rules are
never restated here, every validity cell is what `ValidityIndex.timeline()`, `_successor_walk()` and `state()` compute."""

from __future__ import annotations

import datetime as dt

import polars as pl

from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import PackError, read_optional_table, read_table

VIEWS_VERSION = 1       # bump when a column, or an input of the rules, changes
VIEW_COLUMNS: dict[str, tuple[str, ...]] = {
    "docs": ("doc_id", "vileon_id", "vbpl_id", "number", "doc_type", "title", "issuer", "scope", "issued", "label"),
    "validity_segments": ("doc_id", "valid_from", "valid_to", "state", "partial"),
    "successions": ("doc_id", "successor_doc_id", "kind", "hops", "effective_date"),
    "events": ("event_id", "kind", "acting_doc_id", "affected_doc_id", "effective_date", "source"),
    "articles": ("article_id", "doc_id", "article_no", "segment", "position"),
    "article_events": ("change_id", "acting_doc_id", "affected_doc_id", "article_no", "clause", "point", "op",
                       "effective_date", "uncertain_from"),
    "kg_info": ("pack", "profile", "data_as_of", "views_version", "built_at"),
}
_DATE = pl.Date
_DATES = {"issued", "valid_from", "valid_to", "effective_date", "uncertain_from"}


def _frame(columns: dict[str, list], types: dict[str, type[pl.DataType]] | None = None) -> pl.DataFrame:
    """Strings for every column except the dates (ISO text, parsed leniently: a malformed day becomes null)."""
    types = types or {}
    df = pl.DataFrame({c: pl.Series(c, v, dtype=types.get(c, pl.Utf8)) for c, v in columns.items()})
    return df.with_columns(*(pl.col(c).str.to_date("%Y-%m-%d", strict=False) for c in df.columns if c in _DATES))


def build_views(index: ValidityIndex) -> dict[str, pl.DataFrame]:
    """Every table of :data:`VIEW_COLUMNS`, except `article_events` when the pack has no article files."""
    ids = index.pack_dir
    pack_docs = read_table(ids, "documents", ["doc_id", "vileon_id", "vbpl_id"])
    other = {r[0]: (r[1], r[2]) for r in pack_docs.iter_rows()}
    docs: dict[str, list] = {c: [] for c in VIEW_COLUMNS["docs"]}
    seg: dict[str, list] = {c: [] for c in VIEW_COLUMNS["validity_segments"]}
    suc: dict[str, list] = {c: [] for c in VIEW_COLUMNS["successions"]}
    for doc_id, d in index.docs.items():
        f = index._facts(d)
        vid, bid = other.get(doc_id, (None, None))
        row = (doc_id, vid, bid, d.number, d.doc_type, d.title, d.issuer, d.scope, index._issue(f), f.label)
        for c, v in zip(VIEW_COLUMNS["docs"], row, strict=True):
            docs[c].append(None if v is None else str(v))
        for s in index.timeline(doc_id):
            for c, v in zip(VIEW_COLUMNS["validity_segments"], (doc_id, s.valid_from, s.valid_to, s.state, s.partial),
                            strict=True):
                seg[c].append(v)
        for succ, kind, hops, eff in index._successor_walk(doc_id):
            for c, v in zip(VIEW_COLUMNS["successions"], (doc_id, succ, kind, hops, eff), strict=True):
                suc[c].append(v)
    ev = {c: [getattr(e, c) for e in index.events] for c in VIEW_COLUMNS["events"]}
    arts = read_table(ids, "articles", list(VIEW_COLUMNS["articles"])).filter(pl.col("doc_id").is_in(list(index.docs)))
    out = {
        "docs": _frame(docs),
        "validity_segments": _frame(seg, {"partial": pl.Boolean}),
        "successions": _frame(suc, {"hops": pl.Int32}),
        "events": _frame(ev),
        "articles": arts.select(VIEW_COLUMNS["articles"]),
    }
    out["articles"] = out["articles"].with_columns(pl.col("position").cast(pl.Int64, strict=False))
    ae = read_optional_table(ids, "article_events", list(VIEW_COLUMNS["article_events"]), manifest=index.manifest)
    if ae is not None:
        missing = [c for c in VIEW_COLUMNS["article_events"] if c not in ae.columns and c != "uncertain_from"]
        if missing:
            raise PackError(f"{ids}: article_events.parquet lacks column(s) {', '.join(missing)}")
        if "uncertain_from" not in ae.columns:      # optional in packs: null, as the index reads it
            ae = ae.with_columns(pl.lit(None, pl.Utf8).alias("uncertain_from"))
        out["article_events"] = ae.select(VIEW_COLUMNS["article_events"]).with_columns(
            *(pl.col(c).cast(pl.Utf8).str.to_date("%Y-%m-%d", strict=False) for c in _DATES & set(ae.columns)))
    as_of = index.info()["data_as_of"]
    out["kg_info"] = pl.DataFrame({
        "pack": [index.name], "profile": [index.profile],
        "data_as_of": pl.Series([as_of], dtype=pl.Utf8).str.to_date("%Y-%m-%d", strict=False),
        "views_version": [VIEWS_VERSION],
        "built_at": pl.Series([dt.datetime.now(dt.UTC)], dtype=pl.Datetime("us", "UTC"))})
    return out
