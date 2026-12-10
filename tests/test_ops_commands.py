"""audit, coverage and changes: their logic with FakeIndex, and the CLI entry points with the index injected."""

from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path

import pytest

from tests.fakes import FakeIndex
from vn_legal_validity.cli import main
from vn_legal_validity.commands import _index, audit, changes, coverage

ON = "2026-12-09"
ANSWERS = [
    {"id": "a1", "answer": "Theo Điều 37 Bộ luật Lao động 10/2012/QH13, người lao động phải báo trước."},
    {"id": "a2", "answer": "Theo Điều 35 Bộ luật Lao động 45/2019/QH14, người lao động phải báo trước."},
    {"id": "a3", "answer": "Câu trả lời không trích văn bản nào."},
    {"id": "a4", "answer": "Quyết định 25/2024/QĐ-UBND quy định việc này."},
    {"id": "a5", "answer": "Điều 999 Bộ luật Lao động 45/2019/QH14 và 10/2012/QH13", "asked": "2020-06-01"},
    {"id": "a6"},
]
DOCS = [
    {"so": "10/2012/QH13", "loai": "Bộ luật", "ngay": "18/06/2012", "cq": "Quốc hội"},
    {"so": "45/2019/QH14", "loai": "Bộ luật", "ngay": "20/11/2019", "cq": "Quốc hội"},
    {"so": "25/2024/QĐ-UBND", "loai": "Quyết định", "ngay": "30/10/2024", "cq": "UBND tỉnh A"},
    {"so": "25/2024/QĐ-UBND", "loai": "Quyết định", "ngay": "02/03/2024", "cq": ""},
    {"so": "77/2015/NĐ-CP", "loai": "Nghị định", "ngay": "", "cq": "Chính phủ"},
    {"so": "01/2021/TT-BXX", "loai": "Thông tư", "ngay": "05/01/2021", "cq": "Bộ X"},
    {"so": "123/2099/XX", "loai": "Thông tư", "ngay": "", "cq": ""},
    {"so": "", "loai": "", "ngay": "", "cq": ""},
]


@pytest.fixture
def fake(monkeypatch) -> FakeIndex:
    index = FakeIndex()
    monkeypatch.setattr(_index, "load_index", lambda pack: index)
    return index


def _jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


# ------------------------------------------------------------------ audit
def test_audit_counts_stale_answers_like_reference() -> None:
    per, s = audit.audit_rows(FakeIndex(), ANSWERS, text_field="answer", id_field="id", date_field=None, on=ON)
    assert s["answers"] == 6 and s["answers_without_text"] == 1 and s["answers_citing"] == 4
    # Only answers that cite a document the pack can date count (a3 cites nothing, a4 only an ambiguous number).
    assert s["answers_with_resolved_citation"] == 3 and s["answers_stale"] == 2
    assert s["stale_rate"] == pytest.approx(2 / 3)
    assert s["flags"] == {"ended": 2, "ok": 1, "ambiguous": 1, "phantom_article": 1}
    assert s["citations"] == 5 and s["resolved_citations"] == 4 and s["stale_citations"] == 2
    a1 = next(p for p in per if p["id"] == "a1")
    assert a1["stale"] is True and a1["stale_citations"] == [{"text": "10/2012/QH13", "article": "37", "flag": "ended",
                                                             "suggestion": "Thay bằng Bộ luật Lao động 45/2019/QH14"}]
    assert next(p for p in per if p["id"] == "a3")["stale"] is None
    assert all("answer" not in p for p in per)


def test_audit_takes_each_answers_own_date() -> None:
    per, s = audit.audit_rows(FakeIndex(), ANSWERS, text_field="answer", id_field="id", date_field="asked", on=ON)
    a5 = next(p for p in per if p["id"] == "a5")
    assert a5["on"] == "2020-06-01" and a5["stale"] is False  # in 2020 the 2012 Code was the law in force
    assert s["answers_stale"] == 1 and s["on"] == "per answer (asked), else 2026-12-09"


def test_audit_markdown_holds_aggregates_only() -> None:
    _, s = audit.audit_rows(FakeIndex(), ANSWERS, text_field="answer", id_field="id", date_field=None, on=ON)
    md = audit.summary_markdown(s)
    assert "| Stale-citation rate (answers) | 2 / 3 = 66.7% |" in md
    assert "10/2012/QH13" not in md and "Theo Điều" not in md


def test_audit_cli_writes_summary_and_per_answer_lines(fake, tmp_path) -> None:
    src = _jsonl(tmp_path / "answers.jsonl", ANSWERS)
    out, per = tmp_path / "summary.json", tmp_path / "per.jsonl"
    assert main(["audit", str(src), "--on", ON, "--format", "json", "--out", str(out), "--per-answer", str(per)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["answers_stale"] == 2
    assert [json.loads(line)["id"] for line in per.read_text(encoding="utf-8").splitlines()] == [
        "a1", "a2", "a3", "a4", "a5", "a6"]


# ------------------------------------------------------------------ coverage
def test_coverage_shares_and_types_without_document_text() -> None:
    c = coverage.coverage_rows(FakeIndex(), DOCS, number_col="so", type_col="loai", date_col="ngay",
                               issuer_col="cq", on=ON)
    assert c["rows"] == 8
    assert c["outcomes"] == {"resolved": 5, "ambiguous": 1, "not_found": 1, "no_number": 1}
    assert c["states"] == {"ended": 1, "in_force": 2, "unknown": 1, "conflict": 1}
    assert c["known_state"] == 3 and c["shares"]["known_state"] == pytest.approx(3 / 8)
    assert c["by_type"]["Quyết định"] == {"rows": 2, "resolved": 1, "ambiguous": 1, "not_found": 0, "no_number": 0,
                                          "known_state": 1}
    assert c["inputs"] == {"number_col": "so", "type_col": True, "date_col_in_reference": True, "issuer_col": True}
    dumped = json.dumps(c, ensure_ascii=False) + coverage.coverage_markdown(c)
    assert "10/2012" not in dumped and "25/2024" not in dumped and "Quốc hội" not in dumped


def test_coverage_cli_reads_csv(fake, tmp_path) -> None:
    src = tmp_path / "docs.csv"
    with src.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(DOCS[0]))
        w.writeheader()
        w.writerows(DOCS)
    out = tmp_path / "coverage.md"
    assert main(["coverage", str(src), "--number-col", "so", "--type-col", "loai", "--issuer-col", "cq", "--on", ON,
                 "--out", str(out)]) == 0
    md = out.read_text(encoding="utf-8")
    assert "| Resolved to one document | 5 / 8 = 62.5% |" in md and "| Quyết định | 2 |" in md


def test_coverage_needs_the_number_column(fake, tmp_path, capsys) -> None:
    src = _jsonl(tmp_path / "docs.jsonl", [{"x": "1"}])
    assert main(["coverage", str(src), "--number-col", "so"]) == 2
    assert "no column 'so'" in capsys.readouterr().err


# ------------------------------------------------------------------ changes
def test_changes_lists_events_in_the_range_with_labels() -> None:
    rows = changes.change_rows(FakeIndex(), "2020-01-01", "2021-12-31")
    assert rows == [{"event_id": "E1", "source": "fake", "kind": "replaced", "effective_date": "2021-01-01",
                     "acting_doc_id": "D2", "acting_label": "Bộ luật Lao động 45/2019/QH14",
                     "affected_doc_id": "D1", "affected_label": "Bộ luật Lao động 10/2012/QH13"}]
    assert changes.change_rows(FakeIndex(), "2022-01-01") == []


def test_changes_cli_writes_csv(fake, tmp_path) -> None:
    out = tmp_path / "changes.csv"
    assert main(["changes", "--since", "2020-01-01", "--format", "csv", "--out", str(out)]) == 0
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert [r["event_id"] for r in rows] == ["E1"] and rows[0]["affected_label"] == "Bộ luật Lao động 10/2012/QH13"


# ------------------------------------------------------------------ the real index
def test_commands_need_a_pack(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.delenv(_index.PACK_ENV, raising=False)
    assert main(["changes", "--since", "2020-01-01"]) == 2
    assert "no pack" in capsys.readouterr().err


@pytest.mark.skipif(importlib.util.find_spec("vn_legal_validity.index") is not None, reason="the core is present")
def test_commands_say_when_the_core_is_missing(capsys) -> None:
    assert main(["changes", "--since", "2020-01-01", "--pack", "some-pack"]) == 2
    assert "core" in capsys.readouterr().err


def test_audit_survives_bad_dates_and_counts_stale_flags_not_states(idx_f) -> None:
    stale = "Theo Điều 35 Bộ luật Lao động 10/2012/QH13, người lao động được hưởng quyền theo quy định mẫu."
    mention = "Bộ luật Lao động 10/2012/QH13 đã được thay thế bởi Bộ luật Lao động 45/2019/QH14."
    rows = [{"id": 1, "answer": stale, "date": "2026-12-09"}, {"id": 2, "answer": stale, "date": "2026-13-45"},
            {"id": 3, "answer": mention, "date": "9/12/2026"}]
    per, s = audit.audit_rows(idx_f, rows, text_field="answer", id_field="id", date_field="date", on="2026-12-09")
    assert s["answers"] == 3 and s["answers_bad_date"] == 1
    assert s["answers_with_resolved_citation"] == 2 and s["answers_stale"] == 1 and s["stale_rate"] == 0.5
    assert per[1]["bad_date"] == "2026-13-45" and per[1]["stale"] is None and per[2]["stale"] is False
