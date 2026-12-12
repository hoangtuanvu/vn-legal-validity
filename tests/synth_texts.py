"""A synthetic texts dataset in the Hugging Face layout of tmquan/thuvienphapluat-vn-vbpl, for `pack build --texts`
(tests/test_article_events_pack.py), and synthetic inputs with act groups, built on top of tests/synth.py.

Everything is invented: the texts imitate the drafting formulas of amending documents with the synthetic inputs'
invented numbers and names (and new ones, of years 2031 and later); no sentence comes from a real document.

- :func:`write_texts`: two shards, documents-00000-of-00002.parquet and documents-00001-of-00002.parquet, with the
  columns id, doc_number and vn_text (raw and hard-wrapped, as the real texts are), in a folder named by a made-up
  40-character revision (a Hugging Face snapshot folder). Ids are pack doc ids of the synthetic acting documents;
  one id is in both shards (the first wins), one text is empty, one id is in no pack.
- :func:`write_group_inputs`: tests/synth.py's inputs plus one act that is three pack documents (a ViLeOn law and two
  vbpl.vn rows the crosswalk cannot pair, as real data has them), the two laws that amend it (one names it by number,
  one by name only), a decision that amends one of two provinces' decisions with the same number, two
  (number, issue date) pairs that must stay apart (one local number issued by two provinces on one day, one central
  number whose rows name two bodies) and one province's decision listed twice (one act).
"""

from __future__ import annotations

from pathlib import Path

import polars as pl

from tests.synth import vbpl_tables, vileon_tables
from vn_legal_validity.vendor import vnlegal_text as V

REVISION = "0123456789abcdef0123456789abcdef01234567"     # a made-up revision: the snapshot folder's name
SHARDS = ("documents-00000-of-00002.parquet", "documents-00001-of-00002.parquet")


def _text(number: str, heading: str, *body: str) -> str:
    """An invented amending text: the issuer, the number line, the heading, the articles; one hard wrap inside the
    first instruction, as the raw texts have ("Điều\\n 1")."""
    lines = ["BỘ MẪU", f"Số: {number}", heading, *body]
    return "\n".join(lines).replace("Điều 1 như sau", "Điều\n 1 như sau", 1)


# doc id -> (doc_number, vn_text); shard 0 holds these, shard 1 the rows of SHARD_1
TEXTS: dict[str, tuple[str | None, str]] = {
    "500": ("5/2025/TT-BMA", _text(
        "5/2025/TT-BMA", "THÔNG TƯ Sửa đổi, bổ sung một số điều của Thông tư số 4/2024/TT-BMA",
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 4/2024/TT-BMA ngày 10 tháng 01 năm 2024",
        "1. Sửa đổi, bổ sung khoản 2 Điều 1 như sau:", "“2. Nội dung mẫu đã được sửa đổi.”",
        "2. Bổ sung Điều 1a vào sau Điều 1 như sau:", "“Điều 1a. Quy định mẫu bổ sung”",
        "3. Bãi bỏ điểm b khoản 3 Điều 1 kể từ ngày 01 tháng 01 năm 2026.",
        "4. Thay thế cụm từ “mẫu cũ” bằng cụm từ “mẫu mới” tại Điều 1.",
        "Điều 2. Hiệu lực thi hành", "Thông tư này có hiệu lực từ ngày 01 tháng 6 năm 2025.")),
    "T18-1": ("1/2018/TT-BYY", _text(
        "1/2018/TT-BYY", "THÔNG TƯ Sửa đổi Thông tư số 1/2016/TT-BYY",
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 1/2016/TT-BYY ngày 01 tháng 01 năm 2016",
        "1. Sửa đổi khoản 1 Điều 4 như sau:", "“1. Nội dung mẫu.”", "2. Thay thế Phụ lục I bằng Phụ lục mẫu.")),
    "T18-2": ("2/2018/TT-BYY", _text(
        "2/2018/TT-BYY", "THÔNG TƯ Hướng dẫn mẫu", "Điều 1. Phạm vi điều chỉnh",
        "Thông tư này hướng dẫn một số nội dung mẫu.")),
    "T18-4": ("4/2018/TT-BYY", _text(
        "4/2018/TT-BYY", "THÔNG TƯ Sửa đổi Thông tư số 99/2016/TT-BYY",
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 99/2016/TT-BYY", "1. Bãi bỏ Điều 3.")),
    "T18-5": ("5/2018/TT-BYY", _text(
        "5/2018/TT-BYY", "THÔNG TƯ Sửa đổi Thông tư số 2/2016/TT-BYY",
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 2/2016/TT-BYY",
        "1. Bãi bỏ Điều 3.", "2. Bãi bỏ Điều 4.")),
    "T18-6": ("6/2018/TT-BYY", _text(
        "6/2018/TT-BYY", "THÔNG TƯ Sửa đổi Thông tư số 6/2016/TT-BYY",
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 6/2016/TT-BYY", "1. Bãi bỏ Điều 7.",
        "Điều 2. Sửa đổi khoản 1 Điều 2 của Thông tư số 6/2018/TT-BYY này.")),
    "T18-7": ("7/2018/TT-BYY", _text(
        "7/2018/TT-BYY", "THÔNG TƯ Sửa đổi Thông tư số 7/2016/TT-BYY",
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 7/2016/TT-BYY", "1. Bãi bỏ Điều 3.",
        "2. Xóa Điều 4.", "3. Khoản 2 Điều 5 được sửa đổi như sau: “2. Nội dung mẫu.”")),
    "T18-8": ("8/2018/TT-BYY", _text(
        "8/2018/TT-BYY", "THÔNG TƯ Sửa đổi Thông tư số 8/2016/TT-BYY",
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 8/2016/TT-BYY", "1. Bãi bỏ Điều 6.",
        "2. Bãi bỏ Điều 6.")),
    "T18-9": ("9/2018/TT-BYY", ""),
    "T18-10": ("10/2018/TT-BYY", _text(
        "10/2018/TT-BYY", "THÔNG TƯ Sửa đổi Thông tư số 10/2016/TT-BYY",
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 10/2016/TT-BYY",
        "1. Sửa đổi khoản 1 Điều 2 như sau:", "“1. Nội dung mẫu.”")),
    "T18-11": ("11/2018/TT-BYY", _text(
        "11/2018/TT-BYY", "THÔNG TƯ Sửa đổi Thông tư số 11/2016/TT-BYY (lỗi phân tích)",
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 11/2016/TT-BYY", "1. Bãi bỏ Điều 3.")),
    "T18-12": ("12/2018/TT-BYY", _text(
        "12/2018/TT-BYY", "THÔNG TƯ Sửa đổi Thông tư số 12/2016/TT-BYY",
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 12/2016/TT-BYY",
        "1. Sửa đổi Điều 3 theo hướng mẫu.")),
    "T18-13": ("13/2018/TT-BYY", _text(
        "13/2018/TT-BYY", "THÔNG TƯ Sửa đổi Thông tư số 13/2016/TT-BYY",
        "Điều 1. Sửa đổi, bổ sung một số điều của Thông tư số 13/2016/TT-BYY")),
    "R19-2": ("2/2019/QĐ-TTg", _text(
        "2/2019/QĐ-TTg", "QUYẾT ĐỊNH Bãi bỏ một phần Quyết định số 2/2013/QĐ-TTg",
        "Điều 1. Bãi bỏ Điều 2 của Quyết định số 2/2013/QĐ-TTg.")),
    "200": ("2/2019/QH14", _text(
        "2/2019/QH14", "BỘ LUẬT MẪU", "Điều 1. Phạm vi điều chỉnh",
        "Điều 2. Bãi bỏ Điều 2 của Bộ luật Mẫu số 1/2010/QH12.")),
    "A59": ("3/2032/QH16", _text(
        "3/2032/QH16", "LUẬT Sửa đổi, bổ sung một số điều của Luật Mẫu Nhóm",
        "Điều 1. Sửa đổi, bổ sung một số điều của Luật Mẫu Nhóm số 59/2031/QH16 ngày 17 tháng 6 năm 2031",
        "1. Sửa đổi, bổ sung khoản 3 Điều 8 như sau:", "“3. Nội dung mẫu.”", "2. Bãi bỏ Điều 12.")),
    "A60": ("7/2033/QH16", _text(
        "7/2033/QH16", "LUẬT Sửa đổi Luật Mẫu Nhóm",
        "Điều 1. Sửa đổi, bổ sung một số điều của Luật Mẫu Nhóm", "1. Bổ sung Điều 8a vào sau Điều 8.")),
    "A70": ("9/2031/QĐ-UBND", _text(
        "9/2031/QĐ-UBND", "QUYẾT ĐỊNH Sửa đổi Quyết định số 7/2024/QĐ-UBND",
        "Điều 1. Sửa đổi, bổ sung một số điều của Quyết định số 7/2024/QĐ-UBND ngày 01 tháng 5 năm 2024",
        "1. Bãi bỏ khoản 2 Điều 1.")),
    "300": ("3/2020/NĐ-CP", _text("3/2020/NĐ-CP", "NGHỊ ĐỊNH Mẫu", "Điều 1. Phạm vi điều chỉnh")),
    "999999": (None, _text("88/2030/TT-BXX", "THÔNG TƯ Không thuộc gói", "Điều 1. Phạm vi điều chỉnh")),
}
# the second shard: a later copy of T18-10 (the first row of an id wins) and one more text
SHARD_1: dict[str, tuple[str | None, str]] = {
    "T18-10": ("10/2018/TT-BYY", TEXTS["T18-10"][1] + "\n(bản trùng)"),
    "1201": ("13/2014/QH13", _text("13/2014/QH13", "LUẬT Mẫu Cũ", "Điều 1. Phạm vi điều chỉnh")),
}


def write_texts(root: Path, *, folder: str = REVISION, vn_text: str = "vn_text", shards: tuple[str, ...] = SHARDS,
                id_dtype: pl.DataType | None = None) -> Path:
    """Write the dataset under ``root/folder`` (default: a snapshot folder named by :data:`REVISION`); returns the
    folder. ``vn_text`` renames the text column, ``shards`` writes only some shards and ``id_dtype`` casts the ids
    (the contract tests use them)."""
    d = Path(root) / folder
    d.mkdir(parents=True, exist_ok=True)
    rows = [[{"id": k, "doc_number": n, vn_text: t} for k, (n, t) in TEXTS.items()],
            [{"id": k, "doc_number": n, vn_text: t} for k, (n, t) in SHARD_1.items()]]
    for name, part in zip(SHARDS, rows, strict=True):
        if name not in shards:
            continue
        df = pl.DataFrame(part, schema={"id": pl.Utf8, "doc_number": pl.Utf8, vn_text: pl.Utf8})
        if id_dtype is not None:
            df = df.with_columns(pl.col("id").cast(id_dtype, strict=False))
        df.write_parquet(d / name)
    return d


# ------------------------------------------------------------------------------------------- group inputs
# doc_id, number, type, title, core, issue, effective, expiry, validity, conflict (as tests/synth.py's VDOCS)
GROUP_VDOCS: list[tuple] = [
    ("L59", "59/2031/QH16", "Luật", "Luật Mẫu Nhóm", "mẫu nhóm", "2031-06-17", "2032-01-01", None, "in_force_amended",
     False),
    ("A59", "3/2032/QH16", "Luật", "Luật sửa đổi, bổ sung một số điều của Luật Mẫu Nhóm",
     "sửa đổi, bổ sung một số điều của Luật Mẫu Nhóm", "2032-03-01", "2032-07-01", None, "in_force", False),
    ("A60", "7/2033/QH16", "Luật", "Luật sửa đổi Luật Mẫu Nhóm", "sửa đổi Luật Mẫu Nhóm", "2033-03-01",
     "2033-07-01", None, "in_force", False),
    ("A70", "9/2031/QĐ-UBND", "Quyết định", "Quyết định sửa đổi Quyết định 7/2024/QĐ-UBND tỉnh B", None,
     "2031-04-01", "2031-04-15", None, "in_force", False),
]
GROUP_CHANGES: list[tuple] = [("A60", "L59", "amended", "2033-07-01"), ("A70", "701", "amended", "2031-04-15")]


def _vbpl_row(vid: str, number: str, issued: str, doc_type: str, issuer: str, status: str = "Còn hiệu lực") -> dict:
    return {"id": vid, "title": f"{doc_type} mẫu {number}", "so_ky_hieu": number, "ngay_ban_hanh": issued,
            "loai_van_ban": doc_type, "ngay_co_hieu_luc": None, "ngay_het_hieu_luc": None,
            "co_quan_ban_hanh": issuer, "pham_vi": "Trung ương", "tinh_trang_hieu_luc": status}


GROUP_VBPL: list[dict] = [
    # Luật Mẫu Nhóm twice in vbpl.vn: the crosswalk pairs neither row with L59, so the act is three documents
    _vbpl_row("G1", "59/2031/QH16", "17/06/2031", "Luật", "Quốc hội"),
    _vbpl_row("G2", "59/2031/QH16", "17/06/2031", "Luật", "Quốc hội"),
    _vbpl_row("b-A59", "3/2032/QH16", "01/03/2032", "Luật", "Quốc hội"),     # pairs with A59
    # one local number, two provinces, one day: two documents, never one act
    {**_vbpl_row("QX1", "31/2031/QĐ-UBND", "01/03/2031", "Quyết định", "Ủy ban nhân dân tỉnh An Giang"),
     "pham_vi": "Địa phương"},
    {**_vbpl_row("QX2", "31/2031/QĐ-UBND", "01/03/2031", "Quyết định", "Ủy ban nhân dân tỉnh Bình Phước"),
     "pham_vi": "Địa phương"},
    # one central number whose two rows name two bodies (a source's error): kept apart too
    _vbpl_row("CX1", "8/2031/TT-BXY", "02/02/2031", "Thông tư", "Bộ Mẫu"),
    _vbpl_row("CX2", "8/2031/TT-BXY", "02/02/2031", "Thông tư", "Bộ Khác"),
    # one province's decision listed twice: one act
    {**_vbpl_row("QY1", "32/2031/QĐ-UBND", "05/03/2031", "Quyết định", "Ủy ban nhân dân tỉnh An Giang"),
     "pham_vi": "Địa phương"},
    {**_vbpl_row("QY2", "32/2031/QĐ-UBND", "05/03/2031", "Quyết định", "UBND tỉnh An Giang"), "pham_vi": "Địa phương"},
]
# vbpl.vn says A59 amends G1 (an accepted relationship): the event sits on one document of the act, as in real data
GROUP_RELS = [{"doc_id": "b-A59", "other_doc_id": "G1", "relationship": "Sửa đổi, bổ sung"}]


def write_group_inputs(root: Path) -> tuple[Path, Path]:
    """tests/synth.py's inputs plus the act groups above, under ``root``; returns (vileon_kg_dir, vbpl_dir)."""
    vt = vileon_tables()
    docs = vt["documents"]
    extra = pl.DataFrame([{
        "doc_id": d, "doc_number": n, "doc_number_key": V.docnum_key(n), "doc_type_vi": t, "title_vi": title,
        "title_core": core, "issue_date": iss, "effective_date": eff, "expiry_date": exp, "validity": val,
        "in_force": val in ("in_force", "in_force_amended"), "status_text_conflict": conf, "legal_force_rank": 1,
        "url": f"https://example.invalid/{d}"} for d, n, t, title, core, iss, eff, exp, val, conf in GROUP_VDOCS],
        schema=docs.schema)
    changes = vt["changes"]
    more = pl.DataFrame([{"change_id": f"{a}-{k}-{b}", "acting_doc_id": a, "affected_doc_id": b, "kind": k,
                          "effective_date": e, "evidence": f"(synthetic evidence for {a} {k} {b})"}
                         for a, b, k, e in GROUP_CHANGES], schema=changes.schema)
    vt = {**vt, "documents": pl.concat([docs, extra]), "changes": pl.concat([changes, more])}
    meta, rels = vbpl_tables()
    meta = pl.concat([meta, pl.DataFrame(GROUP_VBPL, schema=meta.schema)])
    rels = pl.concat([rels, pl.DataFrame(GROUP_RELS, schema=rels.schema)])
    kg, vb = Path(root) / "vileon-kg", Path(root) / "vbpl"
    kg.mkdir(parents=True, exist_ok=True)
    vb.mkdir(parents=True, exist_ok=True)
    for name, df in vt.items():
        df.write_parquet(kg / f"{name}.parquet")
    meta.write_parquet(vb / "metadata.parquet")
    rels.write_parquet(vb / "relationships.parquet")
    return kg, vb
