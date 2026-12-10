#!/usr/bin/env python3
"""Load test for the REST service (standard library only): requests per second and latency percentiles for
/v1/state and /v1/check at the given concurrency levels, against a service that serves a real pack:

    python bench/loadtest.py --url http://127.0.0.1:8080 [--token TOKEN] --seconds 10 --concurrency 1 8

The client runs in the same Python process (one keep-alive connection per thread), so on one machine the numbers
are a floor for the service, not a ceiling.
"""

from __future__ import annotations

import argparse
import http.client
import json
import statistics
import threading
import time
import urllib.parse

ON = "2026-12-09"
# Synthetic text with several public law numbers (no real Q&A text): one stale code, one current code, a decree, a
# law named by title and year; about 1,800 characters in all.
ANSWER = ("Theo Điều 35 Bộ luật Lao động 10/2012/QH13 và Điều 36 Bộ luật Lao động 45/2019/QH14, người lao động có quyền "
          "đơn phương chấm dứt hợp đồng. Nghị định 145/2020/NĐ-CP hướng dẫn chi tiết; Luật Đất đai 2013 không áp dụng. ") * 8


def _requests(url: str, token: str | None) -> dict[str, tuple[str, str, bytes | None]]:
    q = urllib.parse.urlencode({"ref": "Bộ luật Lao động 10/2012/QH13", "on": ON})
    return {"state": ("GET", f"/v1/state?{q}", None),
            "check": ("POST", "/v1/check", json.dumps({"answer": ANSWER, "on": ON}).encode("utf-8"))}


def run(url: str, token: str | None, name: str, concurrency: int, seconds: float) -> dict[str, float]:
    parsed = urllib.parse.urlparse(url)
    method, path, body = _requests(url, token)[name]
    headers = {"Content-Type": "application/json", "Connection": "keep-alive"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    latencies: list[float] = []
    errors = 0
    lock = threading.Lock()
    deadline = time.perf_counter() + seconds

    def worker() -> None:
        nonlocal errors
        conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=10)
        mine: list[float] = []
        bad = 0
        while time.perf_counter() < deadline:
            t0 = time.perf_counter()
            try:
                conn.request(method, path, body=body, headers=headers)
                resp = conn.getresponse()
                resp.read()
                if resp.status != 200:
                    bad += 1
            except (OSError, http.client.HTTPException):
                bad += 1
                conn.close()
                conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=10)
                continue
            mine.append(time.perf_counter() - t0)
        conn.close()
        with lock:
            latencies.extend(mine)
            errors += bad

    threads = [threading.Thread(target=worker) for _ in range(concurrency)]
    started = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - started
    latencies.sort()

    def pct(p: float) -> float:
        return 1000 * latencies[min(len(latencies) - 1, int(p * len(latencies)))] if latencies else float("nan")

    return {"endpoint": name, "concurrency": concurrency, "requests": len(latencies), "errors": errors,
            "rps": round(len(latencies) / elapsed, 1), "p50_ms": round(pct(0.50), 2), "p95_ms": round(pct(0.95), 2),
            "p99_ms": round(pct(0.99), 2),
            "mean_ms": round(1000 * statistics.fmean(latencies), 2) if latencies else float("nan")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://127.0.0.1:8080")
    ap.add_argument("--token", default=None, help="a bearer token, when the service requires one")
    ap.add_argument("--seconds", type=float, default=10.0, help="per endpoint and concurrency level")
    ap.add_argument("--concurrency", type=int, nargs="+", default=[1, 8])
    ap.add_argument("--endpoints", nargs="+", default=["state", "check"], choices=["state", "check"])
    args = ap.parse_args()
    rows = [run(args.url, args.token, e, c, args.seconds) for e in args.endpoints for c in args.concurrency]
    cols = ["endpoint", "concurrency", "requests", "errors", "rps", "p50_ms", "p95_ms", "p99_ms", "mean_ms"]
    print(" | ".join(cols))
    for r in rows:
        print(" | ".join(str(r[c]) for c in cols))
    return 1 if any(r["errors"] for r in rows) else 0


if __name__ == "__main__":
    raise SystemExit(main())
