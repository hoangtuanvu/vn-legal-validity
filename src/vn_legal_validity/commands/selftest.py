"""vn-legal-validity selftest: checksums, and answers the pack must give (the Labour Code replacement of 2021)."""

from __future__ import annotations

import argparse
import sys
import time

from vn_legal_validity.commands._index import add_pack_arguments
from vn_legal_validity.pack import PackError


def add_arguments(parser: argparse.ArgumentParser, name: str) -> None:
    add_pack_arguments(parser)


def run(args: argparse.Namespace, name: str) -> int:
    from vn_legal_validity.index import ValidityIndex

    try:
        idx = ValidityIndex.load(args.pack, profile=args.profile, verify=True)
    except PackError as e:
        print(f"FAIL pack: {e}")
        return 1
    print(f"PASS pack {idx.name} ({idx.profile}): checksums match the manifest")
    results = []

    def check(label: str, fn) -> None:
        try:
            ok, detail = fn()
        except Exception as e:  # a selftest reports, it does not crash
            ok, detail = False, f"{type(e).__name__}: {e}"
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'} {label}" + (f": {detail}" if detail else ""))

    def old_code():
        r = idx.resolve("Bộ luật Lao động 10/2012/QH13")
        v = idx.state(r.doc_id, "2026-12-09")
        cur = [idx.docs[s].number for s in idx.current_successors(r.doc_id, "2026-12-09")]
        return (v.state == "ended" and v.end == "2021-01-01" and "45/2019/QH14" in cur), f"{v.state}, end {v.end}, now {cur}"

    def new_code():
        r = idx.resolve("45/2019/QH14")
        a, b = idx.state(r.doc_id, "2026-12-09").state, idx.state(r.doc_id, "2019-01-01").state
        return (a == "in_force" and b == "not_issued"), f"2026-12-09 {a}, 2019-01-01 {b}"

    def answer():
        rep = idx.check_answer("Theo Điều 35 Bộ luật Lao động 10/2012/QH13, người lao động được nghỉ.", "2026-12-09")
        c = rep.citations[0] if rep.citations else None
        return (c is not None and c.flag == "ended" and "45/2019/QH14" in (c.suggestion or "")), \
            (c.flag if c else "no citation found")

    def speed():
        refs = [d.number for d in list(idx.docs.values())[:10] if d.number] or ["45/2019/QH14"]
        t = time.perf_counter()
        for _ in range(20):
            idx.annotate(refs, "2026-12-09")
        ms = (time.perf_counter() - t) / 20 * 1000
        return ms < 50, f"annotate {len(refs)} hits in {ms:.2f} ms"

    check("Bộ luật Lao động 10/2012/QH13 ended 2021-01-01, replaced by 45/2019/QH14", old_code)
    check("45/2019/QH14 in force on 2026-12-09, not issued on 2019-01-01", new_code)
    check("check_answer flags the old code and names the new one", answer)
    check("annotate is fast", speed)
    ok = all(results)
    print("selftest: " + ("all checks passed" if ok else f"{results.count(False)} check(s) failed"), file=sys.stderr)
    return 0 if ok else 1
