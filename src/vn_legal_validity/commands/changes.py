"""vn-legal-validity changes: change events (replaced, repealed, amended ...) effective in a date range.

For invalidating cached answers and re-auditing an answer bank after the law changes. Evidence sentences are left
out unless ``--evidence`` (they are only in packs built with --evidence).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from typing import Any

from vn_legal_validity.commands import _index, _io
from vn_legal_validity.dates import DateError, norm_date
from vn_legal_validity.types import ValidityIndexProtocol

FIELDS = ("event_id", "source", "kind", "effective_date", "acting_doc_id", "acting_label", "affected_doc_id",
          "affected_label")


def _label(index: ValidityIndexProtocol, doc_id: str | None, on: str) -> str | None:
    if not doc_id:
        return None
    try:
        return index.state(doc_id, on).label
    except LookupError:
        return None


def change_rows(index: ValidityIndexProtocol, since: str, until: str | None = None, *,
                evidence: bool = False) -> list[dict[str, Any]]:
    rows = []
    for e in index.changes_since(since, until=until):
        on = e.effective_date or since
        row = {"event_id": e.event_id, "source": e.source, "kind": e.kind, "effective_date": e.effective_date,
               "acting_doc_id": e.acting_doc_id, "acting_label": _label(index, e.acting_doc_id, on),
               "affected_doc_id": e.affected_doc_id, "affected_label": _label(index, e.affected_doc_id, on)}
        if evidence:
            row["evidence"] = e.evidence
        rows.append(row)
    return rows


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    parser.add_argument("--since", required=True, help="first effective date, YYYY-MM-DD")
    parser.add_argument("--until", help="last effective date, YYYY-MM-DD (default: no limit)")
    parser.add_argument("--evidence", action="store_true", help="include evidence sentences (local packs only)")
    parser.add_argument("--format", choices=("json", "csv"), default="json", help="output format (default: json)")
    parser.add_argument("--out", help="write here (default: stdout)")
    _index.add_pack_argument(parser)


def run(args: argparse.Namespace, name: str) -> int:
    try:
        index = _index.load_index(args.pack)
    except _index.IndexUnavailable as e:
        print(f"vn-legal-validity {name}: {e}", file=sys.stderr)
        return 2
    try:
        if not str(args.since).strip():     # a blank --since is no date (the REST service answers 400 too)
            raise DateError(norm_date(args.since)[1])
        rows = change_rows(index, args.since, args.until, evidence=args.evidence)
    except DateError as e:                  # a date --since or --until cannot be read: one line, exit 2
        print(str(e), file=sys.stderr)
        return 2
    if args.format == "json":
        text = json.dumps(rows, ensure_ascii=False, indent=1)
    else:
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=[*FIELDS, *(["evidence"] if args.evidence else [])],
                                lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        text = buf.getvalue()
    _io.write_output(text, args.out)
    return 0
