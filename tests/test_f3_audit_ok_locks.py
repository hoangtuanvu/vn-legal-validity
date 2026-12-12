"""Locks of the audit of verified `ok` verdicts: verdict patterns that exit 0 while claiming something, checked right on real data (fresh
random samples against the acting texts, the vbpl.vn records and ViLeOn's knowledge graph), kept here on invented
documents so a later change cannot silently break them.

Classes (as audited): A verified ok at Layer 2; B article_amended; C1 the D1 caution for a regulation issued with a
document; C2 a document's own article repealed at Điều 1-5 (not the regulation's); D article_unverified with a true
reason; E an act stored as several documents; F document-level states (fused acts, article files never move them).

Everything here is invented (tests/synth_articles.py's world and made-up texts); no real text or number.
"""

from __future__ import annotations

from tests.synth_articles import world_index
from vn_legal_validity.amendments import parse_document

EV = [("B802", "A801", "amended", "2022-01-01"), ("C803", "A801", "amended", "2025-01-01"),
      ("D804", "A801", "amended", "2026-03-01")]
CH = [("B802", "A801", "5", "2", None, "amended", "2022-01-01", "1"),
      ("B802", "A801", "6", "1", "đ", "added", "2022-01-01", "1"),
      ("B802", "A801", "8", "3", None, "amended", "2022-01-01", "1"),
      ("C803", "A801", "8", "3", None, "amended", "2025-01-01", "2"),
      ("C803", "A801", "7", None, None, "amended", "2025-01-01", "2")]
PA = [("B802", "A801", "parsed"), ("C803", "A801", "parsed"), ("D804", "A801", "partial")]
A801 = "Nghị định 801/2019/NĐ-CP"


def _world(fused_pack, **kw):
    kw.setdefault("events", EV)
    kw.setdefault("changes", CH)
    kw.setdefault("parses", PA)
    return world_index(fused_pack, **kw)


def _flags(idx, text: str, on: str) -> list[str]:
    return [c.flag for c in idx.check_answer(text, on).citations]


def _read(text: str, number: str) -> list[tuple]:
    return [(c.article_no, c.clause, c.point, c.op, c.attached)
            for tp in parse_document(text).targets if tp.target.number == number for c in tp.changes]


# ----------------------------------------------------------------------------------------------- A: verified ok
def test_a_an_article_no_parsed_change_names_is_a_verified_ok(fused_pack) -> None:
    idx = _world(fused_pack)
    av = idx.article_state("A801", "7", on="2023-01-01")
    assert (av.state, av.complete) == ("in_force", True)
    assert av.text == (f"Điều 7 {A801} còn hiệu lực tại ngày 2023-01-01; không có sửa đổi, bổ sung hay bãi bỏ nào đối "
                       "với Điều 7 trong dữ liệu")
    assert _flags(idx, f"Theo Điều 7 {A801}, quy định như sau.", "2023-01-01") == ["ok"]


def test_a_a_clause_next_to_an_amended_clause_is_a_verified_ok(fused_pack) -> None:
    av = _world(fused_pack).article_state("A801", "5", clause="1", on="2023-01-01")
    assert (av.state, av.complete) == ("in_force", True)


def test_a_an_act_that_takes_effect_later_does_not_count_before_its_date(fused_pack) -> None:
    idx = _world(fused_pack)
    assert idx.article_state("A801", "7", on="2024-12-31").state == "in_force"
    after = idx.article_state("A801", "7", on="2025-06-01")
    assert after.state == "amended"
    assert after.text == f"Điều 7 {A801} đã được sửa đổi, bổ sung từ 2025-01-01 (Điều 2 Nghị định 803/2024/NĐ-CP)"


def test_a_a_partial_pair_in_force_by_the_date_withholds_the_ok(fused_pack) -> None:
    idx = _world(fused_pack)
    av = idx.article_state("A801", "9", on="2026-06-01")
    assert (av.state, av.complete) == ("unverified", False)
    assert _flags(idx, f"Theo Điều 9 {A801}, quy định như sau.", "2026-06-01") == ["article_unverified"]


# ----------------------------------------------------------------------------------------------- B: article_amended
def test_b_an_amended_clause_names_the_act_its_article_and_date(fused_pack) -> None:
    idx = _world(fused_pack)
    av = idx.article_state("A801", "5", clause="2", on="2023-01-01")
    assert av.state == "amended"
    assert av.text == (f"khoản 2 Điều 5 {A801} đã được sửa đổi, bổ sung từ 2022-01-01 (Điều 1 Nghị định "
                       "802/2021/NĐ-CP)")
    assert _flags(idx, f"Theo khoản 2 Điều 5 {A801}, quy định như sau.", "2023-01-01") == ["article_amended"]


def test_b_an_added_point_reads_added(fused_pack) -> None:
    av = _world(fused_pack).article_state("A801", "6", clause="1", point="đ", on="2023-01-01")
    assert av.text == f"điểm đ khoản 1 Điều 6 {A801} được bổ sung từ 2022-01-01 (Điều 1 Nghị định 802/2021/NĐ-CP)"


def test_b_an_article_names_its_changed_clause(fused_pack) -> None:
    av = _world(fused_pack).article_state("A801", "5", on="2023-01-01")
    assert av.text == (f"Điều 5 {A801} có khoản 2 đã được sửa đổi, bổ sung hoặc bãi bỏ từ 2022-01-01 (Điều 1 Nghị định "
                       "802/2021/NĐ-CP)")


def test_b_two_acts_amending_one_unit_are_both_named_with_their_dates(fused_pack) -> None:
    av = _world(fused_pack).article_state("A801", "8", clause="3", on="2025-06-01")
    assert av.text == (f"khoản 3 Điều 8 {A801} đã được sửa đổi, bổ sung (Điều 1 Nghị định 802/2021/NĐ-CP từ 2022-01-01; "
                       "Điều 2 Nghị định 803/2024/NĐ-CP từ 2025-01-01)")


# ----------------------------------------------------------------------------------------------- C1: the D1 caution
ATTACHED = [("B802", "A801", "2", None, None, "amended", "2022-01-01", "1", True),
            ("B802", "A801", "7", None, None, "repealed", "2022-01-01", "1", True)]


def test_c1_an_attached_change_at_dieu_2_is_a_caution_naming_the_regulation(fused_pack) -> None:
    idx = _world(fused_pack, events=EV[:1], changes=ATTACHED, parses=PA[:1])
    av = idx.article_state("A801", "2", on="2023-01-01")
    assert av.state == "unverified"
    assert av.text == (f"Điều 2 của văn bản ban hành kèm theo {A801} đã được sửa đổi, bổ sung từ 2022-01-01 (Điều 1 "
                       f"Nghị định 802/2021/NĐ-CP); cần xác định Điều 2 được dẫn chiếu là của chính {A801} hay của "
                       "văn bản ban hành kèm theo")
    assert _flags(idx, f"Theo Điều 2 {A801}, quy định như sau.", "2023-01-01") == ["article_unverified"]


def test_c1_an_attached_repeal_above_dieu_5_is_a_normal_repeal(fused_pack) -> None:
    idx = _world(fused_pack, events=EV[:1], changes=ATTACHED, parses=PA[:1])
    assert _flags(idx, f"Theo Điều 7 {A801}, quy định như sau.", "2023-01-01") == ["article_repealed"]


def test_c1_an_article_of_a_chapter_of_the_regulation_issued_with_a_decision_is_attached() -> None:
    text = ("ỦY BAN NHÂN DÂN TỈNH MẪU\nSố: 09/2039/QĐ-UBND\nTỉnh Mẫu, ngày 02 tháng 02 năm 2039\nQUYẾT ĐỊNH\n"
            "SỬA ĐỔI QUY ĐỊNH MẪU\nQUYẾT ĐỊNH:\n"
            "Điều 1. Nay sửa đổi, bổ sung một số điều của Quy định ban hành kèm theo Quyết định số 35/2038/QĐ-UBND "
            "ngày 13/06/2038 về quản lý quỹ mẫu tại tỉnh Mẫu như sau:\n"
            "1. Sửa đổi điều 5 - chương II của Quy định ban hành kèm theo Quyết định số 35/2038/QĐ-UBND ngày "
            "13/06/2038 của UBND Tỉnh:\n“Điều 5. Nội dung mẫu”.\n"
            "Điều 2. Quyết định này có hiệu lực thi hành sau 10 ngày kể từ ngày ký.\n")
    assert _read(text, "35/2038/QĐ-UBND") == [("5", None, None, "amended", True)]


# ----------------------------------------------------------------------------------------------- C2: own articles
OWN = ("BỘ MẪU\nSố: 25/2036/TT-BMA\nHà Nội, ngày 15 tháng 12 năm 2036\nTHÔNG TƯ\nSỬA ĐỔI THÔNG TƯ MẪU\n"
       "Điều 1. Sửa đổi, bổ sung một số điều của Quy chế mẫu ban hành kèm theo Thông tư số 62/2027/TT-BMA như sau:\n"
       "1. Sửa đổi khoản 1 Điều 9 như sau:\n“1. Nội dung mẫu.”.\n"
       "Điều 2. Bãi bỏ Điều 3, Thông tư số 37/2031/TT-BMA ngày 24 tháng 11 năm 2031 của Bộ trưởng Bộ Mẫu.\n"
       "Điều 3. Thông tư này có hiệu lực thi hành kể từ ngày 30 tháng 01 năm 2037.\n")


def test_c2_a_circulars_own_article_repealed_is_not_attached() -> None:
    assert _read(OWN, "37/2031/TT-BMA") == [("3", None, None, "repealed", False)]
    assert _read(OWN, "62/2027/TT-BMA") == [("9", "1", None, "amended", True)]


def test_c2_a_clause_of_a_decision_repealed_by_its_number_is_not_attached() -> None:
    text = ("ỦY BAN NHÂN DÂN TỈNH MẪU\nSố: 02/2045/QĐ-UBND\nTỉnh Mẫu, ngày 05 tháng 02 năm 2045\nQUYẾT ĐỊNH\n"
            "BÃI BỎ MỘT KHOẢN\nQUYẾT ĐỊNH:\nĐiều 1. Ban hành kèm theo Quyết định này Quy định mẫu.\n"
            "Điều 2. Bãi bỏ khoản 3 Điều 3 của Quyết định số 07/2040/QĐ-UBND ngày 10 tháng 3 năm 2040 của Ủy ban nhân "
            "dân tỉnh Mẫu.\nĐiều 3. Quyết định này có hiệu lực từ ngày 17 tháng 02 năm 2045.\n")
    assert _read(text, "07/2040/QĐ-UBND") == [("3", "3", None, "repealed", False)]


def test_c2_a_documents_own_article_repealed_at_dieu_2_is_repealed(fused_pack) -> None:
    idx = _world(fused_pack, events=EV[:1], changes=[("B802", "A801", "2", None, None, "repealed", "2022-01-01", "1",
                                                      False)], parses=PA[:1])
    assert idx.article_state("A801", "2", on="2023-01-01").text == (
        f"Điều 2 {A801} bị bãi bỏ từ 2022-01-01 (Điều 1 Nghị định 802/2021/NĐ-CP)")
    assert _flags(idx, f"Theo Điều 2 {A801}, quy định như sau.", "2023-01-01") == ["article_repealed"]


# ----------------------------------------------------------------------------------------------- D: true reasons
def test_d_a_partial_pair_is_named_with_its_date(fused_pack) -> None:
    av = _world(fused_pack).article_state("A801", "9", on="2026-06-01")
    assert av.text == ("Văn bản đã được sửa đổi một phần (Nghị định 804/2025/NĐ-CP từ 2026-03-01); dữ liệu chưa cho biết "
                       "Điều 9 có bị thay đổi không")


def test_d_an_act_with_no_text_is_named_as_a_gap(fused_pack) -> None:
    idx = _world(fused_pack, events=EV + [("E805", "A801", "amended", "2023-05-01")],
                 parses=PA + [("E805", "A801", "no_text")])
    av = idx.article_state("A801", "9", on="2024-01-01")
    assert (av.state, av.unparsed) == ("unverified", ("E805",))
    assert av.text == ("Văn bản đã được sửa đổi một phần (Nghị định 805/2023/NĐ-CP từ 2023-05-01); dữ liệu chưa cho biết "
                       "Điều 9 có bị thay đổi không")


def test_d_an_act_whose_text_names_no_unit_of_the_document_is_named_as_a_gap(fused_pack) -> None:
    idx = _world(fused_pack, events=EV[:2], changes=CH[:1], parses=[("B802", "A801", "parsed"),
                                                                    ("C803", "A801", "no_items")])
    av = idx.article_state("A801", "9", on="2025-06-01")
    assert av.text == ("Văn bản đã được sửa đổi một phần (Nghị định 803/2024/NĐ-CP từ 2025-01-01); dữ liệu chưa cho biết "
                       "Điều 9 có bị thay đổi không")


def test_d_a_partial_status_without_an_amending_act_says_the_act_is_unknown(fused_pack) -> None:
    idx = _world(fused_pack)
    av = idx.article_state("P812", "2", on="2020-01-01")
    assert av.text == ("Văn bản đã được sửa đổi một phần (không rõ văn bản sửa đổi); dữ liệu chưa cho biết Điều 2 có bị "
                       "thay đổi không")
    assert _flags(idx, "Theo Điều 2 Nghị định 812/2018/NĐ-CP, quy định như sau.", "2020-01-01") == ["article_unverified"]


# ----------------------------------------------------------------------------------------------- E: one act, two documents
def test_e_two_documents_of_one_act_answer_alike(fused_pack) -> None:
    idx = _world(fused_pack, events=EV[:1], changes=CH[:1], parses=PA[:1], twins=True)
    assert idx.act_group("A801") == ("A801", "vbpl:T801")
    assert idx.act_group("vbpl:T801") == ("vbpl:T801", "A801")
    a, b = idx.state("A801", "2023-01-01"), idx.state("vbpl:T801", "2023-01-01")
    assert (a.state, a.partial, a.text) == (b.state, b.partial, b.text) == (
        "in_force", True, "còn hiệu lực tại ngày 2023-01-01; hiệu lực từ 2020-01-01; đã được sửa đổi, bổ sung hoặc bãi "
                          "bỏ một phần")


def test_e_an_amendment_recorded_on_one_document_counts_for_the_act(fused_pack) -> None:
    idx = _world(fused_pack, events=[EV[0], ("C803", "vbpl:T801", "amended", "2025-01-01", "vbpl")], changes=[],
                 parses=PA[:1], twins=True)
    for d in ("A801", "vbpl:T801"):
        assert [(x.acting_doc_id, x.effective_date) for x in idx.amendments(d, until="2025-06-01")] == [
            ("B802", "2022-01-01"), ("C803", "2025-01-01")]
    assert idx.article_state("A801", "9", on="2025-06-01").unparsed == ("C803",)


def test_e_one_number_of_two_provinces_on_one_day_is_never_one_act(fused_pack) -> None:
    idx = _world(fused_pack, twins=True)
    assert idx.act_group("vbpl:Q901") == ("vbpl:Q901",)
    assert idx.act_group("vbpl:Q902") == ("vbpl:Q902",)


# ----------------------------------------------------------------------------------------------- F: document level
def test_f_a_record_saying_in_force_reads_its_acts_state_once_another_document_ends(fused_pack) -> None:
    # vbpl:T802's own record says "Còn hiệu lực"; the act (B802, its ViLeOn document) was replaced from 2026-03-01
    idx = world_index(fused_pack, events=[("D804", "B802", "replaced", "2026-03-01")], changes=None, parses=None,
                      twins=True)
    own, twin = idx.state("B802", "2026-06-01"), idx.state("vbpl:T802", "2026-06-01")
    assert twin.state == own.state != "in_force"
    assert twin.end == own.end == "2026-03-01"


def test_f_a_document_no_record_pairs_takes_its_own_end(fused_pack) -> None:
    # a ViLeOn document the crosswalk pairs with no vbpl.vn record: its own expiry decides (no conflict with a stranger)
    idx = _world(fused_pack)
    assert idx.act_group("H814") == ("H814",)
    assert idx.state("H814", "2023-06-01").state == "in_force"
    after = idx.state("H814", "2025-06-01")
    assert (after.state, after.end) == ("ended", "2024-01-01")


def test_f_a_document_whose_facts_are_unknown_reads_unknown(fused_pack) -> None:
    v = _world(fused_pack).state("X813", "2025-06-01")
    assert (v.state, v.partial) == ("unknown", False)


def test_f_article_files_never_move_a_documents_state(fused_pack) -> None:
    events = [("C803", "A801", "replaced", "2025-01-01"), ("B802", "A801", "amended", "2022-01-01")]
    layer1 = world_index(fused_pack, events=events, changes=None, parses=None, twins=True)
    layer2 = world_index(fused_pack, events=events, changes=CH[:3], parses=PA[:1], twins=True)
    for d in ("A801", "vbpl:T801", "B802", "L811", "P812", "H814"):
        for on in ("2021-06-01", "2023-01-01", "2025-06-01", "2026-12-09"):
            one, two = layer1.state(d, on), layer2.state(d, on)
            assert (one.state, one.partial, one.text) == (two.state, two.partial, two.text), (d, on)
