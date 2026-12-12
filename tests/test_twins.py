"""Acts stored as several documents (twin records of one act) in the fused profiles: resolution to the act, the act's
document-level state under §5.3 with the rules several vbpl.vn records need, partial, amendments, successors, the
check, the article level through the canonical document, MCP and REST, and profile vileon left as it was
(docs/design.md §11.7). Every document, number and date here is invented."""

from __future__ import annotations

import json
from typing import Any

import polars as pl
import pytest

from tests.synth_articles import amendment_parses, article_events
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import read_manifest, read_tables
from vn_legal_validity.vendor import vnlegal_text as V

ON = "2026-12-09"

# ("V", doc_id, number, type, title, title_core, issue, effective, expiry, validity): a ViLeOn document
# ("VB", ...the same..., vbpl status): a ViLeOn document the crosswalk paired with one vbpl.vn record
# ("B", doc_id, number, type, title, issue, effective, end, status, issuer): a vbpl.vn record of its own
DOCS: list[tuple[Any, ...]] = [
    # T1: ViLeOn says nothing; two records in force, one of them partly ended and amended
    ("V", "TW1", "731/2020/QH14", "Luật", "Luật Mẫu Một", "Mẫu Một", "2020-06-17", "2021-01-01", None, "unknown"),
    ("B", "vbpl:TW1a", "731/2020/QH14", "Luật", "Luật Mẫu Một", "2020-06-17", "2021-01-01", None, "Còn hiệu lực",
     "Quốc hội"),
    ("B", "vbpl:TW1b", "731/2020/QH14", "Luật", "mẫu một", "2020-06-17", "2021-01-01", None, "Hết hiệu lực một phần",
     "Quốc hội"),
    ("V", "AM1", "751/2021/QH15", "Luật", "Luật sửa đổi Luật Mẫu Một", "sửa đổi Luật Mẫu Một", "2021-11-01",
     "2022-03-01", None, "in_force"),
    ("B", "vbpl:AM2", "752/2024/QH15", "Luật", "Luật sửa đổi mẫu", "2024-01-10", "2024-07-01", None, "Còn hiệu lực",
     "Quốc hội"),
    # T2: no ViLeOn document; one record ended (replaced), the other a copy still saying in force
    ("B", "vbpl:TW2a", "732/2015/TT-BMA", "Thông tư", "Thông tư mẫu hai", "2015-03-01", "2015-04-15", "2020-07-01",
     "Hết hiệu lực toàn bộ", "Bộ Mẫu"),
    ("B", "vbpl:TW2b", "732/2015/TT-BMA", "Thông tư", "Thông tư mẫu hai", "2015-03-01", "2015-04-15", None,
     "Còn hiệu lực", "Bộ Mẫu"),
    ("V", "RP2", "740/2020/TT-BMA", "Thông tư", "Thông tư 740/2020/TT-BMA mẫu", None, "2020-05-20", "2020-07-01", None,
     "in_force"),
    # T3: a dated ViLeOn end, both records in force; S3: the same facts on one paired record (a §5.3 conflict)
    ("V", "TW3", "733/2010/NĐ-CP", "Nghị định", "Nghị định 733/2010/NĐ-CP mẫu", None, "2010-05-01", "2010-07-01",
     "2016-03-05", "superseded"),
    ("B", "vbpl:TW3a", "733/2010/NĐ-CP", "Nghị định", "Nghị định mẫu ba", "2010-05-01", "2010-07-01", None,
     "Còn hiệu lực", "Chính phủ"),
    ("B", "vbpl:TW3b", "733/2010/NĐ-CP", "Nghị định", "Nghị định mẫu ba", "2010-05-01", "2010-07-01", None,
     "Còn hiệu lực", "Chính phủ"),
    ("VB", "S3", "734/2010/NĐ-CP", "Nghị định", "Nghị định 734/2010/NĐ-CP mẫu", None, "2010-05-01", "2010-07-01",
     "2016-03-05", "superseded", "Còn hiệu lực"),
    # T4: ViLeOn says in force, both records say ended: a real conflict
    ("V", "TW4", "735/2023/TT-BMB", "Thông tư", "Thông tư 735/2023/TT-BMB mẫu", None, "2023-09-11", "2023-10-25",
     None, "in_force"),
    ("B", "vbpl:TW4a", "735/2023/TT-BMB", "Thông tư", "Thông tư mẫu bốn", "2023-09-11", "2023-10-25", "2025-01-01",
     "Hết hiệu lực toàn bộ", "Bộ Mẫu B"),
    ("B", "vbpl:TW4b", "735/2023/TT-BMB", "Thông tư", "Thông tư mẫu bốn", "2023-09-11", "2023-10-25", "2025-01-01",
     "Hết hiệu lực toàn bộ", "Bộ Mẫu B"),
    # T4x: ViLeOn says in force, one record says ended, the other in force: ViLeOn decides between the records
    ("V", "TW4x", "749/2023/TT-BMB", "Thông tư", "Thông tư 749/2023/TT-BMB mẫu", None, "2023-09-11", "2023-10-25",
     None, "in_force"),
    ("B", "vbpl:TW4xa", "749/2023/TT-BMB", "Thông tư", "Thông tư mẫu bốn x", "2023-09-11", None, None,
     "Hết hiệu lực toàn bộ", "Bộ Mẫu B"),
    ("B", "vbpl:TW4xb", "749/2023/TT-BMB", "Thông tư", "Thông tư mẫu bốn x", "2023-09-11", "2023-10-25", None,
     "Còn hiệu lực", "Bộ Mẫu B"),
    # T5: ViLeOn's presumption against a dated vbpl.vn end
    ("V", "TW5", "736/2012/NĐ-CP", "Nghị định", "Nghị định 736/2012/NĐ-CP mẫu", None, "2012-10-05", "2013-01-01",
     None, "presumed_in_force_amended"),
    ("B", "vbpl:TW5", "736/2012/NĐ-CP", "Nghị định", "Nghị định mẫu năm", "2012-10-05", "2013-01-01", "2021-02-01",
     "Hết hiệu lực toàn bộ", "Chính phủ"),
    # T6: one record suspended, the other in force: nothing decides
    ("B", "vbpl:TW6a", "737/1995/TT-LB", "Thông tư liên tịch", "Thông tư liên tịch mẫu sáu", "1995-02-07",
     "1995-02-07", None, "Ngưng hiệu lực", "Bộ Mẫu"),
    ("B", "vbpl:TW6b", "737/1995/TT-LB", "Thông tư liên tịch", "Thông tư liên tịch mẫu sáu", "1995-02-07",
     "1995-02-07", None, "Còn hiệu lực", "Bộ Mẫu"),
    # T7: two records ended on two dates
    ("B", "vbpl:TW7a", "738/1999/QĐ-BMC", "Quyết định", "Quyết định mẫu bảy", "1999-09-11", "1999-09-26",
     "2004-03-22", "Hết hiệu lực toàn bộ", "Bộ Mẫu C"),
    ("B", "vbpl:TW7b", "738/1999/QĐ-BMC", "Quyết định", "Quyết định mẫu bảy", "1999-09-11", "1999-09-26",
     "2005-08-15", "Hết hiệu lực toàn bộ", "Bộ Mẫu C"),
    # one local number of two provinces, each listed twice (on two days)
    ("B", "vbpl:QA1", "741/2025/QĐ-UBND", "Quyết định", "Quyết định mẫu tỉnh A", "2025-03-03", "2025-03-13", None,
     "Còn hiệu lực", "Ủy ban nhân dân tỉnh An Giang"),
    ("B", "vbpl:QA2", "741/2025/QĐ-UBND", "Quyết định", "Quyết định mẫu tỉnh A", "2025-03-03", "2025-03-13", None,
     "Còn hiệu lực", "Ủy ban nhân dân tỉnh An Giang"),
    ("B", "vbpl:QB1", "741/2025/QĐ-UBND", "Quyết định", "Quyết định mẫu tỉnh B", "2025-04-01", "2025-04-11", None,
     "Hết hiệu lực một phần", "Ủy ban nhân dân tỉnh Bình Phước"),
    ("B", "vbpl:QB2", "741/2025/QĐ-UBND", "Quyết định", "Quyết định mẫu tỉnh B", "2025-04-01", "2025-04-11", None,
     "Còn hiệu lực", "Ủy ban nhân dân tỉnh Bình Phước"),
    # a law and a resolution of the National Assembly with one number on one day, each listed twice
    ("V", "L742", "742/2019/QH14", "Luật", "Luật Mẫu Bảy", "Mẫu Bảy", "2019-06-14", "2020-01-01", None, "in_force"),
    ("B", "vbpl:L742", "742/2019/QH14", "Luật", "Luật Mẫu Bảy", "2019-06-14", "2020-01-01", None, "Còn hiệu lực",
     "Quốc hội"),
    ("V", "N742", "742/2019/QH14", "Nghị quyết", "Nghị quyết 742/2019/QH14 mẫu", None, "2019-06-14", "2019-06-14",
     None, "in_force"),
    ("B", "vbpl:N742", "742/2019/QH14", "Nghị quyết", "Nghị quyết mẫu", "2019-06-14", "2019-06-14", None,
     "Còn hiệu lực", "Quốc hội"),
    # two resolutions without a number, issued on one day: two acts
    ("B", "vbpl:K1", "Không số", "Nghị quyết", "Nghị quyết mẫu thứ nhất", "1957-01-22", "1957-01-22", "1990-01-01",
     "Hết hiệu lực toàn bộ", "Quốc hội"),
    ("B", "vbpl:K2", "Không số", "Nghị quyết", "Nghị quyết mẫu thứ hai", "1957-01-22", "1957-01-22", None,
     "Còn hiệu lực", "Quốc hội"),
    # an act replaced by an act stored as two documents
    ("B", "vbpl:OLD9", "743/2010/QĐ-BMA", "Quyết định", "Quyết định mẫu cũ", "2010-03-01", "2010-04-01", "2015-07-01",
     "Hết hiệu lực toàn bộ", "Bộ Mẫu"),
    ("V", "NEW9", "744/2015/QĐ-BMA", "Quyết định", "Quyết định 744/2015/QĐ-BMA mẫu mới", None, "2015-06-01",
     "2015-07-01", None, "in_force"),
    ("B", "vbpl:NEW9", "744/2015/QĐ-BMA", "Quyết định", "Quyết định mẫu mới", "2015-06-01", "2015-07-01", None,
     "Còn hiệu lực", "Bộ Mẫu"),
    # T8: two records in force, one "amending" the other (source noise)
    ("B", "vbpl:TW8a", "747/2016/TT-BMD", "Thông tư", "Thông tư mẫu tám", "2016-05-02", "2016-06-20", None,
     "Còn hiệu lực", "Bộ Mẫu D"),
    ("B", "vbpl:TW8b", "747/2016/TT-BMD", "Thông tư", "Thông tư mẫu tám", "2016-05-02", "2016-06-20", None,
     "Còn hiệu lực", "Bộ Mẫu D"),
    # one law ViLeOn holds twice (two ViLeOn documents of one act)
    ("V", "D746a", "746/2018/QH14", "Luật", "Luật Mẫu Tám", "Mẫu Tám", "2018-06-12", "2019-01-01", None, "unknown"),
    ("V", "D746b", "746/2018/QH14", "Luật", "Luật Mẫu Tám", "Mẫu Tám", "2018-06-12", "2019-01-01", None, "in_force"),
    # two different decisions issued with one number on one day (a numbering collision): two acts
    ("V", "C748a", "748/2006/QĐ-BMD", "Quyết định", "Quyết định 748/2006/QĐ-BMD ban hành danh mục thiết bị mẫu cho "
     "trường học", None, "2006-05-05", "2006-06-01", "2006-08-27", "expired"),
    ("B", "vbpl:C748b", "748/2006/QĐ-BMD", "Quyết định", "Quyết định số 748/2006/QĐ-BMD Ban hành chương trình giáo dục "
     "mẫu phổ thông", "2006-05-05", "2006-06-01", None, "Còn hiệu lực", "Bộ Mẫu D"),
    ("B", "vbpl:C748c", "748/2006/QĐ-BMD", "Quyết định", "Quyết định số 748/2006/QĐ-BMD Decision on the issuance of the "
     "list of sample equipment", "2006-05-05", "2006-06-01", None, "Còn hiệu lực", "Bộ Mẫu D"),
]
EVENTS = [
    ("AM1", "TW1", "amended", "2022-03-01", "vileon"),
    ("AM1", "vbpl:TW1b", "amended", "2022-03-01", "vbpl"),     # the same amending act, recorded on the twin
    ("vbpl:AM2", "vbpl:TW1b", "amended", "2024-07-01", "vbpl"),
    ("vbpl:TW1a", "vbpl:TW1b", "amended", "2021-01-01", "vbpl"),   # noise: the act "amends" itself
    ("RP2", "vbpl:TW2a", "replaced", "2020-07-01", "vbpl"),
    ("vbpl:NEW9", "vbpl:OLD9", "replaced", "2015-07-01", "vbpl"),
    ("NEW9", "vbpl:OLD9", "replaced", "2015-07-01", "vbpl"),     # the replacing act's two documents
    ("vbpl:TW8a", "vbpl:TW8b", "amended", "2016-06-20", "vbpl"),
]
ARTICLES = {"TW1": [str(i) for i in range(1, 11)]}
L1 = "Luật 731/2020/QH14"


def _rows(schema: dict[str, Any]) -> pl.DataFrame:
    rows = []
    for row in DOCS:
        kind, doc_id, number = row[0], row[1], row[2]
        key = V.docnum_key(number)
        if kind in ("V", "VB"):
            _, _, _, typ, title, core, issue, eff, expiry, validity = row[:10]
            paired = kind == "VB"
            rows.append({"doc_id": doc_id, "source": "vileon+vbpl" if paired else "vileon", "vileon_id": doc_id,
                         "vbpl_id": f"p{doc_id}" if paired else None, "number": number, "number_key": key,
                         "vbpl_key": key if paired else None, "doc_type": typ, "title": title, "title_core": core,
                         "issuer": "Chính phủ" if paired else None, "scope": "Trung ương" if paired else None,
                         "vileon_issue_date": issue, "vileon_effective_date": eff, "vileon_expiry_date": expiry,
                         "vileon_validity": validity, "vileon_status_text_conflict": False,
                         "vbpl_issue_date": issue if paired else None, "vbpl_effective_date": eff if paired else None,
                         "vbpl_end_date": None, "vbpl_status": row[10] if paired else None})
        else:
            _, _, _, typ, title, issue, eff, end, status, issuer = row
            rows.append({"doc_id": doc_id, "source": "vbpl", "vileon_id": None, "vbpl_id": doc_id.removeprefix("vbpl:"),
                         "number": number, "number_key": None, "vbpl_key": key, "doc_type": typ, "title": title,
                         "title_core": None, "issuer": issuer, "scope": "Địa phương" if "UBND" in number else "Trung ương",
                         "vileon_issue_date": None, "vileon_effective_date": None, "vileon_expiry_date": None,
                         "vileon_validity": None, "vileon_status_text_conflict": None, "vbpl_issue_date": issue,
                         "vbpl_effective_date": eff, "vbpl_end_date": end, "vbpl_status": status})
    return pl.DataFrame(rows, schema=schema)


def twin_world(fused_pack, *, profile: str = "vileon+vbpl", changes=None, parses=None,
               only: tuple[str, ...] | None = None) -> ValidityIndex:
    """The synthetic fused pack with the documents above (``only``: just those), their events and articles;
    ``changes``/``parses`` add the article files (Layer 2)."""
    base = read_tables(fused_pack)
    t = dict(base)
    docs = _rows(base["documents"].schema)
    if only is not None:
        docs = docs.filter(pl.col("doc_id").is_in(list(only)))
    t["documents"] = pl.concat([base["documents"], docs])
    ev = [{"event_id": f"tw-{i}", "source": src, "kind": kind, "acting_doc_id": a, "affected_doc_id": b,
           "effective_date": day, "evidence": None, "relationship": None}
          for i, (a, b, kind, day, src) in enumerate(EVENTS)]
    t["events"] = pl.concat([base["events"], pl.DataFrame(ev, schema=base["events"].schema)])
    arts = [{"article_id": f"{d}::dieu-{no}", "doc_id": d, "article_no": no, "segment": "main", "heading": None,
             "position": i} for d, nos in ARTICLES.items() for i, no in enumerate(nos)]
    t["articles"] = pl.concat([base["articles"], pl.DataFrame(arts, schema=base["articles"].schema)])
    if changes is not None:
        t["article_events"] = article_events(changes)
        t["amendment_parses"] = amendment_parses(parses or [])
    return ValidityIndex(fused_pack, read_manifest(fused_pack), t, profile)


@pytest.fixture(scope="module")
def tw(fused_pack) -> ValidityIndex:
    return twin_world(fused_pack)


def one(idx: ValidityIndex, text: str, on: str = ON):
    (c,) = idx.check_answer(text, on).citations
    return c


# --------------------------------------------------------------------------------------------- resolution
def test_a_number_naming_only_one_acts_documents_resolves_to_its_canonical_document(tw) -> None:
    r = tw.resolve(L1, on=ON)
    assert (r.doc_id, r.method, r.candidates) == ("TW1", "number_act_group", ("TW1", "vbpl:TW1a", "vbpl:TW1b"))
    assert tw.resolve("731/2020/QH14").doc_id == "TW1"                   # without its type
    # without a ViLeOn document the canonical record is the one vbpl.vn's facts come from (here: the ended one)
    r2 = tw.resolve("Thông tư 732/2015/TT-BMA")
    assert (r2.doc_id, r2.candidates) == ("vbpl:TW2a", ("vbpl:TW2a", "vbpl:TW2b"))
    assert tw.resolve("vbpl:TW1b").doc_id == "vbpl:TW1b"                 # a document's id stays itself
    assert tw.resolve("Luật Mẫu Một 2020").doc_id == "TW1"               # its name, as before


def test_candidates_of_two_acts_stay_ambiguous(tw) -> None:
    r = tw.resolve("Quyết định 741/2025/QĐ-UBND")                        # one number, two provinces
    assert r.doc_id is None and r.method == "number_ambiguous" and len(r.candidates) == 4
    a = tw.resolve("Quyết định 741/2025/QĐ-UBND của Ủy ban nhân dân tỉnh An Giang")
    assert (a.doc_id, a.method, a.candidates) == ("vbpl:QA1", "number+issuer_act_group", ("vbpl:QA1", "vbpl:QA2"))
    assert tw.resolve("Quyết định 741/2025/QĐ-UBND ngày 01/04/2025").method == "number+date_act_group"
    # a law and a resolution with one number and day: two acts, told apart by the type the text names
    assert tw.resolve("742/2019/QH14").method == "number_ambiguous"
    law, res = tw.resolve("Luật 742/2019/QH14"), tw.resolve("Nghị quyết 742/2019/QH14")
    assert (law.doc_id, law.method, law.candidates) == ("L742", "number+type_act_group", ("L742", "vbpl:L742"))
    assert (res.doc_id, res.method) == ("N742", "number+type_act_group")


def test_a_name_and_year_shared_by_two_vileon_documents_of_one_act_resolves(tw, fused_pack) -> None:
    r = tw.resolve("Luật Mẫu Tám 2018")
    assert (r.doc_id, r.method, r.candidates) == ("D746b", "name+year_act_group", ("D746b", "D746a"))
    assert tw.resolve("746/2018/QH14").doc_id == "D746b"     # canonical: the ViLeOn document with a validity
    vileon = twin_world(fused_pack, profile="vileon")
    assert vileon.resolve("746/2018/QH14").method == "number_ambiguous"      # profile vileon: as the reference evaluation


def test_two_acts_that_share_a_number_and_a_day_are_never_fused(tw) -> None:
    # titled as two different acts (an English record's title is no evidence either way): never one act, at the
    # document level nor at the article level (the builder's partition, FIX-BLD-1)
    assert tw.act_group("C748a") == ("C748a",) and tw._act("C748a") is None
    r = tw.resolve("Quyết định 748/2006/QĐ-BMD")
    assert (r.doc_id, r.method) == (None, "number_ambiguous")
    assert (tw.doc_state("C748a", ON), tw.doc_state("vbpl:C748b", ON)) == ("ended", "in_force")
    from vn_legal_validity.index import _two_acts

    assert _two_acts(["Luật Mẫu Một", "Luật Mẫu Một"]) is False                       # too short to compare
    assert _two_acts(["Thông tư 9/2030/TT-BMA quy định mẫu giấy phép lái tàu", "Thông tư số 9/2030/TT-BMA Quy định "
                      "mẫu giấy phép lái tàu hỏa", "Circular No. 9/2030/TT-BMA on the form of the licence"]) is False


def test_documents_without_a_number_issued_on_one_day_are_not_one_act(tw) -> None:
    assert tw.act_group("vbpl:K1") == ("vbpl:K1",)          # the builder's partition joins them no more (TWIN-1)
    assert tw._act("vbpl:K1") is None
    assert (tw.doc_state("vbpl:K1", ON), tw.doc_state("vbpl:K2", ON)) == ("ended", "in_force")


# --------------------------------------------------------------------------------------------- the act's state
def test_every_document_of_an_act_has_the_acts_validity(tw) -> None:
    states = {d: tw.state(d, ON) for d in ("TW1", "vbpl:TW1a", "vbpl:TW1b")}
    assert {(v.state, v.partial, v.start, v.label, v.text) for v in states.values()} == {
        ("in_force", True, "2021-01-01", "Luật Mẫu Một (731/2020/QH14)",
         "còn hiệu lực tại ngày 2026-12-09; hiệu lực từ 2021-01-01; đã được sửa đổi, bổ sung hoặc bãi bỏ một phần")}
    assert [v.doc_id for v in states.values()] == ["TW1", "vbpl:TW1a", "vbpl:TW1b"]
    assert tw.doc_state("TW1", "2020-07-01") == "forthcoming" and tw.doc_state("vbpl:TW1a", "2020-01-01") == "not_issued"
    assert ("vbpl", "status", "Hết hiệu lực một phần") in {(s.source, s.field, s.value) for s in states["TW1"].sources}


def test_a_records_end_beats_another_records_in_force_status(tw) -> None:
    for d in ("vbpl:TW2a", "vbpl:TW2b"):
        v = tw.state(d, ON)
        assert (v.state, v.end, [s.doc_id for s in v.successors]) == ("ended", "2020-07-01", ["RP2"])
        assert tw.doc_state(d, "2019-01-01") == "in_force"
        assert v.text.endswith("thay thế bởi Thông tư 740/2020/TT-BMA mẫu; nguồn: vbpl.vn, dữ liệu đến 2026-08-08")


def test_vbpl_in_force_status_of_a_twin_is_a_presumption_against_a_dated_vileon_end(tw) -> None:
    assert tw.doc_state("TW3", ON) == tw.doc_state("vbpl:TW3a", ON) == "ended"
    assert tw.end_date("vbpl:TW3b") == "2016-03-05" and tw.doc_state("vbpl:TW3b", "2015-01-01") == "in_force"
    assert tw.doc_state("S3", ON) == "conflict"         # one paired record with the same facts: §5.3 unchanged


def test_vileon_decides_between_records_that_disagree(tw) -> None:
    # an explicit in-force claim sides with the in-force record; the other record's end is the copy's
    assert {tw.doc_state(d, ON) for d in ("TW4x", "vbpl:TW4xa", "vbpl:TW4xb")} == {"in_force"}
    assert tw.end_date("vbpl:TW4xa") is None
    assert ("vbpl", "status", "Hết hiệu lực toàn bộ") in {(s.source, s.field, s.value) for s in tw.state("TW4x").sources}


def test_real_conflicts_stay_conflicts(tw) -> None:
    v = tw.state("vbpl:TW4b", ON)           # ViLeOn says in force, both records say ended
    assert v.state == "conflict"
    assert v.text.endswith("các nguồn ghi khác nhau (ViLeOn: in_force; vbpl.vn (2 bản ghi): Hết hiệu lực toàn bộ, hết "
                           "hiệu lực từ 2025-01-01)")
    assert tw.doc_state("TW4", "2024-06-01") == "in_force"
    c = one(tw, "Theo Thông tư 735/2023/TT-BMB, quy định như sau.")
    assert (c.flag, c.suggestion) == ("conflict", "Các nguồn ghi hiệu lực khác nhau: kiểm tra trên vbpl.vn trước khi "
                                                  "dẫn chiếu.")
    # a suspension against an in-force status: a conflict from vbpl.vn's snapshot on, unknown before it
    assert (tw.doc_state("vbpl:TW6b", ON), tw.doc_state("vbpl:TW6a", "2020-01-01")) == ("conflict", "unknown")


def test_a_presumption_loses_to_a_dated_vbpl_end(tw) -> None:
    v = tw.state("TW5", ON)
    assert (v.state, v.end) == ("ended", "2021-02-01") and tw.doc_state("TW5", "2020-06-01") == "in_force"


def test_records_that_end_on_two_dates_are_a_conflict_between_them(tw) -> None:
    got = [tw.doc_state("vbpl:TW7b", d) for d in ("2003-01-01", "2004-03-22", "2005-08-14", "2005-08-15")]
    assert got == ["in_force", "conflict", "conflict", "ended"] and tw.end_date("vbpl:TW7b") == "2004-03-22"


# --------------------------------------------------------------------------------------------- partial, history
def test_amendments_and_partial_are_the_whole_acts_once_per_amending_act(tw) -> None:
    for d in ("TW1", "vbpl:TW1a", "vbpl:TW1b"):
        evs = tw.amendments(d)
        assert [(e.acting_doc_id, e.source, e.effective_date) for e in evs] == [
            ("AM1", "vileon", "2022-03-01"), ("vbpl:AM2", "vbpl", "2024-07-01")]   # ViLeOn's event speaks for AM1
    assert [e.acting_doc_id for e in tw.amendments("TW1", after="2023-01-01")] == ["vbpl:AM2"]
    assert tw.amendments("vbpl:QA1") == []
    # an act's own records "amending" each other is source noise: not an amendment, never partial on its own
    for d in ("vbpl:TW8a", "vbpl:TW8b"):
        v = tw.state(d, ON)
        assert (v.state, v.partial, tw.amendments(d)) == ("in_force", False, [])


def test_successors_name_a_replacing_act_once_by_its_canonical_document(tw) -> None:
    (s,) = tw.successors("vbpl:OLD9")
    assert (s.doc_id, s.kind, s.hops, s.label) == ("NEW9", "replaced", 1, "Quyết định 744/2015/QĐ-BMA mẫu mới")
    assert tw.current_successors("vbpl:OLD9", ON) == ["NEW9"]
    assert [(e.affected_doc_id, e.kind) for e in tw.predecessors("vbpl:NEW9")] == [("vbpl:OLD9", "replaced")]
    c = one(tw, "Theo Quyết định 743/2010/QĐ-BMA, quy định như sau.")
    assert (c.flag, c.suggestion) == ("ended", f"Văn bản thay thế còn hiệu lực tại ngày {ON}: "
                                               "Quyết định 744/2015/QĐ-BMA mẫu mới")
    rep = tw.check_answer("Trước đây theo Quyết định 743/2010/QĐ-BMA, nay theo Quyết định 744/2015/QĐ-BMA.", ON)
    assert [c.flag for c in rep.citations] == ["superseded_mention", "ok"]
    assert rep.citations[1].resolution.method == "number_act_group"


# --------------------------------------------------------------------------------------------- the check
def test_check_flags_and_repairs_twin_acts_as_one_act(tw) -> None:
    text = ("Theo Luật 731/2020/QH14; Thông tư 732/2015/TT-BMA; Nghị định 733/2010/NĐ-CP; "
            "Nghị định 736/2012/NĐ-CP; Quyết định 741/2025/QĐ-UBND.")
    rep = tw.check_answer(text, ON)
    assert [(c.flag, c.resolution.doc_id) for c in rep.citations] == [
        ("ok", "TW1"), ("ended", "vbpl:TW2a"), ("ended", "TW3"), ("ended", "TW5"), ("ambiguous", None)]
    assert rep.citations[0].validity.partial is True
    prompt = tw.repair_prompt(rep)
    assert prompt is not None and "Thông tư 732/2015/TT-BMA" in prompt and "Thông tư 740/2020/TT-BMA mẫu" in prompt
    assert tw.badge("vbpl:TW1a", ON) == tw.badge("TW1", ON)
    (hit,) = tw.annotate([L1], ON)
    assert hit.resolution.doc_id == "TW1" and "một phần" in hit.badge


def test_the_article_level_through_the_canonical_document(fused_pack, tw) -> None:
    # Layer 1: the amending acts sit on a twin; an article the original text lacks may have been added by them
    c = one(tw, f"Theo Điều 3 {L1}, quy định như sau.")
    assert c.flag == "article_unverified" and "Luật 751/2021/QH15" in (c.suggestion or "")
    assert one(tw, f"Theo Điều 15 {L1}, quy định như sau.").flag == "article_unverified"    # never phantom_article
    # Layer 2: the repeal is recorded on a twin record; the citation resolves to the ViLeOn document
    idx = twin_world(fused_pack, changes=[("AM1", "vbpl:TW1b", "6", None, None, "repealed", "2022-03-01", "1")],
                     parses=[("AM1", "TW1", "parsed"), ("vbpl:AM2", "vbpl:TW1b", "parsed")])
    c = one(idx, f"Theo Điều 6 {L1}, quy định như sau.")
    assert (c.flag, c.resolution.doc_id) == ("article_repealed", "TW1")
    assert c.suggestion == "Điều 6 Luật Mẫu Một 731/2020/QH14 bị bãi bỏ từ 2022-03-01 (Điều 1 Luật 751/2021/QH15)."
    assert one(idx, f"Theo Điều 7 {L1}, quy định như sau.").flag == "ok"
    assert idx.article_state("vbpl:TW1a", "6", on=ON).state == "repealed"


# --------------------------------------------------------------------------------------------- MCP and REST
def _mcp(index: ValidityIndex, name: str, args: dict) -> str:
    pytest.importorskip("mcp")
    import anyio
    from mcp import Client

    from vn_legal_validity.adapters.mcp import build_server

    async def go() -> str:
        async with Client(build_server(index)) as client:
            res = await client.call_tool(name, args)
            assert not res.is_error
            return "\n".join(c.text for c in res.content if getattr(c, "text", None))

    return anyio.run(go)


def test_mcp_names_the_act_and_its_documents(tw) -> None:
    text = _mcp(tw, "check_validity", {"reference": L1, "date": ON})
    assert text.splitlines()[0].startswith("Luật Mẫu Một (731/2020/QH14) [TW1]: còn hiệu lực")
    assert ("Văn bản được lưu thành 3 bản ghi trong dữ liệu (TW1, vbpl:TW1a, vbpl:TW1b); hiệu lực được xét chung cho "
            "cả văn bản.") in text
    assert "(cách khớp: number_act_group)" in _mcp(tw, "resolve_reference", {"reference": L1, "date": ON})
    history = _mcp(tw, "amendment_history", {"reference": L1, "date": ON}).splitlines()
    assert history[0].startswith("Luật Mẫu Một (731/2020/QH14) [TW1]: 2 thay đổi")
    assert len([x for x in history if x.startswith("- ")]) == 2
    assert "bản ghi" not in _mcp(tw, "check_validity", {"reference": "Thông tư 740/2020/TT-BMA", "date": ON})


def test_rest_fields(tw) -> None:
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    client = TestClient(create_app(tw))
    r = client.get("/v1/resolve", params={"ref": L1, "on": ON}).json()
    assert r == {"doc_id": "TW1", "method": "number_act_group", "candidates": ["TW1", "vbpl:TW1a", "vbpl:TW1b"]}
    st = client.get("/v1/state", params={"ref": f"Điều 3 {L1}", "on": ON}).json()
    assert (st["resolution"]["method"], st["validity"]["partial"], st["article"]["state"]) == \
        ("number_act_group", True, "unverified")
    twin = client.get("/v1/state", params={"doc_id": "vbpl:TW1a", "on": ON}).json()["validity"]
    assert (twin["doc_id"], twin["label"], twin["partial"]) == ("vbpl:TW1a", "Luật Mẫu Một (731/2020/QH14)", True)
    body = client.post("/v1/check", json={"answer": "Theo Thông tư 732/2015/TT-BMA.", "on": ON}).json()
    assert (body["citations"][0]["flag"], body["citations"][0]["resolution"]["candidates"], body["stale_count"]) == \
        ("ended", ["vbpl:TW2a", "vbpl:TW2b"], 1)


def test_cli_resolve_and_state_list_the_acts_documents(fused_pack, tmp_path, capsys, monkeypatch) -> None:
    from vn_legal_validity.commands import lookup

    idx = twin_world(fused_pack)
    monkeypatch.setattr(lookup, "load_or_report", lambda args, name: idx)
    args = type("A", (), {"reference": L1, "on": ON, "issuer": None, "json": False})()
    assert lookup.run(args, "resolve") == 0
    assert capsys.readouterr().out.strip().split("\t")[2:] == ["(number_act_group)", "TW1, vbpl:TW1a, vbpl:TW1b"]
    assert lookup.run(args, "state") == 0
    assert "one act stored as 3 documents: TW1, vbpl:TW1a, vbpl:TW1b" in capsys.readouterr().out
    args.json = True
    assert lookup.run(args, "state") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["resolution"]["candidates"] == ["TW1", "vbpl:TW1a", "vbpl:TW1b"] and out["validity"]["partial"] is True


# --------------------------------------------------------------------------------------------- profile vileon
def test_profile_vileon_is_unchanged(fused_pack) -> None:
    idx = twin_world(fused_pack, profile="vileon")
    assert idx._groups.members == {} and idx._act("TW1") is None and idx.act_group("TW1") == ("TW1",)
    r = idx.resolve(L1)
    assert (r.doc_id, r.method) == ("TW1", "number")          # vbpl.vn's records are not in this profile
    v = idx.state("TW1", ON)
    assert (v.state, v.partial, v.label) == ("unknown", False, "Luật Mẫu Một (731/2020/QH14)")  # its own facts only
    assert [e.acting_doc_id for e in idx.amendments("TW1")] == ["AM1"]
    without = twin_world(fused_pack, profile="vileon", only=tuple(d[1] for d in DOCS if d[0] != "B"))
    text = "Theo Điều 3 Luật 731/2020/QH14; Nghị định 733/2010/NĐ-CP; Luật Mẫu Tám 2018; 746/2018/QH14."
    a, b = idx.check_answer(text, ON), without.check_answer(text, ON)
    assert [(c.flag, c.suggestion, c.resolution) for c in a.citations] == \
        [(c.flag, c.suggestion, c.resolution) for c in b.citations]
    # the reference evaluation's resolver: a shared name and year gives the first document; a shared number stays ambiguous
    assert [(c.flag, c.resolution.method) for c in a.citations] == [
        ("unknown", "number"), ("ended", "number"), ("unknown", "name+year"), ("ambiguous", "number_ambiguous")]
