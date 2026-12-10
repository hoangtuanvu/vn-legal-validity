"""Memory and load time of ValidityIndex.load in this process.

    VN_LEGAL_VALIDITY_PACK=<pack> uv run python bench/memory.py [--settle 20]

Linux reads VmRSS/VmHWM from /proc; elsewhere RSS comes from `ps` and the peak from getrusage. ``--settle``
waits that many seconds and measures again: allocators return freed pages late, and the settled number is what
a long-running service holds. Measured 2026-12-09 (fused pack, 169,632 documents, python:3.12-slim, polars 2.2):

- normal machine load: load 1.3 s, peak ~570 MiB, settled ~360 MiB (before the compact layout: 2.05 s, 1,050 MiB,
  731 MiB);
- the same code on a busy machine (load average ~8): peak up to ~810 MiB, settled ~585 MiB: polars decodes on one
  thread per CPU and each thread's allocator arena keeps what it freed for a while;
- ``POLARS_MAX_THREADS=1`` (a deployment knob for memory-tight pods): load 2.7 s, peak 533 MiB, settled 298 MiB.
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
    args = ap.parse_args()
    t0 = time.perf_counter()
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
