"""Memory and load time of ValidityIndex.load in this process.

    VN_LEGAL_VALIDITY_PACK=<pack> uv run python bench/memory.py [--settle 20] [--polars-defaults]

Linux reads VmRSS/VmHWM from /proc; elsewhere RSS comes from `ps` and the peak from getrusage. ``--settle``
waits that many seconds and measures again. The process gives polars' freed memory back at once, as the service does
(vn_legal_validity/_allocator.py); ``--polars-defaults`` keeps polars' own allocator options, as a library user's process
does unless it sets ``_RJEM_MALLOC_CONF``. Measured 2026-12-11 in Linux containers with 18 CPUs (python:3.12-slim,
polars 2.2; docs/requirements.md has the containers' limits):

- Layer 1 pack (169,632 documents): settled ~316 MiB, peak ~400 MiB; with polars' defaults ~340 MiB and ~560-575 MiB;
- the same documents with 82,595 article events: settled ~331 MiB, peak ~400 MiB; with polars' defaults ~390 MiB
  and ~600-610 MiB (the defaults keep what polars' ~60 threads freed while loading; fewer CPUs keep less).
"""

from __future__ import annotations

import argparse
import gc
import os
import resource
import subprocess
import sys
import time


def _mem() -> tuple[float, float]:
    """(RSS, peak RSS) in MiB."""
    if os.path.exists("/proc/self/status"):
        with open("/proc/self/status") as f:
            fields = dict(line.split(":", 1) for line in f if ":" in line)
        return int(fields["VmRSS"].split()[0]) / 1024, int(fields["VmHWM"].split()[0]) / 1024
    rss = int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(os.getpid())]).strip()) / 1024
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (2**20 if sys.platform == "darwin" else 2**10)
    return rss, peak


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pack", default=None)
    ap.add_argument("--profile", default=None)
    ap.add_argument("--settle", type=float, default=0.0, help="seconds to wait before measuring again")
    ap.add_argument("--polars-defaults", action="store_true", help="keep polars' own allocator options")
    args = ap.parse_args()
    t0 = time.perf_counter()
    if not args.polars_defaults:
        from vn_legal_validity import _allocator  # noqa: F401  (before polars: as the service does)
    from vn_legal_validity.index import ValidityIndex

    idx = ValidityIndex.load(args.pack, profile=args.profile)
    gc.collect()
    rss, peak = _mem()
    print(f"load {time.perf_counter() - t0:.2f} s | RSS {rss:.0f} MiB | peak {peak:.0f} MiB | "
          f"{len(idx.docs):,} documents ({idx.profile})")
    if args.settle > 0:
        time.sleep(args.settle)
        gc.collect()
        print(f"after {args.settle:.0f} s: RSS {_mem()[0]:.0f} MiB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
