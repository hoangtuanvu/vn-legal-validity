"""vn-legal-validity coverage: how much of a customer's document list the pack can resolve and date.

Runs on the customer's side. The output holds counts, shares, resolution methods and the customer's own document
types; it never prints a document number, title or issuer, so the aggregate can leave the customer.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from typing import Any

from vn_legal_validity.commands import _index, _io
from vn_legal_validity.types import ValidityIndexProtocol

KNOWN_STATES = frozenset({"in_force", "ended", "forthcoming", "not_issued", "suspended"})
OUTCOMES = ("resolved", "ambiguous", "not_found", "no_number")


def _cell(row: dict[str, Any], col: str | None) -> str:
    return str(row.get(col) or "").strip() if col else ""


def coverage_rows(index: ValidityIndexProtocol, rows: Sequence[dict[str, Any]], *, number_col: str,
                  type_col: str | None = None, date_col: str | None = None, issuer_col: str | None = None,
                  on: str) -> dict[str, Any]:
    if rows and not any(number_col in row for row in rows):
        raise ValueError(f"no column {number_col!r} (columns: {', '.join(rows[0])})")
    outcomes: Counter[str] = Counter({k: 0 for k in OUTCOMES})
    states: Counter[str] = Counter()
    methods: Counter[str] = Counter()
    by_type: dict[str, Counter[str]] = {}
    for row in rows:
        number, typ = _cell(row, number_col), _cell(row, type_col)
        bucket = by_type.setdefault(typ or "(none)", Counter({"rows": 0, **{k: 0 for k in OUTCOMES},
                                                              "known_state": 0}))
        bucket["rows"] += 1
        if not number:
            outcome = "no_number"
        else:
            date = _cell(row, date_col)
            ref = " ".join(p for p in (typ, number) if p) + (f" ngày {date}" if date else "")
            r = index.resolve(ref, on=on, issuer=_cell(row, issuer_col) or None)
            methods[r.method] += 1
            if r.doc_id:
                outcome = "resolved"
                state = index.state(r.doc_id, on).state
                states[state] += 1
                if state in KNOWN_STATES:
                    bucket["known_state"] += 1
            else:
                outcome = "ambiguous" if r.method.endswith("ambiguous") else "not_found"
        outcomes[outcome] += 1
        bucket[outcome] += 1
    n = len(rows)
    known = sum(v for k, v in states.items() if k in KNOWN_STATES)
    info = index.info()
    return {
        "on": on,
        "pack": info.get("name"),
        "data_as_of": info.get("data_as_of"),
        "rows": n,
        "outcomes": dict(outcomes),
        "known_state": known,
        "shares": {**{k: outcomes[k] / n if n else None for k in OUTCOMES},
                   "known_state": known / n if n else None,
                   "known_state_of_resolved": known / outcomes["resolved"] if outcomes["resolved"] else None},
        "states": dict(states),
        "methods": dict(methods),
        "by_type": {t: dict(c) for t, c in sorted(by_type.items(), key=lambda kv: (-kv[1]["rows"], kv[0]))},
        "inputs": {"number_col": number_col, "type_col": bool(type_col), "date_col_in_reference": bool(date_col),
                   "issuer_col": bool(issuer_col)},
    }


def coverage_markdown(c: dict[str, Any]) -> str:
    n, o = c["rows"], c["outcomes"]
    lines = [
        "# Coverage",
        "",
        f"Pack `{c['pack']}` (data as of {c['data_as_of']}); states on {c['on']}.",
        "",
        "| Measure | Value |",
        "|---|---|",
        f"| Resolved to one document | {_io.ratio(o['resolved'], n)} |",
        f"| Ambiguous (several documents share the number) | {_io.ratio(o['ambiguous'], n)} |",
        f"| Not found | {_io.ratio(o['not_found'], n)} |",
        f"| No number | {_io.ratio(o['no_number'], n)} |",
        f"| Validity known (in force, ended, forthcoming, not issued, suspended) | {_io.ratio(c['known_state'], n)} |",
        "",
        "| Type | Rows | Resolved | Ambiguous | Not found | Validity known |",
        "|---|---|---|---|---|---|",
        *[f"| {t} | {b['rows']} | {b['resolved']} | {b['ambiguous']} | {b['not_found']} | {b['known_state']} |"
          for t, b in c["by_type"].items()],
        "",
        "| State | Documents |",
        "|---|---|",
        *[f"| {k} | {v} |" for k, v in sorted(c["states"].items(), key=lambda kv: (-kv[1], kv[0]))],
    ]
    return "\n".join(lines)


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    parser.add_argument("input", help="CSV/TSV, Parquet or JSONL of the customer's documents")
    parser.add_argument("--number-col", required=True, help="column holding the document number (số ký hiệu)")
    parser.add_argument("--type-col", help="column holding the document type (loại văn bản)")
    parser.add_argument("--date-col", help="column holding the issue date; passed in the reference as 'ngày <date>'")
    parser.add_argument("--issuer-col", help="column holding the issuer (cơ quan ban hành): settles local numbers")
    parser.add_argument("--on", help="date for the validity states, YYYY-MM-DD, D/M/YYYY or DD-MM-YYYY (default: today)")
    parser.add_argument("--format", choices=("md", "json"), default="md", help="output format (default: md)")
    parser.add_argument("--out", help="write here (default: stdout)")
    _index.add_pack_argument(parser)


def run(args: argparse.Namespace, name: str) -> int:
    try:
        index = _index.load_index(args.pack)
        rows = _io.read_rows(args.input)
        result = coverage_rows(index, rows, number_col=args.number_col, type_col=args.type_col,
                               date_col=args.date_col, issuer_col=args.issuer_col, on=args.on or _io.today())
    except (_index.IndexUnavailable, ValueError, OSError) as e:
        print(f"vn-legal-validity {name}: {e}", file=sys.stderr)
        return 2
    text = json.dumps(result, ensure_ascii=False, indent=1) if args.format == "json" else coverage_markdown(result)
    _io.write_output(text, args.out)
    return 0
