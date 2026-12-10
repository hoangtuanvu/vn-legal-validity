"""vn-legal-validity state | resolve <reference>."""

from __future__ import annotations

import argparse
import sys

from vn_legal_validity.commands._index import add_pack_arguments, dump, load_or_report
from vn_legal_validity.dates import DateError


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    parser.add_argument("reference", help="a number (45/2019/QH14), 'type number', a law's name [+ year], or a doc_id")
    parser.add_argument("--on", help="date, YYYY-MM-DD or D/M/YYYY (default: today)")
    parser.add_argument("--issuer", help="issuing body, for a number several bodies use (local documents)")
    parser.add_argument("--json", action="store_true")
    add_pack_arguments(parser)


def run(args: argparse.Namespace, name: str) -> int:
    idx = load_or_report(args, name)
    if idx is None:
        return 1
    try:
        r = idx.resolve(args.reference, on=args.on, issuer=args.issuer)
        v = idx.state(r.doc_id, args.on) if (r.doc_id and name == "state") else None
    except DateError as e:
        print(str(e), file=sys.stderr)
        return 2
    if args.json:
        print(dump({"resolution": r, "validity": v} if name == "state" else r))
        return 0 if r.doc_id else 1
    if not r.doc_id:
        more = f": {', '.join(idx.docs[c].label for c in r.candidates)}" if r.candidates else ""
        print(f"not resolved ({r.method}){more}")
        return 1
    if name == "resolve":
        print(f"{r.doc_id}\t{idx.docs[r.doc_id].label}\t({r.method})")
        return 0
    assert v is not None      # name == "state" and the reference resolved
    print(v.label)
    print(v.text)
    for s in v.successors:
        print(f"  {'  ' * (s.hops - 1)}→ {s.kind}: {s.label}" + (f" (từ {s.effective_date})" if s.effective_date else ""))
    if v.stale_data:
        print(f"  note: data as of {v.data_as_of}; the date asked is more than 30 days later")
    return 0
