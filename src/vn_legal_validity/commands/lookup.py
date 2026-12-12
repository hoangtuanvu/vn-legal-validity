"""vn-legal-validity state | resolve <reference>.

In the fused profiles a reference may name a provision first ("Điều 6 Nghị định 100/2019/NĐ-CP", "khoản 2 Điều 5 Luật
..."): the document part is resolved, and ``state`` adds the provision's own line (``--json``: an "article" object).
Profile ``vileon`` resolves the reference whole, as v0.3 did.
"""

from __future__ import annotations

import argparse
import sys

from vn_legal_validity.citations import split_provision
from vn_legal_validity.commands._index import add_pack_arguments, dump, load_or_report
from vn_legal_validity.dates import DateError


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    parser.add_argument("reference", help="a number (45/2019/QH14), 'type number', a law's name [+ year], or a doc_id; "
                                          "'Điều N <reference>' also checks that article")
    parser.add_argument("--on", help="date, YYYY-MM-DD, D/M/YYYY or DD-MM-YYYY (default: today)")
    parser.add_argument("--issuer", help="issuing body, for a number several bodies use (local documents)")
    parser.add_argument("--json", action="store_true")
    add_pack_arguments(parser)


def run(args: argparse.Namespace, name: str) -> int:
    idx = load_or_report(args, name)
    if idx is None:
        return 2                # no pack: an error, as in every other command (1 means "not resolved")
    # profile vileon resolves the reference whole and has no article level, as v0.3 (the reference evaluation's rules: RC-3)
    document, article, clause, point = split_provision(args.reference) if idx.fused else (args.reference, None, None,
                                                                                         None)
    articles = article is not None and idx.fused
    try:
        r = idx.resolve(document, on=args.on, issuer=args.issuer)
        v = idx.state(r.doc_id, args.on) if (r.doc_id and name == "state") else None
        av = idx.article_state(r.doc_id, article, clause=clause, point=point, on=args.on) \
            if (v is not None and articles) else None
    except DateError as e:
        print(str(e), file=sys.stderr)
        return 2
    if args.json:
        out = {"resolution": r, "validity": v} if name == "state" else r
        if name == "state" and articles:
            out = {**out, "article": av}
        print(dump(out))
        return 0 if r.doc_id else 1
    if not r.doc_id:
        more = f": {', '.join(idx.docs[c].label for c in r.candidates)}" if r.candidates else ""
        print(f"not resolved ({r.method}){more}")
        return 1
    act = r.method.endswith("_act_group") and len(r.candidates) > 1     # one act stored as several documents
    if name == "resolve":
        print(f"{r.doc_id}\t{idx.docs[r.doc_id].label}\t({r.method})" + (f"\t{', '.join(r.candidates)}" if act else ""))
        return 0
    assert v is not None      # name == "state" and the reference resolved
    print(v.label)
    if act:
        print(f"  one act stored as {len(r.candidates)} documents: {', '.join(r.candidates)}")
    print(v.text)
    for s in v.successors:
        print(f"  {'  ' * (s.hops - 1)}→ {s.kind}: {s.label}" + (f" (từ {s.effective_date})" if s.effective_date else ""))
    if av is not None:
        print(f"article {av.state}: {av.text}")
        if av.state == "unverified" and av.unparsed:
            print(f"  not known article by article: {', '.join(av.unparsed)}")
    if v.stale_data:
        print(f"  note: data as of {v.data_as_of}; the date asked is more than 30 days later")
    return 0
