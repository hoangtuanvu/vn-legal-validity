"""The semantics review: article-level behaviour checked with adversarial synthetic cases and found correct,
locked so a fix elsewhere cannot break it. Invented world only (tests/synth_articles.py)."""

from __future__ import annotations

import io
import json
import time
import unicodedata

import pytest

from tests.synth_articles import ON, world_index
from tests.timing import limit
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.types import CitationCheck

A = "Nghị định 801/2019/NĐ-CP"
B = "Nghị định 802/2021/NĐ-CP"
C = "Nghị định 803/2024/NĐ-CP"
D = "Nghị định 804/2025/NĐ-CP"
EV_B = ("B802", "A801", "amended", "2022-01-01")
EV_C = ("C803", "A801", "amended", "2025-01-01")
EV_D = ("D804", "A801", "amended", "2026-03-01")
OK_B = ("B802", "A801", "parsed")
OK_C = ("C803", "A801", "parsed")
OK_D = ("D804", "A801", "parsed")


def ch(acting: str, unit: tuple, op: str, date: str | None, acting_article: str | None = None,
       affected: str = "A801") -> tuple:
    """A change row; ``unit`` is (article[, clause[, point]])."""
    return (acting, affected, *(*unit, None, None)[:3], op, date, acting_article)


def cite(idx: ValidityIndex, text: str, on: str = ON) -> CitationCheck:
    return next(c for c in idx.check_answer(text, on).citations if c.article)


def state(idx: ValidityIndex, unit: tuple, on: str = ON) -> str:
    a, c, p = (*unit, None, None)[:3]
    return idx.article_state("A801", a, clause=c, point=p, on=on).state


# --------------------------------------------------------------------------------------------- ordering
def test_several_acts_over_time_and_the_boundary_days(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C, EV_D], parses=[OK_B, OK_C, OK_D],
                      changes=[ch("B802", ("5",), "amended", "2022-01-01", "1"),
                               ch("C803", ("5",), "amended", "2025-01-01", "52"),
                               ch("D804", ("5",), "repealed", "2026-03-01", "7")])
    assert [state(idx, ("5",), on) for on in ("2021-12-31", "2022-01-01", "2024-12-31", "2025-01-01", "2026-02-28",
                                              "2026-03-01")] == ["in_force", "amended", "amended", "amended",
                                                                 "amended", "repealed"]
    assert idx.article_state("A801", "5", on="2021-12-31").complete       # before any act: verified unchanged
    rep = idx.check_answer(f"Theo Điều 5 {A}.", "2026-03-01")
    assert [c.flag for c in rep.stale] == ["article_repealed"]
    assert rep.citations[0].suggestion == f"Điều 5 {A} bị bãi bỏ từ 2026-03-01 (Điều 7 {D})."
    assert f"- Điều 5 {A}: bị bãi bỏ từ 2026-03-01 (Điều 7 {D})." in (idx.repair_prompt(rep) or "")


@pytest.mark.parametrize(("b_op", "c_op", "want"), [("repealed", "amended", "amended"),
                                                     ("amended", "repealed", "repealed")])
def test_on_one_day_the_act_issued_later_decides(fused_pack, b_op, c_op, want) -> None:
    # B802 (issued 2021-12-28) and C803 (issued 2024-12-26) both take effect on 2025-01-01
    idx = world_index(fused_pack, events=[("B802", "A801", "amended", "2025-01-01"), EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5",), b_op, "2025-01-01", "1"), ch("C803", ("5",), c_op, "2025-01-01", "52")])
    assert state(idx, ("5",)) == want
    if want == "repealed":
        assert idx.article_state("A801", "5", on=ON).text == f"Điều 5 {A} bị bãi bỏ từ 2025-01-01 (Điều 52 {C})"


def test_a_repealed_article_amended_by_a_later_act_is_a_caution_never_stale(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5",), "repealed", "2022-01-01", "1"),
                               ch("C803", ("5",), "amended", "2025-01-01", "52")])
    assert cite(idx, f"Theo Điều 5 {A}.", "2024-12-31").flag == "article_repealed"
    c = cite(idx, f"Theo Điều 5 {A}.")
    assert c.flag == "article_amended" and idx.check_answer(f"Theo Điều 5 {A}.", ON).ok


def test_a_descendant_change_after_its_ancestors_repeal(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5",), "repealed", "2022-01-01", "1"),
                               ch("C803", ("5", "3"), "amended", "2025-01-01", "52")])
    assert [state(idx, u, "2023-01-01") for u in (("5",), ("5", "2"), ("5", "3"))] == ["repealed"] * 3
    assert [state(idx, u) for u in (("5",), ("5", "2"), ("5", "3"), ("5", "3", "a"))] == [
        "amended", "repealed", "amended", "amended"]


def test_a_repealed_point_under_a_clause_that_changes_later(fused_pack) -> None:
    rep_a = ch("B802", ("5", "2", "a"), "repealed", "2022-01-01", "1")
    # another act adds a point to the same clause: the repealed point stays repealed
    add_d = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                        changes=[rep_a, ch("C803", ("5", "2", "đ"), "added", "2025-01-01", "52")])
    assert [state(add_d, u) for u in (("5", "2", "a"), ("5", "2", "đ"), ("5", "2"), ("5", None, "a"))] == [
        "repealed", "amended", "amended", "in_force"]
    # another act rewrites the clause: the point may be back (a caution); the repealing act's own rewrite: not
    later = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                        changes=[rep_a, ch("C803", ("5", "2"), "amended", "2025-01-01", "52")])
    assert state(later, ("5", "2", "a")) == "amended" and state(later, ("5", "2", "a"), "2023-01-01") == "repealed"
    same = world_index(fused_pack, events=[EV_B], parses=[OK_B],
                       changes=[rep_a, ch("B802", ("5", "2"), "amended", "2022-01-01", "1")])
    assert state(same, ("5", "2", "a")) == "repealed"


# --------------------------------------------------------------------------------------------- existence
def test_added_units_cited_before_and_on_their_date(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C],
                      changes=[ch("C803", ("6a",), "added", "2025-01-01", "52"),
                               ch("C803", ("5", "4"), "added", "2025-01-01", "52")])
    before = idx.check_answer(f"Theo Điều 6a {A} và khoản 4 Điều 5 {A}.", "2024-12-31")
    assert [(c.flag, c.article_validity.state) for c in before.citations] == [("phantom_article", "not_yet")] * 2
    assert before.citations[1].suggestion == (f"Khoản 4 Điều 5 {A} chưa có tại ngày 2024-12-31: được bổ sung từ "
                                              f"2025-01-01 (Điều 52 {C}).")
    assert not before.ok and "được bổ sung từ 2025-01-01" in (idx.repair_prompt(before) or "")
    on_day = idx.check_answer(f"Theo Điều 6a {A} và khoản 4 Điều 5 {A}.", "2025-01-01")
    assert [c.flag for c in on_day.citations] == ["article_amended"] * 2 and on_day.ok
    assert on_day.citations[0].suggestion == f"Điều 6a {A} được bổ sung từ 2025-01-01 (Điều 52 {C}): dẫn chiếu nội dung đã sửa đổi."


def test_units_added_then_repealed(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("6a",), "added", "2022-01-01", "1"),
                               ch("C803", ("6a",), "repealed", "2025-01-01", "52"),
                               ch("B802", ("5", "4"), "added", "2022-01-01", "1"),
                               ch("C803", ("5", "4"), "repealed", "2025-01-01", "52")])
    for unit in (("6a",), ("5", "4")):
        assert [state(idx, unit, on) for on in ("2021-06-01", "2023-01-01", "2024-12-31", "2025-01-01")] == [
            "not_yet", "amended", "amended", "repealed"], unit
    assert cite(idx, f"Theo Điều 6a {A}.").suggestion == f"Điều 6a {A} bị bãi bỏ từ 2025-01-01 (Điều 52 {C})."


def test_an_absent_article_and_an_article_cited_without_a_document(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B], parses=[OK_B], changes=[ch("B802", ("5",), "amended", "2022-01-01")])
    c = cite(idx, f"Theo khoản 2 Điều 13 {A}.")
    assert (c.flag, c.article_validity.state, c.suggestion) == ("phantom_article", "absent",
                                                                f"{A} quy định mẫu không có Điều 13.")
    assert idx.check_answer("Theo Điều 6, khoản 2 Điều 7 thì quy định như sau.", ON).citations == ()
    # one article cited twice: one check, at the first place
    rep = idx.check_answer(f"Theo Điều 5 {A}. Ngoài ra, Điều 5 {A} còn quy định thêm.", ON)
    assert [(c.article, c.start) for c in rep.citations] == [("5", 5)]


# --------------------------------------------------------------------------------------------- dates
def test_the_documents_own_dates_come_first(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, ("B802", "H814", "amended", "2022-01-01")],
                      parses=[OK_B, ("B802", "H814", "parsed")],
                      changes=[ch("B802", ("5",), "repealed", "2022-01-01"),
                               ch("B802", ("5",), "repealed", "2022-01-01", affected="H814")])
    early = cite(idx, f"Theo Điều 5 {A}.", "2019-12-31")                 # A801 takes effect 2020-01-01
    assert (early.flag, early.article_validity.state) == ("forthcoming", "not_applicable")
    assert cite(idx, f"Theo Điều 5 {A}.", "2020-01-01").flag == "ok"
    assert cite(idx, "Theo Điều 5 Nghị định 814/2015/NĐ-CP.", "2023-12-31").flag == "article_repealed"
    ended = cite(idx, "Theo Điều 5 Nghị định 814/2015/NĐ-CP.", "2024-01-01")   # H814 expired 2024-01-01
    assert (ended.flag, ended.article_validity.state) == ("ended", "not_applicable")


def test_undated_changes_wait_for_their_acts_issue_date(fused_pack) -> None:
    idx = world_index(fused_pack, events=[("E805", "A801", "amended", None), ("F806", "A801", "amended", None)],
                      parses=[("E805", "A801", "parsed"), ("F806", "A801", "parsed")],
                      changes=[ch("E805", ("5",), "repealed", None, "3"), ch("F806", ("6",), "repealed", None, "2")])
    av = idx.article_state("A801", "5", on="2023-04-30")                # E805 issued 2023-05-01
    assert (av.state, av.complete) == ("in_force", True)
    assert state(idx, ("6",)) == "in_force"                              # F806 issued 2026-02-01, after the date
    assert idx.article_state("A801", "5", on=ON).text == f"Điều 5 {A} bị bãi bỏ (Điều 3 Nghị định 805/2023/NĐ-CP, chưa rõ ngày hiệu lực)"


@pytest.mark.parametrize("kind", ["partially_expired", "partially_repealed"])
def test_every_amending_kind_counts_for_coverage(fused_pack, kind) -> None:
    for status, want in (("parsed", "in_force"), ("no_text", "unverified")):
        idx = world_index(fused_pack, events=[("C803", "A801", kind, "2025-01-01")], parses=[("C803", "A801", status)],
                          changes=[ch("C803", ("6",), "repealed", "2025-01-01", "52")] if status == "parsed" else [])
        av = idx.article_state("A801", "9", on=ON)
        assert (av.state, av.unparsed) == (want, () if want == "in_force" else ("C803",)), (kind, status)


# --------------------------------------------------------------------------------------------- documents not in force
def test_a_suspended_document_is_judged_as_a_document(fused_pack) -> None:
    idx = world_index(fused_pack, changes=[ch("B802", ("1",), "amended", "2022-01-01", affected="F09")],
                      parses=[("B802", "F09", "parsed")], events=[("B802", "F09", "amended", "2022-01-01")])
    assert idx.doc_state("F09", "2026-12-09") == "suspended"
    rep = idx.check_answer("Theo Điều 1 Thông tư 9/2018/TT-BFA.", "2026-12-09")
    [c] = rep.citations
    assert (c.flag, c.article_validity.state, c.article_validity.document.state) == (
        "suspended", "not_applicable", "suspended")
    assert not rep.ok and c.article_validity.text.endswith("văn bản đang bị ngưng hiệu lực tại ngày 2026-12-09, "
                                                           "nên điều này cũng theo hiệu lực của văn bản")


# --------------------------------------------------------------------------------------------- act groups
def test_an_act_of_two_documents_at_the_article_level(fused_pack) -> None:
    idx = world_index(fused_pack, twins=True,
                      events=[("C803", "vbpl:T801", "amended", "2025-01-01", "vbpl"), EV_B,
                              ("vbpl:T802", "A801", "amended", "2022-01-01", "vbpl")],
                      parses=[("C803", "vbpl:T801", "parsed"), OK_B, ("vbpl:T802", "A801", "no_text")],
                      changes=[ch("C803", ("6",), "repealed", "2025-01-01", "52", affected="vbpl:T801"),
                               ch("B802", ("5",), "amended", "2022-01-01", "1")])
    for doc in ("A801", "vbpl:T801"):
        assert [idx.article_state(doc, a, on=ON).state for a in ("5", "6", "9")] == ["amended", "repealed", "in_force"]
    ref = '```json\n{"citations": [{"document": "A801", "article": "%s"}]}\n```'
    assert [c.flag for c in idx.check_answer(ref % "6", ON).citations] == ["article_repealed"]
    assert idx.article_coverage("A801", "vbpl:T802") == "parsed"                  # its twin's parse covers it
    assert idx.article_state("A801", "9", on=ON).complete                         # the twin without a text counts once


# --------------------------------------------------------------------------------------------- acknowledgments
@pytest.mark.parametrize("ack", [
    f" (đã được sửa đổi, bổ sung theo {B})", " (sửa đổi, bổ sung năm 2021)", " (đã được sửa đổi, bổ sung năm 2022)",
    f" (Được Sửa Đổi, Bổ Sung Bởi {B})", f" [được sửa đổi bởi {B}]", f" — được sửa đổi bởi {B} —",
    f", được sửa đổi bởi khoản 1 Điều 1 {B},", f" (được sửa đổi bổ sung bởi {B})", f" (đã sửa đổi theo {B})",
    f" (hiện đã được sửa đổi bởi {B})",
    " (được sửa đổi, bổ sung bởi Nghị định số 802/2021/NĐ-CP ngày 28 tháng 12 năm 2021 của Chính phủ)",
])
def test_acknowledgments_that_are_read(fused_pack, ack) -> None:
    idx = world_index(fused_pack, events=[EV_B], parses=[OK_B], changes=[ch("B802", ("5",), "amended", "2022-01-01")])
    assert cite(idx, f"Theo Điều 5 {A}{ack} thì mức phạt là mẫu.").flag == "ok"


def test_an_acknowledgment_never_excuses_a_phantom_or_another_act(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5",), "amended", "2022-01-01"), ch("C803", ("6a",), "added", "2025-01-01")])
    assert cite(idx, f"Theo Điều 6a {A} (được sửa đổi, bổ sung bởi {C}).", "2023-01-01").flag == "phantom_article"
    assert cite(idx, f"Theo Điều 5 {A} (được sửa đổi, bổ sung bởi {C}).").flag == "article_amended"
    assert cite(idx, f"Theo Điều 5 {A}, quy định mẫu; nội dung này được sửa đổi bởi {B}.").flag == "article_amended"


# --------------------------------------------------------------------------------------------- Layer 1 and Layer 2
def test_layer_one_and_layer_two_agree_on_listed_articles(fused_pack) -> None:
    """The same facts with no article file, and with article files that know no act article by article: every
    citation of an article the document lists gets the same flag."""
    events = [EV_B, ("C803", "A801", "partially_repealed", None), ("D804", "L811", "amended", "2026-03-01"),
              ("E805", "P812", "partially_expired", "2023-06-01")]
    l1 = world_index(fused_pack, events=events, changes=None, parses=None)
    l2 = world_index(fused_pack, events=events, changes=[], parses=[(e[0], e[1], "no_text") for e in events])
    for doc in (A, "Luật Mẫu Tổ chức 811/2017/QH14", "Nghị định 812/2018/NĐ-CP"):
        for on in ("2019-06-01", "2021-06-01", "2023-01-01", "2023-06-01", ON, "2026-12-01"):
            for unit in ("Điều 1", "khoản 2 Điều 3", "điểm a khoản 1 Điều 2"):
                text = f"Theo {unit} {doc}, quy định mẫu."
                assert [c.flag for c in l1.check_answer(text, on).citations] == \
                    [c.flag for c in l2.check_answer(text, on).citations], (text, on)


def test_profile_vileon_reports_ignore_the_article_files(fused_pack) -> None:
    changes = [ch("B802", ("5",), "amended", "2022-01-01", "1"), ch("C803", ("6",), "repealed", "2025-01-01", "52"),
               ch("C803", ("6a",), "added", "2025-01-01", "52"), ch("C803", ("8", "1", "b"), "amended", "2025-01-01")]
    with_files = world_index(fused_pack, profile="vileon", events=[EV_B, EV_C], changes=changes, parses=[OK_B, OK_C])
    without = world_index(fused_pack, profile="vileon", events=[EV_B, EV_C], changes=None, parses=None)
    units = ["Điều 6", "khoản 2 Điều 6", "điểm b khoản 1 Điều 8", "Điều 6a", "Điều 13", "Điều 5"]
    tails = ["", f" (được sửa đổi, bổ sung bởi {C})", " đã bị bãi bỏ", " (sửa đổi, bổ sung năm 2022)"]
    for i, unit in enumerate(units):
        for j, tail in enumerate(tails):
            text = f"Theo {unit} {A}{tail}, và Điều 35 Bộ luật Lao động 10/2012/QH13{tails[(i + j) % 4]}."
            for on in ("2021-06-01", ON):
                a, b = with_files.check_answer(text, on), without.check_answer(text, on)
                assert [(c.text, c.article, c.flag, c.suggestion, c.start, c.end, c.article_validity)
                        for c in a.citations] == [(c.text, c.article, c.flag, c.suggestion, c.start, c.end,
                                                   c.article_validity) for c in b.citations]
                assert with_files.repair_prompt(a) == without.repair_prompt(b)
                assert not any(c.flag.startswith("article_") for c in a.citations)


# --------------------------------------------------------------------------------------------- citation forms
@pytest.mark.parametrize(("written", "unit"), [
    (f"khoản 2, Điều 7 {A}", ("7", "2", None)), (f"khoản 2 Điều 7 của {A}", ("7", "2", None)),
    (f"ĐIỀU 6 {A}", ("6", None, None)), (f"KHOẢN 2 ĐIỀU 7 {A}", ("7", "2", None)),
    (f"Điều 4a {A}", ("4a", None, None)), (f"điểm đ khoản 3 Điều 7 {A}", ("7", "3", "đ")),
    ("Điều 6 Nghị định số 801/2019/NĐ-CP", ("6", None, None)), (f"Điều 6 {A} ngày 30/12/2019", ("6", None, None)),
])
def test_citation_forms_that_are_read(fused_pack, written, unit) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C], changes=[
        ch("B802", ("7", "2", None), "repealed", "2022-01-01"), ch("B802", ("4a",), "added", "2022-01-01"),
        ch("C803", ("4a",), "repealed", "2025-01-01"), ch("C803", ("6",), "repealed", "2025-01-01"),
        ch("C803", ("7", "3", "đ"), "repealed", "2025-01-01")])
    for text in (f"Theo {written}, quy định mẫu.", unicodedata.normalize("NFD", f"Theo {written}, quy định mẫu.")):
        rep = idx.check_answer(text, ON)
        assert [((c.article, c.clause, c.point), c.flag) for c in rep.citations if c.article] == [
            (unit, "article_repealed")]
        c = rep.citations[0]
        assert unicodedata.normalize("NFC", text)[c.start:c.start + 4].lower() in ("điều", "khoả", "điểm")


def test_lists_that_name_every_article_and_the_contract_block(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C],
                      changes=[ch("C803", (a,), "repealed", "2025-01-01") for a in ("5", "6")]
                      + [ch("C803", ("7", "3", "a1"), "repealed", "2025-01-01")])
    rep = idx.check_answer(f"Theo các Điều 5, Điều 6 và Điều 7 {A}.", ON)
    assert [(c.article, c.flag) for c in rep.citations] == [("5", "article_repealed"), ("6", "article_repealed"),
                                                            ("7", "article_amended")]
    block = ('```json\n{"citations": [{"document": "801/2019/NĐ-CP", "article": "Điều 7", "clause": "khoản 3", '
             '"point": "a1"}, {"document": "801/2019/NĐ-CP", "dieu": 7, "khoan": 3, "diem": "b)"}]}\n```')
    assert [((c.article, c.clause, c.point), c.flag) for c in idx.check_answer(block, ON).citations] == [
        (("7", "3", "a1"), "article_repealed"), (("7", "3", "b"), "ok")]


# --------------------------------------------------------------------------------------------- report and CLI
def test_the_cli_exit_codes_and_json_on_article_verdicts(fused_pack, tmp_path, capsys) -> None:
    from tests.synth_articles import write_article_pack

    pack = write_article_pack(fused_pack, tmp_path / "p", events=[EV_B, EV_C], parses=[OK_B, OK_C],
                              changes=[ch("B802", ("5",), "amended", "2022-01-01", "1"),
                                       ch("C803", ("6a",), "added", "2025-01-01", "52")])
    f = tmp_path / "a.txt"
    for text, on, code, flags in ((f"Theo Điều 6a {A}.", "2024-06-01", 1, ["phantom_article"]),
                                  (f"Theo Điều 5 {A} và Điều 6a {A}.", ON, 0, ["article_amended", "article_amended"]),
                                  (f"Theo Điều 9 {A}.", ON, 0, ["ok"])):
        f.write_text(text, encoding="utf-8")
        assert main(["check", "--pack", str(pack), "--on", on, "--json", str(f)]) == code
        body = json.loads(capsys.readouterr().out)
        assert [c["flag"] for c in body["report"]["citations"]] == flags
        assert body["ok"] is (code == 0) and body["cautions"] == flags.count("article_amended")
        assert (body["repair_prompt"] is None) is (code == 0)
    assert main(["check", "--pack", str(pack), "--on", "not-a-date", str(f)]) == 2


# --------------------------------------------------------------------------------------------- run time
def test_long_and_pathological_answers_stay_fast(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_B, EV_C], parses=[OK_B, OK_C],
                      changes=[ch("B802", ("5",), "amended", "2022-01-01"), ch("C803", ("6",), "repealed", "2025-01-01")])
    para = ("Người lao động có quyền theo quy định của pháp luật; " * 6) + f"Điều 5 {A} quy định mức phạt. "
    cases = {
        "5,000 distinct clause citations of a partly changed decree":
            "Theo " + "; ".join(f"khoản {k} Điều {a} {A}" for a in range(1, 51) for k in range(1, 101)) + ".",
        "200 kB of prose": para * (200_000 // len(para)),
        "200 kB of law names": "Luật Mẫu " * 22_000,
        "200 kB of article lists": "Điều 5, " * 25_000 + A,
        "200 kB of acknowledgment openers": f"Điều 5 {A}" + " (được sửa đổi, bổ sung bởi" * 7_000,
        "200 kB of years after a law's name": "Luật Mẫu Tổ chức " + "năm 2019 " * 22_000,
    }
    for name, text in cases.items():
        t0 = time.perf_counter()
        rep = idx.check_answer(text, ON)
        idx.repair_prompt(rep)
        assert time.perf_counter() - t0 < limit(2.0), name    # measured 0.01-0.2 s on a laptop


def test_stdin_and_a_file_give_the_same_report(fused_pack, tmp_path, monkeypatch, capsys) -> None:
    from tests.synth_articles import write_article_pack

    pack = write_article_pack(fused_pack, tmp_path / "p", events=[EV_C], parses=[OK_C],
                              changes=[ch("C803", ("6",), "repealed", "2025-01-01", "52")])
    text = f"Theo khoản 2 Điều 6 {A}, quy định mẫu."
    (tmp_path / "a.txt").write_text(text, encoding="utf-8")
    assert main(["check", "--pack", str(pack), "--on", ON, str(tmp_path / "a.txt")]) == 1
    from_file = capsys.readouterr().out
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    assert main(["check", "--pack", str(pack), "--on", ON]) == 1
    assert capsys.readouterr().out == from_file
    assert from_file.startswith(f"article_repealed   khoản 2 Điều 6 {A}\n")
