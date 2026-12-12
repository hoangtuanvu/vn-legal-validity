"""check_answer, repair_prompt (§5.6) and the first adopter's requirements: tool text, mentions, local issuers."""

from __future__ import annotations

import random

from vn_legal_validity import STALE_FLAGS


def test_stale_provision_gets_its_current_successor(idx_f) -> None:
    rep = idx_f.check_answer("Theo Điều 35 Bộ luật Lao động 10/2012/QH13, người lao động được nghỉ.", "2026-12-09")
    (c,) = rep.citations
    assert (c.flag, c.article, c.resolution.doc_id) == ("ended", "35", "1012") and not rep.ok
    assert c.suggestion == "Văn bản thay thế còn hiệu lực tại ngày 2026-12-09: Bộ luật Lao động (45/2019/QH14)"
    assert c.start == 5 and c.end > c.start
    prompt = idx_f.repair_prompt(rep)
    assert "Điều 35 Bộ luật Lao động 10/2012/QH13" in prompt and "45/2019/QH14" in prompt


def test_flags(idx_f) -> None:
    text = ("Căn cứ Điều 35 Bộ luật Lao động 45/2019/QH14 và Điều 999 Bộ luật Lao động 45/2019/QH14; "
            "Điều 2 Thông tư 121/2026/TT-BFA; Điều 1 Quyết định 25/2024/QĐ-UBND; Điều 3 Nghị định 99/2099/NĐ-CP.")
    flags = [(c.text, c.article, c.flag) for c in idx_f.check_answer(text, "2026-12-09").citations]
    assert flags == [("Bộ luật Lao động 45/2019/QH14", "35", "ok"),
                     ("Bộ luật Lao động 45/2019/QH14", "999", "phantom_article"),
                     ("Thông tư 121/2026/TT-BFA", "2", "forthcoming"), ("Quyết định 25/2024/QĐ-UBND", "1", "ambiguous"),
                     ("Nghị định 99/2099/NĐ-CP", "3", "not_found")]
    early = idx_f.check_answer("Điều 35 Bộ luật Lao động 45/2019/QH14", "2019-01-01").citations[0]
    assert early.flag == "not_issued" and early.flag in STALE_FLAGS


def test_contract_block_and_ok_report(idx_f) -> None:
    ans = 'Trả lời.\n```json\n{"citations": [{"document": "45/2019/QH14", "article": 113}]}\n```'
    rep = idx_f.check_answer(ans, "2026-12-09")
    assert [c.flag for c in rep.citations] == ["ok"] and rep.ok and idx_f.repair_prompt(rep) is None


def test_a_mention_of_the_old_law_with_its_successor_is_not_stale(idx_f) -> None:
    fixed = ("Điều 111 Bộ luật Lao động 10/2012/QH13 đã được thay thế bởi Điều 113 Bộ luật Lao động 45/2019/QH14. "
             "Theo Điều 113 Bộ luật Lao động 45/2019/QH14, người lao động được hưởng quyền theo quy định mẫu.")
    rep = idx_f.check_answer(fixed, "2026-12-09")
    assert [c.flag for c in rep.citations] == ["superseded_mention", "ok", "ok"] or \
        [c.flag for c in rep.citations] == ["superseded_mention", "ok"]
    assert rep.ok and idx_f.repair_prompt(rep) is None
    # "trước đây" alone is no longer enough: without a successor cited after a transition word, it is stale
    marked = idx_f.check_answer("Trước đây, Điều 111 Bộ luật Lao động 10/2012/QH13 quy định như vậy.", "2026-12-09")
    assert marked.citations[0].flag == "ended"
    plain = idx_f.check_answer("Điều 111 Bộ luật Lao động 10/2012/QH13 quy định như vậy. Bộ luật 45/2019/QH14 cũng vậy.",
                               "2026-12-09")
    assert plain.citations[0].flag == "ended"   # the successor is named in another sentence only


def test_an_issuer_after_an_ambiguous_number_resolves_it(idx_f) -> None:
    rep = idx_f.check_answer("Theo Điều 3 Quyết định 25/2024/QĐ-UBND của UBND tỉnh Bình Phước thì ...", "2026-12-09")
    (c,) = rep.citations
    assert c.resolution.doc_id == "vbpl:Q2" and c.flag == "ended"
    assert c.suggestion.endswith("Quyết định thay thế quy định mẫu (40/2026/QĐ-UBND)")


def test_tool_text_with_bare_numbers(idx_f) -> None:
    tool = ("1. Bộ luật Lao động (45/2019/QH14) — Điều 113. Quy định mẫu\n"
            "   [Hiệu lực tại 2026-12-09: còn hiệu lực]\n2. Bộ luật Lao động (10/2012/QH13) — Điều 111\n"
            "3. Thông tư 4/2016/TT-BFA — Điều 2\n")
    got = {c.text: c.flag for c in idx_f.check_answer(tool, "2026-12-09", documents=True).citations}
    assert got == {"Thông tư 4/2016/TT-BFA": "ended", "45/2019/QH14": "ok", "10/2012/QH13": "ended"}
    assert all(c.start >= 0 for c in idx_f.check_answer(tool, "2026-12-09", documents=True).citations)
    assert idx_f.check_answer(tool, "2026-12-09", documents=False).citations == ()   # no "Điều N <law>" in it


def test_any_text_is_accepted(idx_f) -> None:
    rng = random.Random(7)
    words = ["Điều", "35", "khoản", "2", "Luật", "Bộ luật", "Nghị định", "số", "45/2019/QH14", "của", "này", "{", "}",
             '"citations":', "[", "]", "ngày", "30/10/2024", "4.000.000", "đồng", "\n", "-", "1.", "Thông tư", "và"]
    for _ in range(30):
        text = " ".join(rng.choice(words) for _ in range(rng.randint(0, 4000)))
        for documents in (False, True):
            idx_f.check_answer(text, "2026-12-09", documents=documents)
    assert idx_f.check_answer(None, "2026-12-09").citations == ()
    assert idx_f.check_answer(12345, "2026-12-09").citations == ()


def test_far_dates_unknown_documents_and_reference_pairs(idx_f) -> None:
    import pytest

    for on in ("1800-01-01", "9999-12-31"):
        v = idx_f.state("4519", on)
        assert v.state in ("not_issued", "in_force", "conflict", "unknown") and v.issued == "2019-11-20"
    assert idx_f.state("4519", "1800-01-01").state == "not_issued"
    assert idx_f.changes_since("1800-01-01", until="9999-12-31")
    for call in (lambda: idx_f.state("nope"), lambda: idx_f.successors("nope"), lambda: idx_f.amendments("nope")):
        with pytest.raises(KeyError):
            call()
    assert idx_f.resolve(("25/2024/QĐ-UBND", "UBND tỉnh An Giang")).doc_id == "vbpl:Q1"
    assert idx_f.resolve(("25/2024/QĐ-UBND", None)).method == "number_ambiguous"


def test_answers_that_name_a_law_without_an_article_are_checked_by_default(idx_f) -> None:
    """A guard must catch "Theo <law>, ..." too: answers often cite a law without an article."""
    report = idx_f.check_answer("Theo Bộ luật Lao động 10/2012/QH13, người lao động được nghỉ.", "2026-12-09")
    assert [c.flag for c in report.citations] == ["ended"] and not report.ok
    strict = idx_f.check_answer("Theo Bộ luật Lao động 10/2012/QH13, người lao động được nghỉ.", "2026-12-09",
                                documents=False)
    assert strict.citations == () and strict.ok


ON = "2026-12-09"


def test_an_issuer_in_another_sentence_does_not_resolve_an_ambiguous_number(idx_f) -> None:
    text = "Theo Điều 2 Quyết định 25/2024/QĐ-UBND thì được phép. Đề nghị gửi hồ sơ của Ủy ban nhân dân tỉnh An Giang."
    (c,) = idx_f.check_answer(text, ON).citations
    assert c.flag == "ambiguous" and c.resolution.doc_id is None and not idx_f.check_answer(text, ON).stale


def test_resolution_does_not_depend_on_citation_order(idx_f) -> None:
    plain = "Điều 1 Quyết định 25/2024/QĐ-UBND quy định mẫu."
    qualified = "Điều 2 Quyết định 25/2024/QĐ-UBND của UBND tỉnh An Giang quy định khác."
    want = {"1": ("ambiguous", None), "2": ("ok", "vbpl:Q1")}
    for text in (f"{plain} {qualified}", f"{qualified} {plain}"):
        got = {c.article: (c.flag, c.resolution.doc_id) for c in idx_f.check_answer(text, ON).citations}
        assert got == want, text


def test_markers_must_predicate_on_the_citation_itself(idx_f) -> None:
    """The reviewer's counterexamples: a marker elsewhere in the sentence never hides a stale citation."""
    gov = ("Điều 35 Bộ luật Lao động 45/2019/QH14 còn hiệu lực, Điều 1 Bộ luật Lao động 10/2012/QH13 cũng được áp dụng, "
           "còn Nghị định 6/2018/NĐ-CP hết hiệu lực.")
    flags = {c.text: c.flag for c in idx_f.check_answer(gov, ON).citations}
    assert flags["Bộ luật Lao động 10/2012/QH13"] == "ended"
    for text in ("Theo Điều 1 Bộ luật Lao động 10/2012/QH13, Bộ đã bãi bỏ thủ tục này.",
                 "Theo Bộ luật Lao động 10/2012/QH13 thì hợp đồng đã hết hiệu lực."):
        assert idx_f.check_answer(text, ON).citations[0].flag == "ended", text


def test_transitions_to_a_successor_are_mentions(idx_f) -> None:
    for text in ("Bộ luật Lao động 10/2012/QH13 đã được thay thế bởi Bộ luật Lao động 45/2019/QH14.",
                 "Điều 111 Bộ luật Lao động 10/2012/QH13 (nay là Điều 113 Bộ luật Lao động 45/2019/QH14) quy định mẫu.",
                 "Trước đây theo Điều 111 Bộ luật Lao động 10/2012/QH13, nay theo Điều 113 Bộ luật Lao động "
                 "45/2019/QH14, người lao động được hưởng quyền theo quy định mẫu.",
                 "Bộ luật Lao động 10/2012/QH13 hiện đã hết hiệu lực từ ngày 01/01/2021."):
        rep = idx_f.check_answer(text, ON)
        assert rep.citations[0].flag == "superseded_mention" and rep.ok, text


def test_the_suggestion_says_in_force_only_when_the_successor_is(idx_f) -> None:
    (c,) = idx_f.check_answer("Theo Luật Mẫu Cũ 12/2010/QH12, người dân được hưởng quyền mẫu.", ON).citations
    assert c.flag == "ended" and not c.suggestion.startswith("Văn bản thay thế còn hiệu lực")
    assert c.suggestion.startswith("Văn bản thay thế gần nhất: Luật Mẫu Cũ (13/2014/QH13)")
    assert "không còn hiệu lực tại ngày 2026-12-09" in c.suggestion


def test_phantom_articles_count_annexes_and_spare_amended_documents(idx_f) -> None:
    def flag(text: str) -> str:
        return idx_f.check_answer(text, ON).citations[0].flag

    assert flag("Theo Điều 300 Bộ luật Lao động 45/2019/QH14, quy định mẫu được áp dụng.") == "ok"     # annex
    # amended: the article may have been inserted, so never phantom; v0.4 (Layer 1): the document was partly changed
    # and the pack cannot tell what happened to the article, so a caution instead of v0.3's "ok"
    assert flag("Theo Điều 7 Thông tư 4/2024/TT-BMA, quy định mẫu được áp dụng.") == "article_unverified"
    assert flag("Theo Điều 999 Bộ luật Lao động 45/2019/QH14, quy định mẫu được áp dụng.") == "phantom_article"
