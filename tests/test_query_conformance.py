"""The views and the query store on a real pack (docs/design.md §12.2, §12.3): every validity segment agrees with
state() on every boundary, the day before it and random dates; validity_on(d) and current_successors_on(d) agree with
the index on fixed dates; every example runs; and the KG's doc ids join the pack. Needs VN_LEGAL_VALIDITY_QUERY_PACKS
(pack dirs separated by os.pathsep), skipped without; VN_LEGAL_VALIDITY_QUERY_KG (a ViLeOn KG Parquet dir) is optional.

    VN_LEGAL_VALIDITY_QUERY_PACKS=<pack dir> VN_LEGAL_VALIDITY_QUERY_KG=<kg dir> \
        uv run pytest tests/test_query_conformance.py -m conformance -q -s
"""

from __future__ import annotations

import datetime as dt
import os
import random
import time
from collections import defaultdict
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from vn_legal_validity.dates import add_days
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import read_manifest
from vn_legal_validity.views import build_views

pytestmark = pytest.mark.conformance
PACKS = [p for p in os.environ.get("VN_LEGAL_VALIDITY_QUERY_PACKS", "").split(os.pathsep) if p]
FIRST, LAST = dt.date(1945, 1, 1), dt.date(2035, 12, 31)
RANDOM_DATES = 3
KG = os.environ.get("VN_LEGAL_VALIDITY_QUERY_KG") or None
FIXED = ("1990-01-01", "2015-06-30", "2020-01-01", "2023-07-01", "2025-01-01", "2025-07-01", "2026-11-08", "2026-12-09")


def _cases() -> list:
    out = []
    for p in PACKS:
        profiles = ["vileon", *(x for x in read_manifest(Path(p)).get("profiles", []) if x == "vileon+vbpl")]
        out += [pytest.param(p, prof, id=f"{Path(p).name}-{prof}") for prof in profiles]
    return out or [pytest.param(None, None, id="no-packs")]


@pytest.mark.parametrize(("pack", "profile"), _cases())
def test_segments_agree_with_state_on_every_document(pack, profile) -> None:
    if pack is None:
        pytest.skip("VN_LEGAL_VALIDITY_QUERY_PACKS not set")
    idx = ValidityIndex.load(pack, profile=profile)
    t0 = time.perf_counter()
    views = build_views(idx)
    seconds = time.perf_counter() - t0
    by_doc = {k[0]: g.sort("valid_from").rows() for k, g in
              views["validity_segments"].select("doc_id", "valid_from", "valid_to", "state", "partial")
              .group_by("doc_id", maintain_order=True)}
    assert set(by_doc) == set(idx.docs)
    probes, failures = 0, []
    for doc_id, segs in by_doc.items():
        rnd = random.Random(doc_id)
        inner = [s[1].isoformat() for s in segs[1:]]
        rand = [FIRST + dt.timedelta(days=rnd.randint(0, (LAST - FIRST).days)) for _ in range(RANDOM_DATES)]
        for p in sorted({*inner, *(add_days(b, -1) for b in inner), *(r.isoformat() for r in rand)}):
            day = dt.date.fromisoformat(p)
            seg = next(s for s in segs if s[1] <= day < s[2])
            v = idx.state(doc_id, p)
            probes += 1
            if (seg[3], seg[4]) != (v.state, v.partial):
                failures.append((doc_id, p, seg, v.state, v.partial))
    print(f"\n{pack and Path(pack).name} {profile}: build_views {seconds:.1f} s, {probes} probes, {len(failures)} failures")
    assert failures[:5] == []


@pytest.fixture(scope="module")
def stores(tmp_path_factory) -> Iterator[Callable[[str, str], tuple[ValidityIndex, Any]]]:
    """One KGStore per (pack, profile), with the KG when VN_LEGAL_VALIDITY_QUERY_KG is set, in a temporary cache."""
    pytest.importorskip("duckdb")
    from vn_legal_validity.adapters.query import KGStore

    opened: dict[tuple[str, str], tuple[ValidityIndex, KGStore]] = {}

    def get(pack: str, profile: str) -> tuple[ValidityIndex, KGStore]:
        if (pack, profile) not in opened:
            idx = ValidityIndex.load(pack, profile=profile)
            t0 = time.perf_counter()
            store = KGStore.open(idx, kg_dir=Path(KG) if KG else None, cache_dir=tmp_path_factory.mktemp("views"))
            print(f"\n{Path(pack).name} {profile}: KGStore.open {time.perf_counter() - t0:.1f} s, views.duckdb "
                  f"{store.path.stat().st_size / 1e6:.1f} MB, views: {', '.join(store.views)}")
            opened[pack, profile] = idx, store
        return opened[pack, profile]

    yield get
    for _, store in opened.values():
        store.close()


def _rows(store: Any, sql: str) -> list[tuple]:
    """Every row, on the store's own connection: the macros' SQL without query()'s row cap."""
    cur = store._con.cursor()
    try:
        return cur.execute(sql).fetchall()
    finally:
        cur.close()


@pytest.mark.parametrize(("pack", "profile"), _cases())
def test_validity_on_matches_state_on_fixed_dates(pack, profile, stores) -> None:
    if pack is None:
        pytest.skip("VN_LEGAL_VALIDITY_QUERY_PACKS not set")
    idx, store = stores(pack, profile)
    t0, failures = time.perf_counter(), []
    for day in FIXED:
        rows = _rows(store, f"SELECT doc_id, state, partial, in_force FROM validity_on(DATE '{day}')")
        assert sorted(r[0] for r in rows) == sorted(idx.docs), day          # one row per document
        for doc_id, state, partial, in_force in rows:
            v = idx.state(doc_id, day)
            if (state, partial, in_force) != (v.state, v.partial, v.in_force):
                failures.append((doc_id, day, (state, partial, in_force), (v.state, v.partial, v.in_force)))
    print(f"\n{Path(pack).name} {profile}: validity_on, {len(FIXED)} dates x {len(idx.docs)} documents, "
          f"{time.perf_counter() - t0:.1f} s, {len(failures)} failures")
    assert failures[:5] == []


@pytest.mark.parametrize(("pack", "profile"), _cases())
def test_current_successors_on_matches_on_fixed_dates(pack, profile, stores) -> None:
    if pack is None:
        pytest.skip("VN_LEGAL_VALIDITY_QUERY_PACKS not set")
    idx, store = stores(pack, profile)
    t0, failures, pairs = time.perf_counter(), [], 0
    for day in FIXED:
        got: dict[str, set[str]] = defaultdict(set)
        for doc_id, successor in _rows(store, f"SELECT doc_id, successor_doc_id FROM current_successors_on(DATE '{day}')"):
            got[doc_id].add(successor)
            pairs += 1
        want = {d: set(s) for d in idx.docs if (s := idx.current_successors(d, day))}
        failures += [(d, day, sorted(got.get(d, ())), sorted(want.get(d, ()))) for d in sorted({*got, *want})
                     if got.get(d, set()) != want.get(d, set())]
    print(f"\n{Path(pack).name} {profile}: current_successors_on, {len(FIXED)} dates, {pairs} pairs, "
          f"{time.perf_counter() - t0:.1f} s, {len(failures)} failures")
    assert failures[:5] == []


@pytest.mark.parametrize(("pack", "profile"), _cases())
def test_every_example_runs_on_the_real_pack(pack, profile, stores) -> None:
    if pack is None:
        pytest.skip("VN_LEGAL_VALIDITY_QUERY_PACKS not set")
    from vn_legal_validity.adapters.query import EXAMPLES, MAX_ROWS, QueryRefused

    _, store = stores(pack, profile)
    guide = store.describe().split("\n")
    refused, skipped = [], []
    for question, sql in EXAMPLES:
        if f"- {question}" not in guide:                 # describe() shows an example only where its views are
            skipped.append(question)
            continue
        try:
            r = store.query(sql, "2025-01-01", max_rows=MAX_ROWS)
        except QueryRefused as e:
            refused.append((question, e.rule, str(e)))
            continue
        print(f"\n  {'10,000+' if r.total is None else r.total} rows, {r.elapsed_ms} ms: {question}", end="")
    print(f"\n{Path(pack).name} {profile}: {len(EXAMPLES) - len(skipped)} of {len(EXAMPLES)} examples run; "
          f"not shown (views not mounted): {skipped}")
    assert refused == []


@pytest.mark.parametrize(("pack", "profile"), [c for c in _cases() if c.values[1] in (None, "vileon+vbpl")])
def test_kg_doc_ids_join_the_pack(pack, profile, stores) -> None:
    if pack is None or not KG:
        pytest.skip("VN_LEGAL_VALIDITY_QUERY_PACKS or VN_LEGAL_VALIDITY_QUERY_KG not set")
    idx, store = stores(pack, profile)
    ids = [r[0] for r in _rows(store, "SELECT doc_id FROM kg_documents")]
    misses = sorted(i for i in ids if i not in idx.docs)
    print(f"\n{Path(pack).name} {profile}: {len(ids) - len(misses):,} of {len(ids):,} kg_documents ids are in docs; "
          f"{len(misses)} misses: {misses[:100]}")
    assert ids and len(misses) <= 0.01 * len(ids)
