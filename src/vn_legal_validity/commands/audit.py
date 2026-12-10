"""vn-legal-validity audit: check the citations of every answer in a JSONL answer bank or agent log.

Runs where the answers live. The summary holds counts only; ``--per-answer`` writes one line per answer with its id,
date, flags and the references it cites (never the answer text).

Stale-citation rate, as the reference evaluation defines it: among answers that cite at least one document the pack can date, the
share citing a document that had ended, was not yet issued, or was suspended on the answer's date. A citation counts
as stale by its flag (``STALE_FLAGS``; a ``superseded_mention`` is not stale), or when it points to an article the
document lacks and the document itself is no longer applicable. An answer whose date cannot be read is listed with
``bad_date`` and left out of the rates; it never stops the audit.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable
from typing import Any

from vn_legal_validity.commands import _index, _io
from vn_legal_validity.dates import DateError, as_date
from vn_legal_validity.types import STALE_FLAGS, CitationCheck, ValidityIndexProtocol

STALE_STATES = frozenset({"ended", "not_issued", "suspended"})


def is_stale(c: CitationCheck) -> bool:
    """Stale by its flag, or an article the document lacks in a document that is no longer applicable."""
    return c.flag in STALE_FLAGS or (c.flag == "phantom_article" and c.validity is not None
                                     and c.validity.state in STALE_STATES)


def audit_rows(index: ValidityIndexProtocol, rows: Iterable[dict[str, Any]], *, text_field: str, id_field: str,
               date_field: str | None, on: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    per: list[dict[str, Any]] = []
    flags: Counter[str] = Counter()
    states: Counter[str] = Counter()
    n = no_text = bad_dates = citing = with_resolved = stale_answers = cits = resolved_cits = stale_cits = 0
    for i, row in enumerate(rows, 1):
        n += 1
        rid = row.get(id_field, i)
        raw = row.get(date_field) if date_field else None
        if raw in (None, ""):
            row_on = on
        else:
            try:
                row_on = as_date(raw)
            except DateError:
                bad_dates += 1
                per.append({"id": rid, "bad_date": str(raw), "stale": None})
                continue
        text = row.get(text_field)
        if not isinstance(text, str) or not text.strip():
            no_text += 1
            per.append({"id": rid, "on": row_on, "no_text": True, "stale": None})
            continue
        report = index.check_answer(text, row_on)
        resolved = [c for c in report.citations if c.validity is not None]
        stale = [c for c in resolved if is_stale(c)]
        row_flags = Counter(c.flag for c in report.citations)
        flags.update(row_flags)
        states.update(c.validity.state for c in resolved if c.validity is not None)
        cits += len(report.citations)
        resolved_cits += len(resolved)
        stale_cits += len(stale)
        citing += bool(report.citations)
        with_resolved += bool(resolved)
        stale_answers += bool(stale)
        per.append({"id": rid, "on": report.on, "citations": len(report.citations), "resolved": len(resolved),
                    "flags": dict(row_flags), "stale": bool(stale) if resolved else None,
                    "stale_citations": [{"text": c.text, "article": c.article, "flag": c.flag,
                                         "suggestion": c.suggestion} for c in stale]})
    info = index.info()
    summary = {
        "on": f"per answer ({date_field}), else {on}" if date_field else on,
        "pack": info.get("name"),
        "data_as_of": info.get("data_as_of"),
        "answers": n,
        "answers_without_text": no_text,
        "answers_bad_date": bad_dates,
        "answers_citing": citing,
        "answers_with_resolved_citation": with_resolved,
        "answers_stale": stale_answers,
        "stale_rate": stale_answers / with_resolved if with_resolved else None,
        "citations": cits,
        "resolved_citations": resolved_cits,
        "stale_citations": stale_cits,
        "citation_stale_rate": stale_cits / resolved_cits if resolved_cits else None,
        "flags": dict(flags),
        "states": dict(states),
    }
    return per, summary


def summary_markdown(s: dict[str, Any]) -> str:
    lines = [
        "# Citation audit",
        "",
        f"Pack `{s['pack']}` (data as of {s['data_as_of']}); dates: {s['on']}.",
        "",
        "| Measure | Value |",
        "|---|---|",
        f"| Answers | {s['answers']} ({s['answers_without_text']} without text, {s.get('answers_bad_date', 0)} with an "
        "unreadable date: left out of the rates) |",
        f"| Answers citing a document | {s['answers_citing']} |",
        f"| Answers citing a document the pack can date | {s['answers_with_resolved_citation']} |",
        f"| Stale-citation rate (answers) | {_io.ratio(s['answers_stale'], s['answers_with_resolved_citation'])} |",
        f"| Stale citations | {_io.ratio(s['stale_citations'], s['resolved_citations'])} |",
        "",
        "| Citation flag | Count |",
        "|---|---|",
        *[f"| {k} | {v} |" for k, v in sorted(s["flags"].items(), key=lambda kv: (-kv[1], kv[0]))],
        "",
        "Stale: the document had ended, was not yet issued, or was suspended on the answer's date.",
    ]
    return "\n".join(lines)


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    parser.add_argument("input", help="JSONL (or .json/.csv/.parquet) of answers; '-' reads JSONL from stdin")
    parser.add_argument("--text-field", default="answer", help="field holding the answer text (default: answer)")
    parser.add_argument("--id-field", default="id", help="field holding the answer id (default: id)")
    parser.add_argument("--date-field", help="field holding each answer's date (default: --on for every answer)")
    parser.add_argument("--on", help="the date asked, YYYY-MM-DD or D/M/YYYY (default: today)")
    parser.add_argument("--per-answer", metavar="PATH", help="also write one JSON line per answer (no answer text)")
    parser.add_argument("--format", choices=("md", "json"), default="md", help="summary format (default: md)")
    parser.add_argument("--out", help="write the summary here (default: stdout)")
    _index.add_pack_argument(parser)


def run(args: argparse.Namespace, name: str) -> int:
    try:
        index = _index.load_index(args.pack)
        rows = _io.read_rows(args.input)
    except (_index.IndexUnavailable, ValueError, OSError) as e:
        print(f"vn-legal-validity {name}: {e}", file=sys.stderr)
        return 2
    per, summary = audit_rows(index, rows, text_field=args.text_field, id_field=args.id_field,
                              date_field=args.date_field, on=args.on or _io.today())
    if args.per_answer:
        _io.write_output("".join(json.dumps(p, ensure_ascii=False) + "\n" for p in per), args.per_answer)
    text = json.dumps(summary, ensure_ascii=False, indent=1) if args.format == "json" else summary_markdown(summary)
    _io.write_output(text, args.out)
    return 0
