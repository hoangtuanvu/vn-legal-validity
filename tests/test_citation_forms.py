"""How citations are read (the citation reader): unit numbers and digits in the fused profiles (D14: RC-7, FZ-10,
FZ-11), profile vileon left exactly as v0.3 read and showed it on every surface (D4: RC-1..RC-4, FZ-12), and the
wording of the lines (DOC-10, DOC-11, DOC-12).

Everything is invented: the world of tests/synth_articles.py (Nghị định 801/2019/NĐ-CP = A801, articles 1-12, its
Điều 6 repealed here by C803 from 2025-01-01; Luật Mẫu Tổ chức 811/2017/QH14 = L811, articles 1-20).
"""

from __future__ import annotations

import json

import pytest

from tests.synth_articles import world_index, world_tables
from vn_legal_validity import citations as C
from vn_legal_validity.adapters._common import describe_amendments, describe_report
from vn_legal_validity.adapters.langchain import stale_note
from vn_legal_validity.citations import (
    extract_text_citations,
    fused_citations,
    normalize_answer,
    split_provision,
)
from vn_legal_validity.commands.audit import audit_rows, summary_markdown
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import read_manifest

ON = "2025-06-01"
A = "Nghị định 801/2019/NĐ-CP"
L = "Luật Mẫu Tổ chức 811/2017/QH14"
EV_C = ("C803", "A801", "amended", "2025-01-01")
OK_C = ("C803", "A801", "parsed")
WIDE = str.maketrans("0123456789", "０１２３４５６７８９")
ARABIC = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


@pytest.fixture(scope="module")
def fused(fused_pack) -> ValidityIndex:
    return world_index(fused_pack, events=[EV_C], parses=[OK_C],
                       changes=[("C803", "A801", "6", None, None, "repealed", "2025-01-01", "52"),
                                ("C803", "A801", "7", "2", None, "amended", "2025-01-01", "52")])


@pytest.fixture(scope="module")
def vileon(fused_pack) -> ValidityIndex:
    return world_index(fused_pack, profile="vileon", events=[EV_C], changes=None, parses=None)


def flags(idx: ValidityIndex, answer: str, on: str = ON) -> list[tuple[str | None, str | None, str]]:
    return [(c.article, c.clause, c.flag) for c in idx.check_answer(answer, on).citations]


# ----------------------------------------------------------------------------------------------- D14: numbers
@pytest.mark.parametrize(("written", "article"), [
    ("6", "6"), ("06", "6"), ("006", "6"), ("Điều 06", "6"), ("６", "6"), ("٠٦", "6"), ("4A", "4a"), ("04a", "4a"),
    ("0", "0"), (6, "6"), (6.0, "6"), ("abc", None), ("1234", None), ("", None),
])
def test_the_fused_profiles_read_an_article_number_canonical(written, article) -> None:
    assert C._f_article(written) == article


def test_clause_and_point_numbers_too_and_profile_vileons_readers_stay_as_in_v03() -> None:
    assert (C._f_clause("02"), C._f_clause("khoản 2A"), C._f_clause("２"), C._f_clause(None)) == ("2", "2a", "2", None)
    assert (C._f_point("Ð"), C._f_point("ð"), C._f_point("A"), C._f_point("a1"), C._f_point("a)"), C._f_point("12")) \
        == ("đ", "đ", "a", "a1", "a", None)
    assert (C._clean_article("06"), C._clean_clause("02"), C._clean_point("a1"), C._clean_point("ð")) == \
        ("06", "02", None, None)


def test_any_unicode_digit_reads_as_its_ascii_digit_one_for_one() -> None:
    raw = f"Theo Điều 6 {A}".translate(WIDE) + " và Điều ٦"
    assert normalize_answer(raw) == f"Theo Điều 6 {A} và Điều 6" and len(normalize_answer(raw)) == len(raw)
    assert C.ascii_digits("không có chữ số") == "không có chữ số" and C.ascii_digits("") == ""


@pytest.mark.parametrize("answer", [
    f"Theo Điều 06 {A}, quy định như sau.", f"Theo Điều 006 {A}, quy định như sau.",
    f"Theo Điều 6 {A}, quy định như sau.".translate(WIDE), f"Theo Điều 6 {A}, quy định như sau.".translate(ARABIC),
    "Trả lời.\n```json\n" + json.dumps({"citations": [{"document": A, "article": "06"}]}) + "\n```",
    "Trả lời.\n```json\n" + json.dumps({"citations": [{"document": A.translate(WIDE), "dieu": "６"}]}) + "\n```",
])
def test_a_repealed_article_written_any_way_is_stale(fused, answer) -> None:
    assert flags(fused, answer) == [("6", None, "article_repealed")]


def test_a_clause_with_a_leading_zero_is_the_clause(fused) -> None:
    assert flags(fused, f"Theo khoản 02 Điều 7 {A}, quy định như sau.") == [("7", "2", "article_amended")]
    assert fused.article_state("A801", "07", clause="02", on=ON).state == "amended"


def test_the_span_starts_at_the_article_as_written(fused) -> None:
    text = f"Theo Điều 06 {A}, quy định như sau."
    [c] = fused.check_answer(text, ON).citations
    assert text[c.start:].startswith("Điều 06") and c.text == A


# ------------------------------------------------------------------------------------------- D14: what stands between
@pytest.mark.parametrize("answer", [
    f"Theo Điều 6 *({A})*, quy định như sau.", f"Theo [Điều 6] {A}, quy định như sau.",
    f"Theo `Điều 6` của `{A}`, quy định như sau.", f"Theo Điều 6 — {A}, quy định như sau.",
    f"Theo Điều 6 \"{A}\", quy định như sau.", f"Theo Điều 6, trong {A}, quy định như sau.",
])
def test_markup_quotes_brackets_dashes_and_connectors_keep_the_article(fused, answer) -> None:
    assert flags(fused, answer) == [("6", None, "article_repealed")]


def test_a_law_named_with_marks_around_its_name(fused) -> None:
    for answer in ("Theo Điều 5 Luật **Mẫu Tổ chức** 2017, quy định như sau.",
                   "Theo Điều 5 **Luật Mẫu Tổ chức**, quy định như sau."):
        [c] = [c for c in fused.check_answer(answer, ON).citations if c.article]
        assert (c.article, c.resolution.doc_id) == ("5", "L811")


@pytest.mark.parametrize("answer", [
    f"Theo Điều 5. {A} quy định như sau.",          # a period: "Điều 5." is a heading, not a citation
    f"Theo Điều 5: {A} quy định như sau.",
    f"Theo Điều 5-7 {A}, quy định như sau.",         # a hyphen range is not read
    f"Theo Điều 5 và {A}, quy định như sau.",
])
def test_what_still_ends_a_reference(fused, answer) -> None:
    assert all(c.article is None for c in fused.check_answer(answer, ON).citations)


def test_units_in_brackets_after_a_law_stay_that_laws_whatever_follows(fused) -> None:
    text = f"Theo {A} (Điều 6) {L}, quy định như sau."
    cited = [(c.article, c.resolution.doc_id) for c in fused.check_answer(text, ON).citations if c.article]
    assert cited == [("6", "A801")]


def test_profile_vileon_reads_these_forms_as_v03(vileon) -> None:
    for answer in (f"Theo Điều 6 **{A}**.", f"Theo Điều 06 {A}.", f"Theo Điều 6 {A}.".translate(WIDE),
                   f"Theo Điều 6 tại {A}.", f"Theo “Điều 6” {A}."):
        report = vileon.check_answer(answer, ON)
        assert [(c.text, c.article) for c in report.citations] == \
            [(r.document, r.article) for r in extract_text_citations(answer)]
        assert all((c.clause, c.point, c.article_validity) == (None, None, None) for c in report.citations)


@pytest.mark.parametrize(("ref", "want"), [
    (f"Điều 6 tại **{A}**", (A, "6", None, None)), (f"Điều 06 {A}".translate(WIDE), (A, "6", None, None)),
    (f"khoản 02 Điều 7 ({A})", (A, "7", "2", None)), (f"“Điều 6” {A}", (A, "6", None, None)),
    ("Điều 6 Luật Mẫu (sửa đổi)", ("Luật Mẫu (sửa đổi)", "6", None, None)),
])
def test_split_provision_reads_the_same_forms(ref, want) -> None:
    assert split_provision(ref) == want


def test_fused_citations_read_the_numbers_canonical() -> None:
    refs = fused_citations(f"Theo điểm Ð khoản 02 Điều 007 {A}.")
    assert [(r.article, r.clause, r.point) for r in refs if r.article] == [("7", "2", "đ")]


# ----------------------------------------------------------------------------------- D4: profile vileon's surfaces
def test_rest_state_never_refuses_what_v03_answered_in_profile_vileon(fused, vileon) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    q = {"ref": A, "on": ON, "clause": "2"}
    old = TestClient(create_app(vileon)).get("/v1/state", params=q)
    assert old.status_code == 200 and old.json()["article"] is None
    assert TestClient(create_app(fused)).get("/v1/state", params=q).status_code == 400     # CONS-12, fused only


def test_rest_state_answers_an_over_long_article_parameter_as_v03_in_profile_vileon(vileon) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    r = TestClient(create_app(vileon)).get("/v1/state", params={"ref": A, "on": ON, "article": "6" * 17})
    assert r.status_code == 200 and r.json()["article"] is None


def test_mcp_pack_info_in_profile_vileon_is_v03s_text(fused, vileon) -> None:
    pytest.importorskip("mcp")
    import anyio

    from vn_legal_validity.adapters.mcp import build_server

    def info(idx: ValidityIndex) -> dict:
        async def go():
            res = await build_server(idx).call_tool("pack_info", {})
            return res.content[0].text if hasattr(res, "content") else res[0][0].text

        return json.loads(anyio.run(go))

    assert not {"article_level", "article_events"} & set(info(vileon))
    assert {"article_level", "article_events"} <= set(info(fused))


def test_the_langchain_note_in_profile_vileon_keeps_v03s_punctuation(vileon) -> None:
    report = vileon.check_answer(f"Theo Điều 99 {L}, quy định như sau.", ON)
    note = stale_note(report, units=False) or ""
    assert "- Luật Mẫu Tổ chức (811/2017/QH14) Điều 99: văn bản không có điều này. Luật Mẫu Tổ chức (811/2017/QH14) " \
           "không có Điều 99.." in note


def test_audit_in_profile_vileon_has_v03s_keys_and_lines(vileon, fused) -> None:
    rows = [{"id": 1, "answer": f"Theo Điều 6 {A}."}, {"id": 2, "answer": f"Theo Điều 99 {L}."}]
    per, s = audit_rows(vileon, rows, text_field="answer", id_field="id", date_field=None, on=ON)
    assert set(s) == {"on", "pack", "data_as_of", "answers", "answers_without_text", "answers_bad_date",
                      "answers_citing", "answers_with_resolved_citation", "answers_stale", "stale_rate", "citations",
                      "resolved_citations", "stale_citations", "citation_stale_rate", "flags", "states"}
    assert set(per[0]) == {"id", "on", "citations", "resolved", "flags", "stale", "stale_citations"}
    md = summary_markdown(s)
    assert md.endswith("Stale: the document had ended, was not yet issued, or was suspended on the answer's date.")
    assert "Article-repealed" not in md and "caution" not in md
    _, fs = audit_rows(fused, rows * 2, text_field="answer", id_field="id", date_field=None, on=ON)
    assert fs["article_level"] is True and "in 0 answers |" in summary_markdown(fs)


# ------------------------------------------------------------------------------------------- labels (RC-2, DOC-10)
def test_the_fused_labels_say_what_the_article_verdict_says(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C],
                      changes=[("C803", "A801", "6", None, None, "repealed", "2025-01-01", "52"),
                               ("C803", "A801", "13", None, None, "added", "2025-01-01", "52")])
    report = idx.check_answer(f"Theo Điều 13 {A} và Điều 99 {L}.", "2024-06-01")
    lines = describe_report(report, idx).splitlines()
    assert lines[1].startswith(f"- Điều 13 {A}: điều, khoản này chưa có tại ngày này. Điều 13 {A} chưa có")
    assert lines[2].startswith(f"- Điều 99 {L}: văn bản không có điều này.")
    mention = idx.check_answer(f"Điều 6 {A} đã bị bãi bỏ từ 2025-01-01.", ON)
    assert "câu trả lời đã nêu rõ điều, khoản này đã bị bãi bỏ" in describe_report(mention, idx)
    ended = idx.check_answer("Bộ luật Lao động 10/2012/QH13 đã được thay thế bởi Bộ luật Lao động 45/2019/QH14.",
                             "2026-12-09")
    assert "văn bản cũ được nhắc kèm văn bản thay thế" in describe_report(ended, idx)       # a document: as v0.3


# ------------------------------------------------------------------------------------------------ DOC-11, DOC-12
def test_a_short_label_drops_a_type_or_so_from_the_number_field_only(fused_pack) -> None:
    import polars as pl

    t = world_tables(fused_pack)
    extra = []
    for doc_id, number, typ in (("vbpl:Z961", "Số: 961/2031/NĐ-CP", "Nghị định"), ("vbpl:Z962", "số:", "Luật"),
                                ("vbpl:Z963", "Quyết định số 963/2031/QĐ-UBND", "Quyết định"),
                                ("vbpl:Z964", ",Số: 964/2031/NQ-HĐND", "Nghị quyết")):
        r = dict.fromkeys(t["documents"].schema)
        r.update({"doc_id": doc_id, "source": "vbpl", "vbpl_id": doc_id[5:], "number": number, "doc_type": typ,
                  "title": "Văn bản mẫu", "vbpl_issue_date": "2031-03-01", "vbpl_status": "Còn hiệu lực"})
        extra.append(r)
    t["documents"] = pl.concat([t["documents"], pl.DataFrame(extra, schema=t["documents"].schema)])
    idx = ValidityIndex(fused_pack, read_manifest(fused_pack), t, "vileon+vbpl")
    assert [idx.short_label(d) for d in ("vbpl:Z961", "vbpl:Z962", "vbpl:Z963", "vbpl:Z964", "A801")] == [
        "Nghị định 961/2031/NĐ-CP", "Luật số:", "Quyết định 963/2031/QĐ-UBND", "Nghị quyết 964/2031/NQ-HĐND", A]


def test_parts_are_listed_in_their_order_and_named_within_the_cited_unit(fused_pack) -> None:
    changes = [("C803", "A801", "8", "1", "e", "amended", "2025-01-01", "52"),
               ("C803", "A801", "8", "1", "b", "repealed", "2025-01-01", "52"),
               ("C803", "A801", "8", "4", None, "amended", "2025-01-01", "52"),
               ("C803", "A801", "8", "2", None, "amended", "2025-01-01", "52")]
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C], changes=changes)
    assert idx.article_state("A801", "8", on=ON).text.startswith(
        f"Điều 8 {A} có điểm b khoản 1, điểm e khoản 1, khoản 2, khoản 4 đã được sửa đổi, bổ sung hoặc bãi bỏ")
    assert idx.article_state("A801", "8", clause="1", on=ON).text.startswith(
        f"khoản 1 Điều 8 {A} có điểm b, điểm e đã được")
    [c] = idx.check_answer(f"Theo khoản 1 Điều 8 {A}.", ON).citations
    assert c.suggestion.startswith(f"Khoản 1 Điều 8 {A} có điểm b, điểm e")         # a sentence starts with a capital


def test_a_long_history_counts_articles_clauses_and_points(fused_pack) -> None:
    changes = [("C803", "A801", "5", str(k), "a", "amended", "2025-01-01", "52") for k in range(1, 26)]
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C], changes=changes)
    text = describe_amendments(idx, "A801", idx.amendments("A801", until=ON), after=None, until=ON)
    assert "và 5 điều, khoản, điểm khác" in text and "Chi tiết theo điều, khoản:" in text
