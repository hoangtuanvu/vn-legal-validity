"""Findings of the document-level audit in the core: the document-level state of acts stored as several documents (index.py's
act fusion, docs/design.md §11.7), measured on a random sample of the 1,363 documents whose state 0.4.0 changes on
the 2026-12 pack (records: the audit's findings file, ids AD-n).

Each finding is a strict xfail until it is fixed; a passing test beside it checks that its world is what the finding
says (one act, the facts as described), so the xfail can only hold for the reason it names. Every document, number,
title and date here is invented; the synthetic fused pack (tests/synth.py) gives the rest of the world (ViLeOn's
snapshot 2026-11-08, vbpl.vn's 2026-08-08).
"""

from __future__ import annotations

from typing import Any

import polars as pl
import pytest

from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import read_manifest, read_tables
from vn_legal_validity.vendor import vnlegal_text as V

ON = "2026-12-09"


# --------------------------------------------------------------------------------------------------- the world
def vdoc(doc_id: str, number: str, typ: str, title: str, issue: str | None, effective: str | None,
         expiry: str | None, validity: str) -> dict[str, Any]:
    """A ViLeOn document the crosswalk paired with no vbpl.vn record."""
    return {"doc_id": doc_id, "source": "vileon", "vileon_id": doc_id, "vbpl_id": None, "number": number,
            "number_key": V.docnum_key(number), "vbpl_key": None, "doc_type": typ, "title": title, "title_core": None,
            "issuer": None, "scope": None, "vileon_issue_date": issue, "vileon_effective_date": effective,
            "vileon_expiry_date": expiry, "vileon_validity": validity, "vileon_status_text_conflict": False}


def record(doc_id: str, number: str, typ: str, title: str, issue: str | None, effective: str | None,
           end: str | None, status: str, issuer: str) -> dict[str, Any]:
    """A vbpl.vn record of its own (``doc_id`` starts with "vbpl:")."""
    local = "UBND" in number or "HĐND" in number
    return {"doc_id": doc_id, "source": "vbpl", "vileon_id": None, "vbpl_id": doc_id.removeprefix("vbpl:"),
            "number": number, "number_key": None, "vbpl_key": V.docnum_key(number), "doc_type": typ, "title": title,
            "title_core": None, "issuer": issuer, "scope": "Địa phương" if local else "Trung ương",
            "vileon_issue_date": None, "vileon_effective_date": None, "vileon_expiry_date": None,
            "vileon_validity": None, "vileon_status_text_conflict": None, "vbpl_issue_date": issue,
            "vbpl_effective_date": effective, "vbpl_end_date": end, "vbpl_status": status}


def world(fused_pack, docs: list[dict[str, Any]], events: list[tuple[str, str, str, str | None, str]] = (),
          profile: str = "vileon+vbpl") -> ValidityIndex:
    """The synthetic fused pack plus ``docs`` and ``events`` ((acting, affected, kind, effective date, source))."""
    base = read_tables(fused_pack)
    t = dict(base)
    schema = base["documents"].schema
    t["documents"] = pl.concat([base["documents"], pl.DataFrame([{c: d.get(c) for c in schema} for d in docs],
                                                                schema=schema)])
    ev = [{"event_id": f"ad-{i}", "source": src, "kind": kind, "acting_doc_id": a, "affected_doc_id": b,
           "effective_date": day, "evidence": None, "relationship": None}
          for i, (a, b, kind, day, src) in enumerate(events)]
    t["events"] = pl.concat([base["events"], pl.DataFrame(ev, schema=base["events"].schema)])
    return ValidityIndex(fused_pack, read_manifest(fused_pack), t, profile)


def flag(idx: ValidityIndex, text: str, on: str = ON) -> str:
    (c,) = idx.check_answer(text, on).citations
    return c.flag


# ------------------------------------------------------------------------------- AD-2: an amending act's twins
# An act whose whole content amends one article of another act (vbpl.vn lists it twice, both records still "Còn
# hiệu lực"; ViLeOn says nothing). The act it amends was abolished in 2006 (vbpl.vn: ended, dated). Real case: a 1999
# decision amending one article of a 1998 decision whose policy a 2006 decision abolished "and the related documents".
AMENDED = record("vbpl:AD2X", "951/1998/QĐ-BMQ", "Quyết định", "Quyết định số 951/1998/QĐ-BMQ ban hành quy định thuế "
                 "suất mẫu theo tỷ lệ chín trăm năm mươi mốt", "1998-12-25", "1999-01-01", "2006-10-01",
                 "Hết hiệu lực toàn bộ", "Bộ Mẫu Q")
AMENDING_TITLE = "Quyết định 952/1999/QĐ-BMQ về việc sửa đổi Điều 3 Quyết định số 951/1998/QĐ-BMQ"
AD2_DOCS = [
    AMENDED,
    vdoc("AD2A", "952/1999/QĐ-BMQ", "Quyết định", AMENDING_TITLE, "1999-07-06", "1999-07-01", None, "unknown"),
    record("vbpl:AD2A1", "952/1999/QĐ-BMQ", "Quyết định", "Quyết định số 952/1999/QĐ-BMQ về việc sửa đổi Điều 3 "
           "Quyết định số 951/1998/QĐ-BMQ", "1999-07-06", "1999-07-01", None, "Còn hiệu lực", "Bộ Mẫu Q"),
    record("vbpl:AD2A2", "952/1999/QĐ/BMQ", "Quyết định", "Quyết định số 952/1999/QĐ/BMQ về việc sửa đổi Điều 3 "
           "Quyết định số 951/1998/QĐ/BMQ", "1999-07-06", "1999-07-01", None, "Còn hiệu lực", "Bộ Mẫu Q"),
]
AD2_EVENTS = [("AD2A", "vbpl:AD2X", "amended", "1999-07-01", "vileon"),
              ("vbpl:AD2A1", "vbpl:AD2X", "amended", "1999-07-01", "vbpl")]
AD2_REF = "Quyết định 952/1999/QĐ-BMQ"


@pytest.fixture(scope="module")
def ad2(fused_pack) -> ValidityIndex:
    return world(fused_pack, AD2_DOCS, AD2_EVENTS)


def test_ad2_world_one_amending_act_whose_target_has_ended(ad2) -> None:
    """The facts AD-2 rests on (all pass today): the amending act is one act of three documents that resolves by its
    number, it has no ending event or status of its own, and the act it amends ended on 2006-10-01."""
    act = ad2._act("AD2A")
    assert act is not None and set(act.members) == {"AD2A", "vbpl:AD2A1", "vbpl:AD2A2"}
    assert ad2.resolve(AD2_REF).method.endswith("act_group")
    assert ad2.doc_state("vbpl:AD2X", ON) == "ended" and ad2.end_date("vbpl:AD2X") == "2006-10-01"
    assert ad2.doc_state("AD2A", "2005-01-01") == "in_force"


def test_ad2_an_amending_act_does_not_read_in_force_after_the_act_it_amends_ends(ad2) -> None:
    assert ad2.doc_state("AD2A", ON) != "in_force"
    assert flag(ad2, f"Theo {AD2_REF}, thuế suất được áp dụng.") != "ok"


# ------------------------------------------------------------------- AD-3: a dateless end beside an in-force copy
# One province's decision listed twice by vbpl.vn: one record "Còn hiệu lực", the other "Hết hiệu lực toàn bộ" with no
# end date. The pack holds the repealing decision's dated event (2020-02-20) on the ended record. Real case: a 2014
# decision repealed in 2020, in force (0.3.2) and unknown (0.4.0) on 2019-01-01.
BODY = "UBND tỉnh Hà Mẫu"
AD3_DOCS = [
    record("vbpl:AD3a", "953/2014/QĐ-UBND", "Quyết định", "Quyết định số 953/2014/QĐ-UBND sửa đổi quy định dạy thêm mẫu",
           "2014-04-01", "2014-04-11", None, "Còn hiệu lực", BODY),
    record("vbpl:AD3b", "953/2014/QĐ-UBND", "Quyết định", "Quyết định số 953/2014/QĐ-UBND sửa đổi quy định dạy thêm mẫu",
           "2014-04-01", "2014-04-10", None, "Hết hiệu lực toàn bộ", BODY),
    record("vbpl:AD3R", "954/2020/QĐ-UBND", "Quyết định", "Quyết định số 954/2020/QĐ-UBND bãi bỏ hai quyết định mẫu",
           "2020-02-10", "2020-02-20", None, "Còn hiệu lực", BODY),
]
AD3_EVENTS = [("vbpl:AD3R", "vbpl:AD3b", "superseded", "2020-02-20", "vbpl")]


@pytest.fixture(scope="module")
def ad3(fused_pack) -> ValidityIndex:
    return world(fused_pack, AD3_DOCS, AD3_EVENTS)


def test_ad3_world_one_act_with_a_dated_ending_event_on_its_dateless_ended_record(ad3) -> None:
    """The facts AD-3 rests on (all pass today): the two records are one act, its end is known after vbpl.vn's
    snapshot, and the pack holds the repeal's date on the ended record."""
    act = ad3._act("vbpl:AD3a")
    assert act is not None and set(act.members) == {"vbpl:AD3a", "vbpl:AD3b"}
    assert ad3.doc_state("vbpl:AD3a", ON) == ad3.doc_state("vbpl:AD3b", ON) == "ended"
    assert [(e.kind, e.effective_date) for e in ad3.changes_in["vbpl:AD3b"]] == [("superseded", "2020-02-20")]


def test_ad3_a_dated_ending_event_dates_a_dateless_ended_record(ad3) -> None:
    assert ad3.doc_state("vbpl:AD3a", "2019-01-01") == "in_force"
    assert ad3.doc_state("vbpl:AD3a", "2021-01-01") == "ended"
