"""vn-legal-validity check [FILE]: flag the citations of an answer.

Exit 1 when a citation is stale (the document ended, was not yet issued or is suspended, or the cited article was
repealed) or names an article the document lacks; cautions (an article amended, or one the pack cannot verify article
by article) print with their suggestion and exit 0.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from vn_legal_validity.citations import unit_name
from vn_legal_validity.commands._index import add_pack_arguments, dump, load_or_report
from vn_legal_validity.dates import DateError


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    parser.add_argument("file", nargs="?", default="-", help="the answer, a text file (default: stdin)")
    parser.add_argument("--on", help="the question's date, YYYY-MM-DD, D/M/YYYY or DD-MM-YYYY (default: today)")
    parser.add_argument("--articles-only", action="store_true",
                        help="check only provisions cited as 'Điều N <law>' (the reference evaluation's benchmark rule); default: every law the text names")
    parser.add_argument("--json", action="store_true")
    add_pack_arguments(parser)


def run(args: argparse.Namespace, name: str) -> int:
    try:
        text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        reason = ("no such file" if isinstance(e, FileNotFoundError) else "not UTF-8 text"
                  if isinstance(e, UnicodeDecodeError) else (e.strerror or type(e).__name__))
        print(f"{name}: cannot read {args.file!r}: {reason} (the answer goes in a UTF-8 text file, or on stdin: "
              f"echo \"<answer>\" | vn-legal-validity check)", file=sys.stderr)
        return 2
    idx = load_or_report(args, name)
    if idx is None:
        return 2
    try:
        rep = idx.check_answer(text, args.on, documents=not args.articles_only)
    except DateError as e:
        print(str(e), file=sys.stderr)
        return 2
    if args.json:
        print(dump({"report": rep, "ok": rep.ok, "cautions": len(rep.cautions), "repair_prompt": idx.repair_prompt(rep)}))
        return 0 if rep.ok else 1
    if not rep.citations:
        print(f"no citation found (on {rep.on})")
    fused = getattr(idx, "fused", True)       # profile vileon prints the article alone, as v0.3 did
    for c in rep.citations:
        art = (f"{unit_name(c.article, c.clause, c.point) if fused else f'Điều {c.article}'} " if c.article else "")
        print(f"{c.flag:<18} {art}{c.text}" + (f"\n{'':<19}{c.suggestion}" if c.suggestion else ""))
    if rep.cautions:
        print(f"\n{len(rep.cautions)} caution(s): the cited provision changed, or the pack cannot tell article by "
              "article; check before citing (not stale)")
    prompt = idx.repair_prompt(rep)
    if prompt:
        print("\n" + prompt)
    return 0 if rep.ok else 1
