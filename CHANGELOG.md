# Changelog

Versions follow docs/release.md (semver; the contract in `types.py` is v1; packs carry a `format_version`).

## 0.3.2 (2026-12-10)

### Changed
- A built pack keeps no article headings: the `heading` column of `articles.parquet` is always empty. Headings are
  text from the documents' bodies and nothing read them, so a pack now holds metadata only (NOTICE.md). Packs built
  before still load; a rebuild differs from them in `articles.parquet` only (about 8 MB smaller).

### Added
- `pack archive <pack> --out DIR` writes the three files `pack publish` uploads (the archive, its sha256, the
  manifest) to `DIR/<name>/`, for a static host or an offline copy; `pack pull <name> --url <host>` installs from
  there, and `--url file://DIR` from a folder. It refuses what `publish` refuses, and never overwrites a release.
- The pack `vileon-2.0.0+vbpl-8977887` is published on the GitHub Releases of
  https://github.com/hoangtuanvu/vn-legal-validity: `pack pull vileon-2.0.0+vbpl-8977887 --url
  https://github.com/hoangtuanvu/vn-legal-validity/releases/download` installs it, verified, without a build.

### Fixed
- The activation gate printed its 0.5% state-flip limit as "at most 0%"; every limit now prints as set.
- `pack pull` from a `file://` folder that lacks the pack says "not found", as a registry's HTTP 404 does.

## 0.3.1 (2026-12-10)

### Fixed
- An adopter's row for a local document (…/QĐ-UBND, …/NQ-HĐND: numbers that repeat across provinces) could join
  another province's document with the same number: the unique-number rule ignored the issuer. Local rows now join
  only a document whose issuer names the same body ("UBND An Giang" = "Ủy ban nhân dân tỉnh An Giang"; never another
  province, and never a province's document from its city's row), the unique-number rule needs an issuer on both
  sides, and one to one is counted among the compatible documents only, so a row from province A joins A's document
  even when the pack also holds B's. Central numbers join exactly as before (their type names the body), and so does
  the ViLeOn ↔ vbpl crosswalk. On the real pack, 200 rows that reused a province's unique number with another
  province's issuer: 200 joined the wrong document before, none now; the same 200 documents with re-spelled issuers:
  200 joined before and now; 200 rows for numbers several provinces share, with the right issuer and no date: none
  joined before, 200 now, each to its own province's document.
- An overlay's name now also covers the version that built it. After an upgrade, the same export builds a new pack
  instead of reusing the one an older version made (with 0.3.0, a pack that could hold the wrong joins above).
- `pack overlay` and `pack build --metadata` say how many rows the issuer kept apart (`kept apart: N issuer differs,
  M issuer missing`), with examples in the manifest (`stats.metadata.crosswalk`).
- docs/metadata-source.md and docs/adopter-guide.vi.md: `issuer` is needed for local documents.

## 0.3.0 (2026-12-10)

An adopter's own data, refreshed with one command per export ([docs/adopter-guide.vi.md](docs/adopter-guide.vi.md)).

### Your own data over a built pack
- `pack overlay BASE --metadata FILE`: lays an adopter's validity metadata over a built pack, without ViLeOn's or
  vbpl.vn's sources. The result equals `pack build --metadata` from the same sources, table for table (byte for byte)
  and verdict for verdict (tests/test_overlay.py). An overlay given as the base (`current`, an earlier overlay) stands
  for the pack it lies over, so each export replaces the previous one. Named `<base>+meta-<digest>` (the base, the
  file, the options); the same inputs find and keep the pack they made; built aside and renamed into place; a
  killed run's leftovers are removed by the next run.
- `--activate`: gates the new pack against the pack `current` points to with a routine refresh's thresholds (state
  flips ≤ 0.5%, ≤ 10% of the documents the adopter's data covers, ≤ 20 new conflicts, no removed document) and points
  `current` at it. Exit 4 changes nothing and prints the `pack diff` to review and the `pack activate` to run. The
  first activation checks integrity only and shows the change. `--keep N` deletes the base's older overlays (never
  the active, the previous or a base pack).
- `pack activate NAME`: points `current` at a verified pack (an override after review, or a rollback); a relative link
  renamed over the old one.
- Commands without `--pack` and `$VN_LEGAL_VALIDITY_PACK` use the pack `current` points to in the packs directory, else
  the newest pack.
- `pack diff` reports how many of the documents the old pack's adopter metadata covers change state.
- Index loads in `pack build`, `diff` and `gate` free each index before the next one loads.

### Service
- `serve --watch`, `mcp --watch`: with `--pack current`, reload by themselves when the link moves (checked every
  `--check-every`, default 60 s); a pack that fails to load keeps the previous one serving and is not retried until
  the link moves again. Metrics `vn_legal_validity_pack_watch_checks_total{result}` and
  `vn_legal_validity_pack_watch_last_check_timestamp_seconds`. `--check-every` defaults to 6h with `--follow-channel`.

### Deployment
- Helm chart 0.3.0: an optional `refresh` CronJob (off by default) runs the overlay with `--activate --keep` on the
  pack volume; `pack.watch` adds `--watch` to the pods.

### Materials
- [docs/adopter-guide.vi.md](docs/adopter-guide.vi.md): a step-by-step guide in Vietnamese (the export, the first run,
  the service, the daily cron and its exit codes, exit 4, rollback, the search index, privacy, Kubernetes,
  troubleshooting).
- `examples/metadata-example.csv` (synthetic) and `examples/refresh_daily.sh` (cron-ready; exit codes for alerts).
- `notebooks/07_your_own_data`: an export over the base, a routine refresh, a broken export refused, rollback, a
  service following `current`.

## 0.2.0 (2026-12-10)

First release meant for adoption.

### Install and release
- One version source (`src/vn_legal_validity/__init__.py`); CI checks that a release tag matches it.
- CI: lint, type check, tests on Python 3.11 to 3.13 with a coverage floor, wheel and sdist, dependency
  audit, Helm lint and template, a secret scan; on a `v*` tag the wheel and sdist go to PyPI.
- Install from PyPI, a git URL or a wheel (README).

### Data packs
- `pack publish`: a verified pack as a deterministic tar.gz, its sha256 and its manifest on a GitLab generic
  package registry. Packs are immutable (publishing a name twice is refused) and a pack built with `--evidence`
  is never published.
- `pack pull`: downloads, checks the archive's sha256 and every file's checksum against the manifest, extracts
  safely (no absolute paths, `..`, links or devices) and installs atomically.
- `pack verify`; loading a pack of an unsupported `format_version` fails with the supported versions named.
- `pack publish` uploads the manifest first (a rejected token fails at once with its HTTP status) and the
  sha256 last (a partial upload never looks published); `pack pull` also reads the Helm token name
  `VN_LEGAL_VALIDITY_PACK_TOKEN`.

### Operations
- `vn-legal-validity doctor`: version, extras, pack found / format / checksums / data age, memory after load;
  exit 1 on a blocking problem.

### Service (REST and MCP over HTTP)
- Optional bearer-token auth (`VN_LEGAL_VALIDITY_API_TOKENS` or `_FILE`, at least 16 characters, constant-time
  compare); probes and `/metrics` stay open; one startup warning when no token is set.
- `/livez`, `/readyz` (503 until the pack is loaded and its checksums verified), `/healthz` kept.
- `/metrics` (Prometheus text, no new dependency): requests, latency histogram, citation flags, auth failures,
  readiness, pack info and age, reloads, resident memory.
- One JSON log line per request (route, status, latency, request id, counts): never question, answer, reference or
  token text; uvicorn's own access log is off.
- Hot reload (SIGHUP, or `POST /admin/reload` with its own `VN_LEGAL_VALIDITY_ADMIN_TOKEN`): verify, swap atomically,
  keep the old pack on failure. Graceful shutdown, timeouts, a 4 MiB body cap, `serve --print-openapi`.
- Helm 0.2.0: probes on livez/readyz, token Secret, image digest, pinned pack pulled and verified by an init
  container, optional HPA, PDB, NetworkPolicy and ServiceMonitor; requests 512Mi, limit 1536Mi.
- Image: OCI labels, a HEALTHCHECK, no pip. `docs/openapi.json` (kept in sync by a test) and `docs/mcp-tools.md`.
- Measured on one process: `/v1/state` 2,295 requests/s (p99 7.5 ms) and `/v1/check` 1,003 requests/s (p99 13.4 ms)
  at 8 concurrent clients, with auth on.

### Data
- Memory: ~320 MiB resident once settled (from ~700), ~580 MiB peak while loading; conformance unchanged.
- `pack diff OLD NEW`: documents and events added or removed, state flips on a date, conflict delta.
- `pack build --metadata FILE`: an adopter's own validity metadata as a third source (docs/metadata-source.md);
  the newest explicit status wins, disagreements stay `conflict`; such a pack (format 2) is never published.
- `audit-pack sample|score`: a stratified sheet for a human reviewer and precision per state with Wilson
  intervals (docs/accuracy-audit.md).

### Frequent upstream updates (docs/updates.md)
- Input contract (`schema.py`): `pack build` fails on a missing or renamed column, naming the closest columns present;
  the manifest's `drift` section records unknown values, off-form dates, emptied columns, type changes, columns
  upstream added and vbpl relationship kinds the data rule newly accepts. Blocking drift stops `pack gate` and
  `pack publish`. Unknown values stay safe: an unknown validity class or status is `unknown`, an unknown change kind
  never ends a document.
- `pack upstream`: ViLeOn's latest release and vbpl.vn's latest revision against what the pack was built from
  (exit 3 when an upstream cannot be reached); `pack build --vileon-commit`, and `release.json` beside a ViLeOn KG.
- `pack diff --id-map --changed-ids`: old→new document ids (never fuzzy) and the ids a downstream index must
  refresh; state flips are compared through the map.
- `pack gate OLD NEW`: checksums, drift, every profile loads, the known answers, and bounded change (flips ≤ 5%,
  new conflicts ≤ max(50, 10%), removed ≤ 1%); a rebuild of the real pack from unchanged inputs passes with 0 flips.
- Channels: `pack publish --channel`, `pack promote`, `pack pull --channel`, `pack channels`; one index per
  registry, written last; packs stay immutable; a failed gate is refused for a channel.
- `serve` / `mcp --follow-channel stable --check-every 6h` for single-instance deployments.
- `ci/run.sh refresh` and `ci/run.sh promote`: a scheduled refresh (upstream check, fetch, build, diff, gate,
  publish to `latest`) and a person's promotion to `stable`.

### Notebooks
- Seven notebooks (quickstart, validity-aware retrieval, citation guard, coverage and conflicts, agent middleware,
  service, freshness) run top to bottom on a pack; CI runs them on a synthetic pack, and the committed copies carry
  outputs from the real pack (public legal metadata only).

### Requirements
- Measured minimums (docs/requirements.md): the service needs a 448 MiB memory limit to start and serve (384 MiB is
  killed), 512 MiB is recommended, a hot reload needs at least 768 MiB; library use needs ~450 MiB free.
- A reload guard: a hot reload that the memory limit cannot hold is refused (the current pack keeps serving)
  instead of the kernel killing the service; `VN_LEGAL_VALIDITY_RELOAD_GUARD=0` turns it off.
- `doctor` checks the machine: Python, platform, free memory against the pack's needs (cgroup limits included),
  effective CPUs, free disk; `--no-load`.

### Operations signals
- Staleness estimate (`freshness.py`): per scope, documents that probably ended after the pack's data dates. The
  rate is from the 12 complete months before the older snapshot, multiplied by the days since the scope's data
  date, minus the endings the pack already knows. It is in the manifest, in `pack info` (with the data age per
  source), in `doctor`, and in the gauge `vn_legal_validity_pack_estimated_unseen_endings{scope}`.
- Resolution signal (`resolutions.py`): every resolution counts as resolved, ambiguous, not_found or no_reference,
  in `vn_legal_validity_resolutions_total{route,outcome}` (REST and the MCP tools that resolve). The middleware
  report carries the counts of the hits it annotated, and `on_report` passes each report to monitoring. A falling
  resolved share flags a crawler or mapping change.
- Auto-promotion: `pack promote --channel stable --auto --gate-report gate.json` promotes only when the gate passed
  for this pack and the change is normal: state flips ≤ 0.5%, new conflicts ≤ 20, no removal, no gate or drift
  warning. Otherwise it exits 4 ("needs a person") and changes nothing. The gate report now counts drift. The
  refresh job runs it with `AUTO_PROMOTE=1`, and exit 4 does not fail the pipeline.

### Fixes
- An issuer is matched as whole words, never as a prefix: "UBND tỉnh A" had resolved a local decision to An Giang.

## 0.1.0.dev0 (2026-12-09, untagged)

- Core: a data pack fusing ViLeOn 2.0.0 with vbpl.vn metadata (169,632 documents; unknown validity 6.4%),
  `ValidityIndex` (resolve, state with seven states incl. `conflict`, successors, amendments, annotate with
  demote/filter, check_answer, repair_prompt, changes_since); profile `vileon` identical to the reference evaluation.
- Adapters: MCP server, REST service with Docker and Helm, Milvus fields and date filters, LangChain v1 / Deep
  Agents middleware; commands `audit`, `coverage`, `changes`.
- An independent code review's 15 findings fixed, each with a test.
