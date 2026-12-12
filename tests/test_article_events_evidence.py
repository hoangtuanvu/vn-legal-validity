"""`pack build --texts`, the builder's side of four rules (article_events.py):

- D10: a change the parser read whose target is a pack document that no document-level event links to the acting act
  is kept as an evidence row (``evidence_only``): never a change, never counted among them, never in a pair's
  coverage;
- AO-1: an instruction whose target the parser could not name leaves every pair of its acting act short of
  ``parsed``;
- D11: a change dated by its acting document whose text gives another whole-document effect date is certain from the
  later date (``effective_date``) and uncertain from the earlier one (``uncertain_from``);
- the parser's ``narrowed`` flag travels (AO-5), and the acting documents no source gives an issue date are counted
  (D8).

A stand-in parser with the parser's shapes (tests/test_article_events_pack.py) gives the parse results, plus the two
optional fields (``ParsedChange.narrowed``, ``ParseResult.effective_from``) the rules parser may or may not have; one
test runs the rules parser end to end. Every number, name, date and sentence below is invented.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

import polars as pl
import pytest

from tests.synth_texts import write_texts
from tests.test_article_events_pack import METHOD, C, ParseResult, T, _frame, _restamp
from tests.test_f3_audit_stale_locks import amending_text, build_world, flags
from vn_legal_validity import article_events as AE
from vn_legal_validity import distribution as D
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import OPTIONAL_FILES, read_manifest, read_optional_table, read_table


@dataclass(frozen=True)
class Change:
    """The parser's ParsedChange with its optional flags (``attached``, ``narrowed``)."""

    article_no: str
    clause: str | None = None
    point: str | None = None
    op: str = "amended"
    acting_article_no: str | None = None
    effective_date: str | None = None
    attached: object = False
    narrowed: object = False


@dataclass(frozen=True)
class Result:
    """The parser's ParseResult with its optional ``effective_from`` (the text's own whole-document effect date)."""

    targets: tuple
    method: str = METHOD
    effective_from: object = None


def _docs(acting: dict | None = None) -> pl.DataFrame:
    """The acting document 500 (its own text: tests/synth_texts.py) and three documents it may change: 400 and 402
    (amending events link them) and 401 (no event does)."""
    return _frame([
        {"doc_id": "500", "number_key": "5/2025/TT-BMA", "vileon_id": "500", "vileon_issue_date": "2031-06-01",
         "vileon_effective_date": "2031-07-01", **(acting or {})},
        {"doc_id": "400", "number_key": "4/2024/TT-BMA", "vileon_id": "400", "vileon_issue_date": "2024-01-10"},
        {"doc_id": "401", "number_key": "7/2024/TT-BMA", "vileon_id": "401", "vileon_issue_date": "2024-02-10"},
        {"doc_id": "402", "number_key": "8/2024/TT-BMA", "vileon_id": "402", "vileon_issue_date": "2024-03-10"}])


EVENTS = pl.DataFrame({"acting_doc_id": ["500", "500"], "affected_doc_id": ["400", "402"],
                       "kind": ["amended", "partially_repealed"]})


def _build(tmp_path: Path, result: object, docs: pl.DataFrame | None = None) -> AE.ArticleTables:
    return AE.build_article_events(docs if docs is not None else _docs(), EVENTS,
                                   AE.text_shards(write_texts(tmp_path)), parse=lambda text: result)


def _rows(art: AE.ArticleTables, *cols: str) -> list[tuple]:
    return art.events.select(*cols).rows()


# ------------------------------------------------------------------------------------------ D10: evidence only
def test_a_change_no_event_links_is_an_evidence_row_never_a_change(tmp_path) -> None:
    result = ParseResult((T("7/2024/TT-BMA", C("3", op="repealed", acting_article_no="1"),
                            C("3", op="repealed", acting_article_no="1"), C("5", "1", acting_article_no="1")),
                          T("4/2024/TT-BMA", C("1", "2", acting_article_no="2"))))
    art = _build(tmp_path, result)
    # the change keeps the id it has without evidence (the evidence follows, in text order)
    assert _rows(art, "change_id", "affected_doc_id", "article_no", "clause", "op", "evidence_only") == [
        ("500:0001", "400", "1", "2", "amended", False),
        ("500:0002", "401", "3", None, "repealed", True),
        ("500:0003", "401", "5", "1", "amended", True)]
    st = art.stats
    assert (st["changes"], st["by_op"]) == (1, {"amended": 1})                 # the changes only
    assert st["evidence_only"] == {"rows": 2, "pairs": 1, "by_op": {"amended": 1, "repealed": 1}, "duplicate": 1,
                                   "contradicted": 0}
    assert st["dropped_unanchored"] == 3 and st["dropped_duplicate"] == 0      # every unanchored change, as before
    # no pair for the document no event links; the linked pairs' statuses are what they were
    assert art.parses.select("acting_doc_id", "affected_doc_id", "status", "n_changes").rows() == [
        ("500", "400", "parsed", 1), ("500", "402", "unresolved", 0)]
    assert art.events.schema == pl.Schema(AE.SCHEMAS["article_events"])
    for c, form in AE.FORMS.items():         # nothing but numbers, codes and dates
        if c in art.events.columns:
            assert art.events[c].drop_nulls().str.contains(form).all(), c


def _evidence_docs(acting_issued: str) -> pl.DataFrame:
    """The acting decision 500 of province An Giang, the document an amending event links (400), and documents no
    event links: a circular (401), two provinces' decisions and one whose issuer no source names."""
    def doc(d: str, key: str, typ: str, issued: str, issuer: str | None = None, **more: str) -> dict:
        return {"doc_id": d, "number_key": key, "vileon_id": d, "vileon_issue_date": issued, "doc_type": typ,
                "issuer": issuer, **more}

    return _frame([
        doc("500", "5/2024/QD-UBND", "Quyết định", acting_issued, "UBND tỉnh An Giang",
            vileon_effective_date=acting_issued),
        doc("400", "4/2024/TT-BMA", "Thông tư", "2024-01-10"),
        doc("401", "7/2024/TT-BMA", "Thông tư", "2024-02-10"),
        doc("601", "9/2023/QD-UBND", "Quyết định", "2023-03-01", "UBND tỉnh Bình Phước"),
        doc("602", "11/2023/QD-UBND", "Quyết định", "2023-04-01", "Ủy ban nhân dân tỉnh An Giang"),
        doc("603", "12/2023/QD-UBND", "Quyết định", "2023-04-02")])


LATER = "2031-06-01"            # an acting act issued after the provinces merged (article_events.PROVINCES_MERGED)
BEFORE = "2024-06-01"           # ... and one issued before


@pytest.mark.parametrize(("acting_issued", "target", "evidence"), [
    (LATER, T("7/2024/TT-BMA", C("3")), True),                             # nothing written to compare: kept
    (LATER, T("7/2024/TT-BMA", C("3"), date="2024-02-10"), True),           # the act's issue date
    (LATER, T("7/2024/TT-BMA", C("3"), date="2024-02-12"), True),           # a record off by days: the same act
    (LATER, T("7/2024/TT-BMA", C("3"), date="2027-02-10"), False),          # years apart: another document
    (LATER, T("7/2024/TT-BMA", C("3"), typ="Thông tư liên tịch"), True),    # the same family
    (LATER, T("7/2024/TT-BMA", C("3"), typ="Nghị định"), False),            # another type
    (BEFORE, T("11/2023/QĐ-UBND", C("3"), typ="Quyết định"), True),         # a local number of the acting province
    (BEFORE, T("9/2023/QĐ-UBND", C("3"), typ="Quyết định"), False),         # another province shares the number
    (BEFORE, T("12/2023/QĐ-UBND", C("3"), typ="Quyết định"), True),         # no issuer to compare: kept
    (LATER, T("9/2023/QĐ-UBND", C("3"), typ="Quyết định"), True),           # merged since: a predecessor's act
])
def test_an_evidence_row_is_left_out_only_when_the_texts_facts_name_another_document(tmp_path, acting_issued, target,
                                                                                     evidence) -> None:
    """No event anchors such a change, and its document was found by number alone (a local number is shared by the
    provinces, and a source may misspell the right document's number): a written fact that names another document
    leaves it out (counted), so an unrelated document never gets a caution; a fact the pack cannot compare keeps it
    (it can only withhold a verified ok)."""
    art = AE.build_article_events(_evidence_docs(acting_issued), EVENTS.filter(pl.col("affected_doc_id") == "400"),
                                  AE.text_shards(write_texts(tmp_path)),
                                  parse=lambda text: ParseResult((T("4/2024/TT-BMA", C("1")), target)))
    assert art.stats["evidence_only"]["rows"] == int(evidence)
    assert art.stats["evidence_only"]["contradicted"] == int(not evidence)
    assert art.stats["dropped_unanchored"] == 1 and art.stats["changes"] == 1
    assert art.parses.select("affected_doc_id", "status").rows() == [("400", "parsed")]


def test_a_linked_record_written_with_its_label_is_found_by_the_number(tmp_path) -> None:
    """The act's own event links a record written "Số: 9/2023/QĐ-UBND"; another province's decision bears the number
    too, and no event links it. The pack keys the record without its label (FIX4-BUILD-1), so the number finds both
    and the event chooses the linked record: the change is the linked record's, never an evidence row on the other
    decision, and nothing is contradicted."""
    from vn_legal_validity.pack import _key

    labelled = "Số: 9/2023/QĐ-UBND"
    docs = pl.concat([
        _evidence_docs(LATER).with_columns(pl.lit(None, dtype=pl.Utf8).alias("number")),
        _frame([{"doc_id": "vbpl:701", "vbpl_key": _key(labelled), "vbpl_issue_date": "2023-03-01",
                 "doc_type": "Quyết định", "issuer": "UBND tỉnh An Giang"}]).with_columns(pl.lit(labelled).alias("number"))])
    events = pl.DataFrame({"acting_doc_id": ["500", "500"], "affected_doc_id": ["400", "vbpl:701"],
                           "kind": ["amended", "amended"]})
    target = T("9/2023/QĐ-UBND", C("3"), typ="Quyết định")
    art = AE.build_article_events(docs, events, AE.text_shards(write_texts(tmp_path)),
                                  parse=lambda text: ParseResult((T("4/2024/TT-BMA", C("1")), target)))
    assert _key(labelled) == "9/2023/QD-UBND"
    assert (art.stats["evidence_only"]["rows"], art.stats["evidence_only"]["contradicted"]) == (0, 0)
    assert dict(art.parses.select("affected_doc_id", "status").rows()) == {"400": "parsed", "vbpl:701": "parsed"}
    assert art.events.filter(pl.col("affected_doc_id") == "vbpl:701").select("article_no", "op").rows() == [
        ("3", "amended")]


def test_a_linked_act_the_number_found_and_the_resolver_set_aside_contradicts_nothing(tmp_path) -> None:
    """A law and a resolution share a number without a type code; the act's event links the resolution, its text
    amends the law ("Luật …"): the number found both and the type chose the law, which no event links. The linked
    resolution was a candidate set aside, not a record its key hides: the law keeps the evidence row."""
    def doc(d: str, typ: str, issued: str) -> dict:
        return {"doc_id": d, "number_key": "57/2031/QH16", "vileon_id": d, "vileon_issue_date": issued,
                "doc_type": typ}

    docs = pl.concat([_evidence_docs(LATER), _frame([doc("L57", "Luật", "2031-11-15"),
                                                     doc("R57", "Nghị quyết", "2031-11-26")])]).with_columns(
        pl.when(pl.col("number_key") == "57/2031/QH16").then(pl.lit("57/2031/QH16")).otherwise(None).alias("number"))
    events = pl.DataFrame({"acting_doc_id": ["500", "500"], "affected_doc_id": ["400", "R57"],
                           "kind": ["amended", "amended"]})
    target = T("57/2031/QH16", C("3"), typ="Luật", title="Luật Mẫu Thuế")
    art = AE.build_article_events(docs, events, AE.text_shards(write_texts(tmp_path)),
                                  parse=lambda text: ParseResult((T("4/2024/TT-BMA", C("1")), target)))
    assert (art.stats["evidence_only"]["rows"], art.stats["evidence_only"]["contradicted"]) == (1, 0)
    assert art.events.filter(pl.col("evidence_only"))["affected_doc_id"].to_list() == ["L57"]


def test_evidence_rows_never_make_a_pair_or_a_status_and_a_text_with_only_evidence_counts_none(tmp_path) -> None:
    art = _build(tmp_path, ParseResult((T("7/2024/TT-BMA", C("3", op="repealed")),)))
    assert art.stats["changes"] == 0 and art.stats["evidence_only"]["rows"] == 1
    assert art.parses.select("affected_doc_id", "status").rows() == [("400", "unresolved"), ("402", "unresolved")]


def test_an_evidence_row_never_decides_a_verdict(tmp_path) -> None:
    """The rules parser end to end: an act whose text amends and repeals articles of a decree that no event links to
    it (its only event replaces another decree). The two changes travel as evidence; the repealed article is never
    `article_repealed` and the amended one never `article_amended`."""
    text = amending_text(
        "35/2031/NĐ-CP", "Hà Nội, ngày 29 tháng 3 năm 2031", "NGHỊ ĐỊNH Quy định chi tiết hợp tác mẫu",
        "Điều 1. Phạm vi điều chỉnh", "Nghị định này quy định chi tiết hợp tác mẫu.",
        "Điều 2. Sửa đổi, bổ sung một số điều của Nghị định số 25/2030/NĐ-CP ngày 28 tháng 02 năm 2030 của Chính phủ "
        "quy định đầu tư mẫu", "1. Sửa đổi Điều 7 như sau:", "“Điều 7. Nội dung mẫu mới”.", "2. Bãi bỏ Điều 9.",
        "Điều 3. Hiệu lực thi hành", "Nghị định này có hiệu lực thi hành từ ngày 29 tháng 3 năm 2031 và thay thế Nghị "
        "định số 63/2028/NĐ-CP.", issuer="Chính phủ")
    docs = [("E25", "25/2030/NĐ-CP", "Nghị định", "Nghị định quy định đầu tư mẫu", "2030-02-28", "2030-02-28",
             "in_force"),
            ("E35", "35/2031/NĐ-CP", "Nghị định", "Nghị định quy định chi tiết hợp tác mẫu", "2031-03-29",
             "2031-03-29", "in_force"),
            ("E63", "63/2028/NĐ-CP", "Nghị định", "Nghị định quy định hợp tác mẫu", "2028-05-04", "2028-06-19",
             "expired")]
    pack = build_world(tmp_path, docs=docs, articles={"E25": [str(i) for i in range(1, 13)]},
                       events=[("E35", "E63", "replaced", "2031-03-29")],
                       texts={"E35": ("35/2031/NĐ-CP", text)})
    ev = read_optional_table(pack, "article_events")
    assert ev is not None
    assert ev.select("affected_doc_id", "article_no", "op", "evidence_only").rows() == [
        ("E25", "7", "amended", True), ("E25", "9", "repealed", True)]
    st = read_manifest(pack)["stats"]["articles"]
    assert st["changes"] == 0 and st["evidence_only"]["rows"] == 2
    parses = read_optional_table(pack, "amendment_parses")
    assert parses is not None and parses.filter(pl.col("acting_doc_id") == "E35").height == 0
    assert AE.publish_problems(pack, OPTIONAL_FILES) == []
    idx = ValidityIndex.load(pack, verify=True)
    for article in ("7", "9"):
        assert idx.article_state("E25", article, on="2032-01-01").state not in ("repealed", "amended", "absent",
                                                                                 "not_yet")
    cited = flags(idx, "Theo Điều 9 Nghị định 25/2030/NĐ-CP, nội dung mẫu.", "2032-01-01")
    assert cited["Điều 9"][0] not in ("article_repealed", "phantom_article")


# ------------------------------------------------------------------------------- AO-1: instructions without a target
NAMED = (T("4/2024/TT-BMA", C("1")), T("8/2024/TT-BMA", C("2")))


@pytest.mark.parametrize(("lost", "statuses", "instructions"), [
    # the parser's code for an instruction whose target it lost (a heading wrapped before the target's name)
    (T(None, typ=None, items=1, unparsed=("no_target_doc",)), ("partial", "partial"), 1),
    # instructions under no named target reported with another code: their target is lost too
    (T(None, typ=None, items=2, unparsed=("unrecognized", "section")), ("partial", "partial"), 2),
    # the acting text's own units (… của Thông tư này) are no other document's change
    (T(None, typ=None, items=1, unparsed=("self_reference",)), ("parsed", "parsed"), 0),
    # a no_target_doc under a named target (units of a technical regulation): its pair is partial by its own reason,
    # and the other pair cannot know the instruction was not its
    (T("4/2024/TT-BMA", items=1, unparsed=("no_target_doc",)), ("partial", "partial"), 1),
])
def test_an_instruction_whose_target_is_lost_keeps_every_pair_of_its_act_from_being_parsed(tmp_path, lost, statuses,
                                                                                           instructions) -> None:
    art = _build(tmp_path, ParseResult((*NAMED, lost)))
    assert tuple(s for _, s in art.parses.select("affected_doc_id", "status").rows()) == statuses
    capped = sum(s == "partial" for s in statuses) - (lost.target.number is not None)
    assert art.stats["target_less"] == {"instructions": instructions, "texts": int(instructions > 0),
                                        "pairs_capped": capped}
    assert art.stats["changes"] == 2                    # the changes read are kept as they were


# ----------------------------------------------------------------------- D11: the text's own effect date
@pytest.mark.parametrize(("effective", "issued", "text", "dated"), [
    # the record holds the day the act was passed; its text takes effect later (AS-6): certain from the text's date
    ("2031-06-14", "2031-06-01", "2031-07-01", ("2031-07-01", "2031-06-14")),
    # the metadata date is the date of the act's exception; its text takes effect earlier (AO-2): certain from the
    # metadata's date only, uncertain from the text's
    ("2032-01-01", "2031-10-20", "2031-10-31", ("2032-01-01", "2031-10-31")),
    ("2031-07-01", "2031-06-01", "2031-07-01", ("2031-07-01", None)),          # the sources agree
    ("2031-07-01", "2031-06-01", None, ("2031-07-01", None)),                  # no date of the text's own: as before
    (None, "2031-06-01", None, (None, None)),                                  # no date at all: undated, as before
    # undated in the metadata (the index places it by the act's issue date): the text's date, uncertain before it
    (None, "2031-06-01", "2031-07-01", ("2031-07-01", "2031-06-01")),
    (None, None, "2031-07-01", ("2031-07-01", None)),
    (None, "2031-08-01", "2031-07-01", ("2031-08-01", "2031-07-01")),         # a text date before the issue date
])
def test_a_change_dated_by_its_act_is_certain_only_from_the_later_of_two_dates(tmp_path, effective, issued, text,
                                                                               dated) -> None:
    docs = _docs({"vileon_effective_date": effective, "vileon_issue_date": issued})
    result = Result((T("4/2024/TT-BMA", Change("1", acting_article_no="1"),
                       Change("2", acting_article_no="1", effective_date="2031-09-01")),), effective_from=text)
    art = _build(tmp_path, result, docs)
    assert _rows(art, "article_no", "effective_date", "uncertain_from") == [
        ("1", *dated), ("2", "2031-09-01", None)]           # an instruction's own date is the text's: certain
    st = art.stats["effective_from"]
    assert st["changes"] == int(dated[1] is not None) and st["acting_documents"] == int(dated[1] is not None)
    assert st["texts"] == int(text is not None)
    kind = ("dated_by_text" if effective is None else "agree" if text == effective else
            "text_later" if text > effective else "text_earlier") if text else None
    assert {k: st[k] for k in ("agree", "text_later", "text_earlier", "dated_by_text") if st[k]} == (
        {kind: 1} if kind else {})


@pytest.mark.parametrize("value", ["31/10/2031", "2031-02-30", 20311031, "ngày 31 tháng 10 năm 2031"])
def test_an_effect_date_of_another_form_is_never_used_and_is_counted(tmp_path, value) -> None:
    art = _build(tmp_path, Result((T("4/2024/TT-BMA", Change("1")),), effective_from=value))
    assert _rows(art, "effective_date", "uncertain_from") == [("2031-07-01", None)]
    assert (art.stats["effective_from"]["invalid"], art.stats["effective_from"]["texts"]) == (1, 0)


def test_a_parser_without_the_effect_date_dates_changes_as_before(tmp_path) -> None:
    art = _build(tmp_path, ParseResult((T("4/2024/TT-BMA", C("1")),)))       # no effective_from attribute
    assert _rows(art, "effective_date", "uncertain_from") == [("2031-07-01", None)]
    assert art.stats["effective_from"] == {"texts": 0, "invalid": 0, "agree": 0, "text_later": 0, "text_earlier": 0,
                                           "dated_by_text": 0, "changes": 0, "acting_documents": 0,
                                           "evidence_rows": 0}


@pytest.mark.parametrize(("own", "build", "text", "issued", "expected"), [
    ("2031-09-01", "2031-07-01", "2031-08-01", "2031-06-01", ("2031-09-01", None)),
    ("2031-09-01", None, None, None, ("2031-09-01", None)),
    (None, "2031-07-01", "2031-07-01", "2031-06-01", ("2031-07-01", None)),
    (None, "2031-07-01", "2031-08-01", None, ("2031-08-01", "2031-07-01")),
    (None, "2031-08-01", "2031-07-01", "2031-09-01", ("2031-08-01", "2031-07-01")),   # the issue date only stands
    (None, None, "2031-07-01", "2031-07-01", ("2031-07-01", None)),                   # in for a missing date
])
def test_the_dating_rule(own, build, text, issued, expected) -> None:
    assert AE._dated(own, build, text, issued) == expected


# --------------------------------------------------------------------------------- AO-5: the narrowed flag
def test_the_narrowed_flag_travels_joins_the_duplicate_key_and_never_takes_another_value(tmp_path) -> None:
    result = ParseResult((T("4/2024/TT-BMA", Change("2", narrowed=True), Change("2"), Change("2", narrowed=True),
                            Change("3", narrowed="yes"), Change("4", narrowed=None), C("5")),))
    art = _build(tmp_path, result)
    # a narrowed change and a rewrite of one unit are two changes; a value that is not a flag drops the change
    assert _rows(art, "article_no", "narrowed") == [("2", True), ("2", False), ("4", False), ("5", False)]
    assert (art.stats["narrowed"], art.stats["dropped_duplicate"], art.stats["dropped_invalid"]) == (1, 1, 1)
    assert art.parses.filter(pl.col("affected_doc_id") == "400")["status"].to_list() == ["partial"]


# --------------------------------------------------------------------------- D8: acts the data cannot date
def test_acting_documents_without_an_issue_date_are_counted(tmp_path) -> None:
    docs = _docs({"vileon_issue_date": None})
    result = ParseResult((T("4/2024/TT-BMA", C("1"), C("2")), T("7/2024/TT-BMA", C("3"))))
    st = _build(tmp_path, result, docs).stats
    assert st["acting_without_issue_date"] == {"documents": 1, "with_changes": 1, "changes": 2, "evidence_rows": 1}
    st = _build(tmp_path / "dated", result).stats
    assert st["acting_without_issue_date"] == {"documents": 0, "with_changes": 0, "changes": 0, "evidence_rows": 0}


# ------------------------------------------------------------------------------- the manifest and the guard
def test_the_manifest_holds_no_run_time_and_codes_only(tmp_path) -> None:
    art = _build(tmp_path, Result((T("4/2024/TT-BMA", Change("1")), T("7/2024/TT-BMA", Change("2"))),
                                  effective_from="2031-08-01"))
    assert "seconds" not in art.stats                    # two builds of the same inputs give the same manifest (RP-6)
    assert D.article_stats_problems({"stats": {"articles": art.stats}}) == []


@pytest.fixture(scope="module")
def evidence_pack(tmp_path_factory) -> Path:
    """A pack with every optional column filled: evidence rows, a narrowed change, an uncertain date."""
    from tests.synth_texts import write_group_inputs
    from tests.test_article_events_pack import _build as build

    def parse(text: str) -> Result:
        if "Số: 5/2025/TT-BMA" not in text:
            return Result(())
        return Result((T("4/2024/TT-BMA", Change("1", "2", narrowed=True), Change("1", "3", op="repealed")),
                       T("2/2016/TT-BYY", Change("3", op="repealed"))), effective_from="2025-07-01")

    inputs = write_group_inputs(tmp_path_factory.mktemp("ev-inputs"))
    return build(inputs, tmp_path_factory.mktemp("ev-pack"), texts_dir=write_texts(tmp_path_factory.mktemp("ev-t")),
                 parse=parse)


def test_a_pack_with_the_columns_is_publishable_and_one_without_them_still_travels_and_loads(evidence_pack,
                                                                                            tmp_path) -> None:
    ev = read_table(evidence_pack, "article_events")
    assert ev.select("article_no", "clause", "narrowed", "evidence_only", "effective_date", "uncertain_from").rows() == [
        ("1", "2", True, False, "2025-07-01", "2025-06-01"), ("1", "3", False, False, "2025-07-01", "2025-06-01"),
        ("3", None, False, True, "2025-07-01", "2025-06-01")]
    assert AE.publish_problems(evidence_pack, OPTIONAL_FILES) == []
    D.write_release(evidence_pack, tmp_path / "release")
    older = tmp_path / "older" / evidence_pack.name          # a pack built before the columns existed
    shutil.copytree(evidence_pack, older)
    ev.filter(~pl.col("evidence_only")).drop("narrowed", "evidence_only", "uncertain_from").write_parquet(
        older / "article_events.parquet")
    _restamp(older)
    assert AE.publish_problems(older, OPTIONAL_FILES) == []
    D.write_release(older, tmp_path / "release-older")
    a, b = ValidityIndex.load(evidence_pack), ValidityIndex.load(older)
    for unit in (("1", "2"), ("1", "3"), ("1", None)):
        assert a.article_state("400", unit[0], clause=unit[1], on="2026-01-01").state == b.article_state(
            "400", unit[0], clause=unit[1], on="2026-01-01").state


@pytest.mark.parametrize(("change", "words"), [
    (lambda t: t.with_columns(pl.lit("01/07/2025").alias("uncertain_from")), "value(s) of uncertain_from are not"),
    (lambda t: t.with_columns(pl.col("narrowed").cast(pl.Utf8)), "narrowed is String, expected Boolean"),
    (lambda t: t.with_columns(pl.lit(1).alias("evidence_only")), "evidence_only is Int32, expected Boolean"),
])
def test_an_optional_column_of_another_form_never_travels(evidence_pack, tmp_path, change, words) -> None:
    copy = tmp_path / "copy" / evidence_pack.name
    shutil.copytree(evidence_pack, copy)
    change(read_table(copy, "article_events")).write_parquet(copy / "article_events.parquet")
    _restamp(copy)
    assert any(words in p for p in AE.publish_problems(copy, OPTIONAL_FILES))
    with pytest.raises(D.DistributionError):
        D.write_release(copy, tmp_path / "release")


def test_pack_tools_count_the_changes_only(evidence_pack, capsys) -> None:
    from vn_legal_validity.cli import main
    from vn_legal_validity.pack import article_summary, diff_packs

    st = read_manifest(evidence_pack)["stats"]["articles"]
    assert (st["changes"], st["evidence_only"]["rows"], st["narrowed"]) == (2, 1, 1)
    manifest = read_manifest(evidence_pack)
    del manifest["stats"]["articles"]                    # counted from the files: the changes only
    summary = article_summary(evidence_pack, manifest)
    assert summary is not None and (summary["changes"], summary["by_op"]) == (2, {"amended": 1, "repealed": 1})
    diff = diff_packs(evidence_pack, evidence_pack, on="2026-12-09")["article_events"]
    assert (diff["old"], diff["new"], diff["added"], diff["removed"]) == (2, 2, 0, 0)
    assert main(["pack", "info", str(evidence_pack)]) == 0
    assert "2 changes (amended 1, repealed 1)" in capsys.readouterr().out
