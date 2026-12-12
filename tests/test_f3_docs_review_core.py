"""The docs review: user-facing Vietnamese text of the 0.4.0 article level (core and adapters).

Synthetic world only (tests/synth_articles.py: invented numbers, dates and changes; no real text).
"""

from __future__ import annotations

import polars as pl

from tests.synth_articles import ON, world_index, world_tables
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import read_manifest

A = "Nghị định 801/2019/NĐ-CP"
EV_C = ("C803", "A801", "amended", "2025-01-01")
OK_C = ("C803", "A801", "parsed")
REPEAL_6 = ("C803", "A801", "6", None, None, "repealed", "2025-01-01", "52")


# ------------------------------------------------------------------- an answer that itself states an article's repeal
def test_a_stated_article_repeal_is_not_described_as_an_old_ended_document(fused_pack) -> None:
    from vn_legal_validity.adapters._common import describe_report

    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C], changes=[REPEAL_6])
    report = idx.check_answer(f"Điều 6 {A} đã bị bãi bỏ từ 2025-01-01.", ON)
    (c,) = [c for c in report.citations if c.article]
    assert c.flag == "superseded_mention" and c.validity.state == "in_force"     # the 0.4.0 rule, and the document
    line = next(x for x in describe_report(report, idx).splitlines() if x.startswith("- "))
    # the cited document is in force on the date: the line may say the provision was repealed, not that the
    # document is an old one or has ended
    assert "văn bản cũ" not in line and "hết hiệu lực" not in line, line


# ------------------------------------------------------------------------------- how a line names an amending act
def _with_vbpl_documents(fused_pack, rows: list[dict]) -> ValidityIndex:
    """The world plus vbpl.vn-only documents given as {doc_id, number, doc_type, title} (invented)."""
    t = world_tables(fused_pack)
    schema = t["documents"].schema
    extra = []
    for r in rows:
        row = dict.fromkeys(list(schema))
        row.update({"source": "vbpl", "vbpl_id": r["doc_id"].removeprefix("vbpl:"), "scope": "Trung ương",
                    "vbpl_issue_date": "2031-03-01", "vbpl_effective_date": "2031-04-01",
                    "vbpl_status": "Còn hiệu lực", "issuer": "Bộ Mẫu"}, **r)
        extra.append(row)
    t["documents"] = pl.concat([t["documents"], pl.DataFrame(extra, schema=schema)])
    return ValidityIndex(fused_pack, read_manifest(fused_pack), t, "vileon+vbpl")


def test_a_short_label_names_the_type_once_and_no_so_prefix(fused_pack) -> None:
    idx = _with_vbpl_documents(fused_pack, [
        {"doc_id": "vbpl:Z951", "number": "Thông tư 951/2031/TT-BMA", "doc_type": "Thông tư",
         "title": "Thông tư số Thông tư 951/2031/TT-BMA sửa đổi mẫu"},
        {"doc_id": "vbpl:Z952", "number": "số: 952/2031/QH16", "doc_type": "Luật",
         "title": "Luật Mẫu số số: 952/2031/QH16"},
    ])
    labels = {d: idx.short_label(d) for d in ("vbpl:Z951", "vbpl:Z952")}
    assert labels["vbpl:Z951"] == "Thông tư 951/2031/TT-BMA", labels
    assert "số:" not in labels["vbpl:Z952"] and labels["vbpl:Z952"].endswith(" 952/2031/QH16"), labels
