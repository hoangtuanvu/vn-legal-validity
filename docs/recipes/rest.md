# Recipe: the REST service (Docker, Helm, OpenShift)

`vn-legal-validity serve` (extra `server`) is the structured interface: JSON in and out, for stacks that are not
Python or that call the layer from a gateway. The OpenAPI document is served at `/openapi.json` (UI at `/docs`) and
kept in the repository as [docs/openapi.json](../openapi.json) (`vn-legal-validity serve --print-openapi`).

| Endpoint | Parameters | Returns |
|---|---|---|
| `GET /v1/pack` | – | the pack's manifest summary (`ValidityIndex.info()`) |
| `GET /v1/resolve` | `ref`, `issuer?`, `on?` | `{"doc_id", "method", "candidates"}`; `doc_id` is null when unresolved or ambiguous; in the fused profiles a reference that names a provision ("Điều 6 Nghị định …") resolves its document, as `/v1/state` does (the provision itself: `/v1/state`) |
| `GET /v1/state` | `doc_id` (a pack id) or `ref` (+ `issuer?`), `on?`, `article?`, `clause?`, `point?` | `{"resolution", "validity", "article"}`; `validity` is null when the reference did not resolve; `article` (v0.4) is the provision's verdict when the reference or `article` names one (fused profiles; null in profile `vileon`, which ignores `article`, `clause` and `point` as 0.3 did) |
| `POST /v1/annotate` | `{"hits": [...], "on"?, "policy"?}` | each hit with its resolution, validity, `badge` and `rank` after the policy; a hit that names a provision also gets `article_validity` |
| `POST /v1/check` | `{"answer", "on"?}` | `{"on", "ok", "stale_count", "caution_count", "citations": [...], "repair_prompt"}`; each citation has its `clause`, `point` and `article_validity` |
| `GET /v1/changes` | `since`, `until?` | change events effective in the range |
| `GET /livez` · `/readyz` · `/healthz` | – | process alive · a verified pack is loaded (503 before) · the older combined check |
| `GET /metrics` | – | Prometheus text |
| `POST /admin/reload` | `{"pack"?}`, admin token | reload the pack (or another one) without downtime |

- Dates (`on`, `since`, `until`): YYYY-MM-DD, D/M/YYYY or DD-MM-YYYY; default today in Vietnam (UTC+7); anything else
  is **400**.
- Every error answer has a `detail`: a string saying why (400, 401, 404, 409, 413, 503), or, for a request outside
  the limits below (**422**), FastAPI's list of field errors (each with the field, the reason and the value given);
  [docs/openapi.json](../openapi.json) lists each route's answers.
- An unknown pack `doc_id` is **404**. An unresolved or ambiguous reference is **not** an error: 200 with the
  resolution (method `number_ambiguous` lists the candidates; pass `issuer`). An act stored as several pack documents
  resolves to the act: `method` ends in `_act_group` and `candidates` lists all its documents, the canonical one first.
- `/v1/state` in the fused profiles: a reference may name the provision first ("Điều 7 khoản 2 …"); `clause` and
  `point` without an article (the parameter or the reference's own) are **400**, and given with a reference that names
  an article they replace that reference's clause and point; `article`, `clause` and `point` are at most 16 characters
  each (**400** above). Profile `vileon` resolves the reference whole and ignores the three parameters, as 0.3 did. An
  article change's `attached` is true when it changed the regulation issued with the document (its Điều 1-5 share
  their numbers with the document's own: the verdict is then a caution).
- Hits: reference strings, or objects with `vv_doc_id` (a pack id) or `ref` / `number` / `so_ky_hieu` and
  optionally `issuer` / `co_quan_ban_hanh`. Your own `doc_id` or `id` comes back untouched and is never read as a
  pack id.
- `policy`: `annotate_only` (default, keeps the order), `demote` (ended, suspended and not-issued documents last,
  stable), `filter` (drops them). Forthcoming, unknown and conflict documents are never dropped.

```bash
curl -s -H "Authorization: Bearer $TOKEN" \
  'localhost:8080/v1/state?ref=B%E1%BB%99%20lu%E1%BA%ADt%20Lao%20%C4%91%E1%BB%99ng%2010/2012/QH13&on=2026-12-09'
curl -s localhost:8080/v1/annotate -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"on": "2026-12-09", "policy": "demote", "hits": [{"id": 7, "so_ky_hieu": "10/2012/QH13"}, "45/2019/QH14"]}'
curl -s localhost:8080/v1/check -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"on": "2026-12-09", "answer": "Theo Điều 35 Bộ luật Lao động 10/2012/QH13 ..."}'
```

## In production

**Authentication.** `VN_LEGAL_VALIDITY_API_TOKENS` (comma-separated) or `VN_LEGAL_VALIDITY_API_TOKENS_FILE` (one token
per line, `#` comments; mount a Secret as this file). Tokens have at least 16 characters; requests send
`Authorization: Bearer <token>`; anything else is **401** with `WWW-Authenticate`. Probes and `/metrics` stay open.
With no token configured the service logs `auth disabled` once: run it only behind a gateway that authenticates.
Tokens are read at start: to rotate, put the old and the new token in the file, roll the pods, then drop the old one.

**Health.** `/livez` answers while the process runs; `/readyz` is 200 only when a pack is loaded and its checksums
verified (the service also verifies at start and refuses to start on a mismatch).

**Metrics** (`/metrics`): `vn_legal_validity_requests_total{route,method,status}`,
`vn_legal_validity_request_duration_seconds` (histogram by route), `vn_legal_validity_citations_total{flag}`,
`vn_legal_validity_auth_failures_total`, `vn_legal_validity_ready`, `vn_legal_validity_pack_info{name,profile,data_as_of}`,
`vn_legal_validity_pack_age_seconds`, `vn_legal_validity_pack_reloads_total{result}`,
`vn_legal_validity_process_resident_memory_bytes`. Alert when the pack is older than 30 days
(`vn_legal_validity_pack_age_seconds > 2592000`), when `vn_legal_validity_ready` is 0, and on the 5xx rate.

**Logs.** One JSON line per request on stdout: `route` (the template, never the URL or its query), `method`,
`status`, `latency_ms`, `request_id` (from `X-Request-ID` when it is safe, else generated, and echoed back) and counts
(`hits`, `citations`, `stale`, `resolved`). Never a question, an answer, a reference or a token. `--log-format text`
for a terminal.

**Changing the pack.** In Kubernetes, roll new pods (`helm upgrade` with the new pack): nothing else is needed. On a
single host, reload in place: send SIGHUP (reloads `$VN_LEGAL_VALIDITY_PACK`, e.g. after swapping what
`/packs/current` points to) or `POST /admin/reload {"pack": "/packs/<new>"}` with `VN_LEGAL_VALIDITY_ADMIN_TOKEN`
(a separate token). The new pack is verified before the swap; requests in flight finish on the old one; a failed
reload answers **409** and the old pack keeps serving. A hot reload holds two packs for a moment: plan ≥ 704 MiB
for one reload, 1 GiB for repeated ones (see the numbers below).

**Limits.** Request bodies over 4 MiB are **413** (`--max-body-bytes`); an answer over 200,000 characters, more than
1,000 hits, or a reference, issuer or doc id over 300 characters is **422**. `--limit-concurrency N` answers **503**
above N connections; `--keep-alive-timeout` (5 s); `--graceful-timeout` (20 s) lets requests in flight finish after
SIGTERM; `--no-docs` drops `/docs`, `/redoc` and `/openapi.json`.

**Capacity** (one process, the fused pack, auth on, Docker on an M-series laptop, the client on the same machine,
`bench/loadtest.py`):

| Request | 1 client | 8 clients |
|---|---|---|
| `GET /v1/state` | 1,210 req/s, p99 1.6 ms | 2,295 req/s, p99 7.5 ms |
| `POST /v1/check` (1,800 characters, 4 citations) | 711 req/s, p99 2.3 ms | 1,003 req/s, p99 13.4 ms |

Memory (Linux containers on a host whose transparent-huge-page mode is `always`, 2026-12-12; docs/requirements.md):
314-317 MiB resident once settled (337-338 MiB with the article-level files), 514 / 539-542 MiB after one hot reload;
the smallest limit that serves is 416 MiB (384 MiB with one CPU), a hot reload needs 640 MiB (704 MiB with the
article-level files, where the reload guard counts them). The service tells polars' allocator to give freed memory
back at once (`_RJEM_MALLOC_CONF`, unless set) and turns transparent huge pages off for its own process
(`VN_LEGAL_VALIDITY_THP=system` keeps the host's setting, at a cost: docs/requirements.md §2.6). Scale out with more
pods, not workers.

## Docker

```bash
docker build -f deploy/Dockerfile -t vn-legal-validity:dev \
  --build-arg VERSION=<version> --build-arg REVISION=$(git rev-parse HEAD) --build-arg SOURCE=<repository URL> .
docker run --rm -p 8080:8080 -v /path/to/vileon-2.0.0+vbpl-8977887:/packs/current:ro \
  -e VN_LEGAL_VALIDITY_API_TOKENS="$TOKEN" vn-legal-validity:dev
docker run --rm -p 8765:8765 -v /path/to/pack:/packs/current:ro -e VN_LEGAL_VALIDITY_HEALTH_PORT=8765 \
  -e VN_LEGAL_VALIDITY_API_TOKENS="$TOKEN" vn-legal-validity:dev \
  vn-legal-validity mcp --http --host 0.0.0.0 --port 8765 --stateless
```

The image holds no data (a pack is a release artifact with its own notices) and no pip. It runs as UID 1001 and as
any other non-root UID in group 0 (OpenShift); its HEALTHCHECK calls `/livez` (`VN_LEGAL_VALIDITY_HEALTH_PORT`); OCI
labels carry the version, revision and source. Most of its size is polars' runtime, which the core uses to read the
pack.

## Helm (Kubernetes, OpenShift)

```bash
kubectl create secret generic vv-tokens --from-file=tokens=./tokens.txt     # one token per line
helm install vv deploy/helm/vn-legal-validity \
  --set image.repository=<registry>/vn-legal-validity --set image.digest=sha256:<digest> \
  --set pack.existingClaim=vn-legal-validity-pack \
  --set auth.existingSecret=vv-tokens
# or pull the pack at start-up, pinned by the sha256 of its manifest (which lists every file's sha256):
helm install vv deploy/helm/vn-legal-validity --set pack.existingClaim= \
  --set pack.pull.enabled=true --set pack.pull.url=<pack registry URL> \
  --set pack.pull.manifestSha256=$(sha256sum <pack>/manifest.json | cut -d' ' -f1)
```

- Probes: startup and readiness on `/readyz`, liveness on `/livez`; a preStop sleep (5 s) lets the endpoints drop
  the pod before SIGTERM; `terminationGracePeriodSeconds` 30.
- `auth.existingSecret` / `auth.key`: the API tokens (mounted as a file); `auth.adminSecret`: the admin token.
- `autoscaling.enabled` (HPA on CPU, off by default), `podDisruptionBudget` (on), `networkPolicy.enabled` (ingress
  only from `networkPolicy.from`, default: the release's namespace), `serviceMonitor.enabled` (Prometheus Operator).
- `mcp.enabled=true` adds the MCP container (port 8765, `/mcp`, same tokens and probes); `mcp.allowedHosts` turns on
  DNS-rebinding protection.
- Security context: non-root, no privilege escalation, all capabilities dropped, read-only root filesystem (an
  emptyDir at `/tmp`), seccomp RuntimeDefault, and no `runAsUser`/`fsGroup` so OpenShift's restricted SCC can assign
  them.
- Memory: requests 512 Mi, limit 1536 Mi (the chart's defaults: room for repeated hot reloads); with rolling updates
  only, 512 Mi is enough.
