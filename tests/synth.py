"""A synthetic ViLeOn KG and a synthetic vbpl.vn export, in the real tables' layouts. Nothing here comes from
thuvienphapluat.vn or vbpl.vn: documents, dates and statuses are invented (two public Labour Code numbers are used
with their public dates so that `selftest` runs on synthetic packs too).

The world (ViLeOn snapshot 2026-11-08, vbpl snapshot 2026-08-08):

- the reference evaluation's mini KG (ViLeOn only): Bộ luật Mẫu 1/2010/QH12 (100) replaced 2021-01-01 by 2/2019/QH14 (200);
  Nghị định 3/2020/NĐ-CP (300) replaced 6/2018/NĐ-CP (600) on 2020-03-01; 4/2024/TT-BMA (400) amended by
  5/2025/TT-BMA (500); two provinces' Quyết định 7/2024/QĐ-UBND (700, 701); Luật Thuế Mẫu 8/2014/QH13 (800, status
  in force but replaced 2026-01-01 by 9/2025/QH15, 900).
- Bộ luật Lao động 10/2012/QH13 (1012), replaced 2021-01-01 by 45/2019/QH14 (4519): both sources.
- F03..F17: one document per row of the fusion table (docs/design.md §5.3), named in FUSION_EXPECT.
- vbpl-only local documents Q1, Q2 (both 25/2024/QĐ-UBND, two provinces) and Q3 (40/2026/QĐ-UBND, replaces Q2).
- 40 decree pairs (replaced; vbpl "Thay thế" + "Văn bản quy định hết hiệu lực"), 35 circular pairs (amended; vbpl
  "Sửa đổi, bổ sung" + "Văn bản sửa đổi"), 40 "Bãi bỏ" pairs (half repealed, half partially repealed: rejected),
  40 "Văn bản liên quan khác" rows in both directions (rejected) and a translation row (left out).
"""

from __future__ import annotations

from pathlib import Path

import polars as pl

from vn_legal_validity.vendor import vnlegal_text as V

# doc_id, number, type, title, core, issue, effective, expiry, validity, conflict
VDOCS: list[tuple] = [
    ("100", "1/2010/QH12", "Bộ luật", "Bộ luật Mẫu", "Mẫu", "2010-06-01", "2011-01-01", "2021-01-01", "expired", False),
    ("200", "2/2019/QH14", "Bộ luật", "Bộ luật Mẫu", "Mẫu", "2019-11-01", "2021-01-01", None, "in_force_amended", False),
    ("300", "3/2020/NĐ-CP", "Nghị định", "Nghị định 3/2020/NĐ-CP", None, "2020-01-15", "2020-03-01", None, "unknown", False),
    ("400", "4/2024/TT-BMA", "Thông tư", "Thông tư 4/2024/TT-BMA", None, "2024-01-10", "2024-03-01", None, "in_force_amended", False),
    ("500", "5/2025/TT-BMA", "Thông tư", "Thông tư 5/2025/TT-BMA", None, "2025-04-01", "2025-06-01", None, "in_force", False),
    ("600", "6/2018/NĐ-CP", "Nghị định", "Nghị định 6/2018/NĐ-CP", None, "2018-01-01", "2018-03-01", None, "unknown", False),
    ("700", "7/2024/QĐ-UBND", "Quyết định", "Quyết định 7/2024/QĐ-UBND tỉnh A", None, "2024-02-01", "2024-02-15", None, "unknown", False),
    ("701", "7/2024/QĐ-UBND", "Quyết định", "Quyết định 7/2024/QĐ-UBND tỉnh B", None, "2024-05-01", "2024-05-15", None, "unknown", False),
    ("800", "8/2014/QH13", "Luật", "Luật Thuế Mẫu", "Thuế Mẫu", "2014-06-01", "2015-01-01", None, "in_force", True),
    ("900", "9/2025/QH15", "Luật", "Luật Thuế Mẫu", "Thuế Mẫu", "2025-06-01", "2026-01-01", None, "presumed_in_force_amended", False),
    ("1012", "10/2012/QH13", "Bộ luật", "Bộ luật Lao động", "Lao động", "2012-06-18", "2013-05-01", "2021-01-01", "superseded", False),
    ("4519", "45/2019/QH14", "Bộ luật", "Bộ luật Lao động", "Lao động", "2019-11-20", "2021-01-01", None, "in_force", False),
    # crosswalk by a number unique on both sides: the same issue year (matched) and a different one (rejected)
    ("1300", "77/2005/QĐ-UBDT", "Quyết định", "Quyết định 77/2005/QĐ-UBDT", None, "2005-05-01", "2005-06-01", None, "unknown", False),
    ("1301", "78/2016/QĐ-UBDT", "Quyết định", "Quyết định 78/2016/QĐ-UBDT", None, "2016-03-01", "2016-04-01", None, "unknown", False),
    # a law replaced by a law that has itself ended, with nothing after it
    ("1200", "12/2010/QH12", "Luật", "Luật Mẫu Cũ", "Mẫu Cũ", "2010-06-01", "2011-01-01", "2015-01-01", "expired", False),
    ("1201", "13/2014/QH13", "Luật", "Luật Mẫu Cũ", "Mẫu Cũ", "2014-06-01", "2015-01-01", "2020-01-01", "expired", False),
    # two laws with the same name passed in the same year (a name + year cannot tell them apart)
    ("1100", "11/2025/QH15", "Luật", "Luật Mẫu Kép", "Mẫu Kép", "2025-02-19", "2025-03-01", None, "in_force", False),
    ("1101", "12/2025/QH15", "Luật", "Luật Mẫu Kép", "Mẫu Kép", "2025-06-16", "2025-07-01", None, "in_force", False),
    # fusion rows (docs/design.md §5.3)
    ("F03", "3/2015/TT-BFA", "Thông tư", "Thông tư 3/2015/TT-BFA", None, "2015-01-01", "2015-03-01", "2021-01-01", "expired", False),
    ("F04", "4/2016/TT-BFA", "Thông tư", "Thông tư 4/2016/TT-BFA", None, "2016-01-01", "2016-02-01", None, "unknown", False),
    ("F04N", "41/2026/TT-BFA", "Thông tư", "Thông tư 41/2026/TT-BFA", None, "2026-09-01", "2026-10-01", None, "in_force", False),
    ("F05", "5/2017/TT-BFA", "Thông tư", "Thông tư 5/2017/TT-BFA", None, "2017-01-01", "2017-02-01", None, "in_force", False),
    ("F06", "6/2017/TT-BFA", "Thông tư", "Thông tư 6/2017/TT-BFA", None, "2017-05-01", "2017-06-01", None, "presumed_in_force_amended", False),
    ("F06B", "61/2017/TT-BFA", "Thông tư", "Thông tư 61/2017/TT-BFA", None, "2017-05-01", "2017-06-01", None, "presumed_in_force_amended", False),
    ("F06N", "62/2023/TT-BFA", "Thông tư", "Thông tư 62/2023/TT-BFA", None, "2023-11-01", "2024-01-01", None, "in_force", False),
    ("F07", "7/2018/TT-BFA", "Thông tư", "Thông tư 7/2018/TT-BFA", None, "2018-01-01", "2018-02-01", None, "unknown", False),
    ("F08", "8/2018/TT-BFA", "Thông tư", "Thông tư 8/2018/TT-BFA", None, "2018-03-01", "2018-04-01", None, "unknown", False),
    ("F09", "9/2018/TT-BFA", "Thông tư", "Thông tư 9/2018/TT-BFA", None, "2018-05-01", "2018-06-01", None, "unknown", False),
    ("F09B", "91/2018/TT-BFA", "Thông tư", "Thông tư 91/2018/TT-BFA", None, "2018-07-01", "2018-08-01", None, "in_force", False),
    ("F10", "10/2019/TT-BFA", "Thông tư", "Thông tư 10/2019/TT-BFA", None, "2019-01-01", "2019-02-01", None, "unknown", False),
    ("F11", "11/2019/TT-BFA", "Thông tư", "Thông tư 11/2019/TT-BFA", None, "2019-01-05", "2019-02-05", None, "unknown", False),
    ("F12", "12/2019/TT-BFA", "Thông tư", "Thông tư 12/2019/TT-BFA", None, "2019-03-01", "2019-04-01", None, "unknown", False),
    ("F12N", "121/2026/TT-BFA", "Thông tư", "Thông tư 121/2026/TT-BFA", None, "2026-10-15", "2027-01-01", None, "not_yet_effective", False),
    ("F13", "13/2019/TT-BFA", "Thông tư", "Thông tư 13/2019/TT-BFA", None, "2019-05-01", "2019-06-01", None, "unknown", False),
    ("F14", "14/2019/TT-BFA", "Thông tư", "Thông tư 14/2019/TT-BFA", None, "2019-07-01", "2019-08-01", None, "in_force", False),
    ("F14N", "141/2024/TT-BFA", "Thông tư", "Thông tư 141/2024/TT-BFA", None, "2024-11-01", "2025-01-01", None, "in_force", False),
    ("F16", "16/2010/TT-BFA", "Thông tư", "Thông tư 16/2010/TT-BFA", None, "2010-01-01", "2010-02-01", None, "expired", False),
    ("F17", "17/2015/TT-BFA", "Thông tư", "Thông tư 17/2015/TT-BFA", None, "2015-01-01", "2015-02-01", "2021-01-01", "expired", False),
    ("F18", "18/2015/TT-BFA", "Thông tư", "Thông tư 18/2015/TT-BFA", None, "2015-01-01", "2015-02-01", "2020-01-01", "expired", False),
]
ARTICLES = {"100": ["1", "2"], "200": ["1", "2", "3"], "300": ["1"], "400": ["1"], "500": ["1"], "600": ["1"],
            "800": ["1"], "900": ["1"], "1012": ["1", "35", "111"], "4519": ["1", "35", "113"]}
ANNEX_ARTICLES = {"4519": ["300"]}     # an article in an appendix (segment att1), as the real KG has them
# acting, affected, kind, effective_date
CHANGES: list[tuple] = [
    ("200", "100", "replaced", "2021-01-01"), ("500", "400", "amended", "2025-06-01"),
    ("300", "600", "replaced", "2020-03-01"), ("900", "800", "replaced", "2026-01-01"),
    ("4519", "1012", "replaced", "2021-01-01"),
    ("F04N", "F04", "replaced", "2026-10-01"), ("F06N", "F06B", "replaced", "2024-01-01"),
    ("F12N", "F12", "replaced", "2027-01-01"), ("F14N", "F14", "replaced", "2025-01-01"),
    ("1201", "1200", "replaced", "2015-01-01"),
]
# vbpl rows for ViLeOn documents: doc_id -> (status, end dd/mm/yyyy)
VBPL_OF = {
    "1012": ("Hết hiệu lực toàn bộ", "01/01/2021"), "4519": ("Còn hiệu lực", None),
    "F03": ("Còn hiệu lực", None), "F04": ("Còn hiệu lực", None), "F05": ("Hết hiệu lực toàn bộ", "01/01/2024"),
    "F06": ("Hết hiệu lực toàn bộ", "01/01/2024"), "F06B": ("Hết hiệu lực toàn bộ", "01/01/2024"),
    "F07": ("Hết hiệu lực toàn bộ", "01/01/2024"), "F08": ("Hết hiệu lực toàn bộ", None), "F09": ("Ngưng hiệu lực", None),
    "F09B": ("Ngưng hiệu lực", None), "F10": ("Còn hiệu lực", None), "F11": ("Hết hiệu lực một phần", None),
    "F12": ("Chưa xác định", None), "F13": ("Chưa xác định", None), "F14": ("Chưa xác định", None),
    "F17": ("Hết hiệu lực toàn bộ", "01/07/2020"), "F18": ("Hết hiệu lực toàn bộ", "01/07/2021"),
}
# (state on 2026-12-09 unless a date is given) per fusion row; tests/test_fusion.py
FUSION_EXPECT = [
    ("F10", "2018-12-01", "not_issued"), ("F12N", "2026-12-09", "forthcoming"),
    ("F03", "2026-12-09", "conflict"), ("F04", "2026-12-09", "ended"), ("F04", "2026-09-01", "in_force"),
    ("F05", "2026-12-09", "conflict"), ("F06", "2026-12-09", "ended"), ("F06B", "2026-12-09", "ended"),
    ("F07", "2026-12-09", "ended"), ("F07", "2023-06-01", "in_force"), ("F08", "2026-12-09", "ended"),
    ("F08", "2025-01-01", "unknown"), ("F09", "2026-12-09", "suspended"), ("F09", "2025-01-01", "unknown"),
    ("F09B", "2026-12-09", "conflict"), ("F10", "2026-12-09", "in_force"), ("F11", "2026-12-09", "in_force"),
    ("F12", "2026-12-09", "in_force"), ("F13", "2026-12-09", "unknown"), ("F14", "2026-12-09", "conflict"),
    ("vbpl:F15", "2026-12-09", "in_force"), ("vbpl:F15B", "2026-12-09", "unknown"),
    ("F16", "2026-12-09", "ended"), ("F16", "2026-01-01", "unknown"),
    ("F17", "2020-09-01", "conflict"), ("F17", "2021-06-01", "ended"), ("F17", "2020-01-01", "in_force"),
    ("F18", "2020-09-01", "conflict"), ("F18", "2021-09-01", "ended"),   # ViLeOn's end before vbpl's
]
N_REPLACED, N_AMENDED, N_REPEAL = 40, 35, 40


def _dmy(iso: str | None) -> str | None:
    return f"{iso[8:]}/{iso[5:7]}/{iso[:4]}" if iso else None


def _generated() -> tuple[list[tuple], list[tuple], list[tuple]]:
    """Synthetic decree / circular pairs that give the relationship mapping its evidence."""
    docs, changes, rels = [], [], []
    for i in range(1, N_REPLACED + 1):
        old, new = (f"D15-{i}", f"{i}/2015/NĐ-CP"), (f"D20-{i}", f"{i}/2020/NĐ-CP")
        docs += [(old[0], old[1], "Nghị định", f"Nghị định {old[1]}", None, "2015-01-01", "2015-02-01", "2020-07-01",
                  "superseded", False),
                 (new[0], new[1], "Nghị định", f"Nghị định {new[1]}", None, "2020-05-01", "2020-07-01", None, "in_force", False)]
        changes.append((new[0], old[0], "replaced", "2020-07-01"))
        rels += [(new[0], old[0], "Thay thế"), (old[0], new[0], "Văn bản quy định hết hiệu lực")]
    for i in range(1, N_AMENDED + 1):
        base, amd = (f"T16-{i}", f"{i}/2016/TT-BYY"), (f"T18-{i}", f"{i}/2018/TT-BYY")
        docs += [(base[0], base[1], "Thông tư", f"Thông tư {base[1]}", None, "2016-01-01", "2016-02-01", None,
                  "in_force_amended", False),
                 (amd[0], amd[1], "Thông tư", f"Thông tư {amd[1]}", None, "2018-01-01", "2018-03-01", None, "in_force", False)]
        changes.append((amd[0], base[0], "amended", "2018-03-01"))
        rels += [(amd[0], base[0], "Sửa đổi, bổ sung"), (base[0], amd[0], "Văn bản sửa đổi"), (amd[0], base[0], "Căn cứ")]
    for i in range(1, N_REPLACED + 1):   # legal-basis links with no change behind them: "Căn cứ" must be rejected
        for j in range(1, 6):
            rels.append((f"D20-{i}", f"T16-{(i * j) % N_AMENDED + 1}", "Căn cứ"))
    for i in range(1, N_REPEAL + 1):
        tgt, act = (f"R13-{i}", f"{i}/2013/QĐ-TTg"), (f"R19-{i}", f"{i}/2019/QĐ-TTg")
        docs += [(tgt[0], tgt[1], "Quyết định", f"Quyết định {tgt[1]}", None, "2013-01-01", "2013-02-01", None, "unknown", False),
                 (act[0], act[1], "Quyết định", f"Quyết định {act[1]}", None, "2019-01-01", "2019-02-01", None, "unknown", False)]
        changes.append((act[0], tgt[0], "repealed" if i % 2 else "partially_repealed", "2019-02-01"))
        rels += [(act[0], tgt[0], "Bãi bỏ"), (act[0], tgt[0], "Văn bản liên quan khác") if i % 2 else
                 (tgt[0], act[0], "Văn bản liên quan khác")]
    return docs, changes, rels


def vileon_tables() -> dict[str, pl.DataFrame]:
    gdocs, gchanges, _ = _generated()
    docs = pl.DataFrame([{
        "doc_id": d, "doc_number": n, "doc_number_key": V.docnum_key(n), "doc_type_vi": t, "title_vi": title,
        "title_core": core, "issue_date": iss, "effective_date": eff, "expiry_date": exp, "validity": val,
        "in_force": val in ("in_force", "in_force_amended", "presumed_in_force_amended"), "status_text_conflict": conf,
        "legal_force_rank": 1, "url": f"https://example.invalid/{d}"}
        for d, n, t, title, core, iss, eff, exp, val, conf in VDOCS + gdocs])
    arts = pl.DataFrame([{"article_id": f"{d}::dieu-{no}", "doc_id": d, "article_no": no, "segment": "main",
                          "heading": f"Điều {no}", "position": i}
                         for d, nos in ARTICLES.items() for i, no in enumerate(nos)]
                        + [{"article_id": f"{d}::att1-dieu-{no}", "doc_id": d, "article_no": no, "segment": "att1",
                            "heading": f"Điều {no}", "position": 1000 + i}
                           for d, nos in ANNEX_ARTICLES.items() for i, no in enumerate(nos)])
    changes = pl.DataFrame([{"change_id": f"{a}-{k}-{b}", "acting_doc_id": a, "affected_doc_id": b, "kind": k,
                             "effective_date": e, "evidence": f"(synthetic evidence for {a} {k} {b})"}
                            for a, b, k, e in CHANGES + gchanges])
    sources = pl.DataFrame([{"dataset": "synthetic/vileon", "revision": "test", "licence": "cc-by-4.0"}])
    return {"documents": docs, "articles": arts, "changes": changes, "sources": sources}


def vbpl_tables() -> tuple[pl.DataFrame, pl.DataFrame]:
    gdocs, _, grels = _generated()
    by_id = {d[0]: d for d in VDOCS + gdocs}
    rows = []
    for vid, (status, end) in VBPL_OF.items():
        d = by_id[vid]
        rows.append({"id": f"b-{vid}", "title": d[3], "so_ky_hieu": d[1], "ngay_ban_hanh": _dmy(d[5]),
                     "loai_van_ban": d[2], "ngay_co_hieu_luc": _dmy(d[6]), "ngay_het_hieu_luc": end,
                     "co_quan_ban_hanh": "Bộ Mẫu", "pham_vi": "Trung ương", "tinh_trang_hieu_luc": status})
    for d in gdocs:
        status, end = ("Hết hiệu lực toàn bộ", "01/07/2020") if d[0].startswith("D15") else ("Còn hiệu lực", None)
        if d[0].startswith("R13"):   # repealed (odd) or partly repealed (even) on 2019-02-01
            status, end = ("Hết hiệu lực toàn bộ", "01/02/2019") if int(d[0].split("-")[1]) % 2 else \
                ("Hết hiệu lực một phần", None)
        rows.append({"id": f"b-{d[0]}", "title": d[3], "so_ky_hieu": d[1], "ngay_ban_hanh": _dmy(d[5]),
                     "loai_van_ban": d[2], "ngay_co_hieu_luc": _dmy(d[6]), "ngay_het_hieu_luc": end,
                     "co_quan_ban_hanh": "Chính phủ", "pham_vi": "Trung ương", "tinh_trang_hieu_luc": status})
    rows += [
        {"id": "Q1", "title": "Quyết định ban hành quy định mẫu", "so_ky_hieu": "25/2024/QĐ-UBND",
         "ngay_ban_hanh": "30/10/2024", "loai_van_ban": "Quyết định", "ngay_co_hieu_luc": "15/11/2024",
         "ngay_het_hieu_luc": None, "co_quan_ban_hanh": "Ủy ban nhân dân tỉnh An Giang", "pham_vi": "Địa phương",
         "tinh_trang_hieu_luc": "Còn hiệu lực"},
        {"id": "Q2", "title": "Quyết định ban hành quy định mẫu", "so_ky_hieu": "25/2024/QĐ-UBND",
         "ngay_ban_hanh": "02/03/2024", "loai_van_ban": "Quyết định", "ngay_co_hieu_luc": "15/03/2024",
         "ngay_het_hieu_luc": "01/06/2026", "co_quan_ban_hanh": "Ủy ban nhân dân tỉnh Bình Phước",
         "pham_vi": "Địa phương", "tinh_trang_hieu_luc": "Hết hiệu lực toàn bộ"},
        {"id": "Q3", "title": "Quyết định thay thế quy định mẫu", "so_ky_hieu": "40/2026/QĐ-UBND",
         "ngay_ban_hanh": "20/05/2026", "loai_van_ban": "Quyết định", "ngay_co_hieu_luc": "01/06/2026",
         "ngay_het_hieu_luc": None, "co_quan_ban_hanh": "Ủy ban nhân dân tỉnh Bình Phước", "pham_vi": "Địa phương",
         "tinh_trang_hieu_luc": "Còn hiệu lực"},
        {"id": "F15", "title": "Nghị quyết mẫu chưa có hiệu lực", "so_ky_hieu": "15/2025/NQ-HĐND",
         "ngay_ban_hanh": "01/10/2025", "loai_van_ban": "Nghị quyết", "ngay_co_hieu_luc": "01/01/2026",
         "ngay_het_hieu_luc": None, "co_quan_ban_hanh": "Hội đồng nhân dân tỉnh An Giang", "pham_vi": "Địa phương",
         "tinh_trang_hieu_luc": "Chưa có hiệu lực"},
        {"id": "F15B", "title": "Nghị quyết mẫu không rõ ngày hiệu lực", "so_ky_hieu": "16/2025/NQ-HĐND",
         "ngay_ban_hanh": "01/10/2025", "loai_van_ban": "Nghị quyết", "ngay_co_hieu_luc": None,
         "ngay_het_hieu_luc": None, "co_quan_ban_hanh": "Hội đồng nhân dân tỉnh An Giang", "pham_vi": "Địa phương",
         "tinh_trang_hieu_luc": "Chưa có hiệu lực"},
        {"id": "L8", "title": "Luật Mẫu A", "so_ky_hieu": "8/2018/QH14", "ngay_ban_hanh": "01/06/2018",
         "loai_van_ban": "Luật", "ngay_co_hieu_luc": "01/01/2019", "ngay_het_hieu_luc": None, "co_quan_ban_hanh": "Quốc hội",
         "pham_vi": "Trung ương", "tinh_trang_hieu_luc": "Còn hiệu lực"},
        {"id": "L10", "title": "Luật Mẫu B", "so_ky_hieu": "10/2022/QH15", "ngay_ban_hanh": "01/06/2022",
         "loai_van_ban": "Luật", "ngay_co_hieu_luc": "01/01/2023", "ngay_het_hieu_luc": None, "co_quan_ban_hanh": "Quốc hội",
         "pham_vi": "Trung ương", "tinh_trang_hieu_luc": "Còn hiệu lực"},
        {"id": "N9", "title": "Nghị định mẫu", "so_ky_hieu": "9/2021/NĐ-CP", "ngay_ban_hanh": "01/03/2021",
         "loai_van_ban": "Nghị định", "ngay_co_hieu_luc": "01/04/2021", "ngay_het_hieu_luc": None,
         "co_quan_ban_hanh": "Chính phủ", "pham_vi": "Trung ương", "tinh_trang_hieu_luc": "Còn hiệu lực"},
        {"id": "X77", "title": "Quyết định mẫu X77", "so_ky_hieu": "77/2005/QĐ-UBDT", "ngay_ban_hanh": "01/05/2025",
         "loai_van_ban": "Quyết định", "ngay_co_hieu_luc": "01/06/2025", "ngay_het_hieu_luc": None,
         "co_quan_ban_hanh": "Ủy ban Dân tộc", "pham_vi": "Trung ương", "tinh_trang_hieu_luc": "Còn hiệu lực"},
        {"id": "X78", "title": "Quyết định mẫu X78", "so_ky_hieu": "78/2016/QĐ-UBDT", "ngay_ban_hanh": "02/03/2016",
         "loai_van_ban": "Quyết định", "ngay_co_hieu_luc": "01/04/2016", "ngay_het_hieu_luc": None,
         "co_quan_ban_hanh": "Ủy ban Dân tộc", "pham_vi": "Trung ương", "tinh_trang_hieu_luc": "Còn hiệu lực"},
        {"id": "TR1", "title": "Translation", "so_ky_hieu": "45/2019/QH14", "ngay_ban_hanh": "20/11/2019",
         "loai_van_ban": "Bản dịch văn bản", "ngay_co_hieu_luc": None, "ngay_het_hieu_luc": None,
         "co_quan_ban_hanh": "Quốc hội", "pham_vi": "Trung ương", "tinh_trang_hieu_luc": "Còn hiệu lực"},
    ]
    meta = pl.DataFrame(rows)
    rels = [{"doc_id": f"b-{a}", "other_doc_id": f"b-{o}", "relationship": r} for a, o, r in grels]
    rels += [{"doc_id": "Q3", "other_doc_id": "Q2", "relationship": "Thay thế"},
             {"doc_id": "Q2", "other_doc_id": "Q3", "relationship": "Văn bản quy định hết hiệu lực"},
             {"doc_id": "b-4519", "other_doc_id": "b-1012", "relationship": "Thay thế"},
             {"doc_id": "b-F05", "other_doc_id": "b-F04", "relationship": "Dẫn chiếu"},
             {"doc_id": "N9", "other_doc_id": "L8", "relationship": "Thay thế"},     # a decree never replaces a law
             {"doc_id": "L10", "other_doc_id": "L8", "relationship": "Thay thế"}]    # L8 still in force: partial
    return meta, pl.DataFrame(rels)


def write_inputs(root: Path) -> tuple[Path, Path]:
    """Write both synthetic inputs under ``root``; returns (vileon_kg_dir, vbpl_dir)."""
    kg, vb = Path(root) / "vileon-kg", Path(root) / "vbpl"
    kg.mkdir(parents=True, exist_ok=True)
    vb.mkdir(parents=True, exist_ok=True)
    for name, df in vileon_tables().items():
        df.write_parquet(kg / f"{name}.parquet")
    meta, rels = vbpl_tables()
    meta.write_parquet(vb / "metadata.parquet")
    rels.write_parquet(vb / "relationships.parquet")
    return kg, vb
