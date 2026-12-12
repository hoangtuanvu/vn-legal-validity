"""The audit of verified `ok` verdicts, pack area (article_events.py, the builder): verified `ok` verdicts the real data showed wrong,
reproduced through `pack build --texts` with the real rules parser and invented documents only.

- AO-1: an instruction whose target the parser cannot name (a heading hard-wrapped before the province's name) is
  counted for no pair, so the pair stays `parsed` and the unit it changed is a verified `ok`.
- AO-2: the change dates of an act whose metadata date is the date of its closing article's exception, not of the act.
- AO-7: a change the parser read for a document that no document-level event links to the acting act is dropped as
  unanchored, and the unit it changed is a verified `ok`.

Later fixes: the parser now reads AO-1's wrapped heading, so its pair is rightly ``parsed``; the build
caps at ``partial`` every pair of an act one of whose instructions names no document (BUILD, D10), tested with AOA4, an
act whose first instruction names none. AO-2 follows D11: the act's changes are certain from the later of its two dates
(the metadata's, the exception's here) and a caution between them. AO-7: a change no event links is an evidence row
(D10): it withholds the verified ok of the unit it touches.

Every number, name, date and sentence below is invented.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from tests.synth import vbpl_tables, vileon_tables
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import build_pack, read_optional_table
from vn_legal_validity.vendor import vnlegal_text as V

REVISION = "0123456789abcdef0123456789abcdef01234567"
ON = "2036-06-01"

# doc_id, number, type, title, issue, effective, validity, own articles
DOCS = [
    ("AOX1", "05/2031/QĐ-UBND", "Quyết định", "Quyết định ban hành Quy định chức năng, nhiệm vụ của Sở Mẫu", "2031-01-21",
     "2031-01-31", "in_force_amended", ["1", "2", "3"]),
    ("AOA1", "22/2034/QĐ-UBND", "Quyết định", "Quyết định sửa đổi Quy định chức năng, nhiệm vụ của Sở Mẫu", "2034-04-21",
     "2034-05-01", "in_force", []),
    ("AOX2", "02/2034/TT-BMA", "Thông tư", "Thông tư quy định thử nghiệm mẫu", "2034-03-01", "2034-04-15",
     "in_force_amended", [str(i) for i in range(1, 21)]),
    ("AOA2", "105/2035/TT-BMA", "Thông tư", "Thông tư sửa đổi, bổ sung Thông tư số 02/2034/TT-BMA", "2035-10-31",
     "2036-01-01", "in_force", []),
    ("AOX3", "25/2030/NĐ-CP", "Nghị định", "Nghị định quy định đầu tư mẫu", "2030-02-28", "2030-02-28",
     "in_force_amended", [str(i) for i in range(1, 101)]),
    ("AOB3", "12/2031/NĐ-CP", "Nghị định", "Nghị định sửa đổi Nghị định số 25/2030/NĐ-CP", "2031-01-10", "2031-03-01",
     "in_force", []),
    ("AOA3", "35/2031/NĐ-CP", "Nghị định", "Nghị định quy định chi tiết hợp tác mẫu", "2031-03-29", "2031-03-29",
     "in_force", []),
    ("AOZ3", "63/2028/NĐ-CP", "Nghị định", "Nghị định quy định hợp tác mẫu", "2028-05-04", "2028-06-19", "expired",
     []),
    ("AOA4", "07/2035/TT-BMA", "Thông tư", "Thông tư sửa đổi Thông tư mẫu", "2035-03-01", "2035-04-15", "in_force", []),
]
# acting, affected, kind, date: AOA3 amends AOX3 in its text, but no event links them (it only replaces AOZ3)
EVENTS = [("AOA1", "AOX1", "amended", "2034-05-01"), ("AOA2", "AOX2", "amended", "2036-01-01"),
          ("AOB3", "AOX3", "amended", "2031-03-01"), ("AOA3", "AOZ3", "replaced", "2031-03-29"),
          ("AOA4", "AOX2", "amended", "2035-04-15")]
HEAD_PROV = "ỦY BAN NHÂN DÂN TỈNH MẪU\nSố: {n}\nTỉnh Mẫu, ngày {d}\nQUYẾT ĐỊNH\n{t}\nQUYẾT ĐỊNH:\n"
HEAD_GOV = "CHÍNH PHỦ\nSố: {n}\nHà Nội, ngày {d}\nNGHỊ ĐỊNH\n{t}\n"
TEXTS = {
    # the heading of Điều 1 is hard-wrapped before the province's name: the parser loses its target
    "AOA1": HEAD_PROV.format(n="22/2034/QĐ-UBND", d="21 tháng 4 năm 2034", t="SỬA ĐỔI MỘT SỐ ĐIỀU QUY ĐỊNH SỞ MẪU") + (
        "Điều 1. Sửa đổi Điểm b, Khoản 5, Điều 2 Quy định chức năng, nhiệm vụ, quyền hạn và cơ cấu tổ chức của Sở Mẫu "
        "tỉnh Bình\nPhước ban hành kèm theo Quyết định số 05/2031/QĐ-UBND ngày 21/01/2031 của Ủy ban nhân dân tỉnh, "
        "như sau:\n“b) Nội dung mẫu đã sửa;”.\n"
        "Điều 2. Bãi bỏ Điểm a, Điểm b, Khoản 3, Điều 3 Quy định chức năng, nhiệm vụ, quyền hạn và cơ cấu tổ chức của "
        "Sở Mẫu ban hành kèm theo Quyết định số 05/2031/QĐ-UBND ngày 21/01/2031 của UBND tỉnh.\n"
        "Điều 3. Quyết định này có hiệu lực thi hành kể từ ngày 01 tháng 5 năm 2034.\n"),
    # the act takes effect on 31/10/2035; only khoản 1 Điều 15 of the amended circular waits for 01/01/2036
    "AOA2": "BỘ MẪU\nSố: 105/2035/TT-BMA\nHà Nội, ngày 31 tháng 10 năm 2035\nTHÔNG TƯ\nSỬA ĐỔI THÔNG TƯ MẪU\n" + (
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 02/2034/TT-BMA\n"
        "1. Sửa đổi, bổ sung khoản 1 Điều 3 như sau:\n“1. Nội dung mẫu đã sửa.”.\n"
        "2. Sửa đổi, bổ sung khoản 1 Điều 15 như sau:\n“1. Nội dung mẫu khác.”.\n"
        "Điều 2. Điều khoản thi hành\n"
        "1. Thông tư này có hiệu lực thi hành kể từ ngày 31 tháng 10 năm 2035, trừ trường hợp quy định tại khoản 2 "
        "Điều này.\n"
        "2. Quy định tại khoản 1 Điều 15 của Thông tư số 02/2034/TT-BMA (được sửa đổi, bổ sung tại khoản 2 Điều 1 của "
        "Thông tư này) có hiệu lực thi hành kể từ ngày 01 tháng 01 năm 2036.\n"),
    "AOB3": HEAD_GOV.format(n="12/2031/NĐ-CP", d="10 tháng 01 năm 2031", t="SỬA ĐỔI NGHỊ ĐỊNH MẪU") + (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 25/2030/NĐ-CP\n"
        "1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:\n“2. Nội dung mẫu.”.\n"
        "Điều 2. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 3 năm 2031.\n"),
    "AOA3": HEAD_GOV.format(n="35/2031/NĐ-CP", d="29 tháng 3 năm 2031", t="QUY ĐỊNH CHI TIẾT HỢP TÁC MẪU") + (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định chi tiết hợp tác mẫu.\n"
        "Điều 2. Sửa đổi, bổ sung một số điều của Nghị định số 25/2030/NĐ-CP ngày 28 tháng 02 năm 2030 của Chính phủ "
        "quy định đầu tư mẫu\n1. Sửa đổi Điều 77 như sau:\n“Điều 77. Nội dung mẫu mới”.\n"
        "Điều 3. Hiệu lực thi hành\nNghị định này có hiệu lực thi hành từ ngày 29 tháng 3 năm 2031 và thay thế Nghị định "
        "số 63/2028/NĐ-CP.\n"),
    # an act whose first instruction names no document at all (the title names none either): a target-less instruction
    "AOA4": "BỘ MẪU\nSố: 07/2035/TT-BMA\nHà Nội, ngày 01 tháng 3 năm 2035\nTHÔNG TƯ\nSỬA ĐỔI THÔNG TƯ MẪU\n" + (
        "Điều 1. Sửa đổi khoản 2 Điều 9 như sau:\n“2. Nội dung mẫu đã sửa.”.\n"
        "Điều 2. Bãi bỏ khoản 4 Điều 11 Thông tư số 02/2034/TT-BMA ngày 01 tháng 3 năm 2034 của Bộ trưởng Bộ Mẫu.\n"
        "Điều 3. Thông tư này có hiệu lực thi hành kể từ ngày 15 tháng 4 năm 2035.\n"),
}


def _inputs(root: Path) -> tuple[Path, Path, Path]:
    vt = vileon_tables()
    docs, arts, changes = vt["documents"], vt["articles"], vt["changes"]
    extra = pl.DataFrame([{
        "doc_id": d, "doc_number": n, "doc_number_key": V.docnum_key(n), "doc_type_vi": t, "title_vi": title,
        "title_core": title, "issue_date": iss, "effective_date": eff, "expiry_date": None, "validity": val,
        "in_force": val != "expired", "status_text_conflict": False, "legal_force_rank": 1,
        "url": f"https://example.invalid/{d}"} for d, n, t, title, iss, eff, val, _ in DOCS], schema=docs.schema)
    own = pl.DataFrame([{"article_id": f"{d}::dieu-{no}", "doc_id": d, "article_no": no, "segment": "main",
                         "heading": f"Điều {no}", "position": i}
                        for d, *_, nos in DOCS for i, no in enumerate(nos)], schema=arts.schema)
    events = pl.DataFrame([{"change_id": f"{a}-{k}-{b}", "acting_doc_id": a, "affected_doc_id": b, "kind": k,
                            "effective_date": e, "evidence": "(synthetic evidence)"} for a, b, k, e in EVENTS],
                          schema=changes.schema)
    vt = {**vt, "documents": pl.concat([docs, extra]), "articles": pl.concat([arts, own]),
          "changes": pl.concat([changes, events])}
    kg, vb, texts = root / "kg", root / "vbpl", root / "texts" / REVISION
    for d in (kg, vb, texts):
        d.mkdir(parents=True)
    for name, df in vt.items():
        df.write_parquet(kg / f"{name}.parquet")
    meta, rels = vbpl_tables()
    meta.write_parquet(vb / "metadata.parquet")
    rels.write_parquet(vb / "relationships.parquet")
    numbers = {d: n for d, n, *_ in DOCS}
    pl.DataFrame([{"id": d, "doc_number": numbers[d], "vn_text": t} for d, t in TEXTS.items()]).write_parquet(
        texts / "documents-00000-of-00001.parquet")
    return kg, vb, texts


@pytest.fixture(scope="module")
def pack(tmp_path_factory) -> Path:
    kg, vb, texts = _inputs(tmp_path_factory.mktemp("ao-inputs"))
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", count_on="2026-12-09",
                      out_dir=tmp_path_factory.mktemp("ao-pack"), texts_dir=texts)


@pytest.fixture(scope="module")
def idx(pack) -> ValidityIndex:
    return ValidityIndex.load(pack, profile="vileon+vbpl")


def _status(pack: Path, acting: str, affected: str) -> str:
    p = read_optional_table(pack, "amendment_parses")
    return p.filter((pl.col("acting_doc_id") == acting) & (pl.col("affected_doc_id") == affected))["status"].item()


def test_an_instruction_whose_target_is_lost_keeps_its_pair_from_being_parsed(pack, idx) -> None:
    # AOA1: the wrapped heading is read now (PT), so the pair is rightly parsed, and the point Điều 1 amends is the
    # regulation's (D1, at Điều <= 5: a caution), never a verified ok
    assert _status(pack, "AOA1", "AOX1") == "parsed"
    assert idx.article_state("AOX1", "2", clause="5", point="b", on=ON).state != "in_force"
    # AOA4: its Điều 1 names no document at all; the pair its Điều 2 makes is at most partial (BUILD), and the clause
    # Điều 1 rewrote is not known article by article, never a verified ok
    assert _status(pack, "AOA4", "AOX2") == "partial"
    assert idx.article_state("AOX2", "9", clause="2", on="2035-06-01").state == "unverified"
    assert idx.article_state("AOX2", "11", clause="4", on="2035-06-01").state == "repealed"


def test_the_changes_of_an_act_take_its_own_main_effective_date(pack, idx) -> None:
    # D11: the text says 2035-10-31 for the act, the metadata 2036-01-01 (the exception's day): the change is certain
    # from the later date and uncertain from the earlier one; the exception's own date stays certain
    ev = read_optional_table(pack, "article_events").filter(pl.col("acting_doc_id") == "AOA2")
    dates = {(r["article_no"], r["clause"]): (r["effective_date"], r["uncertain_from"]) for r in ev.iter_rows(named=True)}
    assert dates[("3", "1")] == ("2036-01-01", "2035-10-31")
    assert dates[("15", "1")] == ("2036-01-01", None)
    before = idx.article_state("AOX2", "3", clause="1", on="2035-10-30")
    window = idx.article_state("AOX2", "3", clause="1", on="2035-12-01")
    after = idx.article_state("AOX2", "3", clause="1", on="2036-02-01")
    assert before.state != "amended" and window.state in ("amended", "unverified") and after.state == "amended"
    assert "2035-10-31" in window.text and "2036-01-01" in window.text      # a caution naming both dates


def test_a_unit_an_unanchored_change_touched_is_never_a_verified_ok(pack, idx) -> None:
    # D10: no event links AOA3 to 25/2030 (it replaces 63/2028), so the change is an evidence row: never a change,
    # but the unit it touches is no longer a verified ok, and the line names the act
    ev = read_optional_table(pack, "article_events").filter(pl.col("acting_doc_id") == "AOA3")
    assert ev.select("affected_doc_id", "article_no", "op", "evidence_only").rows() == [("AOX3", "77", "amended", True)]
    av = idx.article_state("AOX3", "77", on="2032-01-01")
    assert av.state == "unverified" and "35/2031/NĐ-CP" in av.text and av.changes == ()
    assert idx.article_state("AOX3", "77", on="2031-03-28").state == "in_force"      # before its date: as before


def test_the_pack_reads_the_rest_of_these_texts_as_intended(pack, idx) -> None:
    # what is right today, so the xfails above fail for their own reason only
    ev = read_optional_table(pack, "article_events")
    a1 = ev.filter(pl.col("acting_doc_id") == "AOA1").select("article_no", "clause", "point", "op", "attached").rows()
    assert sorted(a1) == [("2", "5", "b", "amended", True),     # Điều 1's wrapped heading is read (AO-1, parser side)
                          ("3", "3", "a", "repealed", True), ("3", "3", "b", "repealed", True)]
    assert _status(pack, "AOB3", "AOX3") == "parsed"
    assert ev.filter((pl.col("acting_doc_id") == "AOA3") & ~pl.col("evidence_only")).height == 0   # no change row (D10)
    assert idx.article_state("AOX3", "5", clause="2", on="2032-01-01").state == "amended"
    assert idx.article_state("AOX2", "15", clause="1", on="2036-06-01").state == "amended"
