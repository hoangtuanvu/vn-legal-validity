"""vn-legal-validity check [FILE]: flag the citations of an answer (exit 1 when any is stale)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from vn_legal_validity.commands._index import add_pack_arguments, dump, load_or_report
from vn_legal_validity.dates import DateError


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    parser.add_argument("file", nargs="?", default="-", help="the answer, a text file (default: stdin)")
    parser.add_argument("--on", help="the question's date, YYYY-MM-DD or D/M/YYYY (default: today)")
    parser.add_argument("--articles-only", action="store_true",
                        help="check only provisions cited as 'Điều N <law>' (the reference evaluation's benchmark rule); default: every law the text names")
    parser.add_argument("--json", action="store_true")
    add_pack_arguments(parser)


def run(args: argparse.Namespace, name: str) -> int:
    text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
    idx = load_or_report(args, name)
    if idx is None:
        return 2
    try:
        rep = idx.check_answer(text, args.on, documents=not args.articles_only)
    except DateError as e:
        print(str(e), file=sys.stderr)
        return 2
    if args.json:
        print(dump({"report": rep, "ok": rep.ok, "repair_prompt": idx.repair_prompt(rep)}))
        return 0 if rep.ok else 1
    if not rep.citations:
        print(f"no citation found (on {rep.on})")
    for c in rep.citations:
        art = f"Điều {c.article} " if c.article else ""
        print(f"{c.flag:<18} {art}{c.text}" + (f"\n{'':<19}{c.suggestion}" if c.suggestion else ""))
    prompt = idx.repair_prompt(rep)
    if prompt:
        print("\n" + prompt)
    return 0 if rep.ok else 1
