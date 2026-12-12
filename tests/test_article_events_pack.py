"""`pack build --texts`: article-level change events and their coverage (article_events.py), and how every pack tool
treats the two optional files. Synthetic data only (tests/synth.py, tests/synth_texts.py) and a stand-in parser with
the parser's shapes (vn_legal_validity.amendments lives on another branch until integration).

The pack this module builds (art_pack) holds one scenario per acting document; tests/synth_texts.py writes their
invented texts, RESULTS below says what the stand-in parser "finds" in each.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import types
from dataclasses import dataclass
from pathlib import Path

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from tests.synth_texts import REVISION, SHARDS, write_group_inputs, write_texts
from tests.test_metadata_source import ROWS, _write
from vn_legal_validity import article_events as AE
from vn_legal_validity import distribution as D
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import (
    FILES,
    OPTIONAL_FILES,
    PackError,
    build_overlay,
    build_pack,
    diff_markdown,
    diff_packs,
    read_manifest,
    read_optional_table,
    read_table,
    sha256_file,
    verify,
)

ON = "2026-12-09"
METHOD = "fake-parse-v1"
STATS_KEYS = {"acting_documents", "with_text", "statuses", "changes", "by_op", "unparsed_by_reason",
              "dropped_unanchored", "dropped_unresolved", "act_groups_multi", "method"}   # the contract's keys


# ------------------------------------------------------------------------------- a stand-in for the parser
@dataclass(frozen=True)
class TargetRef:
    number: str | None
    issue_date: str | None = None
    doc_type: str | None = None
    title: str | None = None


@dataclass(frozen=True)
class ParsedChange:
    article_no: str
    clause: str | None = None
    point: str | None = None
    op: str = "amended"
    acting_article_no: str | None = None
    effective_date: str | None = None


@dataclass(frozen=True)
class TargetParse:
    target: TargetRef
    changes: tuple[ParsedChange, ...] = ()
    items_seen: int = 0
    unparsed: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParseResult:
    targets: tuple[TargetParse, ...]
    method: str = METHOD


C = ParsedChange


def T(number: str | None, *changes: ParsedChange, date: str | None = None, typ: str | None = "Thông tư",
      title: str | None = None, items: int | None = None, unparsed: tuple[str, ...] = ()) -> TargetParse:
    seen = len(changes) + len(unparsed) if items is None else items
    return TargetParse(TargetRef(number, date, typ, title), tuple(changes), seen, unparsed)


# What the stand-in "finds" in each invented text, by the text's number line (tests/synth_texts.py).
RESULTS: dict[str, tuple[TargetParse, ...]] = {
    "5/2025/TT-BMA": (T("4/2024/TT-BMA", C("1", "2", acting_article_no="1"), C("1a", op="added", acting_article_no="1"),
                        C("1", "3", "b", "repealed", "1", "2026-01-01"), C("1", op="wording", acting_article_no="1"),
                        date="2024-01-10"),),
    "1/2018/TT-BYY": (T("1/2016/TT-BYY", C("4", "1", acting_article_no="1"), date="2016-01-01",
                        unparsed=("annex",)),),
    "4/2018/TT-BYY": (T("99/2016/TT-BYY", C("3", op="repealed")),),                     # names no pack document
    "5/2018/TT-BYY": (T("2/2016/TT-BYY", C("3", op="repealed"), C("4", op="repealed")),),   # no event links them
    "6/2018/TT-BYY": (T("6/2016/TT-BYY", C("7", op="repealed", acting_article_no="1")),
                      T("6/2018/TT-BYY", C("2", "1", acting_article_no="2"))),             # itself
    "7/2018/TT-BYY": (T("7/2016/TT-BYY", C("3", op="repealed"), C("4", op="deleted"),
                        C("khoản 2 Điều 5 được sửa đổi như sau")),),                         # two invalid changes
    "8/2018/TT-BYY": (T("8/2016/TT-BYY", C("6", op="repealed"), C("6", op="repealed")),),  # one twice
    "10/2018/TT-BYY": (T("10/2016/TT-BYY", C("2", "1")),),
    "12/2018/TT-BYY": (T("12/2016/TT-BYY", items=1),),                                    # seen, nothing came out
    "13/2018/TT-BYY": (T("13/2016/TT-BYY", items=0),),                                    # a target, no instruction
    "2/2019/QĐ-TTg": (T("2/2013/QĐ-TTg", C("2", op="repealed", acting_article_no="1"), typ="Quyết định"),),
    "2/2019/QH14": (T("1/2010/QH12", C("2", op="repealed", acting_article_no="2"), typ="Bộ luật"),),
    "3/2032/QH16": (T("59/2031/QH16", C("8", "3", acting_article_no="1"), C("12", op="repealed", acting_article_no="1"),
                      typ="Luật", date="2031-06-17", title="Luật Mẫu Nhóm"),),
    "7/2033/QH16": (T(None, C("8a", op="added", acting_article_no="1"), typ="Luật", title="Luật Mẫu Nhóm"),),
    "9/2031/QĐ-UBND": (T("7/2024/QĐ-UBND", C("1", "2", op="repealed", acting_article_no="1"), typ="Quyết định",
                         date="2024-05-01"),),
}


def fake_parse(text: str) -> ParseResult:
    if "(lỗi phân tích)" in text:
        raise ValueError("synthetic parser failure")
    if "(bản trùng)" in text:                   # the later copy of a text: never read (the first row wins)
        return ParseResult((T("10/2016/TT-BYY", C("9", op="repealed")),))
    m = re.search(r"Số: (\S+)", text)
    return ParseResult(RESULTS.get(m[1], ()) if m else ())


EXPECTED_STATUSES = {
    ("500", "400"): ("parsed", 4), ("T18-1", "T16-1"): ("partial", 1), ("T18-2", "T16-2"): ("no_items", 0),
    ("T18-3", "T16-3"): ("no_text", 0), ("T18-4", "T16-4"): ("unresolved", 0), ("T18-5", "T16-5"): ("unresolved", 0),
    ("T18-6", "T16-6"): ("parsed", 1), ("T18-7", "T16-7"): ("partial", 1), ("T18-8", "T16-8"): ("parsed", 1),
    ("T18-9", "T16-9"): ("no_text", 0), ("T18-10", "T16-10"): ("parsed", 1), ("T18-11", "T16-11"): ("no_items", 0),
    ("T18-12", "T16-12"): ("partial", 0), ("T18-13", "T16-13"): ("no_items", 0), ("R19-2", "R13-2"): ("parsed", 1),
    ("200", "100"): ("parsed", 1), ("A59", "vbpl:G1"): ("parsed", 2), ("A60", "L59"): ("parsed", 1),
    ("A70", "701"): ("parsed", 1), ("vbpl:L10", "vbpl:L8"): ("no_text", 0),
}


# --------------------------------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def group_inputs(tmp_path_factory) -> tuple[Path, Path]:
    return write_group_inputs(tmp_path_factory.mktemp("group-inputs"))


@pytest.fixture(scope="module")
def texts_dir(tmp_path_factory) -> Path:
    return write_texts(tmp_path_factory.mktemp("texts"))


def _build(inputs: tuple[Path, Path], out: Path, **kw) -> Path:
    kg, vb = inputs
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", out_dir=out, count_on=ON, **kw)


@pytest.fixture(scope="module")
def art_pack(group_inputs, texts_dir, tmp_path_factory) -> Path:
    return _build(group_inputs, tmp_path_factory.mktemp("art"), texts_dir=texts_dir, parse=fake_parse)


@pytest.fixture(scope="module")
def plain_pack(group_inputs, tmp_path_factory) -> Path:
    """The same inputs without --texts."""
    return _build(group_inputs, tmp_path_factory.mktemp("plain"))


def _events(pack: Path) -> pl.DataFrame:
    t = read_optional_table(pack, "article_events")
    assert t is not None
    return t


def _parses(pack: Path) -> dict[tuple[str, str], tuple[str, int]]:
    t = read_optional_table(pack, "amendment_parses")
    assert t is not None
    return {(a, f): (s, n) for a, f, s, n, _ in t.iter_rows()}


def _restamp(pack: Path) -> None:
    """Rewrite the manifest's checksums after a test tampered with a file (to test a guard, not the checksum)."""
    m = read_manifest(pack)
    m["files"] = {f: sha256_file(pack / f) for f in m["files"]}
    (pack / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------------------------------- the manifest
def test_the_manifest_lists_both_files_names_the_texts_and_counts_everything(art_pack) -> None:
    m = read_manifest(art_pack)
    assert m["name"] == f"vileon-2.0.0+vbpl-synthet+art-{REVISION[:7]}" and m["format_version"] == 1
    assert list(m["files"]) == [*FILES, *OPTIONAL_FILES] and verify(art_pack) == []
    texts = m["sources"][-1]
    assert [s["name"] for s in m["sources"]] == ["vileon", "vbpl", "texts"]
    assert texts["dataset"] == "tmquan/thuvienphapluat-vn-vbpl" and texts["revision"] == REVISION
    # the card licenses its metadata under CC BY 4.0; the bodies the build parses are © thuvienphapluat.vn (D7)
    assert texts["licence"] == AE.TEXTS_LICENCE and "never their text" in texts["attribution"]
    assert "metadata" in texts["licence"] and "© thuvienphapluat.vn" in texts["licence"]
    assert set(texts["inputs"]) == set(SHARDS) and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in texts["inputs"].values())
    st = m["stats"]["articles"]
    assert set(st) >= STATS_KEYS and st["method"] == METHOD
    docs, events = read_table(art_pack, "documents"), read_table(art_pack, "events")
    vileon = set(docs.filter(pl.col("vileon_id").is_not_null())["doc_id"].to_list())
    acting = set(events["acting_doc_id"].to_list())
    assert st["acting_documents"] == len(acting) and st["acting_vileon"] == len(acting & vileon)
    # the texts by id; the empty one is found by the scan and never read again (rows_read counts the rows parsed);
    # the 44 amending acts without a text by id are looked up (tests/test_crosswalk.py), these texts have no headers
    assert st["with_text"] == 19 and st["texts"] == {
        "shards": 2, "rows_read": 20, "duplicate_ids": 1, "empty_texts": 1,
        "routes": {"by_id": 19, "by_twin": 0, "by_crosswalk": 0, "ambiguous": 0, "none": 111}, "sought": 44,
        "crosswalk": {"rows_scanned": 22, "headers_read": 17, "candidates": 0, "none": 44}}
    assert texts["note"] == AE.TEXTS_NOTE
    assert st["changes"] == 15 and st["by_op"] == {"added": 2, "amended": 4, "repealed": 8, "wording": 1}
    assert st["statuses"] == {"no_items": 3, "no_text": 44, "parsed": 9, "partial": 3, "unresolved": 2}
    assert st["unparsed_by_reason"] == {"annex": 1} and st["items_seen"] == 24
    assert st["targets"] == {"total": 16, "resolved": 15,
                             "by": {"not_in_pack": 1, "number": 13, "number_date": 1, "title_linked": 1}}
    assert st["parse_errors"] == 1 and st["parse_error_examples"] == ["T18-11: ValueError"]
    assert m["drift"]["blocking"] == [] and m["drift"]["warnings"] == []


# ---------------------------------------------------------------------------------------- kept changes
def test_kept_changes_carry_numbers_codes_and_dates_in_text_order(art_pack) -> None:
    ev = _events(art_pack)
    assert ev.columns == [*AE.EVENT_COLUMNS, *AE.OPTIONAL_EVENT_COLUMNS]       # the optional column last (D1)
    assert ev.schema == pl.Schema(AE.SCHEMAS["article_events"]) and ev["attached"].null_count() == 0
    assert not ev["attached"].any()             # the stand-in parser has no attached field: false throughout
    rows = [r for r in ev.iter_rows(named=True) if r["acting_doc_id"] == "500"]
    assert [(r["change_id"], r["affected_doc_id"], r["article_no"], r["clause"], r["point"], r["op"],
             r["effective_date"], r["acting_article_no"]) for r in rows] == [
        ("500:0001", "400", "1", "2", None, "amended", "2025-06-01", "1"),       # the acting document's date
        ("500:0002", "400", "1a", None, None, "added", "2025-06-01", "1"),
        ("500:0003", "400", "1", "3", "b", "repealed", "2026-01-01", "1"),       # the instruction's own date
        ("500:0004", "400", "1", None, None, "wording", "2025-06-01", "1")]
    assert set(ev["method"].to_list()) == {METHOD}
    assert ev["acting_doc_id"].to_list() == sorted(ev["acting_doc_id"].to_list())     # by acting document
    for (acting,), rows in ev.group_by("acting_doc_id", maintain_order=True):         # then 0001, 0002, …
        assert rows["change_id"].to_list() == [f"{acting}:{n:04d}" for n in range(1, rows.height + 1)]
    for c, form in AE.FORMS.items():     # nothing but numbers, codes and dates (the text guard's forms)
        if c in ev.columns:
            assert ev[c].drop_nulls().str.contains(form).all(), c


def test_drops_are_counted_never_silent(art_pack) -> None:
    st = read_manifest(art_pack)["stats"]["articles"]
    assert (st["dropped_unanchored"], st["dropped_unresolved"], st["dropped_self"], st["dropped_duplicate"],
            st["dropped_invalid"]) == (2, 1, 1, 1, 2)
    ev = _events(art_pack)
    # 2/2016 is not linked to it: its two changes are no changes, kept as evidence only (D10)
    t5 = ev.filter(pl.col("acting_doc_id") == "T18-5")
    assert t5["evidence_only"].to_list() == [True, True] and t5["affected_doc_id"].to_list() == ["T16-2", "T16-2"]
    assert st["evidence_only"] == {"rows": 2, "pairs": 1, "by_op": {"repealed": 2}, "duplicate": 0, "contradicted": 0}
    assert ev.filter(pl.col("acting_doc_id") == "T18-6")["affected_doc_id"].to_list() == ["T16-6"]   # not itself
    assert ev.filter(pl.col("acting_doc_id") == "T18-7")["article_no"].to_list() == ["3"]   # invalid ones dropped
    assert ev.filter(pl.col("acting_doc_id") == "T18-8").height == 1           # the duplicate once
    t10 = ev.filter(pl.col("acting_doc_id") == "T18-10").row(0, named=True)
    assert (t10["article_no"], t10["clause"], t10["op"]) == ("2", "1", "amended")   # the first copy of the text


def test_every_pair_gets_its_status(art_pack) -> None:
    parses = _parses(art_pack)
    for pair, expected in EXPECTED_STATUSES.items():
        assert parses[pair] == expected, pair
    no_text = [p for p, (s, _) in parses.items() if s == "no_text"]
    assert len(no_text) == 44 and ("T18-35", "T16-35") in no_text and ("R19-40", "R13-40") in no_text
    assert ("R19-1", "R13-1") not in parses           # a whole repeal is not an amending event, nor were changes kept
    assert list(parses) == sorted(parses)            # sorted by acting, then affected document
    t = read_optional_table(art_pack, "amendment_parses")
    assert t is not None and t.schema == pl.Schema(AE.SCHEMAS["amendment_parses"])
    assert set(t["method"].to_list()) == {METHOD}


# ------------------------------------------------------------------------------------------- act groups
def test_an_act_of_several_documents_is_one_target(art_pack) -> None:
    docs = read_table(art_pack, "documents")
    g = AE.act_groups(docs)
    assert g.group("L59") == g.group("vbpl:G1") == g.group("vbpl:G2") and len(g.members) == 2
    assert g.group("vbpl:QY1") == g.group("vbpl:QY2")       # one province's decision listed twice: one act
    assert g.group("vbpl:QX1") != g.group("vbpl:QX2")       # a local number of two provinces: two acts
    assert g.group("vbpl:CX1") != g.group("vbpl:CX2")       # two bodies named: two acts
    st = read_manifest(art_pack)["stats"]["articles"]
    assert st["act_groups_multi"] == 2 and st["act_groups_split"] == 2
    ev = _events(art_pack)
    # by number: recorded on the document the amending event names (vbpl.vn's row), not on the ViLeOn one
    assert ev.filter(pl.col("acting_doc_id") == "A59").select("affected_doc_id", "article_no", "clause", "op").rows() \
        == [("vbpl:G1", "8", "3", "amended"), ("vbpl:G1", "12", None, "repealed")]
    # by name only, among the acts the acting document's events link: on the ViLeOn document its event names
    assert ev.filter(pl.col("acting_doc_id") == "A60").select("affected_doc_id", "article_no", "op").rows() == [
        ("L59", "8a", "added")]
    # one number, two provinces' decisions, told apart by the issue date the text gives
    assert ev.filter(pl.col("acting_doc_id") == "A70")["affected_doc_id"].to_list() == ["701"]


def _frame(rows: list[dict]) -> pl.DataFrame:
    cols = ("doc_id", "number_key", "vbpl_key", "vileon_issue_date", "vbpl_issue_date", "doc_type", "title",
            "title_core", "vileon_id", "vileon_effective_date", "vbpl_effective_date", "issuer")
    return pl.DataFrame([{c: r.get(c) for c in cols} for r in rows], schema={c: pl.Utf8 for c in cols})


@pytest.mark.parametrize(("key", "issuers", "one"), [
    ("59/2031/QH16", [None, "Quốc hội", "Quốc hội"], True),         # a ViLeOn document names no body
    ("8/2031/TT-BXY", ["Bộ Mẫu", "Bộ Khác"], False),
    ("32/2031/QD-UBND", ["UBND tỉnh An Giang", "Ủy ban nhân dân tỉnh An Giang"], True),
    ("32/2031/QD-UBND", ["UBND tỉnh An Giang", None], False),        # a local number needs every body named
    ("32/2031/QD-UBND", ["UBND tỉnh An Giang", "UBND"], False),      # "UBND" alone names none
    ("32/2031/QD-UBND", ["UBND tỉnh An Giang", "UBND tỉnh Bình Phước"], False),
])
def test_when_documents_of_one_number_and_date_are_one_act(key, issuers, one) -> None:
    docs = _frame([{"doc_id": f"d{i}", "number_key": key, "vileon_issue_date": "2031-03-05", "issuer": x}
                   for i, x in enumerate(issuers)])
    g = AE.act_groups(docs)
    assert (len({g.group(f"d{i}") for i in range(len(issuers))}) == 1) is one
    assert (len(g.members), g.split) == ((1, 0) if one else (0, 1))


def test_a_number_without_a_type_code_is_split_by_type_and_one_with_a_code_is_not() -> None:
    """The National Assembly numbers its laws and its resolutions apart: a law and a resolution can share
    "N/YYYY/QHnn" and the day, each listed by both sources. A number with a type code is one act whatever type a
    source labels it."""
    def doc(d: str, key: str, typ: str | None, issuer: str | None = None) -> dict:
        return {"doc_id": d, "number_key": key, "vileon_issue_date": "2031-06-17", "doc_type": typ, "issuer": issuer}

    g = AE.act_groups(_frame([
        doc("law", "61/2031/QH16", "Luật"), doc("vbpl:law", "61/2031/QH16", "Bộ luật", "Quốc hội"),
        doc("res", "61/2031/QH16", "Nghị quyết"), doc("vbpl:res", "61/2031/QH16", "Nghị quyết", "Quốc hội"),
        doc("vbpl:untyped", "61/2031/QH16", None, "Quốc hội"),
        doc("tt", "3/2031/TTLT-BMA-BMB", "Thông tư liên tịch"),
        doc("vbpl:tt", "3/2031/TTLT-BMA-BMB", "Thông tư", "Bộ Mẫu"),
    ]))
    assert g.group("law") == g.group("vbpl:law") != g.group("res") == g.group("vbpl:res")
    assert g.group("vbpl:untyped") == "d:vbpl:untyped"           # two families and no type: joins neither
    assert g.group("tt") == g.group("vbpl:tt")                    # a type code in the number: one act
    assert (len(g.members), g.split, g.by_type) == (3, 0, 1)


def test_the_resolver_narrows_by_date_type_and_link_and_never_guesses() -> None:
    docs = _frame([
        {"doc_id": "a", "number_key": "5/2031/QD-BXX", "vileon_issue_date": "2031-01-01", "doc_type": "Quyết định",
         "vileon_id": "a"},
        {"doc_id": "b", "number_key": "5/2031/QD-BXX", "vileon_issue_date": "2031-02-01", "doc_type": "Chỉ thị",
         "vileon_id": "b"},
        {"doc_id": "c", "number_key": "6/2031/QD-BXX", "vileon_issue_date": "2031-01-01", "doc_type": "Quyết định"},
        {"doc_id": "d", "number_key": "6/2031/QD-BXX", "vileon_issue_date": "2031-03-01", "doc_type": "Quyết định"},
        {"doc_id": "x", "number_key": "9/2032/QD-BXX", "vileon_issue_date": "2032-01-01", "doc_type": "Quyết định",
         "vileon_id": "x"},
        {"doc_id": "n1", "number_key": "1/2030/QH16", "vileon_issue_date": "2030-01-01", "doc_type": "Luật",
         "title": "Luật Mẫu Một", "title_core": "mẫu một"},
        {"doc_id": "n2", "number_key": "2/2030/QH16", "vileon_issue_date": "2030-02-01", "doc_type": "Luật",
         "title": "Luật Mẫu Một"}])
    events = pl.DataFrame({"acting_doc_id": ["x", "x", "x"], "affected_doc_id": ["d", "n1", "n2"],
                           "kind": ["amended", "amended", "amended"]})
    r = AE._Resolver(docs, events, AE.act_groups(docs))

    def resolve(number, date=None, typ=None, title=None, acting="x"):
        return r.resolve(TargetRef(number, date, typ, title), r.groups.group(acting))

    assert resolve("5/2031/QĐ-BXX", "2031-02-01") == ("d:b", "number_date")
    assert resolve("5/2031/QĐ-BXX", typ="Chỉ thị") == ("d:b", "number_type")
    assert resolve("5/2031/QĐ-BXX") == (None, "ambiguous")                  # two acts, nothing tells them apart
    assert resolve("6/2031/QĐ-BXX") == ("d:d", "number_linked")             # the one the acting document's event names
    assert resolve("6/2031/QĐ-BXX", acting="a") == (None, "ambiguous")
    assert resolve("6/2031/QĐ-BXX", "2031-05-05") == ("d:d", "number_linked")   # a date that fits none: not trusted
    assert resolve("77/2031/QĐ-BXX") == (None, "not_in_pack")
    assert resolve(None) == (None, "no_number") and resolve("  ", title="Luật Không Có") == (None, "no_number")
    assert resolve(None, typ="Luật", title="Luật Mẫu Một") == (None, "ambiguous")     # two linked acts bear it
    assert resolve(None, typ="Luật", title="Luật Mẫu Một", acting="a") == (None, "no_number")   # none linked


# ------------------------------------------------------------------------------------------ determinism
def test_two_builds_give_identical_files(art_pack, group_inputs, texts_dir, tmp_path) -> None:
    again = _build(group_inputs, tmp_path, texts_dir=texts_dir, parse=fake_parse)
    for f in (*FILES, *OPTIONAL_FILES):
        assert (again / f).read_bytes() == (art_pack / f).read_bytes(), f
    a, b = read_manifest(art_pack), read_manifest(again)
    assert a["files"] == b["files"]
    assert {**a["stats"]["articles"], "seconds": 0} == {**b["stats"]["articles"], "seconds": 0}


def test_cli_build_uses_the_rules_parser_by_default(group_inputs, texts_dir, art_pack, tmp_path, monkeypatch,
                                                    capsys) -> None:
    rules = types.ModuleType("vn_legal_validity.amendments")
    rules.parse_document = fake_parse          # type: ignore[attr-defined]
    rules.METHOD = METHOD                      # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "vn_legal_validity.amendments", rules)
    kg, vb = group_inputs
    assert main(["pack", "build", "--vileon", str(kg), "--vbpl", str(vb), "--vbpl-revision", "synthetic0",
                 "--texts", str(texts_dir), "--out", str(tmp_path), "--count-on", ON]) == 0
    out = capsys.readouterr()
    pack = Path(out.out.strip().splitlines()[-1])
    assert pack.name == art_pack.name and "article events: 15 changes" in out.err
    for f in OPTIONAL_FILES:
        assert (pack / f).read_bytes() == (art_pack / f).read_bytes()


def test_without_the_parser_the_build_fails_cleanly(group_inputs, texts_dir, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setitem(sys.modules, "vn_legal_validity.amendments", None)     # importing it raises ImportError
    kg, vb = group_inputs
    assert main(["pack", "build", "--vileon", str(kg), "--vbpl", str(vb), "--texts", str(texts_dir),
                 "--out", str(tmp_path), "--count-on", ON]) == 1
    assert "needs the amendment parser" in capsys.readouterr().err


# -------------------------------------------------------------------------------------- texts and revision
def test_the_revision_defaults_to_the_snapshot_folder_and_is_otherwise_required(texts_dir, tmp_path) -> None:
    assert AE.texts_revision(texts_dir, None) == REVISION
    assert AE.texts_revision(texts_dir, REVISION.upper()) == REVISION          # the commit's own spelling (RP-12)
    assert AE.texts_revision(texts_dir, REVISION[:7].upper()) == REVISION      # a prefix of it: the folder's (DOC-15)
    with pytest.raises(PackError, match="differs from the revision the snapshot folder"):
        AE.texts_revision(texts_dir, "f" * 40)
    with pytest.raises(PackError, match="differs from the revision the snapshot folder"):
        AE.texts_revision(texts_dir, REVISION[1:8])                           # not a prefix: another commit
    plain = write_texts(tmp_path, folder="texts")
    with pytest.raises(PackError, match="give --texts-revision"):
        AE.texts_revision(plain, None)
    assert AE.texts_revision(plain, "705ade5") == "705ade5" and AE.texts_revision(plain, "f" * 40) == "f" * 40
    assert AE.texts_revision(plain, "705ADE5") == "705ade5"
    with pytest.raises(PackError, match="hexadecimal"):          # a tag moves (FIX-OPS-2)
        AE.texts_revision(plain, "v1.2-rc")
    with pytest.raises(PackError, match="letters, digits"):
        AE.texts_revision(plain, "../x")
    link = tmp_path / "linked"
    link.symlink_to(texts_dir)              # a link to a snapshot folder: the folder it points at names it
    assert AE.texts_revision(link, None) == REVISION


@pytest.mark.parametrize(("args", "message"), [
    (["--texts-revision", REVISION], "--texts-revision needs --texts"),
    (["--texts", "{plain}"], "give --texts-revision"),
    (["--texts", "{snap}", "--texts-revision", "f" * 40], "differs from the revision"),
])
def test_cli_texts_usage_errors_exit_2(group_inputs, texts_dir, tmp_path, capsys, args, message) -> None:
    plain = write_texts(tmp_path, folder="texts")
    kg, vb = group_inputs
    argv = [a.format(plain=plain, snap=texts_dir) for a in args]
    assert main(["pack", "build", "--vileon", str(kg), "--vbpl", str(vb), "--out", str(tmp_path / "out"), *argv]) == 2
    assert message in capsys.readouterr().err and not (tmp_path / "out").exists()


def test_the_texts_contract(tmp_path) -> None:
    with pytest.raises(PackError, match="no documents-"):
        AE.text_shards(tmp_path)
    with pytest.raises(PackError, match="no such folder"):
        AE.text_shards(tmp_path / "missing")
    half = write_texts(tmp_path / "half", shards=SHARDS[:1])
    with pytest.raises(PackError, match="1 of 2 shards"):
        AE.text_shards(half)
    odd = write_texts(tmp_path / "odd")
    (odd / "documents-extra.parquet").write_bytes(b"")
    with pytest.raises(PackError, match="not a shard name"):
        AE.text_shards(odd)
    broken = write_texts(tmp_path / "broken")
    (broken / SHARDS[1]).unlink()
    (broken / SHARDS[1]).symlink_to(tmp_path / "no-such-blob")
    with pytest.raises(PackError, match="broken link"):
        AE.text_shards(broken)
    nested = tmp_path / "nested"
    write_texts(nested, folder="data")
    assert [p.name for p in AE.text_shards(nested)] == list(SHARDS)    # the shards in data/ also work
    from vn_legal_validity import schema as S

    renamed = write_texts(tmp_path / "renamed", vn_text="vn_texts")
    with pytest.raises(PackError) as e:
        S.check_texts(AE.text_shards(renamed))
    assert "no column 'vn_text'" in str(e.value) and "'vn_texts'" in str(e.value)
    ints = write_texts(tmp_path / "ints", id_dtype=pl.Int64)
    assert S.check_texts(AE.text_shards(ints)) == {"blocking": [], "warnings": [], "new_columns": []}


def test_a_texts_column_of_another_type_blocks_and_a_new_column_warns(group_inputs, tmp_path) -> None:
    d = write_texts(tmp_path)
    for name in SHARDS:
        df = pl.read_parquet(d / name)
        df.with_columns(pl.col("vn_text").cast(pl.Binary), pl.lit(1).alias("new_col")).write_parquet(d / name)
    pack = _build(group_inputs, tmp_path / "packs", texts_dir=d, parse=fake_parse)
    drift = read_manifest(pack)["drift"]
    assert drift["blocking"] == ["texts.documents.vn_text: type Binary, expected text (2 of 2 shards)"]
    assert drift["new_columns"]["texts.documents"] == ["new_col"] and "new_col" in drift["warnings"][0]
    with pytest.raises(D.DistributionError, match="blocking drift"):
        D.write_release(pack, tmp_path / "release")


def test_ids_stored_as_numbers_are_read_as_doc_ids(group_inputs, tmp_path) -> None:
    """An upstream revision that types the id column as integers still finds the texts of numeric ids."""
    d = write_texts(tmp_path, id_dtype=pl.Int64)
    pack = _build(group_inputs, tmp_path / "packs", texts_dir=d, parse=fake_parse)
    ev = _events(pack)
    assert set(ev["acting_doc_id"].to_list()) == {"500", "200"}        # the numeric ids among the acting documents


# ---------------------------------------------------------------------------------- reading and the tools
def test_read_optional_table(art_pack, fused_pack, tmp_path) -> None:
    assert read_optional_table(fused_pack, "article_events") is None
    assert read_optional_table(fused_pack, "amendment_parses") is None
    t = read_optional_table(art_pack, "article_events", ["op", "no_such_column"])
    assert t is not None and t.columns == ["op"] and t.height == 17          # 15 changes and 2 evidence rows (D10)
    with pytest.raises(PackError, match="not an optional table"):
        read_optional_table(art_pack, "documents")
    stray = tmp_path / "stray"
    shutil.copytree(fused_pack, stray)
    shutil.copyfile(art_pack / "article_events.parquet", stray / "article_events.parquet")
    assert read_optional_table(stray, "article_events") is None         # not listed: never read
    gone = tmp_path / "gone"
    shutil.copytree(art_pack, gone)
    (gone / "amendment_parses.parquet").unlink()
    with pytest.raises(PackError, match="amendment_parses.parquet missing"):
        read_optional_table(gone, "amendment_parses")
    assert verify(gone) == ["amendment_parses.parquet: missing"]


def test_a_changed_article_file_fails_verification(art_pack, tmp_path) -> None:
    copy = tmp_path / "copy"
    shutil.copytree(art_pack, copy)
    _events(copy).head(3).write_parquet(copy / "article_events.parquet")
    assert verify(copy) == ["article_events.parquet: checksum differs from the manifest"]
    with pytest.raises(PackError, match="checksum"):
        ValidityIndex.load(copy, verify=True)


def test_every_profile_loads_and_ignores_the_files(art_pack, plain_pack) -> None:
    for profile in read_manifest(art_pack)["profiles"]:
        a, b = ValidityIndex.load(art_pack, profile=profile), ValidityIndex.load(plain_pack, profile=profile)
        assert set(a.docs) == set(b.docs) and len(a.events) == len(b.events)
        for d in ("L59", "vbpl:G1", "400", "T16-1"):
            if d in a.docs:
                assert a.state(d, ON).state == b.state(d, ON).state


def test_overlay_carries_the_files_and_equals_a_build_with_both(art_pack, group_inputs, texts_dir, tmp_path) -> None:
    own = _write(ROWS, tmp_path / "own.csv")
    ov = build_overlay(art_pack, own, metadata_as_of="2026-12-01", out_dir=tmp_path / "ov", count_on=ON)
    m = read_manifest(ov.path)
    assert list(m["files"]) == [*FILES, *OPTIONAL_FILES] and verify(ov.path) == []
    assert ov.path.name.startswith(f"{art_pack.name}+meta-")
    for f in OPTIONAL_FILES:
        assert (ov.path / f).read_bytes() == (art_pack / f).read_bytes()
    built = _build(group_inputs, tmp_path / "built", texts_dir=texts_dir, parse=fake_parse, metadata=own,
                   metadata_as_of="2026-12-01")
    assert built.name.startswith(f"{art_pack.name}+meta-")              # +art before +meta, as the overlay names it
    for table in ("documents", "events", "articles"):
        assert_frame_equal(read_table(ov.path, table), read_table(built, table))
    for table in ("article_events", "amendment_parses"):
        a, b = read_optional_table(ov.path, table), read_optional_table(built, table)
        assert a is not None and b is not None
        assert_frame_equal(a, b)
    mb = read_manifest(built)
    for key in ("format_version", "profiles", "default_profile", "snapshots", "sources", "evidence_included",
                "drift", "state_counts"):
        assert m[key] == mb[key], key
    strip = {"seconds": 0}
    assert {**m["stats"]["articles"], **strip} == {**mb["stats"]["articles"], **strip}
    assert m["files"] == mb["files"]


def test_cli_info_and_doctor_report_the_coverage(art_pack, capsys) -> None:
    assert main(["pack", "info", str(art_pack)]) == 0
    out = capsys.readouterr().out
    line = next(x for x in out.splitlines() if "article events:" in x)
    assert ("15 changes (added 2, amended 4, repealed 8, wording 1) from 19 of" in line
            and "no_text 44" in line and "parsed 9" in line and f"method {METHOD}" in line)
    assert main(["doctor", "--pack", str(art_pack), "--no-load", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    check = next(c for c in r["checks"] if c["check"] == "article events")
    assert check["status"] == "info" and "15 changes" in check["detail"]
    assert r["articles"]["changes"] == 15 and r["articles"]["statuses"]["parsed"] == 9
    assert main(["doctor", "--pack", str(art_pack)]) == 0
    assert "INFO  article events" in capsys.readouterr().out


def test_the_summary_is_counted_from_the_files_when_the_manifest_lacks_it(art_pack, tmp_path, capsys) -> None:
    copy = tmp_path / "copy"
    shutil.copytree(art_pack, copy)
    m = read_manifest(copy)
    del m["stats"]["articles"]
    (copy / "manifest.json").write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    assert main(["pack", "info", str(copy)]) == 0
    assert "15 changes (added 2, amended 4, repealed 8, wording 1) from" in capsys.readouterr().out


def test_an_unreadable_article_file_is_reported_not_fatal(art_pack, tmp_path, capsys) -> None:
    copy = tmp_path / "copy"
    shutil.copytree(art_pack, copy)
    m = read_manifest(copy)
    del m["stats"]["articles"]
    (copy / "manifest.json").write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    (copy / "article_events.parquet").write_bytes(b"not parquet")
    _restamp(copy)
    assert main(["pack", "info", str(copy)]) == 0
    assert "article events: unreadable" in capsys.readouterr().out
    assert main(["doctor", "--pack", str(copy), "--no-load", "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert next(c for c in r["checks"] if c["check"] == "article events")["status"] == "warn"


def test_an_overlay_that_lost_the_files_says_so(art_pack, tmp_path, capsys) -> None:
    """An overlay made by a version that does not know the files (0.3.2 copies FILES only, and the base's sources
    and stats): the manifest names the texts but lists no article file; the tools say to rebuild it."""
    copy = tmp_path / "old-overlay"
    shutil.copytree(art_pack, copy)
    m = read_manifest(copy)
    for f in OPTIONAL_FILES:
        (copy / f).unlink()
        del m["files"][f]
    (copy / "manifest.json").write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    assert verify(copy) == [] and read_optional_table(copy, "article_events") is None
    assert main(["pack", "info", str(copy)]) == 0
    assert "lists no article-level file" in capsys.readouterr().out
    assert main(["doctor", "--pack", str(copy), "--no-load", "--json"]) == 0
    check = next(c for c in json.loads(capsys.readouterr().out)["checks"] if c["check"] == "article events")
    assert check["status"] == "warn" and "rebuild the overlay" in check["detail"]


def test_diff_counts_article_events_added_and_removed(art_pack, plain_pack, capsys) -> None:
    d = diff_packs(plain_pack, art_pack, on=ON)
    assert d["documents"]["added"] == d["documents"]["removed"] == 0 and d["states"]["changed"] == 0
    # the changes (as the manifest counts them); D10's evidence rows are counted apart (pack diff)
    assert d["article_events"] == {"old": 0, "new": 15, "added": 15, "removed": 0,
                                   "added_by_op": {"added": 2, "amended": 4, "repealed": 8, "wording": 1},
                                   "removed_by_op": {},
                                   "evidence": {"old": 0, "new": 2, "added": 2, "removed": 0}}
    assert "- Article events: 0 → 15 (+15 / -0); added: added 2, amended 4, repealed 8, wording 1" in diff_markdown(d)
    back = diff_packs(art_pack, plain_pack, on=ON)["article_events"]
    assert (back["added"], back["removed"], back["removed_by_op"]["repealed"]) == (0, 15, 8)
    assert diff_packs(art_pack, art_pack, on=ON)["article_events"]["added"] == 0
    assert "article_events" not in diff_packs(plain_pack, plain_pack, on=ON)
    assert main(["pack", "gate", str(plain_pack), str(art_pack), "--on", ON, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["diff"]["article_events"]["added"] == 15


# --------------------------------------------------------------------------------------- publishing
def test_a_clean_pack_with_the_files_is_publishable_and_travels_whole(art_pack, tmp_path) -> None:
    files = D.write_release(art_pack, tmp_path / "release")
    D.pull(art_pack.name, base=(tmp_path / "release").as_uri(), packs_dir=tmp_path / "pulled")
    pulled = tmp_path / "pulled" / art_pack.name
    assert verify(pulled) == [] and files[0].is_file()
    for f in OPTIONAL_FILES:
        assert (pulled / f).read_bytes() == (art_pack / f).read_bytes()


LONG = "khoản 2 Điều 5 được sửa đổi, bổ sung như sau đây nhé"     # invented: a sentence where a number belongs


def _tampered(art_pack: Path, tmp_path: Path, table: str, change) -> Path:
    copy = tmp_path / "copy"
    shutil.copytree(art_pack, copy)
    t = read_optional_table(copy, table)
    assert t is not None
    change(t).write_parquet(copy / f"{table}.parquet")
    _restamp(copy)
    return copy


@pytest.mark.parametrize(("table", "change", "message"), [
    ("article_events", lambda t: t.with_columns(pl.lit("Điều 6. Nội dung mẫu").alias("note")),
     "column(s) outside the article-level contract: note"),
    ("article_events", lambda t: t.with_columns(pl.lit(LONG).alias("article_no")),
     f"holds a value of {len(LONG)} characters"),
    ("article_events", lambda t: t.with_columns(pl.lit("bãi bỏ").alias("op")), "value(s) of op are not of the form"),
    ("article_events", lambda t: t.with_columns(pl.lit("no-such-doc").alias("affected_doc_id")),
     "17 value(s) of affected_doc_id are not documents of this pack"),        # every row, evidence rows too
    ("article_events", lambda t: t.with_columns(pl.lit("x:1").alias("change_id")), "change_id value(s) are not"),
    ("article_events", lambda t: t.with_columns(pl.lit(None, dtype=pl.Utf8).alias("op")), "empty value(s) in op"),
    ("article_events", lambda t: t.drop("method"), "lacks method"),
    ("amendment_parses", lambda t: t.with_columns(pl.col("n_changes").cast(pl.Utf8)), "n_changes is String"),
    ("amendment_parses", lambda t: t.with_columns(pl.lit("rất tốt").alias("status")), "value(s) of status"),
])
def test_the_text_guard_refuses_what_is_not_ids_numbers_codes_or_dates(art_pack, tmp_path, table, change,
                                                                        message) -> None:
    pack = _tampered(art_pack, tmp_path, table, change)
    with pytest.raises(D.DistributionError) as e:
        D.write_release(pack, tmp_path / "release")
    assert message in str(e.value) and "never text" in str(e.value)
    assert not (tmp_path / "release").exists() or not any((tmp_path / "release").iterdir())


def test_ids_longer_than_the_text_limit_pass_when_they_are_the_packs_documents(art_pack, tmp_path) -> None:
    """vbpl.vn ids reach 41 characters (vbpl: and a UUID): an id column is checked against the documents instead."""
    long_id = "vbpl:" + "0" * 36
    copy = tmp_path / "copy"
    shutil.copytree(art_pack, copy)
    docs = read_table(copy, "documents")
    docs.with_columns(pl.when(pl.col("doc_id") == "vbpl:G1").then(pl.lit(long_id)).otherwise(pl.col("doc_id"))
                      .alias("doc_id")).write_parquet(copy / "documents.parquet")
    for table, col in (("article_events", "affected_doc_id"), ("amendment_parses", "affected_doc_id")):
        t = read_optional_table(copy, table)
        assert t is not None
        t.with_columns(pl.col(col).replace("vbpl:G1", long_id)).write_parquet(copy / f"{table}.parquet")
    _restamp(copy)
    assert AE.publish_problems(copy, OPTIONAL_FILES) == []
    assert AE.publish_problems(copy, ["documents.parquet"]) == ["documents.parquet: not an article-level file"]


# ----------------------------------------------------------------------------------- a pack without them
def test_a_pack_without_the_files_works_everywhere_as_before(fused_pack, tmp_path, capsys) -> None:
    m = read_manifest(fused_pack)
    assert list(m["files"]) == list(FILES) and "articles" not in m["stats"]
    assert main(["pack", "info", str(fused_pack)]) == 0
    assert "article events: none (built without --texts" in capsys.readouterr().out
    assert main(["doctor", "--pack", str(fused_pack), "--json"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["articles"] is None and "none: built without --texts" in next(
        c["detail"] for c in r["checks"] if c["check"] == "article events")
    assert "article_events" not in diff_packs(fused_pack, fused_pack, on=ON)
    D.write_release(fused_pack, tmp_path / "release")
    ov = build_overlay(fused_pack, _write(ROWS, tmp_path / "own.csv"), metadata_as_of="2026-12-01",
                       out_dir=tmp_path / "ov", count_on=ON)
    assert list(read_manifest(ov.path)["files"]) == list(FILES)
    assert not any((ov.path / f).exists() for f in OPTIONAL_FILES)


def test_a_rebuild_without_texts_under_the_same_name_leaves_no_stale_file(group_inputs, texts_dir, tmp_path) -> None:
    first = _build(group_inputs, tmp_path, texts_dir=texts_dir, parse=fake_parse, name="same")
    assert all((first / f).is_file() for f in OPTIONAL_FILES)
    again = _build(group_inputs, tmp_path, name="same")
    assert again == first and not any((again / f).exists() for f in OPTIONAL_FILES)
    assert list(read_manifest(again)["files"]) == list(FILES) and verify(again) == []


def test_without_vileon_acting_documents_nothing_is_read(tmp_path) -> None:
    """A pack whose events have no ViLeOn acting document reads no text: every pair is no_text."""
    docs = _frame([{"doc_id": "vbpl:1", "number_key": "1/2031/TT-BXX", "doc_type": "Thông tư"},
                   {"doc_id": "vbpl:2", "number_key": "2/2031/TT-BXX", "doc_type": "Thông tư"}])
    events = pl.DataFrame({"acting_doc_id": ["vbpl:2"], "affected_doc_id": ["vbpl:1"], "kind": ["amended"]})
    calls: list[str] = []

    def parse(text: str) -> ParseResult:
        calls.append(text)
        return ParseResult(())

    art = AE.build_article_events(docs, events, AE.text_shards(write_texts(tmp_path)), parse=parse)
    assert calls == [] and art.events.height == 0 and art.stats["method"] == "unknown"
    assert art.parses.rows() == [("vbpl:2", "vbpl:1", "no_text", 0, "unknown")]


def test_empty_ids_in_the_tables_are_left_out(tmp_path) -> None:
    docs = _frame([{"doc_id": "500", "number_key": "5/2025/TT-BMA", "vileon_id": "500"},
                   {"doc_id": "400", "number_key": "4/2024/TT-BMA", "vileon_id": "400"},
                   {"doc_id": None, "number_key": "4/2024/TT-BMA"}])
    events = pl.DataFrame({"acting_doc_id": ["500", None, "500"], "affected_doc_id": ["400", "400", None],
                           "kind": ["amended", "amended", "amended"]}, schema={c: pl.Utf8 for c in
                                                                              ("acting_doc_id", "affected_doc_id", "kind")})
    art = AE.build_article_events(docs, events, AE.text_shards(write_texts(tmp_path)), parse=fake_parse)
    assert art.parses.rows() == [("500", "400", "parsed", 4, METHOD)] and art.stats["acting_documents"] == 1


def test_a_vileon_only_pack_with_texts(group_inputs, texts_dir, tmp_path) -> None:
    kg, _ = group_inputs
    p = build_pack(vileon_dir=kg, out_dir=tmp_path, count_on=ON, texts_dir=texts_dir, parse=fake_parse)
    m = read_manifest(p)
    assert m["name"] == f"vileon-2.0.0+art-{REVISION[:7]}" and m["profiles"] == ["vileon"]
    assert [s["name"] for s in m["sources"]] == ["vileon", "texts"] and verify(p) == []
    parses = _parses(p)
    assert parses[("500", "400")] == ("parsed", 4) and ("vbpl:L10", "vbpl:L8") not in parses   # no vbpl.vn events
    assert not [p for p in parses if p[0] == "A59"]          # its only event is vbpl.vn's: not an acting document
    assert read_manifest(p)["stats"]["articles"]["act_groups_multi"] == 0


def test_reason_codes_that_are_not_codes_never_reach_the_manifest(tmp_path) -> None:
    docs = _frame([{"doc_id": "500", "number_key": "5/2025/TT-BMA", "vileon_id": "500"},
                   {"doc_id": "400", "number_key": "4/2024/TT-BMA", "vileon_id": "400"}])
    events = pl.DataFrame({"acting_doc_id": ["500"], "affected_doc_id": ["400"], "kind": ["amended"]})
    result = ParseResult((T("4/2024/TT-BMA", C("1", "2"), unparsed=("annex", "Điều 5 được sửa đổi như sau", None)),))
    art = AE.build_article_events(docs, events, AE.text_shards(write_texts(tmp_path)), parse=lambda text: result)
    assert art.stats["unparsed_by_reason"] == {"annex": 1, AE.INVALID_REASON: 2}      # GOLD-2: no near twin
    assert art.parses.rows() == [("500", "400", "partial", 1, METHOD)]


def test_a_parser_method_that_is_not_a_short_code_fails(tmp_path) -> None:
    docs = _frame([{"doc_id": "500", "number_key": "5/2025/TT-BMA", "vileon_id": "500"},
                   {"doc_id": "400", "number_key": "4/2024/TT-BMA", "vileon_id": "400"}])
    events = pl.DataFrame({"acting_doc_id": ["500"], "affected_doc_id": ["400"], "kind": ["amended"]})
    with pytest.raises(PackError, match="is not a short code"):
        AE.build_article_events(docs, events, AE.text_shards(write_texts(tmp_path)),
                                parse=lambda text: ParseResult((), method="a parser with a long sentence for a name"))


# ------------------------------------------------------------------------------ D1: the attached flag
@dataclass(frozen=True)
class AttachedChange:
    """The parser's ParsedChange with its last field, ``attached`` (D1): a unit of a regulation issued with the
    target ("Quy chế … ban hành kèm theo …"), whose articles share their numbers with the target's own first ones."""

    article_no: str
    clause: str | None = None
    point: str | None = None
    op: str = "amended"
    acting_article_no: str | None = None
    effective_date: str | None = None
    attached: object = False


def _attached_build(tmp_path: Path, *changes: object) -> AE.ArticleTables:
    docs = _frame([{"doc_id": "500", "number_key": "5/2025/TT-BMA", "vileon_id": "500"},
                   {"doc_id": "400", "number_key": "4/2024/TT-BMA", "vileon_id": "400"}])
    events = pl.DataFrame({"acting_doc_id": ["500"], "affected_doc_id": ["400"], "kind": ["amended"]})
    result = ParseResult((T("4/2024/TT-BMA", *changes),))         # type: ignore[arg-type]
    return AE.build_article_events(docs, events, AE.text_shards(write_texts(tmp_path)), parse=lambda text: result)


def test_a_unit_of_an_attached_regulation_is_a_change_with_its_flag(tmp_path) -> None:
    art = _attached_build(tmp_path, AttachedChange("2", "1", op="repealed", attached=True),
                          AttachedChange("2", "1", op="repealed"),                 # the document's own Điều 2: kept too
                          AttachedChange("9", attached=True), C("3"))             # a parser without the field: false
    rows = art.events.select("article_no", "clause", "op", "attached").rows()
    assert rows == [("2", "1", "repealed", True), ("2", "1", "repealed", False), ("9", None, "amended", True),
                    ("3", None, "amended", False)]
    assert art.stats["attached"] == 2 and art.stats["dropped_duplicate"] == 0
    assert art.parses.rows() == [("500", "400", "parsed", 4, METHOD)]          # every instruction read: parsed
    assert art.events.schema == pl.Schema(AE.SCHEMAS["article_events"])


def test_the_attached_flag_joins_the_duplicate_key_and_never_takes_another_value(tmp_path) -> None:
    art = _attached_build(tmp_path, AttachedChange("2", attached=True), AttachedChange("2", attached=True),
                          AttachedChange("4", attached="yes"), AttachedChange("5", attached=1),
                          AttachedChange("6", attached=None))
    assert art.events.select("article_no", "attached").rows() == [("2", True), ("6", False)]
    assert (art.stats["dropped_duplicate"], art.stats["dropped_invalid"]) == (1, 2)
    assert art.parses.rows() == [("500", "400", "partial", 2, METHOD)]          # invalid changes: not all read


def test_a_pack_with_the_flag_is_publishable_and_one_without_it_still_loads(art_pack, tmp_path) -> None:
    copy = tmp_path / "flagged"
    shutil.copytree(art_pack, copy)
    ev = _events(copy).with_columns(pl.lit(True).alias("attached"))
    ev.write_parquet(copy / "article_events.parquet")
    _restamp(copy)
    assert AE.publish_problems(copy, OPTIONAL_FILES) == []
    older = tmp_path / "older"                     # a pack built before the column existed: readers take it as false
    shutil.copytree(art_pack, older)
    _events(older).drop("attached").write_parquet(older / "article_events.parquet")
    _restamp(older)
    idx = ValidityIndex.load(older)
    assert idx.article_state("400", "1", clause="3", point="b", on="2026-06-01").state == "repealed"


# --------------------------------------------------------------------- REAL-8: links that run backwards
def test_amending_links_whose_acting_act_is_older_are_counted_never_dropped(tmp_path) -> None:
    docs = _frame([{"doc_id": "H814", "number_key": "814/2015/NĐ-CP", "vileon_issue_date": "2015-05-01"},
                   {"doc_id": "A801", "number_key": "801/2019/NĐ-CP", "vileon_issue_date": "2019-12-30"},
                   {"doc_id": "B900", "number_key": "900/2021/NĐ-CP", "vileon_issue_date": "2021-03-01"}])
    events = pl.DataFrame({"acting_doc_id": ["H814", "B900", "H814"], "affected_doc_id": ["A801", "A801", "A801"],
                           "kind": ["amended", "amended", "partially_repealed"], "source": ["vbpl", "vileon", "vbpl"]})
    art = AE.build_article_events(docs, events, AE.text_shards(write_texts(tmp_path)), parse=fake_parse)
    assert art.stats["amending_issued_earlier"] == {"pairs": 1, "by_source": {"vbpl": 1}}
    assert {(a, f) for a, f, *_ in art.parses.rows()} == {("H814", "A801"), ("B900", "A801")}
