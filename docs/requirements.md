# Requirements

Measured, not guessed: the container floors on 2026-12-11 (section 2), re-checked on 2026-12-12 with the 0.4.0 code
and the 2026-12 packs on a host whose transparent-huge-page mode is `always` (section 2.6); the rest on 2026-12-09.
Reproduce with `bench/requirements.py` (section 7). `vn-legal-validity doctor` checks a machine against these numbers
(Python, platform, memory available against the measured floor, CPUs, disk, huge pages).

The numbers are for the fused pack `vileon-2.0.0+vbpl-8977887` (Layer 1: 169,632 documents, 14.6 MiB) and the same
sources built with the article-level files (Layer 2, `pack build --texts`: the 2026-12 build
`vileon-2.0.0+vbpl-8977887+art-705ade5` has 169,634 documents, 15.3 MiB and 94,318 article rows, 90,767 changes and
3,551 evidence rows; earlier builds of 82,595-88,974 rows gave the same floors). `doctor`, the reload guard and
footprint.py scale the pack-dependent part by the pack's rows (documents and article events;
src/vn_legal_validity/footprint.py).

## 1. Minimum and recommended

| Mode | Minimum | Recommended |
|---|---|---|
| **Library / CLI** (also the LangChain / Deep Agents middleware, in the agent's own process) | Python 3.11. On Linux, a CLI command needs ~400 MiB (`selftest` passes at a 384 MiB limit with either layer; every command tells polars' allocator to give freed memory back at once and turns transparent huge pages off for its process). A library process keeps polars' default allocator options unless its environment sets `_RJEM_MALLOC_CONF=dirty_decay_ms:0,muzzy_decay_ms:0` before Python starts: ~550 MiB without it (544-576 MiB in a container), ~400 MiB with it; the library never changes its host process's huge pages (section 2.6). macOS shows ~600 MiB (637-660 MiB with the Layer-2 pack; its allocator keeps freed pages). 160 MiB disk for the package and polars, plus the pack | Python 3.12 or 3.13; 1 GiB free; 1 CPU |
| **REST service** (`serve`, container) | memory limit 416 MiB (the smallest that loads and serves, both layers, the three images tested, on hosts whose huge-page mode is `always` too; 384 MiB with one CPU); 0.5 CPU | memory request 512 MiB, limit 1 GiB (a hot reload needs ≥ 640 MiB, ≥ 704 MiB with the article files, where the reload guard counts them); 1 CPU; more replicas for more throughput |
| **MCP service** (`mcp --http`) | as REST | as REST |
| **REST + MCP in one pod** (the Helm chart's MCP sidecar) | each container loads its own pack: twice the above | twice the above |
| **Refresh with an adopter's data** (`pack overlay --activate`: a cron job or the chart's `refresh` CronJob) | memory limit 1 GiB (peak 650-651 MiB with Layer 1, 660-662 MiB with Layer 2, measured 2026-12-12; before the CLI set the allocator option and turned huge pages off, ~850 MiB and 768 MiB was killed); about 15 MiB of disk per overlay (15.4 MiB over the 2026-12 Layer-2 build) | request 1 GiB, limit 1.5 GiB |

The services (`serve`, `mcp`) and `doctor`, and since 0.4.0 every CLI command, set
`_RJEM_MALLOC_CONF=dirty_decay_ms:0,muzzy_decay_ms:0` before polars loads unless the environment has its own value
(an operator's value wins, an empty one too: polars then keeps its defaults, and `doctor` warns and counts 160 MiB
more). polars allocates with jemalloc and runs about three threads per CPU, whatever
`POLARS_MAX_THREADS` says; with polars' own options each thread keeps the memory it freed while the pack loaded, so a
process's memory grows with the CPUs it sees (Layer 2 service settled: 333-338 MiB with 1 CPU, 423-432 MiB with 18).
The setting returns that memory at once, and the floors no longer depend on the CPUs (384 vs 416 MiB for 1 vs 18
CPUs). Answers and latency are unchanged.

Change packs in a container with a **rolling update** (new pods) unless the limit is ≥ 704 MiB: a hot reload holds two
packs for a moment. The service refuses a hot reload that would not fit (the reload returns an error and the current
pack keeps serving) instead of being killed for memory; `VN_LEGAL_VALIDITY_RELOAD_GUARD=0` turns that check off.

## 2. What was measured

Container floors (2026-12-11): Docker 29.7.2 on an Apple-silicon Mac (a Linux arm64 VM with 18 CPUs and 7.75 GiB);
images python:3.12-slim-bookworm (the base of `deploy/Dockerfile`), python:3.12-slim and python:3.13-slim with the
0.4.0 wheel and its PyPI dependencies (polars 2.2.0, fastapi 0.167.0, uvicorn 0.56.0, mcp 2.3.0); packs mounted
read-only; memory limits without swap, in 32 MiB steps; a limit counts when 3 runs in a row pass and a run fails on
any `oom_kill` in the container's cgroup. **serve** = `vn-legal-validity serve`, `/readyz`, 600 real-shaped answers
POSTed to `/v1/check` (all 200), alive; **reload** = the same, then `POST /admin/reload` (the guard off: the reload's
own floor), 200 and alive; **selftest** = `vn-legal-validity selftest` exit 0.

The VM's transparent-huge-page mode is `always`. The 2026-12-11 ladder found the floors below; a later check on the
same host showed several of them failing when the kernel had huge pages to give (section 2.6). Since 0.4.0 the
service and the CLI turn huge pages off for their own process, and on 2026-12-12 every documented floor was run
again 3 times with the final 0.4.0 wheel, the 0.3.2 pack (Layer 1) and the 0.4.0 pack (Layer 2): all passed.

### 2.1 Memory limit

| Step | Image | Layer 1 | Layer 2 | Highest failing |
|---|---|---|---|---|
| serve + 600 checks (18 CPUs) | all three | **416 MiB** | **416 MiB** | 384 MiB |
| serve + 600 checks (1 CPU) | bookworm | 384 MiB | 384 MiB | 352 MiB |
| hot reload (18 CPUs) | bookworm | 640 MiB | **640 MiB** | 608 MiB |
| hot reload (18 CPUs) | 3.12-slim, 3.13-slim | 608 MiB | 640 MiB | 576 / 608 MiB |
| hot reload (1 CPU) | bookworm | 608 MiB | 608 MiB | 576 MiB |
| `selftest` (CLI, 0.4.0) | bookworm, 3.12-slim | 384 MiB | 384 MiB | 352 MiB |
| serve, polars' default allocator options (18 CPUs) | bookworm | 576 MiB | 576 MiB | 544 MiB |
| hot reload, polars' defaults (18 CPUs) | bookworm | 800 MiB | 864 MiB | 768 / 832 MiB |

Measured alongside on 2026-12-12 (huge pages off for the process, passing runs at the floors, min-max): settled RSS
**Layer 1 314-322 MiB, Layer 2 336-343 MiB** with 18 CPUs, 291-305 / 309-317 MiB with one CPU; the load's peak
447-467 MiB; resident after one reload Layer 1 490-515 MiB, Layer 2 512-549 MiB, after three (1 GiB) 598-600 MiB.
Latency at the floors over HTTP from the host: `/v1/check` p50 2.1-2.7 ms, p99 3.2-7.8 ms. The 2026-12-11 ladder with
polars' defaults: settled Layer 1 317-352 MiB, Layer 2 371-415 MiB; load peak 640-679 MiB; in process, a check's p50
0.58-0.67 ms.

The final 0.4.0 wheel with the 2026-12 Layer-2 build (94,318 article rows) on python:3.12-slim-bookworm, 3 runs each:
serves the 600 checks at 416 MiB (settled 337.8-338.0 MiB, p99 4.7-5.6 ms) and at 384 MiB with one CPU (309.2-309.5
MiB), reloads at 640 MiB with the guard off (539-542 MiB resident after), lets the first reload through and refuses
the second at 704 MiB with the guard on, and passes `selftest` at 384 MiB; `doctor` says ready at 416 MiB and at 384
MiB with one CPU and loads the pack itself at 480 MiB: 24 of 24 runs, no process killed.

### 2.2 CPUs (512 and 768 MiB, 2026-12-09, Layer 1)

| CPUs | Ready | `/v1/state` c1 / c4 | `/v1/check` c1 / c4 |
|---|---|---|---|
| 0.5 | 3.6-4.1 s | 1,001-1,282/s (p99 1-5 ms) / 812-961/s (p99 ~57 ms) | 499-539/s (p99 28-31 ms) / 425-487/s (p99 62-77 ms) |
| 1 | 1.9-2.2 s | 1,028-1,450/s (p99 1-2 ms) / 1,924-2,293/s (p99 6-7 ms) | 650-801/s (p99 2-3 ms) / 918-1,101/s (p99 6-9 ms) |
| 2 | 1.6-1.9 s | 1,219-1,405/s / 1,881-2,344/s (p99 3-4 ms) | 648-761/s / 950-1,060/s (p99 6-7 ms) |

One uvicorn process serves the requests: beyond one CPU, more CPUs mostly shorten the tail; add replicas for throughput.
Below one CPU the quota throttles: requests queue and p99 reaches tens of milliseconds.

### 2.3 Hot reload and the guard

640 MiB survives a reload with either pack (608 MiB is killed for the Layer-2 pack); the reload holds two packs for a
moment. The guard (on by default) refuses a reload when the resident memory plus the pack's reload cost (317 MiB, +25
MiB per 100,000 article events: 341 MiB for the 2026-12 Layer-2 build) exceeds the limit: Layer 1 at 640 MiB only
while the process holds ≤ 323 MiB, Layer 2 from ~688 MiB. Measured with the guard on, Layer 2: at 672 MiB refused (the
service keeps serving; 2026-12-11); at **704 MiB** one reload succeeds and the next one is refused (resident 548-549
MiB after the first; 2026-12-12); at **1 GiB** three reloads in a row succeed (resident 598-600 MiB after the third:
it levels off). Give a service that reloads in place ≥ 704 MiB, 1 GiB for repeated reloads.

### 2.4 Library and CLI (macOS arm64, pip from the wheel, warm download cache)

| Python | Install (core) | Installed (core) | Install (all extras) | Installed (all extras) | `ValidityIndex.load` | RSS after 10 s | CLI `--help` | CLI `state` (cold, loads the pack) |
|---|---|---|---|---|---|---|---|---|
| 3.11 | 2.1 s | 154 MiB | 27.5 s | 386 MiB | 2.4 s | 581 MiB | 0.42 s | 1.10 s |
| 3.13 | 1.4 s | 153 MiB | 16.8 s | 377 MiB | 5.3 s (first run) | 569 MiB | 3.14 s (first run) | 1.11 s |
| 3.14 | 1.3 s | 154 MiB | 17.9 s | 385 MiB | 2.2 s | 548 MiB | 0.12 s | 1.05 s |

On Linux the same load settles at 314-322 MiB with the 0.3.2 pack (section 2.1). Before any pack, the interpreter
and the service's libraries take 77 MiB (measured in the image).

### 2.5 Disk and image

| Item | Size |
|---|---|
| Wheel / sdist (0.4.0, `uv build` on 2026-12-12) | 328 KiB (335,927 bytes) / 1,146 KiB |
| Installed: core (polars) / with every extra | ~154 MiB / ~377-386 MiB (macOS, section 2.4) |
| Pack: its files / allocated on disk | 15.3 MiB for the 2026-12 Layer-2 build (16,087,133 bytes: documents 12.3, events 1.1, articles 1.1, article events 0.5 and amending pairs 0.2 MiB, document links 22 KiB, manifest 39 KiB); 14.6 MiB without the article files and links (the published pack) / about the same |
| Pack archive (`pack publish` / `pack archive` / `pack pull`) | 15.2 MiB for the 2026-12 Layer-2 build (15,956,671 bytes) |
| Free space for `pack pull` (archive + staged + installed) | ~62 MiB for the 2026-12 Layer-2 build: 3 × the pack + 16 MiB, what `doctor` asks |
| An overlay (`pack overlay`) | about the base pack's size: 15.4 MiB over the 2026-12 Layer-2 build |
| Container image: pulled (compressed) / unpacked | ~107 MiB / 498 MB |

### 2.6 Transparent huge pages (Linux)

On a Linux host whose transparent-huge-page (THP) mode is `always` (`/sys/kernel/mm/transparent_hugepage/enabled`;
the default of many distributions and of Docker Desktop's VM), the kernel backs a process's heap with 2 MiB pages when
it has them free, and a huge page is resident whole. Measured on 2026-12-11 on such a host, before 0.4.0 turned them
off: the service settled up to 425 MiB instead of ~323-344, a hot reload with the guard off failed at its documented
floor (python:3.12-slim and python:3.13-slim: Layer 1 at 608 MiB 0 of 3 runs, Layer 2 at 640 MiB 2 of 3 and 0 of 3;
one CPU on bookworm: 1 of 3 and 0 of 3), the guard refused the first reload at 704 MiB (3 of 3 runs), `selftest` at
384 MiB passed 0 of 3 (Layer 1) and 2 of 3 (Layer 2), and `doctor` was killed loading the pack at 416 MiB (3 of 3).

Since 0.4.0, `serve`, `mcp`, `doctor` and every CLI command turn THP off for their own process
(`prctl(PR_SET_THP_DISABLE)`, where they set polars' allocator option): the setting holds for that process and the
processes it starts; the host's setting and every other process are untouched. The floors of section 2.1 were measured
again that way (section 2.1, 2026-12-12: every run passed). `doctor`'s `huge pages` line says what applies (JSON:
`requirements.huge_pages`, `{"process": "off|system|late|unsupported|unavailable", "host": "always|madvise|never|null"}`).

- `VN_LEGAL_VALIDITY_THP=system` (also `on`, `keep`, `1`, `true`, `yes`) keeps the host's setting for these processes;
  any other value, or none, turns THP off. Keeping it on an `always` host brings the failures above back: add ~100 MiB
  to every limit, or set the host's mode to `madvise` or `never`. `doctor` warns then.
- The library never changes its host process: an application that loads the pack in its own process (polars imported
  first) keeps the host's THP setting. On an `always` host give it ~100 MiB more, or start it under the `madvise`
  mode.
- A kernel without `PR_SET_THP_DISABLE` (before Linux 3.15), a sandbox that refuses `prctl` (gVisor, a strict seccomp
  profile) or a Python without `ctypes`: THP stays as the host has it; `doctor` reports `unavailable` (a warning on an
  `always` host). Not measured: x86_64 hardware, more than 18 CPUs.

## 3. Python and platforms

| | Status |
|---|---|
| Python 3.11, 3.12, 3.13 | supported: the CI matrix runs the test suite on 3.11-3.13; the image runs 3.12 |
| Python 3.14 | works (install, every extra, load, CLI measured above); not in the CI matrix yet |
| Python ≤ 3.10 | not supported (`requires-python >= 3.11`) |
| Linux x86_64 | CI (tests on GitHub Actions runners); the memory floors were not measured on it |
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
| The container exits with code 137 (`OOMKilled`) before `/readyz` | the memory limit is under 416 MiB for this pack, or transparent huge pages stay on (`VN_LEGAL_VALIDITY_THP=system`) on a host whose mode is `always` | raise the limit to ≥ 512 MiB; leave `VN_LEGAL_VALIDITY_THP` unset (section 2.6) |
| `doctor`: `memory available FAIL … needs ≥ N MiB` | the machine or the container limit is under the measured floor (416 MiB; 384 MiB with one CPU; more for a pack with more rows than the measured ones, and 160 MiB more when polars keeps its default allocator options); doctor checks it before loading, so it reports instead of being killed | as above; `doctor --no-load` checks without loading the pack |
| `doctor`: `load INFO skipped: … doctor loads the pack itself only from 480 MiB` | the limit holds the service, but not doctor's own load: its process also verifies the checksums and reads the tables first | nothing, the service fits (doctor still says ready); to see the load's peak run doctor with the floor + 64 MiB (480 MiB; 448 MiB with one CPU; 544 MiB when huge pages stay on) |
| `doctor`: `huge pages WARN …` | transparent huge pages stay on for the process on a host whose mode is `always` (`VN_LEGAL_VALIDITY_THP=system`, an old kernel or a sandbox that refuses `prctl`) | leave the variable unset, or set the host's mode to `madvise` or `never`; otherwise add ~100 MiB to every limit |
| A hot reload returns an error "not enough memory for a hot reload" | the limit leaves no room for a second pack | change packs with a rolling update, or a limit ≥ 704 MiB (1 GiB for repeated reloads) |
| A library process or a script needs ~160 MiB more than the service | polars keeps its default allocator options in a process that loads it first | set `_RJEM_MALLOC_CONF=dirty_decay_ms:0,muzzy_decay_ms:0` before Python starts (the CLI and the services set it themselves) |
| `/readyz` takes 3-4 s and p99 reaches tens of milliseconds | less than one CPU | ≥ 1 CPU per replica, or more replicas |
| `pack pull` fails with "No space left on device" | not enough free space in the packs directory | free ~3 × the pack's size + 16 MiB |
| `pip install` refuses the package | Python older than 3.11 | Python 3.11-3.13 |
| A memory reading says "unknown on this platform" | Windows, or a platform without `/proc`, cgroup files or `sysconf` | run `doctor` in the container that will serve |

## 6. Kubernetes sizing

Helm (`deploy/helm/vn-legal-validity`): requests 512Mi with a 1536Mi limit per container leaves room for repeated hot
reloads (1Gi suffices for one); with rolling updates only, a 512Mi limit is enough. The chart sets no CPU limit, so pods
see every CPU of the node: the service's allocator setting is what keeps its memory independent of the node's size,
and its huge-page setting what keeps it independent of the node's transparent-huge-page mode (section 2.6).
CPU: 0.5 is the floor, 1 per replica keeps p99 in single-digit milliseconds; scale out with replicas (the service is
stateless).

## 7. Reproduce

```bash
docker build -t vn-legal-validity:bench -f deploy/Dockerfile .
# the floor: a 32 MiB ladder from below it, each limit confirmed; --cpus 0 = no CPU limit; --reload for a hot reload
python bench/requirements.py floor --image vn-legal-validity:bench --pack <pack dir> --from 352 --cpus 0 --out out/req-floor.json
python bench/requirements.py floor --image vn-legal-validity:bench --pack <pack dir> --from 576 --cpus 0 --reload \
    --out out/req-reload.json
python bench/requirements.py service --image vn-legal-validity:bench --pack <pack dir> \
    --memory 416 512 768 --cpus 1 --out out/req-service.json
uv build -o out/dist
python bench/requirements.py library --python 3.11 3.13 --wheel out/dist/<wheel> --pack <pack dir> --out out/req-library.json
```

`--env _RJEM_MALLOC_CONF=dirty_decay_ms:500,muzzy_decay_ms:1000` measures with polars' own allocator options. Every
container the script starts is removed; `out/` is not committed.
