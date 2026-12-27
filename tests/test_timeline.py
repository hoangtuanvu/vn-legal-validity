"""ValidityIndex.timeline(): a document's validity as half-open segments [valid_from, valid_to), each read
from state() (docs/design.md §12.2, "Validity as data"). Synthetic data only: the packs of tests/synth.py, the D9
worlds of tests/test_f4_doclevel.py and the adopter's metadata of tests/test_metadata_source.py."""

from __future__ import annotations

import datetime as dt
import itertools
import random
import typing
from collections.abc import Iterable

import pytest

from tests.test_f4_doclevel import (
    A_DOCS,
    A_EVENTS,
    A_LINKS,
    B_DOCS,
    B_EVENTS,
    B_LINKS,
    C_DOCS,
    C_EVENTS,
    world,
)
from tests.test_metadata_source import ROWS, _write
from vn_legal_validity.dates import add_days
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import build_pack
from vn_legal_validity.types import OPEN_END, OPEN_START, Segment, State

FIRST, LAST = dt.date(1945, 1, 1), dt.date(2035, 12, 31)


def _random_dates(doc_id: str, k: int) -> list[str]:
    rnd = random.Random(doc_id)
    return [(FIRST + dt.timedelta(days=rnd.randint(0, (LAST - FIRST).days))).isoformat() for _ in range(k)]


def _disagreements(idx: ValidityIndex, doc_ids: Iterable[str], k: int = 8) -> list[tuple]:
    """(document, date, segment, state()'s state and partial) wherever the segment holding a probe disagrees
    with state(). Probes: every inner boundary, the day before it, ``k`` dates from random.Random(doc_id)."""
    out = []
    for doc_id in doc_ids:
        segs = idx.timeline(doc_id)
        inner = [s.valid_from for s in segs[1:]]
        for p in sorted({*inner, *(add_days(b, -1) for b in inner), *_random_dates(doc_id, k)}):
            seg = next(s for s in segs if s.valid_from <= p < s.valid_to)
            v = idx.state(doc_id, p)
            if (seg.state, seg.partial) != (v.state, v.partial):
                out.append((doc_id, p, seg, v.state, v.partial))
    return out


@pytest.fixture(params=["vileon", "vileon+vbpl"])
def idx(request, idx_v, idx_f) -> ValidityIndex:
    return {"vileon": idx_v, "vileon+vbpl": idx_f}[request.param]


def test_segments_cover_every_date_without_gaps(idx) -> None:
    for doc_id in idx.docs:
        segs = idx.timeline(doc_id)
        assert all(isinstance(s, Segment) for s in segs), doc_id
        assert segs[0].valid_from == OPEN_START and segs[-1].valid_to == OPEN_END, (doc_id, segs)
        assert all(s.valid_from < s.valid_to for s in segs), (doc_id, segs)
        for a, b in itertools.pairwise(segs):
            assert a.valid_to == b.valid_from, (doc_id, a, b)
            assert (a.state, a.partial) != (b.state, b.partial), (doc_id, a, b)


def test_every_segment_agrees_with_state(idx) -> None:
    assert _disagreements(idx, idx.docs) == []


def test_synthetic_packs_cover_every_state(idx_v, idx_f) -> None:
    segs = [s for i in (idx_v, idx_f) for doc_id in i.docs for s in i.timeline(doc_id)]
    assert {s.state for s in segs} == set(typing.get_args(State))
    assert any(s.partial for s in segs)


def test_unknown_document_raises(idx_f) -> None:
    with pytest.raises(KeyError):
        idx_f.timeline("no-such-doc")


# D9 compares a date with dates beyond the document's own facts: a repealing act's effective date (a), the
# end of the act an amending act only amends and that act's own state (b); (c) dates a record's end by an
# event on its act.
@pytest.mark.parametrize("docs, events, links", [(A_DOCS, A_EVENTS, A_LINKS), (B_DOCS, B_EVENTS, B_LINKS),
                                                 (C_DOCS, C_EVENTS, ())], ids=["d9a", "d9b", "d9c"])
def test_the_d9_worlds_agree_with_state(fused_pack, docs, events, links) -> None:
    w = world(fused_pack, docs, events, links)
    assert _disagreements(w, [d["doc_id"] for d in docs], k=64) == []


def test_the_adopters_metadata_agrees_with_state(inputs, tmp_path_factory) -> None:
    kg, vb = inputs
    d = tmp_path_factory.mktemp("meta")
    pack = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0",
                      metadata=_write(ROWS, d / "own.csv"), metadata_as_of="2026-12-01", out_dir=d / "packs",
                      count_on="2026-12-09")
    idx_m = ValidityIndex.load(pack)
    assert idx_m.profile == "vileon+vbpl+metadata"
    assert _disagreements(idx_m, idx_m.docs) == []
