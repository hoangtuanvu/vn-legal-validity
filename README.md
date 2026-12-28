# vn-legal-validity

The validity layer for Vietnamese legal AI. For a legal document and a date it answers: was it in force, what
replaced it, and do the citations in an answer still hold. Deterministic: no LLM and no network at run time.

- **Core** (needs only polars): a data pack (ViLeOn 2.0.0 + vbpl.vn metadata) and `ValidityIndex`:
  `resolve`, `state`, `annotate` (validity badges on search hits, optional demote/filter), `check_answer`
  (stale, not-yet-issued, ambiguous or phantom citations, with successors), `changes_since`.
- **Adapters** (extras): `mcp` (MCP server), `langchain` (middleware for LangChain v1 / Deep Agents), `milvus`
  (validity fields and date filters), `server` (REST, Docker, Helm), `query` (read-only SQL over the validity views).

## Install

```bash
pip install vn-legal-validity                     # the core (polars only); Python 3.11+
pip install "vn-legal-validity[server,mcp]"       # REST service and MCP server
pip install "vn-legal-validity[langchain]"        # middleware for LangChain v1 / Deep Agents
pip install "vn-legal-validity[milvus]"           # Milvus validity fields and date filters
pip install "vn-legal-validity @ git+https://github.com/hoangtuanvu/vn-legal-validity.git"   # from git
```

Then a data pack. Pull the published one (a 16 MB download; its sha256 and every file's checksum are checked before
it is installed) and check the install:

```bash
vn-legal-validity pack pull vileon-2.0.0+vbpl-8977887+art-705ade5 \
    --url https://github.com/hoangtuanvu/vn-legal-validity/releases/download
vn-legal-validity doctor     # version, extras, pack, checksums, data age, memory; exit 1 if blocked
vn-legal-validity selftest   # checksums and known answers (the 2021 Labour Code replacement)
```

The pack is built from ViLeOn's knowledge graph (CC BY 4.0, https://github.com/tmquan/ViLeOn), the vbpl.vn
metadata (CC BY 4.0, Hugging Face `th1nhng0/vietnamese-legal-documents`) and, for its article files, the amending
documents' texts (Hugging Face `tmquan/thuvienphapluat-vn-vbpl`: metadata CC BY 4.0, bodies © thuvienphapluat.vn).
It holds metadata, numbers, operation codes, dates and ids only, never text (NOTICE.md). The 0.3.2 pack
`vileon-2.0.0+vbpl-8977887` (no article files) stays on the releases. To build one yourself instead, run ViLeOn's own build (`python -m vlonto.cli all`), then `pack build` (Quickstart below).

Changes: [CHANGELOG.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/CHANGELOG.md). Data notices: [NOTICE.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/NOTICE.md).

## Requirements

Measured, with the 169k-document pack ([docs/requirements.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/requirements.md)); `vn-legal-validity doctor` checks a
machine against them.

| Mode | Minimum | Recommended |
|---|---|---|
| Library, CLI, in-process middleware | Python 3.11; on Linux ~400 MiB free for the CLI (a command such as `selftest` needs 384 MiB in a container), ~550 MiB for a library process that keeps polars' default allocator options (set `_RJEM_MALLOC_CONF=dirty_decay_ms:0,muzzy_decay_ms:0` before Python starts for ~400); ~600 MiB on macOS; ~160 MiB disk + the 15 MiB pack | Python 3.12/3.13, 1 GiB, 1 CPU |
| REST or MCP service (container) | memory limit 416 MiB (384 MiB with one CPU), 0.5 CPU | request 512 MiB, limit 1 GiB (a hot reload needs ≥ 640 MiB; with the article files the reload guard asks ~688: give it 704 MiB), 1 CPU per replica |

The floors hold on Linux hosts whose transparent-huge-page mode is `always` too: the service and every CLI command
turn huge pages off for their own process (`VN_LEGAL_VALIDITY_THP=system` keeps the host's setting and needs ~100 MiB
more; a library process keeps its host's setting: docs/requirements.md §2.6). No network at run time. Linux and macOS
are tested; Windows is not (no SIGHUP: reload with `POST /admin/reload`).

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
- `bench/latency.py` (Apple-silicon Mac, the 2026-12 build's 169,634 documents, 3 runs): load 1.28-1.54 s, `state`
  p50 7.2-8.0 µs and p99 23.7-28.7 µs, `annotate` of 10 hits p99 0.167-0.186 ms, `check_answer` on 2,000 characters
  p99 2.79-4.64 ms.

## Article-level validity (0.4.0)

**If only part of a law changes, the law stays in force.** `state` says `in_force` with `partial`, and the layer never
treats the whole document as ended because some of its articles were repealed or amended. Whether it can tell which
articles still hold depends on what the pack knows. A cited article gets its own verdict in the fused profiles
(`vileon+vbpl` by default; profile `vileon` stays the reference evaluation's and gives no article verdict), at one of two layers:

- **Layer 1, a pack without the article files** (0.3.2's `vileon-2.0.0+vbpl-8977887`, or one built without
  `--texts`): it cannot tell which articles changed, and says so. A citation of an article of a law that was partly
  changed by the date is a caution, `article_unverified` (`check` exits 0), naming the latest amending acts, instead
  of `ok`. An article numbered above the highest article of the law's list, in a law no act had amended by then, is
  `phantom_article`; a number missing from the middle of the list is treated as listed.
- **Layer 2, a pack with the article files**: the published `vileon-2.0.0+vbpl-8977887+art-705ade5` (Install, above),
  or one you build with `pack build --texts <dir>` (the amending documents' texts, Hugging Face
  `tmquan/thuvienphapluat-vn-vbpl` at a pinned commit: a 2.8 GB download, then about 7 minutes and 1.36 GiB of memory
  for the build): where the amending acts were read in full, it tells which articles, clauses and points still hold
  (`ok`), were repealed (`article_repealed`, stale), amended (`article_amended`, a caution) or added later
  (`phantom_article` until then); `ValidityIndex.article_state` says it for one provision. Where it could not read an
  act in full, or the sources disagree on a date, it says so instead of guessing (`article_unverified`, naming the act).
  A change to Điều 1-5 of a regulation issued with a document ("Quy chế … ban hành kèm theo …") is a caution that names
  the regulation: the document's own articles share those numbers.

```bash
echo "Điều 6 Nghị định 100/2019/NĐ-CP" | vn-legal-validity check --on 2025-06-01 --pack vileon-2.0.0+vbpl-8977887+art-705ade5
# article_repealed   Điều 6 Nghị định 100/2019/NĐ-CP
#                    Điều 6 Nghị định 100/2019/NĐ-CP bị bãi bỏ từ 2025-01-01 (Điều 52 Nghị định 168/2024/NĐ-CP).
# then the repair prompt; exit 1. `state` says the decree itself is in force (partly amended).
# On the 0.3.2 pack (no article files) the same citation is article_unverified, naming the three amending acts; exit 0.
```

**Coverage is partial.** In the 2026-12 build, 2,595 of the 8,057 documents in force and partly changed on 2026-12-09
(32.2%, about a third) are known article by article (laws and codes 36.6%, decrees 38.3%, circulars 31.8%, decisions
33.3%), and 10,825 of the 26,119 amending pairs (41.4%) are read completely; citations into the others stay cautions.
Checked against the sources, 578 of 586 audited verdicts on real data are right or a caution (0.986 [0.973, 0.993],
Wilson 95%), among them a verified `ok` 62 of 62 and `article_repealed` 142 of 144 (docs/design.md §11.4). A verified
`ok` rests on the rules parser's recall: an amendment written in a form it does not recognize is not seen
(docs/design.md §11.6). An act stored as several pack documents (a ViLeOn document and vbpl.vn records) is one act:
cited by number it resolves to the act.

**The pack with the article files is published** (`vileon-2.0.0+vbpl-8977887+art-705ade5`, Install above). It keeps only
numbers, operation codes, dates and ids derived from the texts, never their text: the dataset card licenses its
metadata under CC BY 4.0 and the document bodies are © thuvienphapluat.vn (NOTICE.md). Data, semantics, numbers and
limits: docs/design.md §11.

## Adapters (extras)

| Where it plugs in | Use | Recipe |
|---|---|---|
| Any agent, an MCP knowledge hub | `vn-legal-validity mcp --pack <pack>` (stdio) or `--http --port 8765`: 7 tools (check_validity, find_successors, amendment_history, resolve_reference, annotate_results, check_citations, pack_info) | [docs/recipes/mcp.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/recipes/mcp.md) |
| LangChain v1 / Deep Agents | `create_deep_agent(..., middleware=[ValidityMiddleware(index, search_tools={"search_law"}, on_stale="repair")])`: badges on search results, the final answer checked, at most one repair turn | [docs/recipes/deep-agents.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/recipes/deep-agents.md) |
| Milvus (incl. GPU / cuVS indexes) | `enrich(rows, index, ref_of)` at indexing time, `filter_expr("2026-12-09")` at query time, `changed_rows(index, since)` to refresh | [docs/recipes/milvus.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/recipes/milvus.md) |
| Any stack (REST) | `vn-legal-validity serve --pack <pack>`; `deploy/Dockerfile` (runs as any UID, pack at `/packs/current`); `deploy/helm/vn-legal-validity` | [docs/recipes/rest.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/recipes/rest.md) |
| Answer banks, caches, a customer's corpus | `vn-legal-validity audit answers.jsonl`, `coverage documents.csv --number-col ...`, `changes --since ...` (aggregates only; no answer or document text leaves) | [docs/recipes/audit-coverage.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/recipes/audit-coverage.md) |
| Lists, counts and joins over many documents (SQL) | `vn-legal-validity mcp --pack <pack> --query [--kg <DIR>]` adds `describe_kg` and `query_kg`; in process, `kg_tools(KGStore.open(index))` | [docs/recipes/query.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/recipes/query.md) |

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

## Measured (2026-12-09)

- Coverage: the 0.3.2 pack `vileon-2.0.0+vbpl-8977887` holds 169,632 documents (ViLeOn 40,816 central + vbpl.vn,
  incl. local); ViLeOn's data alone leaves 70.2% of its documents' validity unknown. 0.3.2 reads that pack as
  unknown for 6.4% of all documents and 18.8% of ViLeOn's, with 1,168 `conflict`. 0.4.0's pack of the same sources
  (`vileon-2.0.0+vbpl-8977887+art-705ade5`: 169,634 documents, with the document links and the article files) reads
  unknown for 6.2% of all documents (10,503) and 17.6% of ViLeOn's (7,189), with 2,784 `conflict`, 1,615 of them a
  vbpl.vn repeal link that contradicts an in-force status (a caution, never `ended`: docs/design.md §5.3). 194 number
  matches whose issue years differ are kept out of the crosswalk.
- Conformance: profile `vileon` equals the reference evaluation on every document on seven dates (0 mismatches), and 0.4.0
  answers it as 0.3.2 did on every surface: 5,701 of 5,701 outputs of the library, the CLI, MCP, REST, LangChain and
  `audit` identical.
- Service: 314-317 MiB resident once settled (337-338 MiB with the article files); the smallest memory limit that
  serves is 416 MiB, 512 MiB is recommended (docs/requirements.md, measured 2026-12-12 in Linux containers on a host
  whose transparent-huge-page mode is `always`). One process serves `/v1/state` at 2,295 requests/s (p99 7.5 ms) and
  `/v1/check` at 1,003 requests/s (p99 13.4 ms) with 8 clients; the container runs as an arbitrary UID in group 0.
- Tests: the full suite and the notebooks run on synthetic data (adapters included); the findings of an
  independent code review, of edge-case reviews and of real-data audits are fixed, each with a test, or
  listed as limits (docs/design.md §11.6).

## Production

- Runbook: [docs/production.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/production.md) (deploy, configuration, security, monitoring, pack refresh and
  rollback, capacity).
- `vn-legal-validity doctor` checks an installation and its pack; `pack pull` installs a published, verified pack (`pack archive` writes one's release files for a static host or an offline copy);
  `pack diff` reviews a rebuilt pack before rollout; `audit-pack` measures accuracy with a human reviewer.
- REST and MCP over HTTP take bearer tokens; probes and `/metrics` stay open (docs/recipes/rest.md).

Status: 0.5.0. Design: [docs/design.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/docs/design.md). Data notices: [NOTICE.md](https://github.com/hoangtuanvu/vn-legal-validity/blob/main/NOTICE.md).
Nothing here is legal advice.
