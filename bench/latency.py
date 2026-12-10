"""Latency of the core on a real pack (docs/design.md §8 targets; M-series laptop).

    uv run python bench/latency.py [--pack P] [--profile vileon+vbpl] [--json]

Targets: load < 3 s; state < 50 µs; annotate of 10 hits < 5 ms p99; check_answer on 2,000 characters < 10 ms p99.
The answers are built from templates and document numbers in the pack (no real answer text). Exit 1 when a target
is missed.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time

from vn_legal_validity.index import ValidityIndex

TARGETS = {"load_s": 3.0, "state_us_p99": 50.0, "annotate10_ms_p99": 5.0, "check2000_ms_p99": 10.0}


def _p(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pack")
    ap.add_argument("--profile")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    loads = []
    for _ in range(3):
        t = time.perf_counter()
        idx = ValidityIndex.load(args.pack, profile=args.profile)
        loads.append(time.perf_counter() - t)
    rng = random.Random(0)
    docs = [d for d in idx.docs.values() if d.number]
    on = "2026-12-09"
    sample = rng.sample(docs, min(20000, len(docs)))
    st = []
    for d in sample:
        t = time.perf_counter()
        idx.state(d.doc_id, on)
        st.append((time.perf_counter() - t) * 1e6)
    ann = []
    for _ in range(1000):
        hits = [{"number": d.number} for d in rng.sample(docs, 10)]
        t = time.perf_counter()
        idx.annotate(hits, on, policy="demote")
        ann.append((time.perf_counter() - t) * 1e3)
    chk, sizes = [], []
    for _ in range(300):
        parts = []
        while sum(map(len, parts)) < 2000:
            d = rng.choice(docs)
            parts.append(f"Theo Điều {rng.randint(1, 60)} {d.doc_type} {d.number}, quy định áp dụng như sau. ")
        text = "".join(parts)
        sizes.append(len(text))
        t = time.perf_counter()
        idx.check_answer(text, on)
        chk.append((time.perf_counter() - t) * 1e3)
    res = {"pack": idx.name, "profile": idx.profile, "documents": len(idx.docs),
           "load_s": round(statistics.median(loads), 3),
           "state_us_p50": round(_p(st, 0.5), 1), "state_us_p99": round(_p(st, 0.99), 1),
           "annotate10_ms_p50": round(_p(ann, 0.5), 3), "annotate10_ms_p99": round(_p(ann, 0.99), 3),
           "check2000_ms_p50": round(_p(chk, 0.5), 3), "check2000_ms_p99": round(_p(chk, 0.99), 3),
           "check_chars": int(statistics.mean(sizes))}
    missed = [k for k, lim in TARGETS.items() if res[k] > lim]
    if args.json:
        print(json.dumps({**res, "targets": TARGETS, "missed": missed}, indent=1))
    else:
        for k, v in res.items():
            print(f"{k:<20} {v}" + (f"   (target < {TARGETS[k]})" if k in TARGETS else ""))
        print("all targets met" if not missed else f"missed: {', '.join(missed)}")
    return 1 if missed else 0


if __name__ == "__main__":
    sys.exit(main())
