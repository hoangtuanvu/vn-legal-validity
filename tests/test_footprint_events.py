"""The article level's memory layout (index._Events): the same rows as the polars frame it replaced, nothing of polars
kept after the load. Every document, number and change here is invented."""

from __future__ import annotations

import re
from array import array

import polars as pl
import pytest

from tests.synth_articles import amendment_parses, world_tables
from vn_legal_validity import index as I
from vn_legal_validity.index import ValidityIndex, _Events, _typecode
from vn_legal_validity.pack import read_manifest

EVENT_SCHEMA = {c: pl.Utf8 for c in ("change_id", "acting_doc_id", "affected_doc_id", "article_no", "clause", "point",
                                     "op", "effective_date", "acting_article_no", "method")}


def _first_layout(idx: ValidityIndex, ev: pl.DataFrame) -> tuple[dict[str, list[tuple]], dict[str, int]]:
    """v0.4's first layout, as a reference: one categorical polars frame sorted by the amended document; each held
    document's rows (as ``DataFrame.rows`` gave them) and the counts the loader reports."""
    def counts(col: str) -> list[tuple]:
        return ev.group_by(col).len().rows()

    maps = {c: {v: I._unit_value(v) for v, _ in counts(c)} for c in ("article_no", "clause", "point", "acting_article_no")}
    op_counts = counts("op")
    maps["op"] = {v: (o if (o := str(v).strip().lower()) in I.ARTICLE_OPS else "amended") for v, _ in op_counts}
    date_counts = counts("effective_date")
    maps["effective_date"] = {v: (d if re.match(I._ISO_DAY, d := str(v).strip()) else None)
                              for v, _ in date_counts if v is not None}

    def mapped(col: str) -> pl.Expr:
        return (pl.col(col).replace_strict(maps[col], default=None, return_dtype=pl.Utf8)
                .cast(pl.Categorical).alias(col))

    # the optional flags (D1's attached; narrowed and evidence_only), as the frame layout read them:
    # true-like spellings are true, missing or null is false; uncertain_from (D11): a date or none
    def flag(col: str) -> pl.Expr:
        return (pl.col(col).cast(pl.Utf8).str.strip_chars().str.to_lowercase().is_in(["true", "1", "t", "yes"])
                .fill_null(False) if col in ev.columns else pl.lit(False)).alias(col)

    attached = flag("attached")
    df = (ev.lazy().select(pl.col("change_id").cast(pl.Utf8),
                           *[pl.col(c).cast(pl.Utf8).str.strip_chars().cast(pl.Categorical).alias(c)
                             for c in ("acting_doc_id", "affected_doc_id")],
                           *[mapped(c) for c in ("article_no", "clause", "point", "op", "effective_date",
                                                 "acting_article_no")],
                           attached, flag("narrowed"), flag("evidence_only"),
                           pl.lit(None, pl.Utf8).alias("uncertain_from"))
          .filter(pl.col("article_no").is_not_null() & pl.col("acting_doc_id").is_not_null()
                  & pl.col("affected_doc_id").is_not_null())
          .collect())
    if df["change_id"].null_count():
        df = df.with_row_index("_row").with_columns(pl.col("change_id").fill_null(
            pl.col("acting_doc_id").cast(pl.Utf8) + pl.lit(":row") + pl.col("_row").cast(pl.Utf8))).drop("_row")
    rows: dict[str, list[tuple]] = {}
    for row in df.sort("affected_doc_id", maintain_order=True).rows():
        if row[2] in idx.docs and row[2] != "":
            rows.setdefault(row[2], []).append(row)
    stats = {"article_events": sum(map(len, rows.values())), "dropped_rows": ev.height - sum(map(len, rows.values())),
             "bad_dates": sum(n for v, n in date_counts if v is not None and maps["effective_date"][v] is None),
             "unknown_ops": sum(n for v, n in op_counts if v is None or str(v).strip().lower() not in I.ARTICLE_OPS)}
    return rows, stats


def _awkward_events() -> pl.DataFrame:
    """Every shape the loader normalises: ids missing or twice, padded ids, units written out, unknown operations,
    dates not in ISO form, a held document's rows spread through the file, documents the pack does not hold."""
    rows = [
        (None, "C803", "A801", "Điều 6A", "Khoản 2", "a)", "Repealed", " 2025-01-01 ", "Điều 52"),
        ("C803:0001", " C803 ", " A801 ", "6", None, None, "repealed", "2025-01-01", "52"),
        ("C803:0001", "C803", "A801", "8", "1", "ð", " AMENDED ", "2025-01-01", None),     # the same id again
        ("B802:0001", "B802", "vbpl:Q901", "1", None, None, "wording", "01/01/2022", "1"),  # a date not in ISO form
        ("Đ804:0001", "Đ804", "A801", "9", "2a", "đ", "renumbered", None, None),          # an unknown operation
        ("Z998:0001", "Z998", "Z999", "1", None, None, "amended", "2024-01-01", None),     # neither document held
        ("Z998:0002", "Z998", "L811", "", None, None, "amended", "2024-01-01", None),      # no article: dropped
        ("Z998:0003", "Z998", "   ", "3", None, None, "amended", "2024-01-01", None),     # a blank document
        ("Z998:0004", None, "L811", "3", None, None, "amended", "2024-01-01", None),       # no acting document
        ("Z998:0005", "Z998", None, "3", None, None, "amended", "2024-01-01", None),       # no amended document
        (None, "", "L811", "4", None, None, None, None, None),                              # a blank acting id, no op
        ("B802:0002", "B802", "A801", "5", None, None, "amended", "2022-01-01", "1"),
    ]
    # 300 distinct article numbers in a document of its own: codes wider than one byte
    rows += [(f"E805:{i:04d}", "E805", "P812", str(i), None, None, "added", "2023-06-01", "2") for i in range(1, 301)]
    return pl.DataFrame([dict(zip(EVENT_SCHEMA, (*r, "amend-parse-v2"), strict=True)) for r in rows],
                        schema=EVENT_SCHEMA)


@pytest.fixture(scope="module")
def awkward(fused_pack):
    tables = world_tables(fused_pack)
    tables["article_events"] = _awkward_events()
    tables["amendment_parses"] = amendment_parses([("C803", "A801", "parsed"), ("B802", "A801", "partial")])
    return ValidityIndex(fused_pack, read_manifest(fused_pack), tables, "vileon+vbpl"), tables["article_events"]


def test_the_compact_layout_holds_exactly_the_rows_of_the_frame_it_replaced(awkward) -> None:
    idx, ev = awkward
    expected, stats = _first_layout(idx, ev)
    got = {d: list(idx._ae.rows(*span)) for d, span in idx._ae_doc.items()}
    assert got == expected and set(idx._ae_doc) == set(expected)
    assert {k: idx._article_stats[k] for k in stats} == stats
    assert stats == {"article_events": 307, "dropped_rows": 5, "bad_dates": 1, "unknown_ops": 2}
    assert len(idx._ae) == 307                       # rows of documents the pack does not hold are not kept
    a801 = got["A801"]
    assert [r[0] for r in a801] == ["C803:row0", "C803:0001", "C803:0001", "Đ804:0001", "B802:0002"]   # file order
    assert a801[0][3:] == ("6a", "2", "a", "repealed", "2025-01-01", "52", False, False, False, None)   # no flags
    assert a801[3][3:] == ("9", "2a", "đ", "amended", None, None, False, False, False, None)
    assert got["L811"] == [(":row7", "", "L811", "4", None, None, "amended", None, None, False, False, False,
                            None)]                                                 # a blank acting id


@pytest.mark.parametrize("values", [
    [True, None, False],                                   # the builder's boolean, with a null
    [" TRUE ", "1", "no"],                                  # spellings a hand-made file might hold
], ids=["boolean", "text"])
def test_the_attached_column_travels_in_the_compact_layout(fused_pack, values) -> None:
    """D1: the optional ``attached`` column is one more compact column; every row keeps its flag, a null is false."""
    ev = _awkward_events()
    ev = ev.with_columns(pl.Series("attached", [values[i % len(values)] for i in range(ev.height)]))
    tables = world_tables(fused_pack)
    tables["article_events"] = ev
    tables["amendment_parses"] = amendment_parses([("C803", "A801", "parsed"), ("B802", "A801", "partial")])
    idx = ValidityIndex(fused_pack, read_manifest(fused_pack), tables, "vileon+vbpl")
    expected, _ = _first_layout(idx, ev)
    got = {d: list(idx._ae.rows(*span)) for d, span in idx._ae_doc.items()}
    assert got == expected
    flags = [r[-4] for r in got["A801"]]                  # attached, then narrowed, evidence_only, uncertain_from
    assert all(type(f) is bool for f in flags) and any(flags) and not all(flags)


def test_rows_share_the_documents_own_ids_and_the_answers_follow(awkward) -> None:
    idx, _ = awkward
    a801 = list(idx._ae.rows(*idx._ae_doc["A801"]))
    assert all(r[2] is idx.docs["A801"].doc_id for r in a801)        # one object per distinct value
    assert next(k for k in idx._ae_doc if k == "A801") is idx.docs["A801"].doc_id
    av = idx.article_state("A801", "6a", clause="2", point="a", on="2025-06-01")
    assert av.state == "repealed" and [c.change_id for c in av.changes] == ["C803:row0"]
    assert [c.article_no for c in idx.article_changes("P812")] == [str(i) for i in range(1, 301)]


def test_no_polars_object_outlives_the_load(awkward) -> None:
    idx, _ = awkward
    assert isinstance(idx._ae, _Events) and not any(
        isinstance(v, (pl.DataFrame, pl.LazyFrame, pl.Series)) for v in vars(idx).values())
    assert all(isinstance(values, list) and isinstance(codes, array) for values, codes in idx._ae._columns)


def test_an_empty_article_file_loads_as_an_empty_level(fused_pack) -> None:
    tables = world_tables(fused_pack)
    tables["article_events"] = pl.DataFrame(schema=EVENT_SCHEMA)
    tables["amendment_parses"] = amendment_parses([])
    idx = ValidityIndex(fused_pack, read_manifest(fused_pack), tables, "vileon+vbpl")
    assert idx.article_level and len(idx._ae) == 0 and idx._ae_doc == {} and idx.article_changes("A801") == []


def test_the_events_layout_cuts_ids_at_their_offsets() -> None:
    ev = _Events(["", "Đ1:0001", "x" * 300, "z"], [(["a", None], array("B", [0, 1, 1, 0]))])
    assert list(ev.rows(0, 4)) == [("", "a"), ("Đ1:0001", None), ("x" * 300, None), ("z", "a")]
    assert list(ev.rows(2, 3)) == [("x" * 300, None)] and list(ev.rows(1, 1)) == [] and len(ev) == 4
    assert list(_Events([], []).rows(0, 0)) == [] and len(_Events([], [])) == 0


@pytest.mark.parametrize(("top", "code"), [(0, "B"), (255, "B"), (256, "H"), (65_535, "H"), (65_536, "I"),
                                          (2**32 - 1, "I")])
def test_codes_take_the_smallest_array_type(top, code) -> None:
    assert _typecode(top) == code
    array(_typecode(top), [top])                     # holds it
