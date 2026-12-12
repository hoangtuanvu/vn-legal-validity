"""The document level of the fused profiles beside the sources' statuses (D9) and the cost of a
cold ``state`` of an act stored as several documents (DOC-4).

- D9 (a): a vbpl.vn "Bãi bỏ" link (pack.LINKS_FILE) that contradicts an in-force state resting only on vbpl.vn's
  records gives ``conflict`` from the repealing act's effective date, naming it; never ``ended``.
- D9 (b): an act whose recorded content only amends one act X reads ``unknown`` after X's dated end, naming X,
  unless a source affirms it in force after that end; never ``ended``.
- D9 (c): an ended vbpl.vn record without a date takes the earliest dated ending event on it (on any record of its
  act): in force before, ended after.
- Profile vileon never reads any of it.

Every document, number, title and date here is invented; the synthetic fused pack (tests/synth.py) gives the rest of
the world (ViLeOn's snapshot 2026-11-08, vbpl.vn's 2026-08-08). The world helpers: tests/test_f3_audit_doc_core.py.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import polars as pl
import pytest

from tests.test_f3_audit_doc_core import record
from tests.test_f3_audit_doc_pack import NUMBER, _inputs
from tests.test_metadata_source import ROWS, _write
from vn_legal_validity import distribution
from vn_legal_validity import index as I
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import (
    FILES,
    LINK_COLUMNS,
    LINKS_FILE,
    build_pack,
    link_problems,
    overlay_pack,
    read_manifest,
    read_tables,
    verify,
)
from vn_legal_validity.types import STALE_FLAGS, Source
from vn_legal_validity.vendor import vnlegal_text as V

ON = "2026-12-09"
LIVE, PART, ENDED, UNKNOWN = "Còn hiệu lực", "Hết hiệu lực một phần", "Hết hiệu lực toàn bộ", "Chưa xác định"
BODY = "Bộ Mẫu Q"


def both(doc_id: str, number: str, typ: str, title: str, issue: str, effective: str, validity: str,
         status: str) -> dict[str, Any]:
    """A ViLeOn document the crosswalk paired with one vbpl.vn record (both sources' facts on one document)."""
    return {**record(f"vbpl:{doc_id}", number, typ, title, issue, effective, None, status, BODY),
            "doc_id": doc_id, "source": "vileon+vbpl", "vileon_id": doc_id, "number_key": V.docnum_key(number),
            "vileon_issue_date": issue, "vileon_effective_date": effective, "vileon_validity": validity,
            "vileon_status_text_conflict": False}


def world(fused_pack: Path, docs: list[dict[str, Any]], events=(), links=(), profile: str = "vileon+vbpl",
          with_links: bool = True) -> ValidityIndex:
    """The synthetic fused pack plus ``docs``, ``events`` ((acting, affected, kind, date, source)) and document
    links ((acting, affected)), held in memory as a pack built with them holds them."""
    base = read_tables(fused_pack)
    t: dict[str, pl.DataFrame] = dict(base)
    schema = base["documents"].schema
    t["documents"] = pl.concat([base["documents"], pl.DataFrame([{c: d.get(c) for c in schema} for d in docs],
                                                                schema=schema)])
    ev = [{"event_id": f"f4-{i}", "source": src, "kind": kind, "acting_doc_id": a, "affected_doc_id": b,
           "effective_date": day, "evidence": None, "relationship": None}
          for i, (a, b, kind, day, src) in enumerate(events)]
    t["events"] = pl.concat([base["events"], pl.DataFrame(ev, schema=base["events"].schema)])
    if with_links:
        t["document_links"] = pl.DataFrame([{"acting_doc_id": a, "affected_doc_id": b, "relationship": "Bãi bỏ"}
                                            for a, b in links], schema={c: pl.Utf8 for c in LINK_COLUMNS})
    return ValidityIndex(fused_pack, read_manifest(fused_pack), t, profile)


def flag(idx: ValidityIndex, text: str, on: str = ON) -> str:
    (c,) = idx.check_answer(text, on).citations
    return c.flag


# ------------------------------------------------------------------------------------------------ D9 (a)
REPEALER = record("vbpl:F4R", "972/2019/TT-BMQ", "Thông tư", "Thông tư số 972/2019/TT-BMQ bãi bỏ một số văn bản "
                  "quy phạm pháp luật mẫu", "2019-11-01", "2020-01-15", None, LIVE, BODY)
A_DOCS = [
    REPEALER,
    # one act, two records still wholly in force, ViLeOn silent: the link contradicts them
    record("vbpl:F4X1a", "971/2001/TT-BMQ", "Thông tư", "Thông tư số 971/2001/TT-BMQ hướng dẫn phí mẫu một",
           "2001-03-01", "2001-04-01", None, LIVE, BODY),
    record("vbpl:F4X1b", "971/2001/TT-BMQ", "Thông tư", "Thông tư số 971/2001/TT-BMQ hướng dẫn phí mẫu một",
           "2001-03-01", "2001-04-01", None, LIVE, BODY),
    # ViLeOn's explicit in-force claim (2026-11-08, after the link) keeps it in force
    both("F4X2", "973/2001/TT-BMQ", "Thông tư", "Thông tư 973/2001/TT-BMQ hướng dẫn phí mẫu hai", "2001-03-02",
         "2001-04-02", "in_force", LIVE),
    # ViLeOn says unknown: the record speaks alone
    both("F4X3", "974/2001/TT-BMQ", "Thông tư", "Thông tư 974/2001/TT-BMQ hướng dẫn phí mẫu ba", "2001-03-03",
         "2001-04-03", "unknown", LIVE),
    # the record already says a part ended, as a partial repeal would
    record("vbpl:F4X4", "975/2001/TT-BMQ", "Thông tư", "Thông tư số 975/2001/TT-BMQ hướng dẫn phí mẫu bốn",
           "2001-03-04", "2001-04-04", None, PART, BODY),
    # the repealing act's own event on the act's other record explains the link (an amendment: a partial repeal)
    record("vbpl:F4X5a", "976/2001/TT-BMQ", "Thông tư", "Thông tư số 976/2001/TT-BMQ hướng dẫn phí mẫu năm",
           "2001-03-05", "2001-04-05", None, LIVE, BODY),
    record("vbpl:F4X5b", "976/2001/TT-BMQ", "Thông tư", "Thông tư số 976/2001/TT-BMQ hướng dẫn phí mẫu năm",
           "2001-03-05", "2001-04-05", None, LIVE, BODY),
    # an event on the link's own pair: a replacement the build turned into a partial change (the record says in force)
    record("vbpl:F4X6", "977/2001/TT-BMQ", "Thông tư", "Thông tư số 977/2001/TT-BMQ hướng dẫn phí mẫu sáu",
           "2001-03-06", "2001-04-06", None, LIVE, BODY),
    # a link from an act whose state on its date the data cannot tell
    record("vbpl:F4R7", "978/2019/TT-BMQ", "Thông tư", "Thông tư số 978/2019/TT-BMQ bãi bỏ văn bản mẫu bảy",
           "2019-11-07", "2020-01-17", None, UNKNOWN, BODY),
    record("vbpl:F4X7", "979/2001/TT-BMQ", "Thông tư", "Thông tư số 979/2001/TT-BMQ hướng dẫn phí mẫu bảy",
           "2001-03-07", "2001-04-07", None, LIVE, BODY),
    # a link recorded the wrong way round: its act is older than the document (REAL-8)
    record("vbpl:F4R8", "980/1999/TT-BMQ", "Thông tư", "Thông tư số 980/1999/TT-BMQ hướng dẫn mẫu tám",
           "1999-01-08", "1999-02-08", None, LIVE, BODY),
    record("vbpl:F4X8", "981/2001/TT-BMQ", "Thông tư", "Thông tư số 981/2001/TT-BMQ hướng dẫn phí mẫu tám",
           "2001-03-08", "2001-04-08", None, LIVE, BODY),
    # a link from an act without an effective date
    record("vbpl:F4R9", "982/2019/TT-BMQ", "Thông tư", "Thông tư số 982/2019/TT-BMQ bãi bỏ văn bản mẫu chín",
           None, None, None, LIVE, BODY),
    record("vbpl:F4X9", "983/2001/TT-BMQ", "Thông tư", "Thông tư số 983/2001/TT-BMQ hướng dẫn phí mẫu chín",
           "2001-03-09", "2001-04-09", None, LIVE, BODY),
    # a link dated before the document was issued names another act of that number (local numbers are reused)
    record("vbpl:F4R11", "986/2025/NQ-HĐND", "Nghị quyết", "Nghị quyết số 986/2025/NQ-HĐND quy định mẫu mười một",
           "2025-08-20", "2025-08-28", None, LIVE, BODY),
    record("vbpl:F4X11", "987/2025/NQ-HĐND", "Nghị quyết", "Nghị quyết số 987/2025/NQ-HĐND chính sách mẫu mười một",
           "2025-10-30", "2025-10-30", None, LIVE, BODY),
    # a link from an act that takes effect after ViLeOn's snapshot: ViLeOn's older in-force claim does not cover it
    record("vbpl:F4R10", "984/2026/TT-BMQ", "Thông tư", "Thông tư số 984/2026/TT-BMQ bãi bỏ văn bản mẫu mười",
           "2026-06-10", "2027-01-01", None, "Chưa có hiệu lực", BODY),
    both("F4X10", "985/2001/TT-BMQ", "Thông tư", "Thông tư 985/2001/TT-BMQ hướng dẫn phí mẫu mười", "2001-03-10",
         "2001-04-10", "in_force", LIVE),
]
A_EVENTS = [("vbpl:F4R", "vbpl:F4X5b", "amended", "2020-01-15", "vbpl"),
            ("vbpl:F4R", "vbpl:F4X6", "amended", "2020-01-15", "vbpl")]
A_LINKS = [("vbpl:F4R", "vbpl:F4X1a"), ("vbpl:F4R", "F4X2"), ("vbpl:F4R", "F4X3"), ("vbpl:F4R", "vbpl:F4X4"),
           ("vbpl:F4R", "vbpl:F4X5a"), ("vbpl:F4R", "vbpl:F4X6"), ("vbpl:F4R7", "vbpl:F4X7"),
           ("vbpl:F4R8", "vbpl:F4X8"), ("vbpl:F4R9", "vbpl:F4X9"), ("vbpl:F4R10", "F4X10"), ("vbpl:F4R11", "vbpl:F4X11")]
NOTE = "bị bãi bỏ (toàn bộ hoặc một phần) bởi Thông tư 972/2019/TT-BMQ từ 2020-01-15"


@pytest.fixture(scope="module")
def la(fused_pack) -> ValidityIndex:
    return world(fused_pack, A_DOCS, A_EVENTS, A_LINKS)


@pytest.fixture(scope="module")
def la_without(fused_pack) -> ValidityIndex:
    return world(fused_pack, A_DOCS, A_EVENTS, with_links=False)


def test_a_link_makes_an_act_its_records_alone_say_in_force_a_conflict_from_the_repealing_acts_date(la) -> None:
    assert set(la._act("vbpl:F4X1a").members) == {"vbpl:F4X1a", "vbpl:F4X1b"}
    for d in ("vbpl:F4X1a", "vbpl:F4X1b"):
        assert la.doc_state(d, "2020-01-14") == "in_force"
        assert la.doc_state(d, "2020-01-15") == la.doc_state(d, ON) == "conflict"
    v = la.state("vbpl:F4X1b", ON)
    assert v.state == "conflict" and v.end is None and not v.successors
    assert NOTE in v.text and v.text.startswith("tình trạng hiệu lực mâu thuẫn giữa các nguồn tại ngày 2026-12-09")
    assert Source("vbpl", "relationship:Bãi bỏ", la.docs["vbpl:F4R"].label, "2026-08-08") in v.sources
    assert la.validity_text("vbpl:F4X1a", ON) == v.text
    report = la.check_answer("Theo Thông tư 971/2001/TT-BMQ, phí được thu.", ON)
    assert [c.flag for c in report.citations] == ["conflict"] and report.ok and not report.stale
    assert "conflict" not in STALE_FLAGS


def test_a_link_never_ends_a_document_and_counts_only_from_its_date(la) -> None:
    assert la.doc_state("F4X3", ON) == "conflict" and NOTE in la.validity_text("F4X3", ON)
    assert la.end_date("F4X3") is None and la.in_force("F4X3", ON) is None
    assert {la.doc_state(d, ON) for d in la.docs if d.startswith("vbpl:F4X") or d.startswith("F4X")} <= {
        "in_force", "conflict"}


@pytest.mark.parametrize("doc_id, why", [
    ("F4X2", "ViLeOn's explicit in-force status, made after the link's date"),
    ("vbpl:F4X4", "a partial status already says a part ended"),
    ("vbpl:F4X5a", "the repealing act's own event on the act explains the link"),
    ("vbpl:F4X7", "the repealing act's state on its date is unknown"),
    ("vbpl:F4X8", "a link recorded the wrong way round"),
    ("vbpl:F4X9", "the repealing act has no effective date"),
    ("vbpl:F4X11", "the link is dated before the document was issued"),
])
def test_a_link_that_does_not_contradict_the_in_force_state_changes_nothing(la, la_without, doc_id, why) -> None:
    assert la.doc_state(doc_id, ON) == la_without.doc_state(doc_id, ON) == "in_force", why
    assert la.state(doc_id, ON) == la_without.state(doc_id, ON), why


def test_an_event_on_the_links_own_pair_is_a_replacement_made_partial_and_explains_nothing(la) -> None:
    assert la.doc_state("vbpl:F4X6", ON) == "conflict"
    assert la.state("vbpl:F4X6", ON).partial is False


def test_vileons_in_force_claim_older_than_the_link_does_not_keep_the_document_in_force(la) -> None:
    assert la.doc_state("F4X10", ON) == "in_force"
    assert la.doc_state("F4X10", "2027-02-01") == "conflict"
    assert "bởi Thông tư 984/2026/TT-BMQ từ 2027-01-01" in la.validity_text("F4X10", "2027-02-01")


def test_profile_vileon_never_reads_the_links(fused_pack) -> None:
    a = world(fused_pack, A_DOCS, A_EVENTS, A_LINKS, profile="vileon")
    b = world(fused_pack, A_DOCS, A_EVENTS, profile="vileon", with_links=False)
    assert a._links_in == {} and "F4X10" in a.docs
    for d in ("F4X2", "F4X3", "F4X10"):
        for on in ("2019-06-01", ON, "2027-02-01"):
            assert a.state(d, on) == b.state(d, on)


# ------------------------------------------------------------------------------------------------ D9 (b)
X = record("vbpl:F4BX", "990/2002/QĐ-BMQ", "Quyết định", "Quyết định số 990/2002/QĐ-BMQ ban hành quy định phí mẫu",
           "2002-05-01", "2002-06-01", "2010-05-01", ENDED, BODY)
Y = record("vbpl:F4BY", "999/2002/QĐ-BMQ", "Quyết định", "Quyết định số 999/2002/QĐ-BMQ ban hành quy định lệ phí mẫu",
           "2002-05-09", "2002-06-09", None, LIVE, BODY)
X_DATELESS = record("vbpl:F4BZ", "998/2002/QĐ-BMQ", "Quyết định", "Quyết định số 998/2002/QĐ-BMQ ban hành quy định "
                    "mẫu khác", "2002-05-08", "2002-06-08", None, ENDED, BODY)


def amending(doc_id: str, number: str, target: str = "990/2002/QĐ-BMQ", end: str | None = None,
             status: str = LIVE, title: str | None = None) -> dict[str, Any]:
    return record(doc_id, number, "Quyết định", title or f"Quyết định số {number} về việc sửa đổi Điều 2 Quyết định "
                  f"số {target}", "2003-01-10", "2003-02-01", end, status, BODY)


B_DOCS = [
    X, Y, X_DATELESS,
    amending("vbpl:F4B1", "991/2003/QĐ-BMQ"),
    both("F4B2", "992/2003/QĐ-BMQ", "Quyết định", "Quyết định 992/2003/QĐ-BMQ sửa đổi Điều 3 Quyết định số "
         "990/2002/QĐ-BMQ", "2003-01-11", "2003-02-02", "in_force", LIVE),
    amending("vbpl:F4B3", "993/2003/QĐ-BMQ"),
    record("vbpl:F4B3A", "994/2012/QĐ-BMQ", "Quyết định", "Quyết định số 994/2012/QĐ-BMQ sửa đổi Quyết định số "
           "993/2003/QĐ-BMQ", "2012-01-05", "2012-02-01", None, LIVE, BODY),
    amending("vbpl:F4B4", "995/2003/QĐ-BMQ"),
    amending("vbpl:F4B5", "996/2003/QĐ-BMQ", title="Quyết định số 996/2003/QĐ-BMQ về phí mẫu năm"),
    amending("vbpl:F4B6", "997/2003/QĐ-BMQ", target="998/2002/QĐ-BMQ"),
    amending("vbpl:F4B7", "1001/2003/QĐ-BMQ"),
    amending("vbpl:F4B8", "1002/2003/QĐ-BMQ", end="2015-01-01", status=ENDED),
    # ViLeOn's presumption is no affirmation
    both("F4B9", "1003/2003/QĐ-BMQ", "Quyết định", "Quyết định 1003/2003/QĐ-BMQ sửa đổi, bổ sung Quyết định số "
         "990/2002/QĐ-BMQ", "2003-01-12", "2003-02-03", "presumed_in_force_amended", LIVE),
]
B_EVENTS = [
    ("vbpl:F4B1", "vbpl:F4BX", "amended", "2003-02-01", "vbpl"),
    ("F4B2", "vbpl:F4BX", "amended", "2003-02-02", "vileon"),
    ("vbpl:F4B3", "vbpl:F4BX", "amended", "2003-02-01", "vbpl"),
    ("vbpl:F4B3A", "vbpl:F4B3", "amended", "2012-02-01", "vbpl"),
    ("vbpl:F4B4", "vbpl:F4BX", "amended", "2003-02-01", "vbpl"),
    ("vbpl:F4B4", "vbpl:F4BY", "amended", "2003-02-01", "vbpl"),
    ("vbpl:F4B5", "vbpl:F4BX", "amended", "2003-02-01", "vbpl"),
    ("vbpl:F4B6", "vbpl:F4BZ", "amended", "2003-02-01", "vbpl"),
    ("vbpl:F4B7", "vbpl:F4BX", "amended", "2003-02-01", "vbpl"),
    ("vbpl:F4B8", "vbpl:F4BX", "amended", "2003-02-01", "vbpl"),
    ("F4B9", "vbpl:F4BX", "amended", "2003-02-03", "vileon"),
]
B_LINKS = [("vbpl:F4B7", "vbpl:F4BY")]
SPENT = "chỉ sửa đổi, bổ sung Quyết định 990/2002/QĐ-BMQ; Quyết định 990/2002/QĐ-BMQ đã hết hiệu lực từ 2010-05-01"


@pytest.fixture(scope="module")
def lb(fused_pack) -> ValidityIndex:
    return world(fused_pack, B_DOCS, B_EVENTS, B_LINKS)


def test_an_act_that_only_amends_an_ended_act_is_unknown_after_its_end_never_ended(lb) -> None:
    assert lb.doc_state("vbpl:F4BX", ON) == "ended" and lb.end_date("vbpl:F4BX") == "2010-05-01"
    assert lb.doc_state("vbpl:F4B1", "2010-04-30") == "in_force"
    assert lb.doc_state("vbpl:F4B1", "2010-05-01") == lb.doc_state("vbpl:F4B1", ON) == "unknown"
    v = lb.state("vbpl:F4B1", ON)
    assert v.end is None and SPENT in v.text and v.text.startswith("chưa xác định được hiệu lực tại ngày 2026-12-09")
    assert flag(lb, "Theo Quyết định 991/2003/QĐ-BMQ, phí được thu.") == "unknown"
    assert lb.doc_state("F4B9", ON) == "unknown"                 # ViLeOn's presumption affirms nothing


@pytest.mark.parametrize("doc_id, why", [
    ("F4B2", "ViLeOn's explicit in-force status, made after X's end"),
    ("vbpl:F4B3", "another act amended it after X's end"),
    ("vbpl:F4B4", "it amends two acts"),
    ("vbpl:F4B5", "its title does not say it amends X"),
    ("vbpl:F4B6", "X ended without a date"),
    ("vbpl:F4B7", "it links another act (a repeal): more than amendments of X"),
])
def test_an_amending_act_with_other_content_or_affirmed_in_force_stays_in_force(lb, doc_id, why) -> None:
    assert lb.doc_state(doc_id, ON) == "in_force", why
    assert "chỉ sửa đổi, bổ sung" not in lb.validity_text(doc_id, ON), why


def test_an_amending_acts_own_later_end_affirms_it_until_then(lb) -> None:
    assert lb.doc_state("vbpl:F4B8", "2012-06-01") == "in_force"
    assert lb.doc_state("vbpl:F4B8", "2016-01-01") == "ended"


def test_a_title_names_the_act_it_amends_whatever_the_d_or_the_case() -> None:
    title = "Quyết định 1004/2003/QĐ-BMQ về việc sửa đổi điểm 1 phần II quyết định số 990/2002/qÐ/bmq"
    t = V.nfc(title).replace("Ð", "Đ").replace("ð", "đ")
    verb = I._AMENDS_WORD.search(t)
    num = I._NUM_IN_TEXT.search(t, verb.end())
    assert num is not None and V.docnum_key(num.group(1)) == V.docnum_key("990/2002/QĐ-BMQ")


# ------------------------------------------------------------------------------------------------ D9 (c)
C_DOCS = [
    record("vbpl:F4C1", "1011/2012/QĐ-UBND", "Quyết định", "Quyết định số 1011/2012/QĐ-UBND quy định mẫu một",
           "2012-03-01", "2012-03-11", None, ENDED, "UBND tỉnh Mẫu"),
    record("vbpl:F4C1R", "1012/2018/QĐ-UBND", "Quyết định", "Quyết định số 1012/2018/QĐ-UBND quy định mẫu một mới",
           "2018-02-20", "2018-03-01", None, LIVE, "UBND tỉnh Mẫu"),
    record("vbpl:F4C2", "1013/2012/QĐ-UBND", "Quyết định", "Quyết định số 1013/2012/QĐ-UBND quy định mẫu hai",
           "2012-03-02", "2012-03-12", None, ENDED, "UBND tỉnh Mẫu"),
    record("vbpl:F4C2R", "1014/2026/QĐ-UBND", "Quyết định", "Quyết định số 1014/2026/QĐ-UBND quy định mẫu hai mới",
           "2026-07-01", "2027-01-01", None, "Chưa có hiệu lực", "UBND tỉnh Mẫu"),
    {**both("F4C3", "1015/2012/QĐ-BMQ", "Quyết định", "Quyết định 1015/2012/QĐ-BMQ quy định mẫu ba", "2012-03-03",
            "2012-03-13", "expired", ENDED), "vileon_expiry_date": "2019-01-01"},
    record("vbpl:F4C3R", "1016/2018/QĐ-BMQ", "Quyết định", "Quyết định số 1016/2018/QĐ-BMQ quy định mẫu ba mới",
           "2018-02-21", "2018-03-02", None, LIVE, BODY),
    record("vbpl:F4C4", "1017/2012/QĐ-UBND", "Quyết định", "Quyết định số 1017/2012/QĐ-UBND quy định mẫu bốn",
           "2012-03-04", "2012-03-14", None, ENDED, "UBND tỉnh Mẫu"),
    record("vbpl:F4C4R", "1018/2010/QĐ-UBND", "Quyết định", "Quyết định số 1018/2010/QĐ-UBND quy định mẫu cũ",
           "2010-02-01", "2010-02-11", None, LIVE, "UBND tỉnh Mẫu"),
]
C_EVENTS = [
    ("vbpl:F4C1R", "vbpl:F4C1", "superseded", "2018-03-01", "vbpl"),
    ("vbpl:F4C2R", "vbpl:F4C2", "superseded", "2027-01-01", "vbpl"),       # after vbpl.vn's snapshot
    ("vbpl:F4C3R", "F4C3", "superseded", "2018-03-02", "vbpl"),           # ViLeOn dates the end: 2019-01-01
    ("vbpl:F4C4R", "vbpl:F4C4", "superseded", "2010-02-11", "vbpl"),       # an older act: recorded the wrong way round
]


@pytest.fixture(scope="module")
def lc(fused_pack) -> ValidityIndex:
    return world(fused_pack, C_DOCS, C_EVENTS)


def test_an_ended_record_without_a_date_ends_on_its_earliest_dated_ending_event(lc) -> None:
    assert lc.doc_state("vbpl:F4C1", "2017-06-01") == "in_force"
    assert lc.doc_state("vbpl:F4C1", "2018-03-01") == lc.doc_state("vbpl:F4C1", ON) == "ended"
    assert lc.end_date("vbpl:F4C1") == "2018-03-01"
    assert "hết hiệu lực từ 2018-03-01" in lc.validity_text("vbpl:F4C1", "2019-01-01")


def test_an_ending_event_after_vbpls_snapshot_or_from_an_older_act_dates_nothing(lc) -> None:
    for d in ("vbpl:F4C2", "vbpl:F4C4"):
        assert lc.end_date(d) is None
        assert lc.doc_state(d, "2017-06-01") == "unknown" and lc.doc_state(d, ON) == "ended"


def test_vileons_dated_end_wins_over_an_event_date(lc, fused_pack) -> None:
    """An event's date never meets ViLeOn's own date of the end (no conflict between them is made from it)."""
    assert lc.end_date("F4C3") == "2019-01-01" and lc.doc_state("F4C3", "2018-06-01") == "in_force"
    assert world(fused_pack, C_DOCS, C_EVENTS, profile="vileon").end_date("F4C3") == "2019-01-01"


def test_a_twin_acts_dateless_end_takes_the_event_on_any_of_its_records(fused_pack) -> None:
    docs = [record("vbpl:F4C5a", "1019/2014/QĐ-UBND", "Quyết định", "Quyết định số 1019/2014/QĐ-UBND quy định mẫu năm",
                   "2014-04-01", "2014-04-11", None, LIVE, "UBND tỉnh Mẫu"),
            record("vbpl:F4C5b", "1019/2014/QĐ-UBND", "Quyết định", "Quyết định số 1019/2014/QĐ-UBND quy định mẫu năm",
                   "2014-04-01", "2014-04-10", None, ENDED, "UBND tỉnh Mẫu"),
            record("vbpl:F4C5R", "1020/2020/QĐ-UBND", "Quyết định", "Quyết định số 1020/2020/QĐ-UBND bãi bỏ mẫu năm",
                   "2020-02-10", "2020-02-20", None, LIVE, "UBND tỉnh Mẫu")]
    idx = world(fused_pack, docs, [("vbpl:F4C5R", "vbpl:F4C5a", "repealed", "2020-02-20", "vbpl")])
    assert {idx.doc_state(d, "2019-01-01") for d in ("vbpl:F4C5a", "vbpl:F4C5b")} == {"in_force"}
    assert {idx.doc_state(d, "2021-01-01") for d in ("vbpl:F4C5a", "vbpl:F4C5b")} == {"ended"}
    assert idx.end_date("vbpl:F4C5b") == "2020-02-20"


@pytest.mark.parametrize("twins", [False, True])
def test_ending_events_that_disagree_on_the_date_leave_a_conflict_between_them(fused_pack, twins) -> None:
    """Precision first: an early event may end a part only (a later one the whole), so the dates between the earliest
    and the latest are a conflict, as dated ends that disagree are (§5.3 row 17); in force before, ended after."""
    body = "UBND tỉnh Mẫu"
    docs = [record("vbpl:F4C6", "1021/2012/QĐ-UBND", "Quyết định", "Quyết định số 1021/2012/QĐ-UBND quy định mẫu sáu",
                   "2012-03-06", "2012-03-16", None, ENDED, body),
            record("vbpl:F4C6R", "1022/2016/QĐ-UBND", "Quyết định", "Quyết định số 1022/2016/QĐ-UBND quy định mẫu sáu "
                   "mới", "2016-05-01", "2016-05-15", None, LIVE, body),
            record("vbpl:F4C6S", "1023/2019/QĐ-UBND", "Quyết định", "Quyết định số 1023/2019/QĐ-UBND công bố danh mục "
                   "mẫu", "2019-08-01", "2019-08-20", None, LIVE, body)]
    if twins:
        docs.append(record("vbpl:F4C6b", "1021/2012/QĐ-UBND", "Quyết định", "Quyết định số 1021/2012/QĐ-UBND quy định "
                           "mẫu sáu", "2012-03-06", "2012-03-16", None, LIVE, body))
    events = [("vbpl:F4C6R", "vbpl:F4C6", "superseded", "2016-05-15", "vbpl"),
              ("vbpl:F4C6S", "vbpl:F4C6b" if twins else "vbpl:F4C6", "superseded", "2019-08-20", "vbpl")]
    idx = world(fused_pack, docs, events)
    assert (idx._act("vbpl:F4C6") is not None) is twins
    assert idx.doc_state("vbpl:F4C6", "2016-05-14") == "in_force"
    assert idx.doc_state("vbpl:F4C6", "2016-05-15") == idx.doc_state("vbpl:F4C6", "2019-08-19") == "conflict"
    assert idx.doc_state("vbpl:F4C6", "2019-08-20") == idx.doc_state("vbpl:F4C6", ON) == "ended"
    assert idx.end_date("vbpl:F4C6") == "2016-05-15"


@pytest.mark.parametrize("amendment, voids", [(("vbpl:F4C8A", "amended", "2020-05-01", "vbpl"), True),   # a year on
                                              (("vbpl:F4C8R", "partially_expired", "2019-03-01", "vileon"), False),
                                              (("vbpl:F4C8A", "amended", "2019-03-01", "vbpl"), False)])  # that day
def test_an_act_amended_after_an_ending_event_had_not_ended_then(fused_pack, amendment, voids) -> None:
    """An act is amended only while it is in force: an ending event dated before another act's amendment of it ended
    a part of it, or names another act, and dates nothing (as before: unknown until vbpl.vn's snapshot). An amendment
    that takes effect the same day changes nothing: acts take effect together, and ViLeOn reads some replacements as
    amendments."""
    docs = [record("vbpl:F4C8", "1027/2015/QĐ-UBND", "Quyết định", "Quyết định số 1027/2015/QĐ-UBND bảng giá mẫu",
                   "2015-01-05", "2015-01-15", None, ENDED, "UBND tỉnh Mẫu"),
            record("vbpl:F4C8R", "1028/2019/QĐ-UBND", "Quyết định", "Quyết định số 1028/2019/QĐ-UBND bảng giá mẫu mới",
                   "2019-02-20", "2019-03-01", None, LIVE, "UBND tỉnh Mẫu"),
            record("vbpl:F4C8A", "1029/2020/QĐ-UBND", "Quyết định", "Quyết định số 1029/2020/QĐ-UBND sửa đổi Quyết định "
                   "số 1027/2015/QĐ-UBND", "2020-04-20", "2020-05-01", None, LIVE, "UBND tỉnh Mẫu")]
    ending = ("vbpl:F4C8R", "vbpl:F4C8", "replaced", "2019-03-01", "vbpl")
    acting, kind, day, src = amendment
    idx = world(fused_pack, docs, [ending, (acting, "vbpl:F4C8", kind, day, src)])
    if voids:
        assert idx.end_date("vbpl:F4C8") is None and idx.doc_state("vbpl:F4C8", "2021-01-01") == "unknown"
    else:
        assert idx.end_date("vbpl:F4C8") == "2019-03-01" and idx.doc_state("vbpl:F4C8", "2021-01-01") == "ended"
    assert world(fused_pack, docs, [ending]).end_date("vbpl:F4C8") == "2019-03-01"     # alone, it dates the end


def test_an_amending_acts_title_that_dates_another_act_of_the_number_amends_not_this_one(fused_pack) -> None:
    """Local numbers are reused: a title naming the number with another issue date names another province's act."""
    x = record("vbpl:F4BL", "1030/2008/QĐ-UBND", "Quyết định", "Quyết định số 1030/2008/QĐ-UBND quy định mẫu tỉnh A",
               "2008-01-04", "2008-01-14", "2009-06-02", ENDED, "UBND tỉnh Mẫu A")

    def act(doc_id: str, day: str) -> dict[str, Any]:
        return record(doc_id, "1031/2008/QĐ-UBND", "Quyết định", f"Quyết định số 1031/2008/QĐ-UBND về việc sửa đổi "
                      f"Quyết định số 1030/2008/QĐ-UBND ngày {day} của UBND tỉnh", "2008-06-02", "2008-06-12", None,
                      LIVE, "UBND tỉnh Mẫu B")
    idx = world(fused_pack, [x, act("vbpl:F4BM", "15/01/2008")],
                [("vbpl:F4BM", "vbpl:F4BL", "amended", "2008-06-12", "vbpl")])
    assert idx.doc_state("vbpl:F4BM", ON) == "in_force"
    idx = world(fused_pack, [x, act("vbpl:F4BM", "04/01/2008")],
                [("vbpl:F4BM", "vbpl:F4BL", "amended", "2008-06-12", "vbpl")])
    assert idx.doc_state("vbpl:F4BM", ON) == "unknown"


def test_vileons_own_events_never_date_a_records_dateless_end(fused_pack) -> None:
    """ViLeOn's events speak through its own end (all of them agreeing); when they disagree (two dates usually mean
    a number collision), none of them dates vbpl.vn's end either."""
    doc = both("F4C7", "1024/2012/QĐ-BMQ", "Quyết định", "Quyết định 1024/2012/QĐ-BMQ quy định mẫu bảy", "2012-03-07",
               "2012-03-17", "unknown", ENDED)
    docs = [doc, record("vbpl:F4C7R", "1025/2015/QĐ-BMQ", "Quyết định", "Quyết định số 1025/2015/QĐ-BMQ quy định "
                        "mẫu bảy mới", "2015-01-01", "2015-02-01", None, LIVE, BODY),
            record("vbpl:F4C7S", "1026/2018/QĐ-BMQ", "Quyết định", "Quyết định số 1026/2018/QĐ-BMQ quy định mẫu khác",
                   "2018-01-01", "2018-02-01", None, LIVE, BODY)]
    idx = world(fused_pack, docs, [("vbpl:F4C7R", "F4C7", "replaced", "2015-02-01", "vileon"),
                                   ("vbpl:F4C7S", "F4C7", "replaced", "2018-02-01", "vileon")])
    assert idx._v_end(idx.docs["F4C7"]) is None and idx.end_date("F4C7") is None
    assert idx.doc_state("F4C7", "2016-01-01") == "unknown"


# ------------------------------------------------------------------------------------------------ DOC-4
def test_a_cold_state_of_an_acts_document_never_compares_titles_again(fused_pack, monkeypatch) -> None:
    """The groups already keep two acts apart by their titles (FIX-BLD-1); building an act's facts compared them
    again, which was most of a cold ``state`` (DOC-4)."""
    idx = world(fused_pack, A_DOCS[:3], [], [])
    monkeypatch.setattr(I, "_two_acts", lambda titles: pytest.fail("titles compared again"))
    assert idx.state("vbpl:F4X1a", ON).state == "in_force" and idx._act("vbpl:F4X1a") is not None


# ------------------------------------------------------------------------------------------------ the pack
@pytest.fixture(scope="module")
def linked(tmp_path_factory) -> Path:
    kg, vb = _inputs(tmp_path_factory.mktemp("f4-inputs"))
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0",
                      out_dir=tmp_path_factory.mktemp("f4-pack"), count_on=ON)


@pytest.fixture(scope="module")
def unlinked(tmp_path_factory) -> Path:
    """The same inputs without the 'Bãi bỏ' row."""
    kg, vb = _inputs(tmp_path_factory.mktemp("f4-inputs-u"))
    rel = pl.read_parquet(vb / "relationships.parquet")
    rel.filter(~((pl.col("doc_id") == "AD1R") & (pl.col("relationship") == "Bãi bỏ"))).write_parquet(
        vb / "relationships.parquet")
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0",
                      out_dir=tmp_path_factory.mktemp("f4-pack-u"), count_on=ON)


def test_the_build_keeps_a_link_nothing_else_accounts_for_in_its_own_file(linked, fused_pack) -> None:
    m = read_manifest(linked)
    assert LINKS_FILE in m["files"] and verify(linked) == []
    links = pl.read_parquet(linked / LINKS_FILE)
    assert links.columns == list(LINK_COLUMNS)
    assert links.rows() == [("vbpl:AD1R", "vbpl:AD1a", "Bãi bỏ")]
    st = m["stats"]["document_links"]
    assert st["kept"] == 1 and st["relationships"] == ["Bãi bỏ"] and st["rows"] == 41
    assert st["with_event"] == 40               # the synthetic repeals ViLeOn also records: no link
    fm = read_manifest(fused_pack)
    assert LINKS_FILE not in fm["files"] and fm["stats"]["document_links"]["kept"] == 0
    idx = ValidityIndex.load(linked, profile="vileon+vbpl")
    assert idx.doc_state("AD1V", "2020-02-01") == "conflict" and idx.doc_state("AD1V", "2020-01-31") == "in_force"
    assert ValidityIndex.load(linked, profile="vileon")._links_in == {}


def test_a_link_leaves_the_files_every_reader_reads_byte_for_byte(linked, unlinked) -> None:
    """What lets the released 0.3.2 read a pack with links as before: the base files do not change, the links sit in
    a file it never opens (it reads FILES only)."""
    for f in FILES:
        assert (linked / f).read_bytes() == (unlinked / f).read_bytes(), f
    assert LINKS_FILE not in read_manifest(unlinked)["files"]
    assert read_manifest(linked)["format_version"] == read_manifest(unlinked)["format_version"] == 1


def test_the_publish_guard_takes_the_links_and_nothing_else(linked, tmp_path) -> None:
    assert distribution.listing_problems(list(read_manifest(linked)["files"])) == []
    assert link_problems(linked) == []
    bad = tmp_path / "bad"
    shutil.copytree(linked, bad)
    pl.DataFrame({"acting_doc_id": ["vbpl:AD1R"], "affected_doc_id": ["Điều 5 có nội dung"],
                  "relationship": ["Thay thế"]}).write_parquet(bad / LINKS_FILE)
    problems = link_problems(bad)
    assert len(problems) == 2 and all("Điều" not in p for p in problems)
    pl.DataFrame({"acting_doc_id": ["vbpl:AD1R"], "affected_doc_id": ["vbpl:AD1a"], "note": ["x"]}).write_parquet(
        bad / LINKS_FILE)
    assert link_problems(bad) == [f"{LINKS_FILE}: columns other than acting_doc_id, affected_doc_id, relationship "
                                  "(text)"]


def test_an_overlay_keeps_the_links_and_a_rebuild_without_them_leaves_none(linked, tmp_path) -> None:
    ov = overlay_pack(linked, _write(ROWS, tmp_path / "own.csv"), metadata_as_of="2026-12-01", out_dir=tmp_path,
                      count_on=ON)
    assert (ov / LINKS_FILE).read_bytes() == (linked / LINKS_FILE).read_bytes()
    assert LINKS_FILE in read_manifest(ov)["files"] and verify(ov) == []
    assert ValidityIndex.load(ov).doc_state("AD1V", ON) == "conflict"
    stale = tmp_path / "stale" / linked.name
    shutil.copytree(linked, stale)
    m = json.loads((stale / "manifest.json").read_text(encoding="utf-8"))
    kg, vb = _inputs(tmp_path / "inputs")
    rel = pl.read_parquet(vb / "relationships.parquet")
    rel.filter(pl.col("relationship") != "Bãi bỏ").write_parquet(vb / "relationships.parquet")
    again = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", out_dir=tmp_path / "stale",
                       name=m["name"], count_on=ON)
    assert again == stale and not (stale / LINKS_FILE).exists() and LINKS_FILE not in read_manifest(again)["files"]
    assert NUMBER in {d.number for d in ValidityIndex.load(again).docs.values()}


# ------------------------------------------------------------------------- findings met while fixing these, fixed elsewhere
def test_fix4_doclevel_1_the_audit_sheet_names_the_link_behind_a_conflict(la) -> None:
    from vn_legal_validity import audit_pack

    row = audit_pack._row(la, "vbpl:F4X1a", la.doc_state("vbpl:F4X1a", ON), ON, "conflict")
    assert row["our_state"] == "conflict"
    assert "relationship:Bãi bỏ" in row["sources"]


@pytest.mark.parametrize("ref, note", [("Thông tư 971/2001/TT-BMQ", "bị bãi bỏ (toàn bộ hoặc một phần) bởi"),
                                       ("Quyết định 991/2003/QĐ-BMQ", "chỉ sửa đổi, bổ sung")])
def test_fix4_doclevel_2_a_d9_caution_says_why_in_the_citations_suggestion(la, lb, ref, note) -> None:
    idx = la if "971" in ref else lb
    (c,) = idx.check_answer(f"Theo {ref}, phí được thu.", ON).citations
    assert c.flag in ("conflict", "unknown")
    assert note in (c.suggestion or "")
