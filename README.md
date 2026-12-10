# vn-legal-validity

The validity layer for Vietnamese legal AI. For a legal document and a date it answers: was it in force, what
replaced it, and do the citations in an answer still hold. Deterministic: no LLM and no network at run time.

- **Core** (needs only polars): a data pack (ViLeOn 2.0.0 + vbpl.vn metadata) and `ValidityIndex`:
  `resolve`, `state`, `annotate` (validity badges on search hits, optional demote/filter), `check_answer`
  (stale, not-yet-issued, ambiguous or phantom citations, with successors), `changes_since`.
- **Adapters** (extras): `mcp` (MCP server), `langchain` (middleware for LangChain v1 / Deep Agents), `milvus`
  (validity fields and date filters), `server` (REST, Docker, Helm).

## Install

```bash
pip install vn-legal-validity                     # the core (polars only); Python 3.11+
pip install "vn-legal-validity[server,mcp]"       # REST service and MCP server
pip install "vn-legal-validity[langchain]"        # middleware for LangChain v1 / Deep Agents
pip install "vn-legal-validity[milvus]"           # Milvus validity fields and date filters
pip install "vn-legal-validity @ git+https://github.com/hoangtuanvu/vn-legal-validity.git"   # from git
```

Then a data pack. Pull the published one (a 15 MB download; its sha256 and every file's checksum are checked before
it is installed) and check the install:

```bash
vn-legal-validity pack pull vileon-2.0.0+vbpl-8977887 \
    --url https://github.com/hoangtuanvu/vn-legal-validity/releases/download
vn-legal-validity doctor     # version, extras, pack, checksums, data age, memory; exit 1 if blocked
vn-legal-validity selftest   # checksums and known answers (the 2021 Labour Code replacement)
```

The pack is built from ViLeOn's knowledge graph (CC BY 4.0, https://github.com/tmquan/ViLeOn) and the vbpl.vn
metadata (CC BY 4.0, Hugging Face `th1nhng0/vietnamese-legal-documents`) and holds metadata only (NOTICE.md). To
build one yourself instead, run ViLeOn's own build (`python -m vlonto.cli all`), then `pack build` (Quickstart below).

Changes: [CHANGELOG.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/CHANGELOG.md). Data notices: [NOTICE.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/NOTICE.md).

## Requirements

Measured, with the 169k-document pack ([docs/requirements.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/requirements.md)); `vn-legal-validity doctor` checks a
machine against them.

| Mode | Minimum | Recommended |
|---|---|---|
| Library, CLI, in-process middleware | Python 3.11; ~450 MiB free (Linux; ~600 MiB on macOS); ~160 MiB disk + the 19 MiB pack | Python 3.12/3.13, 1 GiB, 1 CPU |
| REST or MCP service (container) | memory limit 448 MiB, 0.5 CPU | request 512 MiB, limit 1 GiB (a hot reload needs ≥ 768 MiB), 1 CPU per replica |

No network at run time. Linux and macOS are tested; Windows is not (no SIGHUP: reload with `POST /admin/reload`).

## Quickstart (core)

```bash
uv sync                                    # Python >= 3.11; the core needs only polars
# Build a data pack (outside the repo, in ~/.cache/vn-legal-validity/packs; about 10 s):
uv run vn-legal-validity pack build \
    --vileon <ViLeOn build/kg directory> \
    --vbpl <th1nhng0/vietnamese-legal-documents data directory> \
    --vbpl-revision 8977887f17be2defae4c5171d55562e1cde7d695
uv run vn-legal-validity pack info           # sources, licences, relationship kinds, per-state counts, checksums
uv run vn-legal-validity selftest            # checksums + the 2021 Labour Code replacement
uv run vn-legal-validity state "Bộ luật Lao động 10/2012/QH13" --on 2026-12-09
echo "Theo Điều 35 Bộ luật Lao động 10/2012/QH13 ..." | uv run vn-legal-validity check --on 2026-12-09
```

```python
from vn_legal_validity import ValidityIndex

vi = ValidityIndex.load()                  # a path or name, $VN_LEGAL_VALIDITY_PACK, else the newest pack
r = vi.resolve("Quyết định 25/2024/QĐ-UBND", issuer="UBND tỉnh Bình Phước")   # never guesses an ambiguous number
v = vi.state(r.doc_id, on="2026-12-09")    # v.state, v.text, v.successors, v.sources, v.issued, v.stale_data
hits = vi.annotate(search_hits, on="2026-12-09", policy="demote")   # badges; ended / not-issued hits last
report = vi.check_answer(answer, on="2026-12-09")   # every law the answer names; documents=False: "Điều N <law>" only
prompt = vi.repair_prompt(report)          # one Vietnamese instruction for a repair turn, or None
```

- Profiles: `vileon+vbpl` (default) fuses ViLeOn with vbpl.vn metadata (docs/design.md §5.3); `vileon` is
  the reference evaluation's rules verbatim (checked on every document on seven dates).
- The date is a parameter: a question about a 2020 transaction is answered with the law in force in 2020.
- Unknown is never "in force"; sources that disagree give `conflict`, with both sources in `Validity.sources`.
- Every verdict says how old its data is (`data_as_of`); after 30 days `stale_data` is true: rebuild the pack.
- `bench/latency.py`: load about 1.3 s, `state` ~16 µs p99, `annotate` of 10 hits ~0.14 ms, `check_answer` on
  2,000 characters ~3 ms p99 (M-series laptop, 169k documents).

## Adapters (extras)

| Where it plugs in | Use | Recipe |
|---|---|---|
| Any agent, an MCP knowledge hub | `vn-legal-validity mcp --pack <pack>` (stdio) or `--http --port 8765`: 7 tools (check_validity, find_successors, amendment_history, resolve_reference, annotate_results, check_citations, pack_info) | [docs/recipes/mcp.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/recipes/mcp.md) |
| LangChain v1 / Deep Agents | `create_deep_agent(..., middleware=[ValidityMiddleware(index, search_tools={"search_law"}, on_stale="repair")])`: badges on search results, the final answer checked, at most one repair turn | [docs/recipes/deep-agents.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/recipes/deep-agents.md) |
| Milvus (incl. GPU / cuVS indexes) | `enrich(rows, index, ref_of)` at indexing time, `filter_expr("2026-12-09")` at query time, `changed_rows(index, since)` to refresh | [docs/recipes/milvus.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/recipes/milvus.md) |
| Any stack (REST) | `vn-legal-validity serve --pack <pack>`; `deploy/Dockerfile` (runs as any UID, pack at `/packs/current`); `deploy/helm/vn-legal-validity` | [docs/recipes/rest.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/recipes/rest.md) |
| Answer banks, caches, a customer's corpus | `vn-legal-validity audit answers.jsonl`, `coverage documents.csv --number-col ...`, `changes --since ...` (aggregates only; no answer or document text leaves) | [docs/recipes/audit-coverage.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/recipes/audit-coverage.md) |

`examples/agent_e2e.py` runs offline: an agent, a search tool over a tiny synthetic corpus and the middleware; it
shows a badge, a stale citation caught and the repair turn (`--pack <pack>` for the real index, `--deep` for Deep
Agents).

## Your own data

An adopter that crawls legal documents usually knows newer statuses than the public sources. One command per export
lays its status table over the base pack, checks the change and makes it the pack in use; the service follows by itself:

```bash
vn-legal-validity pack overlay vileon-2.0.0+vbpl-8977887 --metadata status.csv --activate --keep 7
vn-legal-validity serve --pack current --watch
```

A routine refresh goes live by itself; a broken export does not (exit 4, nothing changes); `pack activate` rolls back.
Step-by-step guide (Vietnamese): [docs/adopter-guide.vi.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/adopter-guide.vi.md). The file format and the
precedence rules: [docs/metadata-source.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/metadata-source.md). A cron-ready script:
[examples/refresh_daily.sh](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/examples/refresh_daily.sh); a synthetic export: [examples/metadata-example.csv](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/examples/metadata-example.csv).

## Notebooks

Eight notebooks in [notebooks/](https://github.com/hoangtuanvu/vn-legal-validity/tree/main/notebooks/) run the layer on the real pack, outputs saved (GitHub renders them):
quickstart, validity-aware retrieval, the citation guard, coverage and conflicts (with a chart), the agent
middleware, the REST and MCP service, freshness (diff, change events, the accuracy audit), and your own data (an
export over the base pack, a routine refresh, a broken export refused, rollback). Each runs in a few
seconds after `uv sync --group notebooks`; CI runs them all against a synthetic pack ([notebooks/README.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/notebooks/README.md)).

## Measured (2026-12-09, pack `vileon-2.0.0+vbpl-8977887`)

- Coverage: 169,632 documents (ViLeOn 40,816 central + vbpl.vn, incl. local). Validity unknown: 6.4% of all
  documents and 18.8% of ViLeOn's (70.2% with ViLeOn alone). Sources disagree on 1,168 documents (`conflict`); 194
  number matches whose issue years differ are kept out of the crosswalk.
- Conformance: profile `vileon` equals the reference evaluation on every document on seven dates (0 mismatches).
- Service: ~320 MiB resident once settled; the smallest memory limit that serves is 448 MiB, 512 MiB is
  recommended (docs/requirements.md). One process serves `/v1/state` at 2,295 requests/s (p99 7.5 ms) and
  `/v1/check` at 1,003 requests/s (p99 13.4 ms) with 8 clients; the container runs as an arbitrary UID in group 0.
- Tests: the full suite and the notebooks run on synthetic data (adapters included); an independent code
  review's 15 findings are fixed, each with a test.

## Production

- Runbook: [docs/production.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/production.md) (deploy, configuration, security, monitoring, pack refresh and
  rollback, capacity).
- `vn-legal-validity doctor` checks an installation and its pack; `pack pull` installs a published, verified pack (`pack archive` writes one's release files for a static host or an offline copy);
  `pack diff` reviews a rebuilt pack before rollout; `audit-pack` measures accuracy with a human reviewer.
- REST and MCP over HTTP take bearer tokens; probes and `/metrics` stay open (docs/recipes/rest.md).

Status: 0.3.2. Design: [docs/design.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/design.md). Data notices: [NOTICE.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/NOTICE.md).
Nothing here is legal advice.
