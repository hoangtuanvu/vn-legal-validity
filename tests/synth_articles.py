"""A synthetic article-level world on top of the synthetic fused pack (tests/synth.py), for the article-level tests.

Everything here is invented: document numbers, dates and changes (no real text). The documents are added only to the
copies this module makes (in memory, or a copied pack directory), never to tests/synth.py.

The world (all ViLeOn documents, central, unless named otherwise):

- A801 "Nghị định 801/2019/NĐ-CP": issued 2019-12-30, in force from 2020-01-01, ViLeOn status in_force_amended;
  main articles 1-12 (and an annex article 50).
- Amending decrees: B802 (802/2021, from 2022-01-01), C803 (803/2024, from 2025-01-01), D804 (804/2025, from
  2026-03-01), E805 (805/2023, issued 2023-05-01, no effective date), F806 (806/2026, issued 2026-02-01, no effective
  date), G807 (807/2024, no dates at all).
- Twins (only with ``twins=True``: a twin makes the number ambiguous to the resolver, as in the real pack):
  vbpl:T801, a vbpl.vn twin of A801 (same number, issue date and type, issuer "Chính phủ"): one act, two documents;
  vbpl:T802, a vbpl.vn twin of B802 (vbpl.vn documents have no text: their parse status is no_text).
- L811 "Luật Mẫu Tổ chức 811/2017/QH14": a law with a name, issued 2017-06-20, in force from 2018-01-01, ViLeOn status
  in_force (not partial); articles 1-20.
- P812 "Nghị định 812/2018/NĐ-CP": status in_force_amended and no amending event at all (a partial status alone).
- Q901 / Q902: "Quyết định 901/2025/QĐ-UBND" of two provinces, issued the same day: never one act.
- X813 "Nghị định 813/2016/NĐ-CP": no dates and ViLeOn status unknown (a document whose state is unknown);
  articles 1-3.
- H814 "Nghị định 814/2015/NĐ-CP": in force from 2015-07-01, expired 2024-01-01 (ViLeOn); articles 1-10.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import polars as pl

from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import read_manifest, read_tables
from vn_legal_validity.vendor import vnlegal_text as V

ON = "2025-06-01"

# doc_id, number, type, title, title_core, issue, effective, validity; vbpl-only rows: doc_id starts with "vbpl:"
_V = [
    ("A801", "801/2019/NĐ-CP", "Nghị định", "Nghị định 801/2019/NĐ-CP quy định mẫu", "quy định mẫu", "2019-12-30",
     "2020-01-01", "in_force_amended"),
    ("B802", "802/2021/NĐ-CP", "Nghị định", "Nghị định 802/2021/NĐ-CP sửa đổi mẫu", "sửa đổi mẫu", "2021-12-28",
     "2022-01-01", "in_force"),
    ("C803", "803/2024/NĐ-CP", "Nghị định", "Nghị định 803/2024/NĐ-CP quy định mẫu mới", "quy định mẫu mới",
     "2024-12-26", "2025-01-01", "in_force"),
    ("D804", "804/2025/NĐ-CP", "Nghị định", "Nghị định 804/2025/NĐ-CP sửa đổi mẫu", "sửa đổi mẫu", "2025-11-01",
     "2026-03-01", "in_force"),
    ("E805", "805/2023/NĐ-CP", "Nghị định", "Nghị định 805/2023/NĐ-CP sửa đổi mẫu", "sửa đổi mẫu", "2023-05-01",
     None, "in_force"),
    ("F806", "806/2026/NĐ-CP", "Nghị định", "Nghị định 806/2026/NĐ-CP sửa đổi mẫu", "sửa đổi mẫu", "2026-02-01",
     None, "in_force"),
    ("G807", "807/2024/NĐ-CP", "Nghị định", "Nghị định 807/2024/NĐ-CP sửa đổi mẫu", "sửa đổi mẫu", None, None,
     "unknown"),
    ("L811", "811/2017/QH14", "Luật", "Luật Mẫu Tổ chức", "Mẫu Tổ chức", "2017-06-20", "2018-01-01", "in_force"),
    ("P812", "812/2018/NĐ-CP", "Nghị định", "Nghị định 812/2018/NĐ-CP quy định mẫu", "quy định mẫu", "2018-03-01",
     "2018-04-01", "in_force_amended"),
    ("X813", "813/2016/NĐ-CP", "Nghị định", "Nghị định 813/2016/NĐ-CP quy định mẫu", "quy định mẫu", None, None,
     "unknown"),
    ("H814", "814/2015/NĐ-CP", "Nghị định", "Nghị định 814/2015/NĐ-CP quy định mẫu", "quy định mẫu", "2015-05-01",
     "2015-07-01", "expired"),
]
EXPIRY = {"H814": "2024-01-01"}
# vbpl-only: doc_id, number, type, title, issue, effective, status, issuer
_B = [
    ("vbpl:T801", "801/2019/NĐ-CP", "Nghị định", "quy định mẫu", "2019-12-30", "2020-01-01", "Hết hiệu lực một phần",
     "Chính phủ"),
    ("vbpl:T802", "802/2021/NĐ-CP", "Nghị định", "sửa đổi mẫu", "2021-12-28", "2022-01-01", "Còn hiệu lực",
     "Chính phủ"),
    ("vbpl:Q901", "901/2025/QĐ-UBND", "Quyết định", "Quyết định mẫu tỉnh A", "2025-02-28", "2025-03-10",
     "Hết hiệu lực một phần", "Ủy ban nhân dân tỉnh An Giang"),
    ("vbpl:Q902", "901/2025/QĐ-UBND", "Quyết định", "Quyết định mẫu tỉnh B", "2025-02-28", "2025-03-10",
     "Còn hiệu lực", "Ủy ban nhân dân tỉnh Bình Phước"),
]
ARTICLES = {"A801": [str(i) for i in range(1, 13)], "L811": [str(i) for i in range(1, 21)],
            "P812": ["1", "2", "3"], "X813": ["1", "2", "3"], "H814": [str(i) for i in range(1, 11)],
            "vbpl:Q901": ["1", "2"], "vbpl:Q902": ["1", "2"]}
ANNEX = {"A801": ["50"]}
TWINS = ("vbpl:T801", "vbpl:T802")


def _doc_rows(schema: dict[str, Any], twins: bool) -> pl.DataFrame:
    rows = []
    for d, n, t, title, core, iss, eff, val in _V:
        rows.append({"doc_id": d, "source": "vileon", "vileon_id": d, "vbpl_id": None, "number": n,
                     "number_key": V.docnum_key(n), "vbpl_key": None, "doc_type": t, "title": title,
                     "title_core": core, "issuer": None, "scope": None, "vileon_issue_date": iss,
                     "vileon_effective_date": eff, "vileon_expiry_date": EXPIRY.get(d), "vileon_validity": val,
                     "vileon_status_text_conflict": False, "vbpl_issue_date": None, "vbpl_effective_date": None,
                     "vbpl_end_date": None, "vbpl_status": None})
    for d, n, t, title, iss, eff, status, issuer in _B:
        if d in TWINS and not twins:
            continue
        rows.append({"doc_id": d, "source": "vbpl", "vileon_id": None, "vbpl_id": d.removeprefix("vbpl:"), "number": n,
                     "number_key": None, "vbpl_key": V.docnum_key(n), "doc_type": t, "title": title,
                     "title_core": None, "issuer": issuer, "scope": "Trung ương" if "UBND" not in n else "Địa phương",
                     "vileon_issue_date": None, "vileon_effective_date": None, "vileon_expiry_date": None,
                     "vileon_validity": None, "vileon_status_text_conflict": None, "vbpl_issue_date": iss,
                     "vbpl_effective_date": eff, "vbpl_end_date": None, "vbpl_status": status})
    return pl.DataFrame(rows, schema=schema)


def _event_rows(events: Iterable[Sequence[Any]], schema: dict[str, Any]) -> pl.DataFrame:
    """(acting, affected, kind, effective_date[, source]) -> pack event rows."""
    rows = []
    for i, e in enumerate(events):
        acting, affected, kind, date = e[:4]
        source = e[4] if len(e) > 4 else "vileon"
        rows.append({"event_id": f"art-{i}-{acting}-{kind}-{affected}", "source": source, "kind": kind,
                     "acting_doc_id": acting, "affected_doc_id": affected, "effective_date": date, "evidence": None,
                     "relationship": None})
    return pl.DataFrame(rows, schema=schema)


def _article_rows(schema: dict[str, Any], articles: dict[str, list[str]]) -> pl.DataFrame:
    rows = [{"article_id": f"{d}::dieu-{no}", "doc_id": d, "article_no": no, "segment": "main", "heading": None,
             "position": i} for d, nos in articles.items() for i, no in enumerate(nos)]
    rows += [{"article_id": f"{d}::att1-dieu-{no}", "doc_id": d, "article_no": no, "segment": "att1", "heading": None,
              "position": 1000 + i} for d, nos in ANNEX.items() if d in articles for i, no in enumerate(nos)]
    return pl.DataFrame(rows, schema=schema)


def article_events(changes: Iterable[Sequence[Any]]) -> pl.DataFrame:
    """(acting, affected, article, clause, point, op, date[, acting_article[, attached[, narrowed]]]) -> article_events
    rows (section 5). The optional ``attached`` column (a change to a regulation issued with the document) is written
    only when some change gives it; ``narrowed`` (a repeal the parser narrowed to an amendment, docs/design.md §4) likewise."""
    rows, n = [], {}
    changes = list(changes)
    with_attached = any(len(ch) > 8 for ch in changes)
    with_narrowed = any(len(ch) > 9 for ch in changes)
    for ch in changes:
        acting, affected, art, cl, pt, op, date = ch[:7]
        a_art = ch[7] if len(ch) > 7 else None
        n[acting] = n.get(acting, 0) + 1
        row = {"change_id": f"{acting}:{n[acting]:04d}", "acting_doc_id": acting, "affected_doc_id": affected,
               "article_no": art, "clause": cl, "point": pt, "op": op, "effective_date": date,
               "acting_article_no": a_art, "method": "amend-parse-v1"}
        if with_attached:
            row["attached"] = bool(ch[8]) if len(ch) > 8 else False
        if with_narrowed:
            row["narrowed"] = bool(ch[9]) if len(ch) > 9 else False
        rows.append(row)
    schema = {"change_id": pl.Utf8, "acting_doc_id": pl.Utf8, "affected_doc_id": pl.Utf8, "article_no": pl.Utf8,
              "clause": pl.Utf8, "point": pl.Utf8, "op": pl.Utf8, "effective_date": pl.Utf8,
              "acting_article_no": pl.Utf8, "method": pl.Utf8}
    if with_attached:
        schema["attached"] = pl.Boolean
    if with_narrowed:
        schema["narrowed"] = pl.Boolean
    return pl.DataFrame(rows, schema=schema)


def amendment_parses(parses: Iterable[Sequence[Any]]) -> pl.DataFrame:
    """(acting, affected, status[, n_changes]) -> amendment_parses rows (section 5)."""
    rows = [{"acting_doc_id": p[0], "affected_doc_id": p[1], "status": p[2], "n_changes": p[3] if len(p) > 3 else 0,
             "method": "amend-parse-v1"} for p in parses]
    return pl.DataFrame(rows, schema={"acting_doc_id": pl.Utf8, "affected_doc_id": pl.Utf8, "status": pl.Utf8,
                                      "n_changes": pl.Int64, "method": pl.Utf8})


def world_tables(fused_pack: Path, *, events: Iterable[Sequence[Any]] = (), articles: dict[str, list[str]] | None = None,
                 twins: bool = False) -> dict[str, pl.DataFrame]:
    """The fused pack's tables with the world's documents, ``events`` (document level) and articles added."""
    base = read_tables(fused_pack)
    out = dict(base)
    out["documents"] = pl.concat([base["documents"], _doc_rows(base["documents"].schema, twins)])
    out["events"] = pl.concat([base["events"], _event_rows(events, base["events"].schema)])
    out["articles"] = pl.concat([base["articles"], _article_rows(base["articles"].schema,
                                                                 ARTICLES if articles is None else articles)])
    return out


def world_index(fused_pack: Path, *, events: Iterable[Sequence[Any]] = (), changes: Iterable[Sequence[Any]] | None = (),
                parses: Iterable[Sequence[Any]] | None = (), articles: dict[str, list[str]] | None = None,
                profile: str = "vileon+vbpl", twins: bool = False) -> ValidityIndex:
    """An in-memory index of the world. ``changes``/``parses`` None: no article files (Layer 1)."""
    tables = world_tables(fused_pack, events=events, articles=articles, twins=twins)
    if changes is not None and parses is not None:
        tables["article_events"] = article_events(changes)
        tables["amendment_parses"] = amendment_parses(parses)
    return ValidityIndex(fused_pack, read_manifest(fused_pack), tables, profile)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_article_pack(fused_pack: Path, out_dir: Path, *, events: Iterable[Sequence[Any]] = (),
                       changes: Iterable[Sequence[Any]] | None = (), parses: Iterable[Sequence[Any]] | None = (),
                       name: str | None = None, twins: bool = False) -> Path:
    """A copy of the fused pack with the world added and, unless ``changes``/``parses`` is None, the two article
    files; the manifest lists every file with its checksum (``selftest`` verifies them)."""
    dst = Path(out_dir)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(fused_pack, dst)
    tables = world_tables(fused_pack, events=events, twins=twins)
    for t in ("documents", "events", "articles"):
        tables[t].write_parquet(dst / f"{t}.parquet")
    manifest = json.loads((dst / "manifest.json").read_text(encoding="utf-8"))
    if changes is not None and parses is not None:
        article_events(changes).write_parquet(dst / "article_events.parquet")
        amendment_parses(parses).write_parquet(dst / "amendment_parses.parquet")
        manifest["files"] = {**manifest["files"], "article_events.parquet": "", "amendment_parses.parquet": ""}
    manifest["files"] = {f: _sha(dst / f) for f in manifest["files"]}
    manifest["name"] = name or (manifest["name"] + "+art-synthet")
    (dst / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return dst
