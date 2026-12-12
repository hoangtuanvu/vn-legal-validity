"""The article-level contract end to end (docs/design.md §4): the parser's ``narrowed`` and ``effective_from``, the builder's optional columns
(``narrowed``, ``evidence_only``, ``uncertain_from``) and D9's document links, read by the index and the CLI.

One pack is built (``pack.build_pack`` with ``texts_dir`` and the real rules parser, no stand-in) from tests/synth.py's
inputs, the document-level audit's world (a "Bãi bỏ" link only vbpl.vn records) and these invented documents:

- D10: Nghị định 35/2031/NĐ-CP amends Điều 77 of Nghị định 25/2030/NĐ-CP in its text, but no document-level event
  links the two (it replaces 63/2028): an evidence row. It decides nothing; from its date it withholds the verified ok
  of Điều 77 (``article_unverified`` naming the act; check exits 0).
- D11: Nghị quyết 07/2034/NQ-HĐND repeals khoản 1 Điều 2 of 32/2032/NQ-HĐND; the record dates it by the day it was
  passed (2034-06-14), its text says it takes effect on 2034-07-01: certain from 2034-07-01, a caution naming both
  dates between them, never ``article_repealed`` there.
- AO-5 (``narrowed``): Nghị định 802/2031/NĐ-CP repeals Điều 7 of 801/2029/NĐ-CP outright and, in another article,
  the fee rules "quy định tại Điều 7" (a narrowed repeal): the outright repeal stands (check exits 1); a narrowed repeal
  alone (Điều 8) is a caution.
- AO-1 (the target-less cap): Thông tư 07/2035/TT-BMA's first article names no document: every pair of the act is at
  most partial, and the clause it rewrote is never a verified ok.
- D9 (a): the joint circular of the document-level audit's world reads ``conflict`` from the repealing circular's date in the fused profile,
  with the note naming it; profile vileon never reads the link.

Every number, name, date and sentence is invented.
"""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl
import pytest

from tests.test_f3_audit_doc_pack import NUMBER as JOINT_NUMBER
from tests.test_f3_audit_doc_pack import _inputs as linked_inputs
from vn_legal_validity import distribution
from vn_legal_validity.amendments import METHOD
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import (
    LINKS_FILE,
    OPTIONAL_FILES,
    build_pack,
    gate_packs,
    read_manifest,
    read_optional_table,
)
from vn_legal_validity.vendor import vnlegal_text as V

REVISION = "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c"
GOV = "CHÍNH PHỦ\nSố: {n}\nHà Nội, ngày {d}\nNGHỊ ĐỊNH\n{t}\n"
HDND = "HỘI ĐỒNG NHÂN DÂN TỈNH MẪU\nSố: {n}\nMẫu, ngày {d}\nNGHỊ QUYẾT\n{t}\n"
# doc_id, number, type, title, issue, effective, validity, own articles
DOCS = [
    ("E25", "25/2030/NĐ-CP", "Nghị định", "Nghị định quy định đầu tư mẫu", "2030-02-28", "2030-02-28",
     "in_force_amended", [str(i) for i in range(1, 101)]),
    ("E12", "12/2031/NĐ-CP", "Nghị định", "Nghị định sửa đổi Nghị định số 25/2030/NĐ-CP", "2031-01-10", "2031-03-01",
     "in_force", []),
    ("E35", "35/2031/NĐ-CP", "Nghị định", "Nghị định quy định chi tiết hợp tác mẫu", "2031-03-29", "2031-03-29",
     "in_force", []),
    ("E63", "63/2028/NĐ-CP", "Nghị định", "Nghị định quy định hợp tác mẫu", "2028-05-04", "2028-06-19", "expired", []),
    ("R32", "32/2032/NQ-HĐND", "Nghị quyết", "Nghị quyết quy định mức hỗ trợ đội mẫu", "2032-12-09", "2032-12-18",
     "in_force_amended", ["1", "2", "3"]),
    ("R07", "07/2034/NQ-HĐND", "Nghị quyết", "Nghị quyết quy định tiêu chí thành lập tổ mẫu", "2034-06-14",
     "2034-06-14", "in_force"),          # the record's date is the day it was passed
    ("N801", "801/2029/NĐ-CP", "Nghị định", "Nghị định quy định lệ phí mẫu", "2029-12-30", "2030-02-15",
     "in_force_amended", [str(i) for i in range(1, 13)]),
    ("N802", "802/2031/NĐ-CP", "Nghị định", "Nghị định sửa đổi Nghị định số 801/2029/NĐ-CP", "2031-12-28",
     "2032-01-01", "in_force", []),
    ("T02", "02/2034/TT-BMA", "Thông tư", "Thông tư quy định thử nghiệm mẫu", "2034-03-01", "2034-04-15",
     "in_force_amended", [str(i) for i in range(1, 21)]),
    ("T07", "07/2035/TT-BMA", "Thông tư", "Thông tư sửa đổi Thông tư mẫu", "2035-03-01", "2035-04-15", "in_force", []),
]
DOCS = [d if len(d) == 8 else (*d, []) for d in DOCS]
EVENTS = [("E12", "E25", "amended", "2031-03-01"), ("E35", "E63", "replaced", "2031-03-29"), ("R07", "R32", "partially_repealed", "2034-06-14"),
          ("N802", "N801", "amended", "2032-01-01"), ("T07", "T02", "amended", "2035-04-15")]
TEXTS = {
    # the one act the metadata says amends 25/2030: read in full, so 25/2030 is known article by article
    "E12": GOV.format(n="12/2031/NĐ-CP", d="10 tháng 01 năm 2031", t="SỬA ĐỔI NGHỊ ĐỊNH MẪU") + (
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 25/2030/NĐ-CP\n"
        "1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:\n“2. Nội dung mẫu.”\n"
        "Điều 2. Nghị định này có hiệu lực thi hành từ ngày 01 tháng 3 năm 2031.\n"),
    "E35": GOV.format(n="35/2031/NĐ-CP", d="29 tháng 3 năm 2031", t="QUY ĐỊNH CHI TIẾT HỢP TÁC MẪU") + (
        "Điều 1. Phạm vi điều chỉnh\nNghị định này quy định chi tiết hợp tác mẫu.\n"
        "Điều 2. Sửa đổi, bổ sung một số điều của Nghị định số 25/2030/NĐ-CP ngày 28 tháng 02 năm 2030 của Chính phủ "
        "quy định đầu tư mẫu\n1. Sửa đổi Điều 77 như sau:\n“Điều 77. Nội dung mẫu mới”.\n"
        "Điều 3. Hiệu lực thi hành\nNghị định này có hiệu lực thi hành từ ngày 29 tháng 3 năm 2031 và thay thế Nghị định "
        "số 63/2028/NĐ-CP.\n"),
    "R07": HDND.format(n="07/2034/NQ-HĐND", d="14 tháng 6 năm 2034", t="QUY ĐỊNH TIÊU CHÍ THÀNH LẬP TỔ MẪU") + (
        "Điều 1. Phạm vi điều chỉnh\nNghị quyết này quy định tiêu chí thành lập tổ mẫu.\n"
        "Điều 2. Điều khoản thi hành\n"
        "1. Bãi bỏ khoản 1 Điều 2 Nghị quyết số 32/2032/NQ-HĐND ngày 09 tháng 12 năm 2032 của Hội đồng nhân dân tỉnh "
        "Mẫu quy định mức hỗ trợ đội mẫu.\n"
        "2. Nghị quyết này đã được Hội đồng nhân dân tỉnh Mẫu khóa X, kỳ họp thứ 20 thông qua ngày 14 tháng 6 năm 2034 "
        "và có hiệu lực từ ngày 01 tháng 7 năm 2034.\n"),
    "N802": GOV.format(n="802/2031/NĐ-CP", d="28 tháng 12 năm 2031", t="SỬA ĐỔI NGHỊ ĐỊNH MẪU") + (
        "Điều 1. Bãi bỏ Điều 7 Nghị định số 801/2029/NĐ-CP ngày 30 tháng 12 năm 2029 của Chính phủ.\n"
        "Điều 2. Bãi bỏ quy định về lệ phí mẫu được quy định tại Điều 7 và Điều 8 của Nghị định số 801/2029/NĐ-CP ngày "
        "30 tháng 12 năm 2029 của Chính phủ.\n"
        "Điều 3. Nghị định này có hiệu lực từ ngày 01 tháng 01 năm 2032.\n"),
    "T07": "BỘ MẪU\nSố: 07/2035/TT-BMA\nHà Nội, ngày 01 tháng 3 năm 2035\nTHÔNG TƯ\nSỬA ĐỔI THÔNG TƯ MẪU\n" + (
        "Điều 1. Sửa đổi khoản 2 Điều 9 như sau:\n“2. Nội dung mẫu đã sửa.”.\n"
        "Điều 2. Bãi bỏ khoản 4 Điều 11 Thông tư số 02/2034/TT-BMA ngày 01 tháng 3 năm 2034 của Bộ trưởng Bộ Mẫu.\n"
        "Điều 3. Thông tư này có hiệu lực thi hành kể từ ngày 15 tháng 4 năm 2035.\n"),
}


def _inputs(root: Path) -> tuple[Path, Path, Path]:
    kg, vb = linked_inputs(root)
    tables = {p.stem: pl.read_parquet(p) for p in kg.glob("*.parquet")}
    docs = tables["documents"]
    extra = pl.DataFrame([{
        "doc_id": d, "doc_number": n, "doc_number_key": V.docnum_key(n), "doc_type_vi": t, "title_vi": title,
        "title_core": title, "issue_date": iss, "effective_date": eff, "expiry_date": None, "validity": val,
        "in_force": val != "expired", "status_text_conflict": False, "legal_force_rank": 1,
        "url": f"https://example.invalid/{d}"} for d, n, t, title, iss, eff, val, _ in DOCS], schema=docs.schema)
    own = pl.DataFrame([{"article_id": f"{d}::dieu-{no}", "doc_id": d, "article_no": no, "segment": "main",
                         "heading": f"Điều {no}", "position": i}
                        for d, *_, nos in DOCS for i, no in enumerate(nos)], schema=tables["articles"].schema)
    events = pl.DataFrame([{"change_id": f"{a}-{k}-{b}", "acting_doc_id": a, "affected_doc_id": b, "kind": k,
                            "effective_date": e, "evidence": "(synthetic evidence)"} for a, b, k, e in EVENTS],
                          schema=tables["changes"].schema)
    tables["documents"] = pl.concat([docs, extra])
    tables["articles"] = pl.concat([tables["articles"], own])
    tables["changes"] = pl.concat([tables["changes"], events])
    for name, df in tables.items():
        df.write_parquet(kg / f"{name}.parquet")
    texts = root / "texts" / REVISION
    texts.mkdir(parents=True)
    numbers = {d: n for d, n, *_ in DOCS}
    pl.DataFrame([{"id": d, "doc_number": numbers[d], "vn_text": t} for d, t in TEXTS.items()]).write_parquet(
        texts / "documents-00000-of-00001.parquet")
    return kg, vb, texts


@pytest.fixture(scope="module")
def pack(tmp_path_factory) -> Path:
    kg, vb, texts = _inputs(tmp_path_factory.mktemp("contract-inputs"))
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", count_on="2026-12-09",
                      out_dir=tmp_path_factory.mktemp("contract-pack"), texts_dir=texts)


@pytest.fixture(scope="module")
def plain(tmp_path_factory) -> Path:
    kg, vb, _texts = _inputs(tmp_path_factory.mktemp("contract-inputs-plain"))
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", count_on="2026-12-09",
                      out_dir=tmp_path_factory.mktemp("contract-plain"))


@pytest.fixture(scope="module")
def idx(pack) -> ValidityIndex:
    return ValidityIndex.load(pack, profile="vileon+vbpl", verify=True)


def _rows(pack: Path, acting: str) -> list[dict]:
    ev = read_optional_table(pack, "article_events")
    return ev.filter(pl.col("acting_doc_id") == acting).to_dicts()


def _status(pack: Path, acting: str, affected: str) -> str | None:
    p = read_optional_table(pack, "amendment_parses")
    hit = p.filter((pl.col("acting_doc_id") == acting) & (pl.col("affected_doc_id") == affected))["status"]
    return hit.item() if hit.len() else None


def _check(pack: Path, tmp_path: Path, answer: str, on: str, capsys) -> tuple[int, dict]:
    f = tmp_path / "answer.txt"
    f.write_text(answer, encoding="utf-8")
    code = main(["check", "--pack", str(pack), "--on", on, "--json", str(f)])
    return code, json.loads(capsys.readouterr().out)


def _flag(out: dict) -> tuple[str, str]:
    (c,) = out["report"]["citations"]
    return c["flag"], c.get("suggestion") or ""


# --------------------------------------------------------------------------------------------- the pack itself
def test_the_pack_carries_every_optional_file_and_column_and_travels(pack, plain) -> None:
    m = read_manifest(pack)
    assert {*OPTIONAL_FILES, LINKS_FILE} <= set(m["files"]) and m["format_version"] == 1
    ev = read_optional_table(pack, "article_events")
    assert {"attached", "narrowed", "evidence_only", "uncertain_from"} <= set(ev.columns)
    assert set(ev["method"].to_list()) == {METHOD}
    st = m["stats"]["articles"]
    assert st["evidence_only"]["rows"] >= 1 and st["narrowed"] >= 1 and st["effective_from"]["changes"] >= 1
    assert st["changes"] == int((~ev["evidence_only"]).sum())          # evidence rows are never counted as changes
    distribution._check_publishable(pack, m)                            # the publish guard takes every file
    g = gate_packs(plain, pack, on="2026-12-09")
    checks = {c["check"]: c["passed"] for c in g["checks"]}
    assert checks["article files"] and checks["document links"], g["checks"]


# --------------------------------------------------------------------------------------------- D10: evidence rows
def test_an_evidence_row_withholds_a_verified_ok_and_decides_nothing(pack, idx, tmp_path, capsys) -> None:
    (row,) = _rows(pack, "E35")
    assert (row["affected_doc_id"], row["article_no"], row["op"], row["evidence_only"]) == ("E25", "77", "amended",
                                                                                         True)
    assert _status(pack, "E35", "E25") is None                         # never a pair: no coverage either way
    assert _status(pack, "E12", "E25") == "parsed"
    before, after = idx.article_state("E25", "77", on="2031-03-28"), idx.article_state("E25", "77", on="2031-06-01")
    assert before.state == "in_force" and after.state == "unverified" and after.changes == ()
    assert "35/2031/NĐ-CP" in after.text and "chưa ghi nhận" in after.text
    assert idx.article_state("E25", "76", on="2031-06-01").state == "in_force"      # only the unit it touches
    code, report = _check(pack, tmp_path, "Theo Điều 77 Nghị định 25/2030/NĐ-CP, nhà đầu tư phải đăng ký.",
                          "2031-06-01", capsys)
    assert code == 0 and _flag(report)[0] == "article_unverified"


# --------------------------------------------------------------------------------------------- D11: uncertain windows
def test_a_window_between_the_records_date_and_the_texts_is_a_caution(pack, tmp_path, capsys) -> None:
    (row,) = _rows(pack, "R07")
    assert (row["op"], row["effective_date"], row["uncertain_from"]) == ("repealed", "2034-07-01", "2034-06-14")
    answer = "Theo khoản 1 Điều 2 Nghị quyết 32/2032/NQ-HĐND, mức hỗ trợ như sau."
    outcomes = {on: _check(pack, tmp_path, answer, on, capsys) for on in ("2034-06-13", "2034-06-20", "2034-07-01")}
    assert outcomes["2034-06-13"][0] == 0 and _flag(outcomes["2034-06-13"][1])[0] == "ok"
    code, report = outcomes["2034-06-20"]
    flag, line = _flag(report)
    assert code == 0 and flag == "article_unverified" and "2034-06-14" in line and "2034-07-01" in line
    assert outcomes["2034-07-01"][0] == 1 and _flag(outcomes["2034-07-01"][1])[0] == "article_repealed"


# --------------------------------------------------------------------------------------------- AO-5: narrowed
def test_a_narrowed_repeal_never_absorbs_the_same_acts_outright_repeal(pack, idx, tmp_path, capsys) -> None:
    rows = {(r["article_no"], r["op"], r["narrowed"]) for r in _rows(pack, "N802")}
    assert rows == {("7", "repealed", False), ("7", "amended", True), ("8", "amended", True)}
    assert idx.article_state("N801", "7", on="2032-06-01").state == "repealed"
    code, report = _check(pack, tmp_path, "Theo Điều 7 Nghị định 801/2029/NĐ-CP, lệ phí như sau.", "2032-06-01", capsys)
    assert code == 1 and _flag(report)[0] == "article_repealed"
    # Điều 8 alone: a part of it may be repealed, never the whole article and never a verified ok
    eight = idx.article_state("N801", "8", on="2032-06-01")
    assert eight.state == "amended" and "một phần" in eight.text
    code, report = _check(pack, tmp_path, "Theo Điều 8 Nghị định 801/2029/NĐ-CP, lệ phí như sau.", "2032-06-01", capsys)
    assert code == 0 and _flag(report)[0] == "article_amended"


# --------------------------------------------------------------------------------------------- AO-1: the cap
def test_an_act_with_a_target_less_instruction_never_makes_a_parsed_pair(pack, idx) -> None:
    assert _status(pack, "T07", "T02") == "partial"
    assert idx.article_state("T02", "9", clause="2", on="2035-06-01").state == "unverified"
    assert idx.article_state("T02", "11", clause="4", on="2035-06-01").state == "repealed"
    assert read_manifest(pack)["stats"]["articles"]["target_less"]["pairs_capped"] >= 1


# --------------------------------------------------------------------------------------------- D9 (a): links
def test_a_link_only_vbpl_records_makes_a_conflict_in_the_fused_profile_only(pack, tmp_path, capsys) -> None:
    answer = f"Theo Thông tư liên tịch {JOINT_NUMBER}, mức trợ cấp được điều chỉnh."
    code, report = _check(pack, tmp_path, answer, "2026-12-09", capsys)
    assert code == 0 and _flag(report)[0] == "conflict"               # a caution, never stale
    fused = ValidityIndex.load(pack, profile="vileon+vbpl")
    assert fused.doc_state("AD1V", "2020-02-01") == "conflict" and fused.doc_state("AD1V", "2020-01-31") == "in_force"
    assert "bị bãi bỏ (toàn bộ hoặc một phần) bởi" in fused.state("AD1V", "2026-12-09").text
    vileon = ValidityIndex.load(pack, profile="vileon")
    assert vileon._links_in == {} and vileon.doc_state("AD1V", "2026-12-09") != "conflict"
