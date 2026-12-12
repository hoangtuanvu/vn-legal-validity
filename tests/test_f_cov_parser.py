"""Findings of the coverage review in the parser (amendments.py), found while spot-checking changes parsed from texts the
crosswalk matched. Synthetic text only (invented numbers and names)."""

from __future__ import annotations

from vn_legal_validity.amendments import parse_document

# An amending decision whose instructions cite the target with the target's own title, and that title says what the
# target did ("… về sửa đổi, bổ sung Điều 2, Điều 3 tại các quyết định …"): the title is not an instruction.
CITED_TITLE = "\n".join([
    "ỦY BAN NHÂN DÂN TỈNH MẪU A",
    "CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM",
    "Số: 43/2031/QĐ-UBND",
    "QUYẾT ĐỊNH",
    "Sửa đổi, bổ sung Điều 2 Quyết định số 19/2031/QĐ-UBND",
    "QUYẾT ĐỊNH:",
    "Điều 1. Sửa đổi, bổ sung Điều 2 Quyết định số 19/2031/QĐ-UBND ngày 18/4/2031 của UBND tỉnh về sửa đổi, bổ sung "
    "Điều 2, Điều 3 tại các quyết định ban hành bảng giá mẫu như sau:",
    "“Điều 2. Nội dung mẫu đã sửa đổi.”",
    "Điều 2. Hiệu lực thi hành",
    "Quyết định có hiệu lực kể từ ngày 15 tháng 10 năm 2031. Bãi bỏ Điều 2 Quyết định số 19/2031/QĐ-UBND ngày "
    "18/4/2031 của UBND tỉnh về sửa đổi, bổ sung Điều 2, Điều 3 tại các quyết định ban hành bảng giá mẫu.",
    "Điều 3. Tổ chức thực hiện",
    "Chánh Văn phòng Ủy ban nhân dân tỉnh chịu trách nhiệm thi hành Quyết định này.",
])


# COV-1 (the cited target's title, "về sửa đổi, bổ sung Điều 2, Điều 3 tại …", parsed as instructions): fixed in the
# parser: units that are the objects of a cited document's title are not this text's changes
def test_a_cited_title_saying_what_the_target_did_is_no_instruction() -> None:
    [target] = parse_document(CITED_TITLE).targets
    assert target.target.number == "19/2031/QĐ-UBND"
    assert [(c.article_no, c.op, c.acting_article_no) for c in target.changes] == [
        ("2", "amended", "1"), ("2", "repealed", "2")]
