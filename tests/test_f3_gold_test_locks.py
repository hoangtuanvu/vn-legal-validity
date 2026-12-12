"""The parser's gold test split: locks on what the held-out measurement of the amendment parser relied on (passing tests).

The held-out run found no missed change inside a pair reported ``parsed``: every miss sat in a pair the build reports
``partial`` or ``no_items``, and the index then gives a caution after the acting act's date instead of a verified
answer. These tests lock that chain end to end (the real rules parser, ``pack build --texts``, the index) on invented
documents, and the parser property the scorer's ``--attached`` modes depend on:

- an annex instruction beside an article-level instruction keeps the pair ``partial``, so a unit the parser did not
  read stays ``unverified`` after the act's date (on the held-out split this, not the recall guard, is what kept 17
  of 29 misses from being silent);
- an act linked to a document whose text the parser finds no target in is ``no_items``, and the document's units
  stay ``unverified`` after the act's date;
- parser v2 reports no ``attached_regulation``: a unit of a regulation issued with a document is that document's
  change flagged ``attached``.

Synthetic data only: every number, name and sentence is invented.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from tests.synth import vbpl_tables, vileon_tables
from tests.test_article_attached_e2e import AMENDING_TEXT as D1_TEXT
from vn_legal_validity import amendments as A
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import build_pack, read_optional_table
from vn_legal_validity.vendor import vnlegal_text as V

REVISION = "0123456789abcdef0123456789abcdef01234567"       # a made-up texts revision (the snapshot folder's name)
SUBJECT = "quy định về quản lý giống cây mẫu"
ANNEXED, SILENT = "Q47", "Q48"                              # the two amended decrees
ANNEX_ACT, NO_TARGET_ACT = "Q19", "Q37"                     # their amending decrees
ANNEX_TEXT = "\n".join([
    "CHÍNH PHỦ", "Số: 19/2033/NĐ-CP", "Hà Nội, ngày 15 tháng 5 năm 2033", "NGHỊ ĐỊNH",
    f"Sửa đổi, bổ sung một số điều của Nghị định số 47/2031/NĐ-CP ngày 01 tháng 6 năm 2031 của Chính phủ {SUBJECT}",
    f"Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 47/2031/NĐ-CP ngày 01 tháng 6 năm 2031 của Chính phủ "
    f"{SUBJECT}",
    "1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:",
    "“2. Giống cây mẫu được lưu giữ tại cơ sở do cơ quan quản lý chỉ định.”",
    "2. Thay thế Phụ lục II ban hành kèm theo Nghị định số 47/2031/NĐ-CP bằng Phụ lục ban hành kèm theo Nghị định này.",
    "Điều 2. Hiệu lực thi hành", "Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2033."])
NO_TARGET_TEXT = "\n".join([
    "CHÍNH PHỦ", "Số: 37/2034/NĐ-CP", "Hà Nội, ngày 10 tháng 6 năm 2034", "NGHỊ ĐỊNH",
    "Quy định về lưu giữ giống cây mẫu",
    "Điều 1. Phạm vi điều chỉnh", "Nghị định này quy định việc lưu giữ giống cây mẫu tại các cơ sở được chỉ định.",
    "Điều 2. Hiệu lực thi hành", "Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2034."])


def _inputs(root: Path) -> tuple[Path, Path, Path]:
    """tests/synth.py's world plus two decrees (nine articles each), their amending decrees, ViLeOn's document-level
    events and a texts dataset holding the two amending texts."""
    vt = vileon_tables()
    docs = vt["documents"]
    rows = [(ANNEXED, "47/2031/NĐ-CP", f"Nghị định {SUBJECT}", "2031-06-01", "2031-07-01", "in_force_amended"),
            (SILENT, "48/2031/NĐ-CP", "Nghị định quy định về kiểm định giống cây mẫu", "2031-06-01", "2031-07-01",
             "in_force_amended"),
            (ANNEX_ACT, "19/2033/NĐ-CP", "Nghị định sửa đổi, bổ sung một số điều của Nghị định số 47/2031/NĐ-CP",
             "2033-05-15", "2033-07-01", "in_force"),
            (NO_TARGET_ACT, "37/2034/NĐ-CP", "Nghị định quy định về lưu giữ giống cây mẫu", "2034-06-10", "2034-07-01",
             "in_force")]
    extra = pl.DataFrame([{
        "doc_id": d, "doc_number": n, "doc_number_key": V.docnum_key(n), "doc_type_vi": "Nghị định", "title_vi": t,
        "title_core": t, "issue_date": iss, "effective_date": eff, "expiry_date": None, "validity": val,
        "in_force": True, "status_text_conflict": False, "legal_force_rank": 1, "url": f"https://example.invalid/{d}"}
        for d, n, t, iss, eff, val in rows], schema=docs.schema)
    arts = vt["articles"]
    own = pl.DataFrame([{"article_id": f"{d}::dieu-{no}", "doc_id": d, "article_no": str(no), "segment": "main",
                         "heading": f"Điều {no}", "position": no} for d in (ANNEXED, SILENT) for no in range(1, 10)],
                       schema=arts.schema)
    changes = vt["changes"]
    events = pl.DataFrame([{"change_id": f"{a}-amended-{f}", "acting_doc_id": a, "affected_doc_id": f,
                            "kind": "amended", "effective_date": day, "evidence": "(synthetic evidence)"}
                           for a, f, day in ((ANNEX_ACT, ANNEXED, "2033-07-01"), (NO_TARGET_ACT, SILENT, "2034-07-01"))],
                          schema=changes.schema)
    vt = {**vt, "documents": pl.concat([docs, extra]), "articles": pl.concat([arts, own]),
          "changes": pl.concat([changes, events])}
    kg, vb, texts = root / "vileon-kg", root / "vbpl", root / "texts" / REVISION
    for d in (kg, vb, texts):
        d.mkdir(parents=True)
    for name, df in vt.items():
        df.write_parquet(kg / f"{name}.parquet")
    meta, rels = vbpl_tables()
    meta.write_parquet(vb / "metadata.parquet")
    rels.write_parquet(vb / "relationships.parquet")
    pl.DataFrame([{"id": ANNEX_ACT, "doc_number": "19/2033/NĐ-CP", "vn_text": ANNEX_TEXT},
                  {"id": NO_TARGET_ACT, "doc_number": "37/2034/NĐ-CP", "vn_text": NO_TARGET_TEXT}]).write_parquet(
        texts / "documents-00000-of-00001.parquet")
    return kg, vb, texts


@pytest.fixture(scope="module")
def pack(tmp_path_factory) -> Path:
    kg, vb, texts = _inputs(tmp_path_factory.mktemp("gt-inputs"))
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", count_on="2026-12-09",
                      out_dir=tmp_path_factory.mktemp("gt-pack"), texts_dir=texts)


@pytest.fixture(scope="module")
def idx(pack) -> ValidityIndex:
    return ValidityIndex.load(pack, verify=True)


def _statuses(pack: Path) -> dict[tuple[str, str], tuple[str, int]]:
    t = read_optional_table(pack, "amendment_parses")
    assert t is not None
    return {(a, f): (s, n) for a, f, s, n in t.select("acting_doc_id", "affected_doc_id", "status",
                                                      "n_changes").iter_rows()}


def test_parser_v2_reports_no_attached_regulation_reason() -> None:
    """The scorer's --attached map sets aside only targets with an attached_regulation reason: none exists in v2, so
    map and strict score alike, and a regulation's units are matched as the issuing document's own."""
    assert "attached_regulation" not in A.REASONS
    [tp] = A.parse_document(D1_TEXT).targets
    assert [(c.article_no, c.op, c.attached) for c in tp.changes] == [("2", "repealed", True), ("7", "repealed", True)]
    assert tp.unparsed == ()


def test_an_annex_instruction_keeps_its_pair_partial(pack) -> None:
    [tp] = A.parse_document(ANNEX_TEXT).targets
    assert [(c.article_no, c.clause, c.op, c.acting_article_no) for c in tp.changes] == [("5", "2", "amended", "1")]
    assert tp.unparsed == ("annex",) and tp.items_seen == 2
    assert _statuses(pack)[(ANNEX_ACT, ANNEXED)] == ("partial", 1)


def test_a_unit_the_parser_did_not_read_stays_a_caution_after_a_partial_act(idx) -> None:
    after = idx.article_state(ANNEXED, "7", on="2033-08-01")
    assert after.state == "unverified" and not after.complete and after.unparsed == (ANNEX_ACT,)
    assert idx.article_state(ANNEXED, "5", clause="2", on="2033-08-01").state == "amended"
    before = idx.article_state(ANNEXED, "7", on="2033-06-01")
    assert before.state == "in_force" and before.complete
    [c] = idx.check_answer("Theo Điều 7 Nghị định 47/2031/NĐ-CP, giống cây mẫu được lưu giữ.", "2033-08-01").citations
    assert c.flag == "article_unverified"


def test_a_linked_act_whose_text_names_no_target_is_no_items_and_a_caution(pack, idx) -> None:
    assert A.parse_document(NO_TARGET_TEXT).targets == ()
    assert _statuses(pack)[(NO_TARGET_ACT, SILENT)] == ("no_items", 0)
    after = idx.article_state(SILENT, "3", on="2034-08-01")
    assert after.state == "unverified" and not after.complete and after.unparsed == (NO_TARGET_ACT,)
    before = idx.article_state(SILENT, "3", on="2034-06-01")
    assert before.state == "in_force" and before.complete
