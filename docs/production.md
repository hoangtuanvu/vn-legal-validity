# Running vn-legal-validity in production

Version 0.4.0. (Not released yet: the latest release is 0.3.2.) What runs, how to deploy and configure it, how to
watch it, how to keep its data fresh and how to roll back.

## 1. What runs

- **A service** per pod: `vn-legal-validity serve` (REST) and/or `vn-legal-validity mcp --http` (MCP). Each process
  loads one read-only data pack into memory and answers from it. Nothing is stored and nothing is called over the
  network at run time; the only download is `pack pull` in the init container.
- **Or in-process**: the Python library or the LangChain / Deep Agents middleware inside the agent's own process.
  The same pack and the same rules apply; sections 5–9 still hold.

## 2. Install

- Python ≥ 3.11. `pip install "vn-legal-validity[server,mcp]"` from PyPI, or from the
  git URL (README "Install").
- Container: `deploy/Dockerfile` (build it with `docker build -f deploy/Dockerfile .`): non-root, any UID in group 0, no pip,
  HEALTHCHECK on `/livez`, the pack mounted read-only at `/packs/current`.
- Pack: `vn-legal-validity pack pull <name> --url <base>` downloads a published pack and verifies the archive and
  every file against the manifest; or mount a pack directory. Before go-live: `vn-legal-validity doctor --pack <pack>`
  (exit 1 on a blocking problem).

## 3. Deploy on Kubernetes / OpenShift

Chart: `deploy/helm/vn-legal-validity` (chart 0.4.0, appVersion 0.4.0). A release sets both to the package's version
(docs/release.md, step 1).

- Pack source: a PVC, or the init container pulling a pinned pack: `pack.name` and the sha256 of its
  `manifest.json`; a mismatch stops the pod before it serves.
- Probes: liveness `/livez`, readiness `/readyz` (503 until the pack is loaded and its checksums verified).
- Security context without `runAsUser`/`fsGroup` (OpenShift's restricted SCC assigns them).
- Resources (measured, [requirements.md](requirements.md)): requests 512Mi, limit 1536Mi per container. The smallest
  limit that starts and serves is 416 MiB; a hot reload needs a limit of at least 640 MiB, and 704 MiB with the
  article-level files, where the reload guard counts them (below it the guard refuses the reload and the current pack
  keeps serving). These hold on nodes whose transparent-huge-page mode is `always`, because the service turns huge
  pages off for its own process; leave `VN_LEGAL_VALIDITY_THP` unset.
- Optional: HPA (CPU), PodDisruptionBudget, NetworkPolicy, ServiceMonitor; the API tokens from a Secret mounted as
  a file; the admin token from a Secret key; image by digest.

## 4. Configuration

| Variable | Used by | Meaning |
|---|---|---|
| `VN_LEGAL_VALIDITY_PACK` | all | pack path or name (services require it, or `--pack`) |
| `VN_LEGAL_VALIDITY_PACKS` | CLI | directory of local packs (default `~/.cache/vn-legal-validity/packs`) |
| `VN_LEGAL_VALIDITY_API_TOKENS` / `_FILE` | serve, mcp --http | bearer tokens (comma-separated, or one per line in a file), ≥ 16 characters each |
| `VN_LEGAL_VALIDITY_ADMIN_TOKEN` | serve, mcp --http | enables `POST /admin/reload` (404 when unset) |
| `VN_LEGAL_VALIDITY_PACK_URL` | pack pull/publish | registry base URL (no default: set it or pass `--url`) |
| `VN_LEGAL_VALIDITY_PACK_TOKEN` / `VN_LEGAL_VALIDITY_GITLAB_TOKEN` / `CI_JOB_TOKEN` | pack pull/publish | registry token; sent only as a header to the registry's own origin, never printed |
| `VN_LEGAL_VALIDITY_RELOAD_GUARD` | serve, mcp --http | `0` turns off the memory check before a hot reload (on by default) |
| `VN_LEGAL_VALIDITY_THP` | serve, mcp, doctor, CLI (Linux) | unset: transparent huge pages are off for the process (and the processes it starts; the host's setting is untouched). `system` (also `on`, `keep`, `1`, `true`, `yes`) keeps the host's setting: on a host whose mode is `always` the documented floors then fail (requirements.md §2.6) |
| `POLARS_MAX_THREADS` | all | no effect on memory with polars 2.2 (it runs ~3 threads per CPU whatever this says) |
| `_RJEM_MALLOC_CONF` | all | polars' allocator options. The services, `doctor` and the CLI set `dirty_decay_ms:0,muzzy_decay_ms:0` themselves (freed memory goes back at once) unless this is set; an operator's value wins, an empty one too (polars then keeps its defaults: `doctor` warns and counts ~160 MiB more). A library process sets it before Python starts, or keeps polars' defaults (~160 MiB more) |

`serve` flags: `--host`, `--port`, `--pack`, `--profile`, `--watch`, `--log-format`, `--log-level`, `--limit-concurrency`,
`--keep-alive-timeout`, `--graceful-timeout`, `--max-body-bytes`, `--no-docs`, `--print-openapi`,
`--follow-channel`, `--check-every`. Profiles:
`vileon+vbpl` (default), `vileon` (the reference evaluation's rules), and with an adopter's metadata `vileon+vbpl+metadata`.

## 5. Security

- Auth: bearer tokens on every API route; probes and `/metrics` stay open, so restrict them with a NetworkPolicy
  or the gateway. Without tokens the service logs one warning at startup: run it behind your gateway then.
- Logs: one JSON line per request (route, status, latency, request id, counts). No question, answer, reference or
  token text is logged; uvicorn's access log is off because URLs carry references.
- Limits: request bodies ≤ 4 MiB, answers ≤ 200,000 characters, ≤ 1,000 hits, references and issuers ≤ 300
  characters, on REST and MCP alike.
- Supply chain: a locked dependency set, a dependency audit and a secret scan in CI, image by digest in Helm.
- Data licences: packs hold ViLeOn (CC BY 4.0) and vbpl.vn metadata (CC BY 4.0) with attribution in the manifest;
  no evidence sentences. A pack built with an adopter's metadata (format 2) stays with that adopter and is never
  published.

## 6. Monitoring and alerts

Metrics (`/metrics`, Prometheus text): `vn_legal_validity_requests_total{route,method,status}`,
`vn_legal_validity_request_duration_seconds` (histogram), `vn_legal_validity_citations_total{flag}`,
`vn_legal_validity_auth_failures_total`, `vn_legal_validity_ready`, `vn_legal_validity_pack_info`,
`vn_legal_validity_pack_age_seconds`, `vn_legal_validity_pack_loaded_timestamp_seconds`,
`vn_legal_validity_pack_reloads_total`, `vn_legal_validity_process_resident_memory_bytes`, `vn_legal_validity_build_info`, and with
`--watch` `vn_legal_validity_pack_watch_checks_total{result}` (unchanged, reloaded, failed, error) and
`vn_legal_validity_pack_watch_last_check_timestamp_seconds`.

Suggested alerts:

| Alert | Expression | For |
|---|---|---|
| Pack data too old (warning) | `vn_legal_validity_pack_age_seconds > 30 * 86400` | 1h |
| Pack data too old (critical) | `vn_legal_validity_pack_age_seconds > 60 * 86400` | 1h |
| Not ready | `vn_legal_validity_ready == 0` | 5m |
| Server errors | `sum(rate(vn_legal_validity_requests_total{status=~"5.."}[5m])) / sum(rate(vn_legal_validity_requests_total[5m])) > 0.01` | 10m |
| Slow | `histogram_quantile(0.99, sum by (le, route) (rate(vn_legal_validity_request_duration_seconds_bucket[5m]))) > 0.1` | 10m |
| Auth failures | `sum(rate(vn_legal_validity_auth_failures_total[5m])) > 1` | 10m |
| Memory | `vn_legal_validity_process_resident_memory_bytes > 1.2e9` | 15m |
| References stop resolving | `sum(rate(vn_legal_validity_resolutions_total{outcome="resolved"}[30m])) / sum(rate(vn_legal_validity_resolutions_total[30m])) < 0.5` | 30m |
| Unseen endings (data too old for the rate of change) | `sum(vn_legal_validity_pack_estimated_unseen_endings) > 500` | 1d |
| The pack `current` points to does not load (`--watch`) | `increase(vn_legal_validity_pack_watch_checks_total{result=~"failed\|error"}[1h]) > 0` | 0m |
| An adopter's refresh was refused (exit 4) or failed (exit 1) | the scheduler's alert on the job's exit code (a failed CronJob) | - |

`vn_legal_validity_resolutions_total{route,outcome}` counts references by outcome (resolved, ambiguous, not_found,
no_reference; `resolutions.py` maps every resolution method to one). A drop in the resolved share after a crawler
or search change usually means the new documents write their numbers or issuers differently: run `vn-legal-validity
coverage` on a sample of the new corpus, and fix the `ref_of` mapping. `vn_legal_validity_pack_estimated_unseen_endings
{scope}` estimates the documents that ended after the pack's data dates (`freshness.py`); when it grows, a fresher
source is needed, not a rebuild from the same inputs (docs/updates.md).

A product signal: the share of `vn_legal_validity_citations_total{flag="ended"}` among all flags. When it rises, the
agent upstream cites old law more often, or a new pack changed many states (check `pack diff`).

## 7. Capacity

Measured on 2026-12-09 with the fused pack (169,632 documents), one process, auth on, 8 concurrent clients on an
M-series laptop: `/v1/state` 2,295 requests/s (p99 7.5 ms), `/v1/check` with an 1,800-character answer 1,003 requests/s
(p99 13.4 ms). Memory (Linux containers, 2026-12-12, the host's transparent-huge-page mode `always`, huge pages off for
the service's process): 314-317 MiB once settled (337-338 MiB with the article-level files), 452-467 MiB peak while
loading, 490-549 MiB after one hot reload (598-600 MiB after three; requirements.md §2.1). In a container limited to 1
CPU: `/v1/state` ~1,300-1,450 requests/s with 1 client and ~2,200 with 4; `/v1/check` ~650-800 and ~1,000. At 0.5 CPU it
still serves, with p99 of 57-77 ms. Measure on the target nodes with `bench/loadtest.py`; minimum and recommended sizes
per mode: [requirements.md](requirements.md). The service is stateless: scale out with replicas.

## 8. Pack lifecycle: freshness, rollout, rollback

Every verdict carries `data_as_of` and `stale_data` (true 30 days after the newest source snapshot); `doctor` and
`vn_legal_validity_pack_age_seconds` say the same. Freshness is bounded by the newest source:

| Source | Owner | How it gets newer |
|---|---|---|
| ViLeOn knowledge graph | ViLeOn's author | a new ViLeOn release |
| vbpl.vn metadata (Hugging Face mirror) | the dataset's maintainer | a new dataset revision |
| The adopter's own crawl | the adopter | `pack overlay --activate` after each export (docs/adopter-guide.vi.md) |

Automated: `pack upstream` says whether a rebuild is due; the scheduled CI job builds, runs `pack gate OLD NEW`
(thresholds on state flips, new conflicts, removed documents and schema drift) and publishes to the `latest`
channel; a person promotes to `stable` (`pack promote`); deployments pull `--channel stable`, and a single instance
can follow it by itself (`serve --follow-channel stable`). The playbook for daily, weekly and monthly upstream
releases: [updates.md](updates.md).

By hand:

1. Build a pack under a new name: `vn-legal-validity pack build --vileon <build/kg> --vbpl <dir> [--metadata <file>] --out <packs>`.
2. Review it: `vn-legal-validity pack diff <old> <new> --on <today>`: state flips by from→to, new and removed events,
   conflict delta. Spot-check with `audit-pack sample` when many states flip.
3. Publish it to your pack registry (never a pack with adopter metadata): `vn-legal-validity pack publish <new>` with a token in the
   environment. Published packs are immutable.
4. Roll out: set `pack.name` and the manifest sha256 in the Helm values; a rolling update replaces the pods. For a
   single instance, a hot reload (SIGHUP or `POST /admin/reload`) swaps packs without downtime and keeps the old pack
   if the new one fails to verify.
5. Roll back: put the previous pack name and sha256 back; a rolling update restores it.

## 9. Accuracy: what is known

- The `vileon` profile equals the reference evaluation's rules on every ViLeOn document on seven dates (0 mismatches); the fused
  profile follows docs/design.md §5.3, every rule with a test.
- ViLeOn's own sample: 29/30 change events correct (judged by its build agent, not a lawyer).
- Not yet measured by a person: the verdicts of the fused pack. A stratified 200-row sheet (`audit-pack sample`)
  waits for a reviewer; `audit-pack score` gates on ≥ 95% precision for `ended` and `in_force`
  (docs/accuracy-audit.md). Until then, present verdicts as decision support with their sources, not as legal fact.
- Article level and the document-level rules of 0.4.0, on the 2026-12 build: 578 of 586 verdicts audited on real
  data against the amending acts' texts and the official records are right or a caution (0.986 [0.973, 0.993],
  Wilson 95%; judged by the release's audits, not by a lawyer): `article_repealed` 142/144, a verified ok 62/62,
  `phantom_article` 108/108; the rules beside the statuses 118/121 (docs/design.md §5.3, §11.4).
- Known limits: a partly changed document stays `in_force` with `partial`; since 0.4.0 a cited article of it gets its
  own verdict (docs/design.md §11), known article by article for about a third of such documents (a pack built with
  the article files) and a caution otherwise; local decision numbers need the issuer. On the 2026-12 build, 2,784 of
  169,634 documents are `conflict` and 10,503 are `unknown` on 2026-12-09; both are shown as such, never as "in
  force".

## 10. Upgrades and compatibility

Semver; the contract in `types.py` is v1 and grows only additively within 0.x; packs carry `format_version` 1 or 2
and an older build refuses a newer format by name (docs/release.md). After an upgrade: `vn-legal-validity doctor`
and `pack verify`.

