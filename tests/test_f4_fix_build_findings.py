"""Findings of the builder's fix pass (article-level validity) whose fix belonged elsewhere; fixed later
(pack._key reads a number without its label; the parser's D12 rules), kept as regression tests.
Every number, name, date and sentence below is invented.

- FIX4-BUILD-1 (pack: how vbpl.vn numbers are keyed): a vbpl.vn record whose number is written with its "Số:" label
  ("Số: 23/2031/QĐ-UBND") is keyed with it ("SO:23/2031/QD-UBND"), so no text's "Quyết định số 23/2031/QĐ-UBND" ever
  finds it: the changes an act makes to it are dropped (or, by number alone, reach another province's decision of the
  same number), though an amending event links the two.
- FIX4-BUILD-2 (parser: what a unit belongs to): units of one act's sections ("Khoản 2 … Mục II Phần B Thông tư số
  …"), followed by a description of that act that names another one ("… hướng dẫn … quy định tại Điều 18 Quy chế …
  ban hành kèm theo Nghị định số …"), are read as clauses of the other act's Điều 18: repealed.
- FIX4-BUILD-3 (parser: exceptions): "Các Thông tư sau đây hết hiệu lực …: Thông tư số X …, trừ Điều 8 của Thông tư số
  X" repeals the article the exception spares (the units an exception spares are no change).
"""

from __future__ import annotations

import polars as pl

from tests.synth_texts import write_texts
from tests.test_article_events_pack import C, ParseResult, T, _frame
from vn_legal_validity import article_events as AE
from vn_legal_validity.amendments import parse_document
from vn_legal_validity.pack import _key


def test_a_record_whose_number_carries_its_label_is_found_by_the_number(tmp_path) -> None:
    written = "Số: 23/2031/QĐ-UBND"                   # as some vbpl.vn records write so_ky_hieu
    docs = _frame([
        {"doc_id": "500", "number_key": "5/2032/QD-UBND", "vileon_id": "500", "vileon_issue_date": "2032-06-01",
         "vileon_effective_date": "2032-07-01", "issuer": "UBND tỉnh Mẫu"},
        {"doc_id": "vbpl:701", "vbpl_key": _key(written), "vbpl_issue_date": "2031-08-05",
         "doc_type": "Quyết định", "issuer": "UBND tỉnh Mẫu"}])
    events = pl.DataFrame({"acting_doc_id": ["500"], "affected_doc_id": ["vbpl:701"], "kind": ["amended"]})
    result = ParseResult((T("23/2031/QĐ-UBND", C("5", "2"), date="2031-08-05", typ="Quyết định"),))
    art = AE.build_article_events(docs, events, AE.text_shards(write_texts(tmp_path)), parse=lambda text: result)
    assert art.parses.select("affected_doc_id", "status", "n_changes").rows() == [("vbpl:701", "parsed", 1)]


TEXT = "\n".join([
    "BỘ MẪU", "Số: 80/2031/TT-BMA", "THÔNG TƯ Hướng dẫn quản lý thuế mẫu",
    "Điều 1. Phạm vi điều chỉnh", "Thông tư này hướng dẫn quản lý thuế mẫu.",
    "Điều 2. Hiệu lực thi hành", "1. Thông tư này có hiệu lực thi hành kể từ ngày 01 tháng 01 năm 2032.",
    "2. Thông tư này bãi bỏ nội dung tại các Thông tư sau:",
    "a) Điều 1 Thông tư số 19/2029/TT-BMA ngày 25/8/2029 của Bộ Mẫu sửa đổi Thông tư số 16/2028/TT-BMA;",
    "b) Khoản 2, khoản 3, khoản 4 Mục II Phần B và khoản 2, khoản 3, khoản 4 Mục IV Phần B Thông tư số 56/2028/TT-BMA "
    "ngày 23/6/2028 của Bộ Mẫu hướng dẫn thực hiện kê khai, nộp và quyết toán các khoản thu của Nhà nước quy định tại "
    "Điều 18 Quy chế quản lý tài chính của Công ty Mẫu ban hành kèm theo Nghị định số 142/2027/NĐ-CP ngày 5/9/2027 "
    "của Chính phủ."])


def test_units_of_an_acts_sections_never_become_another_acts_clauses() -> None:
    changes = {tp.target.number: [(c.article_no, c.clause, c.op) for c in tp.changes]
               for tp in parse_document(TEXT).targets}
    assert changes.get("19/2029/TT-BMA") == [("1", None, "repealed")]       # read today, as it should be
    assert not changes.get("142/2027/NĐ-CP")                                 # the decree's Điều 18 is not changed


EXPIRY = "\n".join([
    "BỘ MẪU", "Số: 10/2031/TT-BMA", "THÔNG TƯ Quy định về hồ sơ mẫu",
    "Điều 1. Phạm vi điều chỉnh", "Thông tư này quy định về hồ sơ mẫu.",
    "Điều 2. Hiệu lực thi hành", "1. Thông tư này có hiệu lực thi hành kể từ ngày 01 tháng 8 năm 2031.",
    "2. Các Thông tư sau đây hết hiệu lực kể từ ngày Thông tư này có hiệu lực thi hành:",
    "a) Thông tư số 33/2027/TT-BMA ngày 29 tháng 9 năm 2027 của Bộ trưởng Bộ Mẫu quy định chi tiết hồ sơ mẫu, trừ Điều 8 "
    "của Thông tư số 33/2027/TT-BMA;",
    "b) Thông tư số 34/2027/TT-BMA ngày 30 tháng 9 năm 2027 của Bộ trưởng Bộ Mẫu quy định hồ sơ mẫu khác."])


def test_the_article_an_exception_spares_is_never_changed() -> None:
    changes = {tp.target.number: [(c.article_no, c.op) for c in tp.changes] for tp in parse_document(EXPIRY).targets}
    assert ("8", "repealed") not in changes.get("33/2027/TT-BMA", [])
    assert not changes.get("33/2027/TT-BMA")             # the rest goes unsaid (whole_document), Điều 8 stays
