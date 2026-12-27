"""A synthetic ViLeOn KG in the real Parquet layout, for the query store (docs/design.md §12.3): the nine files
KGStore mounts, each with more columns than it keeps, and three it must never mount (qas, news, changes). Doc ids are
tests/synth.py's; every label, title and edge here is invented."""

from __future__ import annotations

from pathlib import Path

import polars as pl

from tests.synth import ARTICLES, VDOCS, _generated

DANGLING = "KG-ONLY-1"          # a legal-basis edge points here: no pack holds this id
PIPE_TITLE_ID = "300"           # its title has a "|" and a newline
LONG_TITLE_ID = "600"           # its title has 5,000 characters
BAD_DATE_ID = "701"             # its issue_date does not parse: NULL once mounted
JOINT_ID = "F05"                # issued by two bodies
TITLES = {PIPE_TITLE_ID: "Nghị định mẫu | có ký tự\nxuống dòng", LONG_TITLE_ID: ("Nghị định mẫu rất dài " * 250)[:5000]}
CLASS = {"Bộ luật": "Code", "Luật": "Law", "Nghị định": "Decree", "Thông tư": "Circular", "Quyết định": "Decision"}
RANK = {"Bộ luật": 1, "Luật": 1, "Nghị định": 3, "Quyết định": 4, "Thông tư": 5}
ISSUER = {"Bộ luật": "QH", "Luật": "QH", "Nghị định": "CP", "Quyết định": "UBND", "Thông tư": "BMA"}
AREA = {**dict.fromkeys(("100", "200", "1012", "4519"), "lao-dong"), **dict.fromkeys(("800", "900"), "thue")}


def _documents() -> pl.DataFrame:
    rows = [{"doc_id": d, "iri": f"https://example.invalid/id/document/{d}", "doc_type_vi": t, "doc_class": CLASS[t],
             "doc_number": n, "doc_number_key": n.lower(), "title_vi": TITLES.get(d, title), "title_core": core,
             "issue_date": "2024-13-45" if d == BAD_DATE_ID else iss, "year": int(iss[:4]), "effective_date": eff,
             "expiry_date": exp, "status_raw": "Còn hiệu lực", "status_code": "in_force", "validity": val,
             "in_force": val == "in_force", "validity_evidence": "status", "legal_force_rank": RANK[t],
             "area_id": AREA.get(d, "mau"), "issuer_ids": ["BMA", "BYY"] if d == JOINT_ID else [ISSUER[t]],
             "url": f"https://example.invalid/{d}", "n_articles_main": len(ARTICLES.get(d, ()))}
            for d, n, t, title, core, iss, eff, exp, val, _ in VDOCS + _generated()[0]]
    return pl.DataFrame(rows).with_columns(pl.col("n_articles_main").cast(pl.UInt32))


def _legal_basis() -> pl.DataFrame:
    edges = [*((f"D20-{i}", "4519", "preamble-citation") for i in range(1, 6)),
             ("F06N", "1012", "preamble-citation"),       # in force; its basis ended on 2021-01-01
             ("D20-1", "1012", "preamble-citation"), ("500", "400", "parent-acts"), ("900", "800", "parent-acts"),
             ("4519", DANGLING, "constitution-preamble")]
    return pl.DataFrame([{"src_doc_id": s, "dst_doc_id": d, "method": m, "methods": [m], "resolve_method": "docnum-key",
                          "raw": f"(synthetic reference from {s} to {d})"} for s, d, m in edges])


def _citations() -> pl.DataFrame:
    edges = [("D20-1", None, "4519", "4519::dieu-35", "2", "a", "external", 1),
             ("200", "200::dieu-1", "4519", "4519::dieu-35", None, None, "external_mention", 3),
             ("4519", "4519::dieu-1", "1012", "1012::dieu-35", "1", None, "external", 2),
             ("F05", None, "F04", None, None, None, "parent_law", 1)]
    cols = ("src_doc_id", "src_article_id", "dst_doc_id", "dst_article_id", "clause", "point", "kind", "n_mentions")
    return pl.DataFrame([{**dict(zip(cols, e, strict=True)), "article_cited": "35", "source_location": "body",
                          "raw": "(synthetic citation)", "method": "docnum-key"} for e in edges]
                        ).with_columns(pl.col("n_mentions").cast(pl.UInt32))


def _labels(key: str, rows: list[tuple], **extra: list) -> pl.DataFrame:
    """(id, label_vi, label_en) rows, with the real table's other columns (``extra``, one value per row)."""
    return pl.DataFrame({key: [r[0] for r in rows], "label_vi": [r[1] for r in rows], "label_en": [r[2] for r in rows],
                         **extra})


def write_kg(dir: Path) -> Path:
    """Write the synthetic KG's Parquet files into ``dir`` (created); returns it."""
    kg = Path(dir)
    kg.mkdir(parents=True, exist_ok=True)
    issuers = [("QH", "Quốc hội", "National Assembly"), ("CP", "Chính phủ", "Government"),
               ("BMA", "Bộ Mẫu", "Sample Ministry"), ("BYY", "Bộ Mẫu Y", "Sample Health Ministry"),
               ("UBND", "Ủy ban nhân dân tỉnh mẫu", "Sample Provincial People's Committee")]
    areas = [("lao-dong", "Lao động", "Labour"), ("thue", "Thuế", "Tax"), ("mau", "Lĩnh vực mẫu", "Sample area")]
    types = [(t, t, c) for t, c in CLASS.items()]
    ranks = [(0, "Hiến pháp", "Constitution"), (1, "Bộ luật, luật", "Codes and laws"),
             (2, "Pháp lệnh, nghị quyết", "Ordinances and resolutions"), (3, "Nghị định", "Decrees"),
             (4, "Quyết định", "Decisions"), (5, "Thông tư", "Circulars")]
    terms = [(1, "Người lao động mẫu", "Sample employee", "lao-dong"), (2, "Thuế suất mẫu", "Sample tax rate", "thue"),
             (3, "Thuật ngữ mẫu", "Sample term", "mau")]
    structure = [("4519::chuong-i", "4519", "Chapter", "i", "Quy định chung mẫu", "4519", 1),
                 ("4519::chuong-ii", "4519", "Chapter", "ii", "Chương mẫu", "4519", 2),
                 ("4519::chuong-ii/muc-1", "4519", "Section", "1", "Mục mẫu", "4519::chuong-ii", 1),
                 ("1012::chuong-i", "1012", "Chapter", "i", "Quy định chung mẫu", "1012", 1)]
    s_cols = ("struct_id", "doc_id", "kind", "number", "heading", "parent_id", "position")
    tables = {
        "documents": _documents(),
        "edges_legal_basis": _legal_basis(),
        "edges_citation": _citations(),
        "issuers": _labels("issuer_id", issuers, kind=["body"] * 5, code_aliases=[[i[0].lower()] for i in issuers],
                           n_documents=[1] * 5),
        "areas": _labels("area_id", areas, schemes=[["LegalAreaScheme"]] * 3, n_documents=[1] * 3),
        "doc_types": pl.DataFrame({"doc_type_vi": [t[0] for t in types], "label_en": [t[2] for t in types],
                                   "class": [t[2] for t in types], "n_documents": [1] * len(types)}),
        "legal_force_ranks": pl.DataFrame({"rank": [r[0] for r in ranks], "concept": [f"rank{r[0]}" for r in ranks],
                                           "label_en": [r[2] for r in ranks], "label_vi": [r[1] for r in ranks]}),
        "structure": pl.DataFrame([{**dict(zip(s_cols, s, strict=True)), "parent_kind": "Document"} for s in structure]),
        "terms": _labels("term_id", [t[:3] for t in terms], area_id=[t[3] for t in terms],
                         status_vi=["Còn hiệu lực"] * 3, in_force=[True, False, True]),
        # never mounted: Q&A metadata, news and the KG's own change table
        "qas": pl.DataFrame({"qa_id": ["Q-1"], "url": ["https://example.invalid/qa/1"], "area_id": ["lao-dong"]}),
        "news": pl.DataFrame({"news_id": ["N-1"], "url": ["https://example.invalid/news/1"]}),
        "changes": pl.DataFrame({"change_id": ["4519-replaced-1012"], "acting_doc_id": ["4519"],
                                 "affected_doc_id": ["1012"], "kind": ["replaced"], "evidence": ["(synthetic)"]}),
    }
    for name, df in tables.items():
        df.write_parquet(kg / f"{name}.parquet")
    return kg
