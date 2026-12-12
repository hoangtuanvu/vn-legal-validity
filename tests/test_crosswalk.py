"""Texts for amending acts without a text by id (article_events.py): a twin's text (an act group's ViLeOn document) and
the header crosswalk (a text whose header gives the act's number, issue date, type and issuer). Precision first: a text
that fits two acts, different texts that fit one act, or another document's own text give no text.

Synthetic data only: invented numbers (years 2031 and later) and names ("tỉnh Mẫu A", "Bộ Mẫu"); the headers imitate
the drafting layout (issuer, motto, number, place and date, type line, title) with hard wraps as the raw texts have.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from tests.synth_texts import REVISION, SHARD_1, TEXTS, write_group_inputs
from tests.test_article_events_pack import ON, C, ParseResult, T, _build, fake_parse
from vn_legal_validity import article_events as AE
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import read_manifest, read_optional_table


def header(number: str, day: str, typ: str = "QUYẾT ĐỊNH", issuer: str = "ỦY BAN NHÂN DÂN\n TỈNH MẪU A",
           place: str = "Mẫu A", title: str = "SỬA ĐỔI MỘT SỐ ĐIỀU CỦA QUY ĐỊNH MẪU", *, motto: bool = True,
           number_line: str = "Số:", body: str = "Điều 1. Nội dung mẫu.") -> str:
    """An invented text: issuer, motto, number line, place and date (``day`` is "dd/mm/yyyy"), type line, title,
    the body; hard-wrapped as the raw texts are ("Số:\\n 11/2032/…", "ngày\\n 05 tháng …")."""
    d, m, y = day.split("/")
    lines = [issuer, "-------", *(["CỘNG HÒA XÃ\n HỘI CHỦ NGHĨA VIỆT NAM", "Độc lập - Tự do - Hạnh phúc",
                                    "---------------"] if motto else []),
             f"{number_line}\n {number}", f"{place}, ngày\n {d} tháng {m} năm {y}", typ, title,
             "Căn cứ Luật Mẫu ngày 01 tháng 01 năm 2030;", body]
    return "\n".join(lines)


# ----------------------------------------------------------------------------------------------- header facts
def test_a_header_gives_number_date_type_and_issuer() -> None:
    f = AE.header_facts(header("11/2032/QĐ-UBND", "05/03/2032"))
    assert f == AE.HeaderFacts("11/2032/QD-UBND", "2032-03-05", "quyết định", "ỦY BAN NHÂN DÂN TỈNH MẪU A")
    assert AE.header_key(header("11/2032/QĐ-UBND", "05/03/2032")) == "11/2032/QD-UBND"


@pytest.mark.parametrize(("typ", "family"), [
    ("LUẬT\nMẪU NHÓM", "luật"), ("BỘ LUẬT\nMẪU", "luật"), ("NGHỊ QUYẾT", "nghị quyết"), ("PHÁP LỆNH", "pháp lệnh"),
    ("THÔNG TƯ LIÊN TỊCH", "thông tư"), ("THÔNG TƯ", "thông tư"), ("NGHỊ ĐỊNH", "nghị định"), ("CHỈ THỊ", "chỉ thị"),
    ("Ý KIẾN", None)])
def test_the_type_line_gives_the_family(typ, family) -> None:
    f = AE.header_facts(header("3/2032/QH16", "17/06/2032", typ, issuer="QUỐC HỘI", place="Hà Nội", title=""))
    assert f is not None and f.family == family and f.key == "3/2032/QH16"


def test_a_law_number_line_and_pdf_artefacts_are_read() -> None:
    law = header("3/2032/QH16", "17/06/2032", "LUẬT", issuer="QUỐC HỘI", number_line="Luật số:")
    assert AE.header_facts(law) == AE.HeaderFacts("3/2032/QH16", "2032-06-17", "luật", "QUỐC HỘI")
    # "S ố:", a number with spaced digits, a day with spaced digits, split syllables and a stray letter in the issuer
    odd = header("1 56 /2032/NĐ-CP", "0 5/04/2032", "NGHỊ ĐỊNH", issuer="eCHÍNH PH Ủ", number_line="S ố:")
    f = AE.header_facts(odd)
    assert f is not None and (f.key, f.issued, f.family) == ("156/2032/ND-CP", "2032-04-05", "nghị định")
    assert f.issuer == "CHÍNH PHỦ" and AE.header_key(odd) == "156/2032/ND-CP"
    split = AE.header_facts(header("7/2032/NQ-HĐND", "01/02/2032", "NGHỊ QUYẾT", issuer="HỘI Đ Ồ NG NHÂN DÂN TỈNH MẪU A"))
    assert split is not None and split.issuer == "HỘI ĐỒNG NHÂN DÂN TỈNH MẪU A"


@pytest.mark.parametrize("text", [
    # a standard issued with a decision cites the decision's number: not the text's own
    "TIÊU CHUẨN NGÀNH MẪU 12:2032\nCỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM\n(Ban hành kèm theo Quyết định số: 11/2032/QĐ-BMU "
    "ngày 05 tháng 3 năm 2032 của Bộ trưởng Bộ Mẫu)\nChương I. QUY ĐỊNH CHUNG",
    header("11/2032/QĐ-UBND", "05/03/2032", motto=False),             # no motto: not a document's own header
    "Số: 11/2032/QĐ-UBND\nỦY BAN NHÂN DÂN TỈNH MẪU A\nCỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM\nMẫu A, ngày 05 tháng 3 năm 2032",
    "ỦY BAN NHÂN DÂN TỈNH MẪU A\nCỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM\nQUYẾT ĐỊNH\nCăn cứ Quyết định số: 3/2031/QĐ-UBND;",
    "", "THE MINISTRY OF SAMPLES\nSOCIALIST REPUBLIC OF VIET NAM\nNo. 11/2032/TT-BMU\nHanoi, March 5, 2032",
])
def test_a_text_without_a_number_of_its_own_gives_no_facts(text) -> None:
    assert AE.header_facts(text) is None


def test_a_date_in_the_body_is_never_the_issue_date() -> None:
    """The header ends where the body begins ("Căn cứ …"): a header without a date gives none."""
    text = "BỘ MẪU\nCỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM\nSố: 4/2032/TT-BMU\nTHÔNG TƯ\nCăn cứ Luật Mẫu ngày 01 tháng 01 năm 2030;"
    f = AE.header_facts(text)
    assert f is not None and f.issued is None and f.family == "thông tư"


@pytest.mark.parametrize(("written", "key"), [
    ("Số: 29/2031/QĐ-UBND", "29/2031/QD-UBND"), ("số 29/2031/QĐ-UBND", "29/2031/QD-UBND"),
    ("029/2031/QĐ- UBND", "29/2031/QD-UBND"), ("12/TTLB", "12/TTLB"), (None, None), ("", None)])
def test_number_key(written, key) -> None:
    assert AE.number_key(written) == key


def test_crosswalk_families() -> None:
    assert AE.crosswalk_family("Bộ luật") == AE.crosswalk_family("Luật") == "luật"
    assert AE.crosswalk_family("Thông tư liên tịch") == AE.crosswalk_family("Thông tư liên bộ") == "thông tư"
    assert AE.crosswalk_family("Nghị quyết liên tịch") == "nghị quyết" and AE.crosswalk_family(None) is None


# --------------------------------------------------------------------------------------------- the matcher
def _xw(*texts: tuple[str, str]) -> AE.Crosswalk:
    xw = AE.Crosswalk()
    for text_id, text in texts:
        facts = AE.header_facts(text)
        assert facts is not None
        xw.add(text_id, facts, AE._digest(text))
    return xw


A = header("11/2032/QĐ-UBND", "05/03/2032")
B = header("11/2032/QĐ-UBND", "05/03/2032", issuer="ỦY BAN NHÂN DÂN TỈNH MẪU B", place="Mẫu B")


def test_a_local_number_needs_the_same_body() -> None:
    xw = _xw(("t-a", A), ("t-b", B))
    assert xw.match("11/2032/QD-UBND", "2032-03-05", "quyết định", "UBND tỉnh Mẫu A") == ("t-a", "match")
    assert xw.match("11/2032/QD-UBND", "2032-03-05", "quyết định", "Ủy ban nhân dân tỉnh Mẫu B") == ("t-b", "match")
    assert xw.match("11/2032/QD-UBND", "2032-03-05", "quyết định", "UBND tỉnh Mẫu C") == (None, "none")
    assert xw.match("11/2032/QD-UBND", "2032-03-05", "quyết định", "Ủy ban nhân dân") == (None, "none")  # names none
    assert xw.match("11/2032/QD-UBND", "2032-03-05", "quyết định", None) == (None, "none")
    assert xw.match("11/2032/QD-UBND", "2032-03-06", "quyết định", "UBND tỉnh Mẫu A") == (None, "none")  # another day


def test_a_number_without_a_type_code_needs_the_same_family() -> None:
    law = header("9/2032/QH16", "17/06/2032", "LUẬT", issuer="QUỐC HỘI", place="Hà Nội")
    res = header("9/2032/QH16", "17/06/2032", "NGHỊ QUYẾT", issuer="QUỐC HỘI", place="Hà Nội")
    xw = _xw(("t-law", law), ("t-res", res))
    assert xw.match("9/2032/QH16", "2032-06-17", "luật", "Quốc hội") == ("t-law", "match")
    assert xw.match("9/2032/QH16", "2032-06-17", "nghị quyết", "Quốc hội") == ("t-res", "match")
    assert xw.match("9/2032/QH16", "2032-06-17", None, "Quốc hội") == (None, "none")


def test_a_number_with_a_type_code_needs_no_other_family() -> None:
    circ = header("4/2032/TT-BMU", "02/02/2032", "THÔNG TƯ", issuer="BỘ MẪU", place="Hà Nội")
    xw = _xw(("t-c", circ))
    assert xw.match("4/2032/TT-BMU", "2032-02-02", "thông tư", "Bộ Mẫu") == ("t-c", "match")
    assert xw.match("4/2032/TT-BMU", "2032-02-02", None, None) == ("t-c", "match")
    assert xw.match("4/2032/TT-BMU", "2032-02-02", "chỉ thị", "Bộ Mẫu") == (None, "none")      # another family
    assert xw.match("4/2032/TT-BMU", "2032-02-02", "thông tư", "Bộ Khác") == (None, "none")    # another body


def test_copies_of_one_text_are_one_text_and_different_texts_are_ambiguous() -> None:
    copy = A.replace("\n", "\n  ")                       # the same text but for white space (a translation page's copy)
    assert _xw(("90", copy), ("100", A), ("80000", A)).match(
        "11/2032/QD-UBND", "2032-03-05", "quyết định", "UBND tỉnh Mẫu A") == ("90", "copies")    # the smallest id
    other = A.replace("Nội dung mẫu", "Nội dung khác")
    assert _xw(("t-1", A), ("t-2", other)).match(
        "11/2032/QD-UBND", "2032-03-05", "quyết định", "UBND tỉnh Mẫu A") == (None, "ambiguous")


def test_the_index_keeps_the_first_row_of_an_id_and_only_dated_texts() -> None:
    xw = AE.Crosswalk()
    f = AE.header_facts(A)
    assert f is not None
    assert xw.add("t", f, "d1") and not xw.add("t", f, "d2") and len(xw) == 1
    assert not xw.add("u", AE.HeaderFacts(f.key, None, f.family, f.issuer), "d3")


# ------------------------------------------------------------------------------------------- the build
COLS = ("doc_id", "vbpl_id", "vileon_id", "number", "number_key", "vbpl_key", "doc_type", "title", "title_core",
        "issuer", "vileon_issue_date", "vbpl_issue_date", "vileon_effective_date", "vbpl_effective_date")


def vdoc(doc_id: str, number: str, issued: str, typ: str, effective: str | None = None) -> dict:
    """A ViLeOn document (its text id is its doc_id)."""
    return {"doc_id": doc_id, "vileon_id": doc_id, "number": number, "number_key": AE.number_key(number),
            "doc_type": typ, "vileon_issue_date": issued, "vileon_effective_date": effective}


def bdoc(vid: str, number: str, issued: str, typ: str, issuer: str, effective: str | None = None) -> dict:
    """A vbpl.vn row the pack holds alone (doc_id vbpl:<id>, no text by id)."""
    return {"doc_id": f"vbpl:{vid}", "vbpl_id": vid, "number": number, "vbpl_key": AE.number_key(number),
            "doc_type": typ, "issuer": issuer, "vbpl_issue_date": issued, "vbpl_effective_date": effective}


DOCS = [
    # amended documents
    bdoc("F1", "5/2031/QĐ-UBND", "2031-01-10", "Quyết định", "UBND tỉnh Mẫu A"),
    vdoc("F2", "7/2031/NĐ-CP", "2031-02-01", "Nghị định"), vdoc("F3", "8/2031/TT-BMU", "2031-03-01", "Thông tư"),
    vdoc("F9", "2/2031/QH16", "2031-06-17", "Luật"),
    # X1: a province's decision found by its header, beside another province's decision of the same number and day
    bdoc("X1", "Số: 11/2032/QĐ-UBND", "2032-03-05", "Quyết định", "UBND tỉnh Mẫu A", "2032-03-20"),
    # X2: a vbpl.vn row whose act also is a ViLeOn document (Y2) that amends nothing itself: Y2's text
    bdoc("X2", "12/2032/NĐ-CP", "2032-04-01", "Nghị định", "Chính phủ", "2032-05-01"),
    vdoc("Y2", "12/2032/NĐ-CP", "2032-04-01", "Nghị định", "2032-05-15"),
    # X3: the same, the ViLeOn document (Y3) amending too: one parse, under Y3
    bdoc("X3", "13/2032/TT-BMU", "2032-04-02", "Thông tư", "Bộ Mẫu"),
    vdoc("Y3", "13/2032/TT-BMU", "2032-04-02", "Thông tư", "2032-06-01"),
    # X4: two different texts fit; X5 and X6: one number and day of two bodies (two acts) and one text fits both
    bdoc("X4", "14/2032/TT-BMU", "2032-05-01", "Thông tư", "Bộ Mẫu"),
    bdoc("X5", "15/2032/TT-BMU", "2032-05-02", "Thông tư", "Bộ Mẫu"),
    bdoc("X6", "15/2032/TT-BMU", "2032-05-02", "Thông tư", "Bộ Khác"),
    # X7: the text that fits is another pack document's own (Y7, which ViLeOn numbers otherwise)
    bdoc("X7", "16/2032/QĐ-BMU", "2032-05-03", "Quyết định", "Bộ Mẫu"),
    vdoc("Y7", "61/2032/QĐ-BMU", "2032-05-03", "Quyết định"),
    # X8: repeals a document wholly (no amending event): never looked up; X9: a law beside a resolution of its number
    bdoc("X8", "18/2032/QĐ-UBND", "2032-05-04", "Quyết định", "UBND tỉnh Mẫu A"),
    bdoc("X9", "9/2032/QH16", "2032-06-17", "Luật", "Quốc hội", "2033-01-01"),
    # X10: no text anywhere; X11: two copies of its text
    bdoc("X10", "20/2032/QĐ-UBND", "2032-05-05", "Quyết định", "UBND tỉnh Mẫu A"),
    bdoc("X11", "21/2032/QĐ-UBND", "2032-05-06", "Quyết định", "UBND tỉnh Mẫu A"),
]
EVENTS = [("vbpl:X1", "vbpl:F1", "amended"), ("vbpl:X2", "F2", "amended"), ("Y3", "F3", "amended"),
          ("vbpl:X3", "F3", "partially_repealed"), ("vbpl:X4", "vbpl:F1", "amended"),
          ("vbpl:X5", "vbpl:F1", "amended"), ("vbpl:X6", "vbpl:F1", "amended"), ("vbpl:X7", "vbpl:F1", "amended"),
          ("vbpl:X8", "vbpl:F1", "repealed"), ("vbpl:X9", "F9", "amended"), ("vbpl:X10", "vbpl:F1", "amended"),
          ("vbpl:X11", "vbpl:F1", "amended")]
BMU = {"issuer": "BỘ MẪU", "place": "Hà Nội", "typ": "THÔNG TƯ"}
SHARD_TEXTS = [
    ("t-x1", header("11/2032/QĐ-UBND", "05/03/2032")),
    ("t-x1b", header("11/2032/QĐ-UBND", "05/03/2032", issuer="ỦY BAN NHÂN DÂN TỈNH MẪU B", place="Mẫu B")),
    ("Y2", header("12/2032/NĐ-CP", "01/04/2032", "NGHỊ ĐỊNH", issuer="CHÍNH PHỦ", place="Hà Nội")),
    ("Y3", header("13/2032/TT-BMU", "02/04/2032", **BMU)),
    ("t-x4a", header("14/2032/TT-BMU", "01/05/2032", **BMU)),
    ("t-x4b", header("14/2032/TT-BMU", "01/05/2032", **BMU, body="Điều 1. Nội dung khác.")),
    ("t-x56", header("15/2032/TT-BMU", "02/05/2032", **{**BMU, "issuer": ""})),
    ("Y7", header("16/2032/QĐ-BMU", "03/05/2032", "QUYẾT ĐỊNH", issuer="BỘ MẪU", place="Hà Nội")),
    ("t-x8", header("18/2032/QĐ-UBND", "04/05/2032")),
    ("t-x9-res", header("9/2032/QH16", "17/06/2032", "NGHỊ QUYẾT", issuer="QUỐC HỘI", place="Hà Nội")),
    ("t-x9-law", header("9/2032/QH16", "17/06/2032", "LUẬT", issuer="QUỐC HỘI", place="Hà Nội")),
]
SHARD_TEXTS_1 = [("t-x11-copy-2", header("21/2032/QĐ-UBND", "06/05/2032").replace("\n", "\n ")),
                 ("t-x11", header("21/2032/QĐ-UBND", "06/05/2032"))]
# what the stand-in parser finds in each text (by its number line)
FOUND = {
    "11/2032/QĐ-UBND": (T("5/2031/QĐ-UBND", C("2", op="repealed", acting_article_no="1"), typ="Quyết định"),),
    "12/2032/NĐ-CP": (T("7/2031/NĐ-CP", C("4", "1", acting_article_no="1"), typ="Nghị định"),),
    "13/2032/TT-BMU": (T("8/2031/TT-BMU", C("3", op="repealed", acting_article_no="1"),
                         C("5", op="added", acting_article_no="1")),),
    "9/2032/QH16": (T("2/2031/QH16", C("6", "2", acting_article_no="1"), typ="Luật"),),
    "21/2032/QĐ-UBND": (T("5/2031/QĐ-UBND", C("7", acting_article_no="2"), typ="Quyết định"),),
}


def parse(text: str) -> ParseResult:
    head = " ".join(text[:300].split())
    number = next((n for n in FOUND if f"Số: {n}" in head), None)
    return ParseResult(FOUND.get(number, ()) if number else ())


def write_shards(root: Path, parts: list[list[tuple[str, str]]]) -> list[Path]:
    root.mkdir(parents=True, exist_ok=True)
    out = []
    for i, part in enumerate(parts):
        p = root / f"documents-{i:05d}-of-{len(parts):05d}.parquet"
        pl.DataFrame({"id": [x for x, _ in part], "vn_text": [t for _, t in part]},
                     schema={"id": pl.Utf8, "vn_text": pl.Utf8}).write_parquet(p)
        out.append(p)
    return out


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> AE.ArticleTables:
    docs = pl.DataFrame([{c: d.get(c) for c in COLS} for d in DOCS], schema={c: pl.Utf8 for c in COLS})
    events = pl.DataFrame(EVENTS, schema={"acting_doc_id": pl.Utf8, "affected_doc_id": pl.Utf8, "kind": pl.Utf8},
                          orient="row")
    shards = write_shards(tmp_path_factory.mktemp("xw-texts"), [SHARD_TEXTS, SHARD_TEXTS_1])
    return AE.build_article_events(docs, events, shards, parse=parse, method="fake-parse-v1")


def _parses(art: AE.ArticleTables) -> dict[tuple[str, str], tuple[str, int]]:
    return {(a, f): (s, n) for a, f, s, n, _ in art.parses.iter_rows()}


def test_every_acting_document_gets_a_route(built) -> None:
    texts = built.stats["texts"]
    assert texts["routes"] == {"by_id": 1, "by_twin": 2, "by_crosswalk": 3, "ambiguous": 4, "none": 2}
    assert texts["sought"] == 10 and built.stats["with_text"] == 6       # X8 amends nothing: not looked up
    xw = texts["crosswalk"]       # the 8 acts the crosswalk looked up (X2 and X3 took their twins' texts)
    assert (xw["match"], xw["copies"], xw["ambiguous"], xw["none"], xw["conflict"]) == (2, 1, 1, 1, 3)
    assert xw["rows_scanned"] == 13 and xw["candidates"] == 12      # every text with a dated header of a wanted number


def test_a_crosswalked_text_gives_the_act_its_changes(built) -> None:
    ev = built.events
    x1 = ev.filter(pl.col("acting_doc_id") == "vbpl:X1").rows(named=True)
    assert [(r["change_id"], r["affected_doc_id"], r["article_no"], r["op"], r["effective_date"]) for r in x1] == [
        ("vbpl:X1:0001", "vbpl:F1", "2", "repealed", "2032-03-20")]     # the act's own effective date
    assert _parses(built)[("vbpl:X1", "vbpl:F1")] == ("parsed", 1)
    # a law found among a resolution of its number and day; copies of one text: the smallest id is read once
    assert ev.filter(pl.col("acting_doc_id") == "vbpl:X9").select("affected_doc_id", "article_no", "clause").rows() \
        == [("F9", "6", "2")]
    assert ev.filter(pl.col("acting_doc_id") == "vbpl:X11")["article_no"].to_list() == ["7"]


def test_a_twin_text_is_parsed_once_for_its_act(built) -> None:
    ev, parses = built.events, _parses(built)
    # Y2 amends nothing itself: its text is X2's, the changes are X2's (X2's own effective date)
    assert ev.filter(pl.col("acting_doc_id") == "vbpl:X2").select("affected_doc_id", "article_no", "clause",
                                                                   "effective_date").rows() == [
        ("F2", "4", "1", "2032-05-01")]
    assert parses[("vbpl:X2", "F2")] == ("parsed", 1) and not ev.filter(pl.col("acting_doc_id") == "Y2").height
    # Y3 amends too: its parse holds the changes; X3 reads the same parse and holds none
    assert ev.filter(pl.col("acting_doc_id") == "Y3")["article_no"].to_list() == ["3", "5"]
    assert ev.filter(pl.col("acting_doc_id") == "vbpl:X3").height == 0
    assert parses[("Y3", "F3")] == ("parsed", 2) and parses[("vbpl:X3", "F3")] == ("parsed", 0)


def test_no_text_rather_than_a_wrong_one(built) -> None:
    parses = _parses(built)
    for acting in ("vbpl:X4", "vbpl:X5", "vbpl:X6", "vbpl:X7", "vbpl:X10"):
        assert parses[(acting, "vbpl:F1")] == ("no_text", 0), acting
        assert built.events.filter(pl.col("acting_doc_id") == acting).height == 0
    assert ("vbpl:X8", "vbpl:F1") not in parses      # a whole repeal is not an amending event: not looked up


def test_the_build_is_deterministic(built, tmp_path) -> None:
    docs = pl.DataFrame([{c: d.get(c) for c in COLS} for d in reversed(DOCS)], schema={c: pl.Utf8 for c in COLS})
    events = pl.DataFrame(list(reversed(EVENTS)), schema={"acting_doc_id": pl.Utf8, "affected_doc_id": pl.Utf8,
                                                          "kind": pl.Utf8}, orient="row")
    again = AE.build_article_events(docs, events, write_shards(tmp_path, [SHARD_TEXTS, SHARD_TEXTS_1]), parse=parse,
                                    method="fake-parse-v1")
    assert again.events.equals(built.events) and again.parses.equals(built.parses)
    assert {k: v for k, v in again.stats.items() if k != "seconds"} == \
        {k: v for k, v in built.stats.items() if k != "seconds"}


def test_an_act_with_its_own_text_is_never_crosswalked(tmp_path) -> None:
    """Y3's own text is its text, though another text's header gives its number and day too."""
    docs = pl.DataFrame([{c: d.get(c) for c in COLS} for d in DOCS if d["doc_id"] in ("Y3", "F3")],
                        schema={c: pl.Utf8 for c in COLS})
    events = pl.DataFrame([("Y3", "F3", "amended")], schema={"acting_doc_id": pl.Utf8, "affected_doc_id": pl.Utf8,
                                                             "kind": pl.Utf8}, orient="row")
    other = ("t-y3", header("13/2032/TT-BMU", "02/04/2032", **{**BMU, "body": "Điều 1. Nội dung khác."}))
    art = AE.build_article_events(docs, events, write_shards(tmp_path, [[*SHARD_TEXTS, other]]), parse=parse)
    texts = art.stats["texts"]
    assert texts["sought"] == 0 and texts["routes"] == {"by_id": 1, "by_twin": 0, "by_crosswalk": 0, "ambiguous": 0,
                                                        "none": 0}
    assert art.events["acting_doc_id"].to_list() == ["Y3", "Y3"] and texts["rows_read"] == 1


# ------------------------------------------------------------------------------- through the pack and the index
L10_TEXT = header("10/2022/QH15", "01/06/2022", "LUẬT", issuer="QUỐC HỘI", place="Hà Nội", title="MẪU B")


def l10_parse(text: str) -> ParseResult:
    if "10/2022/QH15" in " ".join(text[:300].split()):
        return ParseResult((T("8/2018/QH14", C("3", op="repealed", acting_article_no="2"), typ="Luật"),))
    return fake_parse(text)


@pytest.fixture(scope="module")
def l10_pack(tmp_path_factory) -> Path:
    """tests/synth_texts.py's inputs and texts, plus a text for the vbpl.vn law L10 (no ViLeOn document) whose header
    gives its number, date, type and issuer."""
    root = tmp_path_factory.mktemp("l10")
    folder = root / "texts" / REVISION
    folder.mkdir(parents=True)
    rows = [{"id": k, "doc_number": n, "vn_text": t} for k, (n, t) in TEXTS.items()]
    rows.append({"id": "880001", "doc_number": None, "vn_text": L10_TEXT})
    for name, part in (("documents-00000-of-00002.parquet", rows),
                       ("documents-00001-of-00002.parquet",
                        [{"id": k, "doc_number": n, "vn_text": t} for k, (n, t) in SHARD_1.items()])):
        pl.DataFrame(part, schema={"id": pl.Utf8, "doc_number": pl.Utf8, "vn_text": pl.Utf8}).write_parquet(folder / name)
    return _build(write_group_inputs(root / "inputs"), root / "packs", texts_dir=folder, parse=l10_parse)


def test_a_crosswalked_law_answers_article_by_article(l10_pack, capsys) -> None:
    m = read_manifest(l10_pack)
    st = m["stats"]["articles"]
    assert st["texts"]["routes"]["by_crosswalk"] == 1 and st["texts"]["crosswalk"]["match"] == 1
    assert next(s for s in m["sources"] if s["name"] == "texts")["note"] == AE.TEXTS_NOTE
    parses = read_optional_table(l10_pack, "amendment_parses")
    assert parses is not None
    assert parses.filter(pl.col("acting_doc_id") == "vbpl:L10").select("affected_doc_id", "status", "n_changes").rows() \
        == [("vbpl:L8", "parsed", 1)]
    idx = ValidityIndex.load(str(l10_pack))
    v = idx.article_state("vbpl:L8", "3", on="2024-06-01")
    assert v.state == "repealed" and [c.acting_doc_id for c in v.changes] == ["vbpl:L10"]
    assert idx.article_state("vbpl:L8", "3", on="2022-12-31").state != "repealed"     # before L10 takes effect
    assert main(["pack", "info", str(l10_pack)]) == 0
    out = capsys.readouterr().out
    assert "texts by id 19, by twin 0, by crosswalk 1, ambiguous 0, none 110" in out
    assert f"    {AE.TEXTS_NOTE}" in out


def test_without_the_crosswalk_text_the_pair_has_no_text(tmp_path_factory) -> None:
    """The same inputs and texts but L10's: the pair stays no_text, as before (ON is the gate's date)."""
    root = tmp_path_factory.mktemp("l10-none")
    folder = root / "texts" / REVISION
    folder.mkdir(parents=True)
    for name, src in (("documents-00000-of-00002.parquet", TEXTS), ("documents-00001-of-00002.parquet", SHARD_1)):
        pl.DataFrame([{"id": k, "doc_number": n, "vn_text": t} for k, (n, t) in src.items()],
                     schema={"id": pl.Utf8, "doc_number": pl.Utf8, "vn_text": pl.Utf8}).write_parquet(folder / name)
    p = _build(write_group_inputs(root / "inputs"), root / "packs", texts_dir=folder, parse=l10_parse)
    parses = read_optional_table(p, "amendment_parses")
    assert parses is not None and ON
    assert parses.filter(pl.col("acting_doc_id") == "vbpl:L10")["status"].to_list() == ["no_text"]
