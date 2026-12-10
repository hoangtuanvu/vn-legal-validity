# Requirements

Measured on 2026-12-09, not guessed. Reproduce with `bench/requirements.py` (section 7). `vn-legal-validity doctor`
checks a machine against these numbers (Python, platform, memory available against the pack's needs, CPUs, disk).

The numbers below are for the fused pack `vileon-2.0.0+vbpl-8977887`: 169,632 documents, files totalling 18.9 MiB (21.3 MiB allocated
on disk), an 18.7 MiB archive. `doctor` and the service scale the pack-dependent part to the size of another pack (src/vn_legal_validity/footprint.py).

## 1. Minimum and recommended

| Mode | Minimum | Recommended |
|---|---|---|
| **Library / CLI** (also the LangChain / Deep Agents middleware, in the agent's own process) | Python 3.11; ~450 MiB free on Linux (the process settles at ~320 MiB after a ~450 MiB peak while loading; macOS shows ~550-600 MiB because its allocator keeps freed pages); 160 MiB disk for the package and its polars dependency, plus the pack | Python 3.12 or 3.13; 1 GiB free; 1 CPU |
| **REST service** (`serve`, container) | memory limit 448 MiB (the smallest that loads and serves); 0.5 CPU (loads in ~4 s, p99 of tens of ms under concurrency) | memory request 512 MiB, limit 1 GiB (a hot reload needs ≥ 768 MiB); 1 CPU; more replicas for more throughput |
| **MCP service** (`mcp --http`) | as REST: ready in 2.2 s, ~322 MiB settled, 456 MiB peak at a 512 MiB limit | as REST |
| **REST + MCP in one pod** (the Helm chart's MCP sidecar) | each container loads its own pack: twice the above | twice the above |
| **Refresh with an adopter's data** (`pack overlay --activate`: a cron job or the chart's `refresh` CronJob; measured 2026-12-10) | memory limit 1 GiB (~850 MiB peak, ~8 s per run; 768 MiB is killed); ~20 MiB of disk per overlay | request 1 GiB, limit 1.5 GiB |

Change packs in a container with a **rolling update** (new pods) unless the limit is ≥ 768 MiB: a hot reload holds two
packs for a moment. Since 0.2.0 the service refuses a hot reload that would not fit (the reload returns an error and the
current pack keeps serving) instead of being killed for memory; `VN_LEGAL_VALIDITY_RELOAD_GUARD=0` turns that check off.

`POLARS_MAX_THREADS=1` changed nothing measurable here (same 448 MiB floor, same settled memory); it is not needed.

## 2. What was measured

Hardware: an Apple-silicon Mac (macOS 26.7, arm64, 18 CPUs, 48 GiB) running Docker (a Linux arm64 VM with 18 CPUs and
7.9 GiB); the service image from `deploy/Dockerfile` (Python 3.12.16), run as an arbitrary UID with the pack mounted
read-only, memory limits without swap. Load: `bench/loadtest.py` on the same machine (the client shares the CPUs, so the
throughput is a floor), `/v1/state` and `/v1/check` with an 1,800-character answer.

### 2.1 Memory limit (1 CPU)

| Limit | Result | Ready | Settled RSS | Container peak | `/v1/state` c1 / c4 | `/v1/check` c1 / c4 |
|---|---|---|---|---|---|---|
| 256, 320, 384 MiB | killed for memory before ready | – | – | – | – | – |
| 448 MiB | serves (tight: the peak is ~10-20 MiB under the limit) | 2.2 s | 319 MiB | 426-440 MiB | 1,315/s p99 1.8 ms / 2,168/s p99 6.6 ms | 776/s p99 2.3 ms / 1,059/s p99 6.6 ms |
| 512 MiB | serves | 1.9 s | 315 MiB | 449 MiB | 1,450/s p99 1.1 ms / 2,293/s p99 5.8 ms | 801/s p99 2.5 ms / 1,101/s p99 6.2 ms |
| 768 MiB | serves | 1.9 s | 322 MiB | 443 MiB | 1,383/s p99 1.4 ms / 2,246/s p99 6.5 ms | 761/s p99 2.2 ms / 978/s p99 8.2 ms |

The same grid with `POLARS_MAX_THREADS=1`: killed at 384 MiB, serves at 448 MiB, settled 319-320 MiB, peaks 439-472 MiB.

### 2.2 CPUs (512 and 768 MiB)

| CPUs | Ready | `/v1/state` c1 / c4 | `/v1/check` c1 / c4 |
|---|---|---|---|
| 0.5 | 3.6-4.1 s | 1,001-1,282/s (p99 1-5 ms) / 812-961/s (p99 ~57 ms) | 499-539/s (p99 28-31 ms) / 425-487/s (p99 62-77 ms) |
| 1 | 1.9-2.2 s | 1,028-1,450/s (p99 1-2 ms) / 1,924-2,293/s (p99 6-7 ms) | 650-801/s (p99 2-3 ms) / 918-1,101/s (p99 6-9 ms) |
| 2 | 1.6-1.9 s | 1,219-1,405/s / 1,881-2,344/s (p99 3-4 ms) | 648-761/s / 950-1,060/s (p99 6-7 ms) |

One uvicorn process serves the requests: beyond one CPU, more CPUs mostly shorten the tail; add replicas for throughput.
Below one CPU the quota throttles: requests queue and p99 reaches tens of milliseconds.

### 2.3 Hot reload (1 CPU, SIGHUP after the load)

| Limit | Without the guard | With the guard (0.2.0) |
|---|---|---|
| 448, 512, 640 MiB | killed for memory: the whole service goes down | refused, the current pack keeps serving (512 MiB tested) |
| 768 MiB | reloads in 1.6 s; ~493 MiB resident afterwards; container peak 649 MiB | same |
| 1024 MiB | reloads in 1.4-1.7 s; ~493 MiB resident afterwards; container peak 680-709 MiB | same |

### 2.4 Library and CLI (macOS arm64, pip from the wheel, warm download cache)

| Python | Install (core) | Installed (core) | Install (all extras) | Installed (all extras) | `ValidityIndex.load` | RSS after 10 s | CLI `--help` | CLI `state` (cold, loads the pack) |
|---|---|---|---|---|---|---|---|---|
| 3.11 | 2.1 s | 154 MiB | 27.5 s | 386 MiB | 2.4 s | 581 MiB | 0.42 s | 1.10 s |
| 3.13 | 1.4 s | 153 MiB | 16.8 s | 377 MiB | 5.3 s (first run) | 569 MiB | 3.14 s (first run) | 1.11 s |
| 3.14 | 1.3 s | 154 MiB | 17.9 s | 385 MiB | 2.2 s | 548 MiB | 0.12 s | 1.05 s |

On Linux the same load settles at ~320 MiB (section 2.1). Before any pack, the interpreter and the service's libraries take
77 MiB (measured in the image).

### 2.5 Disk and image

| Item | Size |
|---|---|
| Wheel / sdist | 119 KiB / 411 KiB |
| Installed: core (polars) / with every extra | ~154 MiB / ~377-386 MiB |
| Pack: its files (documents 12.3, articles 5.4, events 1.1 MiB, manifest 20 KiB) / allocated on disk | 18.9 MiB / 21.3 MiB |
| Pack archive (`pack publish` / `pack pull`) | 18.7 MiB |
| Free space for `pack pull` (archive + staged + installed) | ~3 × the pack (~80 MiB) |
| Container image: pulled (compressed) / unpacked | ~107 MiB / 498 MB |

## 3. Python and platforms

| | Status |
|---|---|
| Python 3.11, 3.12, 3.13 | supported: the CI matrix runs the test suite on 3.11-3.13; the image runs 3.12 |
| Python 3.14 | works (install, every extra, load, CLI measured above); not in the CI matrix yet |
| Python ≤ 3.10 | not supported (`requires-python >= 3.11`) |
| Linux x86_64 | CI (tests on GitHub Actions runners) |
| Linux arm64 | measured here (the container grid) |
| macOS arm64 | the development machine: test suite, CLI, service |
| macOS x86_64 | not tested (polars ships wheels for it) |
| Windows | not tested. Guarded: no SIGHUP (reload with `POST /admin/reload`), no `resource` module (peak memory reported as unknown), memory read with `GlobalMemoryStatusEx`. For production, run the container (or WSL2) |

## 4. Network

- At run time: none. The service makes no outbound call; it only listens on its port.
- Needs network: `pip install` (PyPI), `pack pull` and `pack publish` (your pack registry over HTTPS), pulling the
  container image.

## 5. Below the minimum: symptom → fix

| Symptom | Cause | Fix |
|---|---|---|
| The container exits with code 137 (`OOMKilled`) before `/readyz` | the memory limit is under ~448 MiB for this pack | raise the limit to ≥ 512 MiB |
| `doctor`: `memory available FAIL` | the machine or the container limit is under the pack's minimum | as above; `doctor --no-load` checks without loading the pack |
| A hot reload returns an error "not enough memory for a hot reload" | the limit leaves no room for a second pack | change packs with a rolling update, or raise the limit to the size the message names (≥ 768 MiB here) |
| `/readyz` takes 3-4 s and p99 reaches tens of milliseconds | less than one CPU | ≥ 1 CPU per replica, or more replicas |
| `pack pull` fails with "No space left on device" | not enough free space in the packs directory | free ~3 × the pack's size |
| `pip install` refuses the package | Python older than 3.11 | Python 3.11-3.13 |
| A memory reading says "unknown on this platform" | Windows, or a platform without `/proc`, cgroup files or `sysconf` | run `doctor` in the container that will serve |

## 6. Kubernetes sizing

Helm (`deploy/helm/vn-legal-validity`): requests 512Mi with a 1536Mi limit per container leaves room for a hot reload; with
rolling updates only, a 768Mi limit is enough. CPU: 0.5 is the floor, 1 per replica keeps p99 in single-digit
milliseconds; scale out with replicas (the service is stateless).

## 7. Reproduce

```bash
docker build -t vn-legal-validity:bench -f deploy/Dockerfile .
python bench/requirements.py service --image vn-legal-validity:bench --pack <pack dir> \
    --memory 256 384 448 512 768 --cpus 1 --threads default 1 --out out/req-service.json
python bench/requirements.py service --image vn-legal-validity:bench --pack <pack dir> \
    --memory 512 640 768 1024 --cpus 1 --threads default --reload --out out/req-reload.json
uv build -o out/dist
python bench/requirements.py library --python 3.11 3.13 --wheel out/dist/<wheel> --pack <pack dir> --out out/req-library.json
```

`service` removes every container it starts; `out/` is not committed.
