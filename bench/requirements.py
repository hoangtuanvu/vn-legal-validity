#!/usr/bin/env python3
"""Minimum requirements, measured (docs/requirements.md). Standard library only.

    # the REST service in its image, under Docker memory and CPU limits (no swap):
    python bench/requirements.py service --image vn-legal-validity:bench --pack <pack dir> \\
        --memory 256 384 512 768 1024 --cpus 1 --threads default 1 --out out/req-service.json
    # the smallest limit (32 MiB steps) that loads and serves, and with --reload survives a hot reload, each
    # confirmed twice more; --cpus 0: no CPU limit (the container sees every CPU of the host):
    python bench/requirements.py floor --image vn-legal-validity:bench --pack <pack dir> --from 352 --cpus 0 \\
        --reload --out out/req-floor.json
    # the library and the CLI in a fresh venv per interpreter, installed from a wheel:
    python bench/requirements.py library --python 3.11 3.13 --wheel dist/<wheel> --pack <pack dir> \\
        --out out/req-library.json

``service`` starts one container per configuration, waits for /readyz, lets the process settle, reads its resident
memory from /metrics and the container's peak from its cgroup, runs bench/loadtest.py's load (/v1/state and
/v1/check at concurrency 1 and 4), then records whether the kernel killed it (OOM) and its exit code. Every
container it starts is removed. ``floor`` repeats ``service`` up a ladder of limits until one passes ``--confirm``
more times: the floors in docs/requirements.md and footprint.py. ``--env KEY=VALUE`` passes a variable to the
containers (e.g. ``_RJEM_MALLOC_CONF``, which the service sets itself when unset: vn_legal_validity/_allocator.py).
``library`` creates a venv per interpreter (``uv python find``), pip-installs the
wheel (core, then with every extra), and measures sizes, install time, pack load time and RSS (bench/memory.py),
and the CLI's cold start.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
RSS_METRIC = re.compile(r"^vn_legal_validity_process_resident_memory_bytes\s+([0-9.e+]+)", re.M)
RELOADS = re.compile(r'^vn_legal_validity_pack_reloads_total\{result="(ok|error)"\}\s+([0-9.]+)', re.M)


def _loadtest() -> Any:
    spec = importlib.util.spec_from_file_location("loadtest", HERE / "loadtest.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sh(*cmd: str, check: bool = False, timeout: float = 600) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(cmd), capture_output=True, text=True, check=check, timeout=timeout)


def _get(url: str, timeout: float = 2.0) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, OSError):
        return 0, ""


def _state(name: str) -> dict[str, Any]:
    out = _sh("docker", "inspect", "-f", "{{.State.Running}} {{.State.OOMKilled}} {{.State.ExitCode}}", name).stdout.split()
    if len(out) != 3:
        return {"running": False, "oom_killed": None, "exit_code": None}
    return {"running": out[0] == "true", "oom_killed": out[1] == "true", "exit_code": int(out[2])}


def _mib_from_docker(text: str) -> float | None:
    m = re.match(r"\s*([0-9.]+)\s*([KMG]i?B)", text)
    if not m:
        return None
    scale = {"KiB": 1 / 1024, "KB": 1 / 1024, "MiB": 1, "MB": 1, "GiB": 1024, "GB": 1024}[m.group(2)]
    return round(float(m.group(1)) * scale, 1)


def _container_peak_mib(name: str) -> float | None:
    out = _sh("docker", "exec", name, "cat", "/sys/fs/cgroup/memory.peak").stdout.strip()
    return round(int(out) / 2**20, 1) if out.isdigit() else None


def environment(image: str) -> dict[str, Any]:
    probe = _sh("docker", "run", "--rm", "--entrypoint", "python", image, "-c",
                "import os,platform;m=open('/proc/meminfo').read().split('\\n')[0].split()[1];"
                "print(os.cpu_count(), int(m)//1024, platform.machine(), platform.python_version())")
    parts = probe.stdout.split()
    size = _sh("docker", "image", "ls", image, "--format", "{{.Size}}").stdout.strip()
    return {"docker_vm_cpus": int(parts[0]) if parts else None, "docker_vm_memory_mib": int(parts[1]) if parts else None,
            "arch": parts[2] if len(parts) > 2 else None, "image_python": parts[3] if len(parts) > 3 else None,
            "image": image, "image_size": size}


def _reloads(metrics: str) -> dict[str, float]:
    return {k: float(v) for k, v in RELOADS.findall(metrics)}


def measure_service(image: str, pack: Path, memory: int, cpus: float, threads: str | None, port: int,
                    settle: float, seconds: float, ready_timeout: float, reload: bool = False,
                    env: list[str] | None = None) -> dict[str, Any]:
    name = f"vv-req-{os.getpid()}-{port}"
    cmd = ["docker", "run", "-d", "--name", name, "--memory", f"{memory}m", "--memory-swap", f"{memory}m",
           "--user", "123456:0", "-p", f"127.0.0.1:{port}:8080", "-v", f"{pack}:/packs/current:ro"]
    if cpus:                                        # 0: no CPU limit, the container sees every CPU of the host
        cmd += ["--cpus", str(cpus)]
    if threads:
        cmd += ["-e", f"POLARS_MAX_THREADS={threads}"]
    for e in env or ():
        cmd += ["-e", e]
    if reload:                                      # the floor of the reload itself, not the guard's refusal
        cmd += ["-e", "VN_LEGAL_VALIDITY_RELOAD_GUARD=0"]
    row: dict[str, Any] = {"memory_mib": memory, "cpus": cpus, "polars_threads": threads or "default"}
    started = _sh(*cmd, image)
    if started.returncode != 0:
        row["error"] = started.stderr.strip()[-300:]
        return row
    url = f"http://127.0.0.1:{port}"
    try:
        t0 = time.perf_counter()
        ready = False
        while time.perf_counter() - t0 < ready_timeout:
            status, _ = _get(url + "/readyz", timeout=1.0)
            if status == 200:
                ready = True
                break
            if not _state(name)["running"]:
                break
            time.sleep(0.25)
        row["ready"] = ready
        row["ready_s"] = round(time.perf_counter() - t0, 1) if ready else None
        if ready:
            time.sleep(settle)
            _, metrics = _get(url + "/metrics")
            m = RSS_METRIC.search(metrics)
            row["rss_settled_mib"] = round(float(m.group(1)) / 2**20, 1) if m else None
            row["container_mem_mib"] = _mib_from_docker(
                _sh("docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", name).stdout)
            lt = _loadtest()
            row["load"] = [lt.run(url, None, endpoint, conc, seconds)
                           for endpoint in ("state", "check") for conc in (1, 4)]
            _, metrics = _get(url + "/metrics")
            m = RSS_METRIC.search(metrics)
            row["rss_after_load_mib"] = round(float(m.group(1)) / 2**20, 1) if m else None
            row["container_peak_mib"] = _container_peak_mib(name)
            if reload:                                  # SIGHUP: load the pack again beside the old one, swap
                before = _reloads(metrics).get("ok", 0.0)
                _sh("docker", "kill", "-s", "HUP", name)
                t1, done = time.perf_counter(), False
                while time.perf_counter() - t1 < ready_timeout and _state(name)["running"]:
                    _, metrics = _get(url + "/metrics")
                    counts = _reloads(metrics)
                    if counts.get("ok", 0.0) > before or counts.get("error", 0.0) > 0:
                        done = counts.get("ok", 0.0) > before
                        break
                    time.sleep(0.25)
                row["reload_ok"] = done
                row["reload_s"] = round(time.perf_counter() - t1, 1) if done else None
                if done:
                    time.sleep(settle)
                    _, metrics = _get(url + "/metrics")
                    m = RSS_METRIC.search(metrics)
                    row["rss_after_reload_mib"] = round(float(m.group(1)) / 2**20, 1) if m else None
                    row["container_peak_after_reload_mib"] = _container_peak_mib(name)
        row.update(_state(name))
        if not row.get("running"):
            row["log_tail"] = _sh("docker", "logs", "--tail", "5", name).stderr.strip()[-600:]
    finally:
        _sh("docker", "rm", "-f", name)
    return row


def service(args: argparse.Namespace) -> dict[str, Any]:
    env = environment(args.image)
    rows = []
    port = args.port_base
    for cpus in args.cpus:
        for threads in args.threads:
            for memory in args.memory:
                row = measure_service(args.image, Path(args.pack).resolve(), memory, cpus,
                                      None if threads == "default" else threads, port, args.settle, args.seconds,
                                      args.ready_timeout, reload=args.reload, env=args.env)
                port += 1
                rows.append(row)
                print(_service_line(row), flush=True)
    return {"mode": "service", "measured_at": time.strftime("%Y-%m-%d"), "environment": env,
            "pack": str(args.pack), "rows": rows}


def _service_line(r: dict[str, Any]) -> str:
    load = {(x["endpoint"], x["concurrency"]): x for x in r.get("load", [])}

    def lt(e: str, c: int) -> str:
        x = load.get((e, c))
        return f"{x['rps']:.0f}/s p99 {x['p99_ms']:.1f}ms" if x and x["requests"] else "-"

    return (f"mem {r['memory_mib']:>5}m cpus {r['cpus']:<4} threads {r['polars_threads']:<7} "
            f"ready {str(r.get('ready')):<5} {r.get('ready_s') or '-':>5}s oom {str(r.get('oom_killed')):<5} "
            f"rss {r.get('rss_settled_mib') or '-'}→{r.get('rss_after_load_mib') or '-'} MiB peak "
            f"{r.get('container_peak_mib') or '-'} | state c1 {lt('state', 1)} c4 {lt('state', 4)} | "
            f"check c1 {lt('check', 1)} c4 {lt('check', 4)}"
            + (f" | reload ok {r.get('reload_ok')} {r.get('reload_s') or '-'}s rss {r.get('rss_after_reload_mib') or '-'}"
               f" peak {r.get('container_peak_after_reload_mib') or '-'}" if "reload_ok" in r else ""))


def _passed(row: dict[str, Any], reload: bool) -> bool:
    load = row.get("load") or []
    return (bool(row.get("ready")) and not row.get("oom_killed") and bool(row.get("running"))
            and all(x.get("requests") and not x.get("errors") for x in load) and (not reload or bool(row.get("reload_ok"))))


def floor(args: argparse.Namespace) -> dict[str, Any]:
    """The smallest limit (``--step`` MiB steps from ``--from``) at which the service passes ``1 + --confirm`` times in
    a row; a limit that fails once is passed over. Start below the floor: a first limit that passes proves nothing."""
    env, rows = environment(args.image), []
    port, limit, found, highest_fail = args.port_base, args.start, None, None
    while limit <= args.to and found is None:
        for i in range(1 + args.confirm):
            row = measure_service(args.image, Path(args.pack).resolve(), limit, args.cpus, None, port, args.settle,
                                  args.seconds, args.ready_timeout, reload=args.reload, env=args.env)
            port += 1
            row["passed"] = _passed(row, args.reload)
            rows.append(row)
            print(_service_line(row) + f" | {'PASS' if row['passed'] else 'fail'} #{i}", flush=True)
            if not row["passed"]:
                highest_fail = limit
                break
        else:
            found = limit
        limit += args.step
    return {"mode": "floor", "measured_at": time.strftime("%Y-%m-%d"), "environment": env, "pack": str(args.pack),
            "cpus": args.cpus, "env": args.env, "reload": args.reload, "floor_mib": found,
            "highest_fail_mib": highest_fail, "rows": rows}


# ----------------------------------------------------------------------------------------------- library mode
def _dir_mib(path: Path) -> float:
    return round(sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 2**20, 1)


def _site_packages(venv: Path) -> Path:
    found = sorted(venv.glob("lib/python3*/site-packages")) or sorted(venv.glob("Lib/site-packages"))
    return found[0]


def _bin(venv: Path, name: str) -> Path:
    unix = venv / "bin" / name
    return unix if unix.exists() else venv / "Scripts" / (name + ".exe")


def library_one(version: str, wheel: Path, pack: Path, work: Path) -> dict[str, Any]:
    found = _sh("uv", "python", "find", version)
    if found.returncode != 0:
        return {"python": version, "error": "no interpreter: " + found.stderr.strip()[-200:]}
    venv = work / f"venv-{version}"
    _sh(found.stdout.strip(), "-m", "venv", str(venv), check=True)
    py = _bin(venv, "python")
    base = _dir_mib(_site_packages(venv))
    row: dict[str, Any] = {"python": version}
    t0 = time.perf_counter()
    core = _sh(str(py), "-m", "pip", "install", "-q", "--disable-pip-version-check", str(wheel))
    row["install_core_s"] = round(time.perf_counter() - t0, 1)
    if core.returncode != 0:
        row["error"] = core.stderr.strip()[-400:]
        return row
    row["installed_core_mib"] = round(_dir_mib(_site_packages(venv)) - base, 1)
    env = {**os.environ, "VN_LEGAL_VALIDITY_PACK": str(pack)}
    mem = _sh(str(py), str(HERE / "memory.py"), "--pack", str(pack), "--settle", "10")
    row["memory_py"] = mem.stdout.strip().splitlines()
    cli = _bin(venv, "vn-legal-validity")
    t0 = time.perf_counter()
    _sh(str(cli), "--help")
    row["cli_help_s"] = round(time.perf_counter() - t0, 2)
    t0 = time.perf_counter()
    st = subprocess.run([str(cli), "state", "10/2012/QH13", "--on", "2026-12-09"], capture_output=True, text=True,
                        env=env, timeout=600)
    row["cli_state_cold_s"] = round(time.perf_counter() - t0, 2)
    row["cli_state_ok"] = st.returncode == 0 and "45/2019/QH14" in st.stdout
    t0 = time.perf_counter()
    extras = _sh(str(py), "-m", "pip", "install", "-q", "--disable-pip-version-check",
                 f"vn-legal-validity[mcp,server,milvus,langchain] @ {wheel.resolve().as_uri()}")
    row["install_all_extras_s"] = round(time.perf_counter() - t0, 1)
    row["installed_all_extras_mib"] = (round(_dir_mib(_site_packages(venv)) - base, 1)
                                       if extras.returncode == 0 else None)
    if extras.returncode != 0:
        row["extras_error"] = extras.stderr.strip()[-400:]
    return row


def library(args: argparse.Namespace) -> dict[str, Any]:
    wheel = Path(args.wheel).resolve()
    rows = []
    with tempfile.TemporaryDirectory(prefix="vv-req-") as tmp:
        for version in args.python:
            row = library_one(version, wheel, Path(args.pack).resolve(), Path(tmp))
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
    return {"mode": "library", "measured_at": time.strftime("%Y-%m-%d"), "wheel": wheel.name,
            "wheel_kib": round(wheel.stat().st_size / 1024, 1), "host": {"platform": sys.platform,
                                                                         "cpus": os.cpu_count()},
            "rows": rows}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="mode", required=True)
    s = sub.add_parser("service")
    s.add_argument("--image", required=True)
    s.add_argument("--pack", required=True)
    s.add_argument("--memory", type=int, nargs="+", default=[256, 384, 512, 768, 1024], help="MiB limits")
    s.add_argument("--cpus", type=float, nargs="+", default=[1.0], help="0: no CPU limit")
    s.add_argument("--threads", nargs="+", default=["default", "1"], help="POLARS_MAX_THREADS values")
    s.add_argument("--settle", type=float, default=15.0)
    s.add_argument("--seconds", type=float, default=4.0, help="per endpoint and concurrency")
    s.add_argument("--ready-timeout", type=float, default=120.0)
    s.add_argument("--port-base", type=int, default=18200)
    s.add_argument("--reload", action="store_true", help="after the load, SIGHUP a hot reload and measure it")
    s.add_argument("--env", action="append", default=[], metavar="KEY=VALUE", help="a variable for the containers")
    s.add_argument("--out", default=None)
    f = sub.add_parser("floor")
    f.add_argument("--image", required=True)
    f.add_argument("--pack", required=True)
    f.add_argument("--from", dest="start", type=int, default=352, help="the first limit (MiB): below the floor")
    f.add_argument("--to", type=int, default=1536)
    f.add_argument("--step", type=int, default=32)
    f.add_argument("--confirm", type=int, default=2, help="passes more at the same limit before it counts")
    f.add_argument("--cpus", type=float, default=1.0, help="0: no CPU limit")
    f.add_argument("--reload", action="store_true", help="the limit must also survive a hot reload")
    f.add_argument("--env", action="append", default=[], metavar="KEY=VALUE")
    f.add_argument("--settle", type=float, default=5.0)
    f.add_argument("--seconds", type=float, default=2.0, help="per endpoint and concurrency")
    f.add_argument("--ready-timeout", type=float, default=120.0)
    f.add_argument("--port-base", type=int, default=18300)
    f.add_argument("--out", default=None)
    lib = sub.add_parser("library")
    lib.add_argument("--python", nargs="+", default=["3.11", "3.13"])
    lib.add_argument("--wheel", required=True)
    lib.add_argument("--pack", required=True)
    lib.add_argument("--out", default=None)
    args = ap.parse_args()
    if args.mode in ("service", "floor") and not shutil.which("docker"):
        print(f"bench/requirements.py {args.mode}: needs docker", file=sys.stderr)
        return 2
    result = service(args) if args.mode == "service" else floor(args) if args.mode == "floor" else library(args)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
