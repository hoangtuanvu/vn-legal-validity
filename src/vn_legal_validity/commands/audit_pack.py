"""vn-legal-validity audit-pack sample | score: the accuracy audit (docs/accuracy-audit.md)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from vn_legal_validity.commands._index import add_pack_arguments, fail, load_or_report


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    sub = parser.add_subparsers(dest="action", required=True)
    s = sub.add_parser("sample", help="a stratified sheet of the pack's verdicts for a human reviewer")
    add_pack_arguments(s)
    s.add_argument("--n", type=int, default=200, help="rows (default 200)")
    s.add_argument("--on", help="date of the verdicts (default: today)")
    s.add_argument("--stratify", default="state,source,scope", help="strata keys among state, source, scope")
    s.add_argument("--seed", type=int, default=0, help="random seed (the same seed gives the same sheet)")
    s.add_argument("--out", type=Path, required=True, help="the CSV sheet to write")
    c = sub.add_parser("score", help="precision per state of a filled sheet, and the gate")
    c.add_argument("sheet", type=Path)
    c.add_argument("--threshold", type=float, default=0.95, help="precision the gate needs (default 0.95)")
    c.add_argument("--min-judged", type=int, default=30, help="judged rows the gate needs per state (default 30)")
    c.add_argument("--json", action="store_true", help="JSON instead of Markdown")


def run(args: argparse.Namespace, name: str) -> int:
    from vn_legal_validity.audit_pack import sample_sheet, score_markdown, score_sheet, write_sheet
    from vn_legal_validity.dates import DateError

    if args.action == "sample":
        idx = load_or_report(args, name)
        if idx is None:
            return 2
        try:
            rows = sample_sheet(idx, n=args.n, on=args.on, stratify=tuple(args.stratify.split(",")), seed=args.seed)
        except DateError as e:
            return fail(name, str(e))
        write_sheet(rows, args.out)
        print(f"{len(rows)} rows on {rows[0]['on'] if rows else '-'} written to {args.out}", file=sys.stderr)
        return 0
    try:
        result = score_sheet(args.sheet, threshold=args.threshold, min_judged=args.min_judged)
    except (OSError, ValueError) as e:
        return fail(name, str(e))
    print(json.dumps(result, ensure_ascii=False, indent=1) if args.json else score_markdown(result), end="\n" if args.json else "")
    return 0 if result["passed"] else 1
