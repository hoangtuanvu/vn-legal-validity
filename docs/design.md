# vn-legal-validity: design (v0.1, 2026-12-09)

The validity layer for Vietnamese legal AI: for a document and a date, is it in force, what replaced it, and do an
answer's citations hold up. Deterministic: no LLM, no network at run time.

## 4. Data pack

A directory `<packs>/<name>/` (default `~/.cache/vn-legal-validity/packs`, or `VN_LEGAL_VALIDITY_PACKS`):

| File | Rows | Columns (minimum) |
|---|---|---|
| `manifest.json` | – | name, format_version 1, built_at, builder_version, profiles, snapshots {vileon, vbpl}, sources [{name, dataset, revision, licence, attribution, input sha256}], files {name: sha256}, evidence_included |
| `documents.parquet` | ViLeOn ∪ vbpl (no translations) | doc_id, source, vileon_id, vbpl_id, number, number_key, doc_type, issuer, scope (central/local), title, label, issue_date, effective_date, vileon_expiry_date, vileon_validity, vileon_status_text_conflict, vbpl_status, vbpl_end_date |
| `events.parquet` | change events | event_id, source, kind, acting_doc_id, affected_doc_id, effective_date, evidence (null unless --evidence) |
| `articles.parquet` | ViLeOn articles | article_id, doc_id, article_no (`heading` is kept empty) |

- `doc_id`: ViLeOn's id for ViLeOn documents (matched vbpl rows are attached through `vbpl_id`), `vbpl:<id>` for
  vbpl-only documents.
- Crosswalk as in Phase 0: number key + issue date, else a key unique on both sides; never a fuzzy match.
- vbpl relationships become events only for kinds whose direction is verified: on the pairs ViLeOn also knows,
  the mapped direction must agree ≥ 95% (report the table of kinds, counts and agreement in the pack manifest).
- Names: `vileon-2.0.0+vbpl-8977887` (both sources). Build: `vn-legal-validity pack build --vileon <build/kg>
  [--vbpl <dir with metadata.parquet, relationships.parquet>] [--evidence] --out <packs>`.

## 5. Core contract and semantics

Types: `src/vn_legal_validity/types.py` (contract v0.1); `ValidityIndex` implements `ValidityIndexProtocol`.

### 5.1 Profiles

- `vileon`: ViLeOn facts only, with the reference evaluation's rules verbatim (the reference evaluation's `kg.py`: `end_date`, `doc_state`,
  `in_force`, `successors`, `current_successors`, `amendments`, `validity_text`, `resolve_number`,
  `resolve_document`; the reference evaluation's `tools.py` badge). Conformance-locked to the reference evaluation (§8).
- `vileon+vbpl` (default when the pack has vbpl): §5.3.

### 5.2 Dates

`on` accepts `YYYY-MM-DD` or `D/M/YYYY` (the reference evaluation's `tools._norm_date`); default today. A dateless status from a
source applies from that source's snapshot on (as the reference evaluation does for ViLeOn). `stale_data` is true when `on` is
more than 30 days after `data_as_of`.

### 5.3 Fusion precedence (profile `vileon+vbpl`)

Facts per document: V (ViLeOn, as of 2026-11-08) and B (vbpl, as of 2026-08-08). Evaluate in order:

1. `issue_date` = V or else B; `on` < issue → `not_issued`. `effective_date` = V or else B; `on` < effective →
   `forthcoming`.
2. End candidates: V_end (the reference evaluation's `end_date`: curated expiry, else consistent dated superseding events);
   B_end (`vbpl_end_date` when B status is Hết hiệu lực toàn bộ / Không còn phù hợp); B dateless end (same
   statuses without a date, applies from B's snapshot); B suspended (Ngưng hiệu lực, dateless).
3. In-force claims: V in force at its snapshot (the reference evaluation's in-force set; `presumed_in_force_amended` counts as a
   presumption, not a claim); B in force at its snapshot (Còn hiệu lực, Hết hiệu lực một phần, Ngưng hiệu lực một
   phần; the partial ones set `partial`).
4. Decide for `on` ≥ start:
   - an end E ≤ `on` and an explicit in-force claim from the other source at a snapshot ≥ E → `conflict` (both
     sources in `sources`); a presumption never creates a conflict, it loses;
   - a V dated end after B's snapshot beats B's "in force" (B could not know): no conflict;
   - else an end ≤ `on` → `ended` (`suspended` for a suspension);
   - else an in-force claim, or a known end after `on` with a known start → `in_force`;
   - else `unknown`.
5. ViLeOn's own `status_text_conflict` stays `conflict` as in the reference evaluation.

Every row of this table gets a synthetic test. The pack builder reports per-state counts on 2026-12-09 for both
profiles and 20 example conflicts with their sources.

### 5.4 Resolution

`resolve(ref, on=None, issuer=None)`: number key → candidates across both sources (deduplicated by the crosswalk);
narrow by document type named in the text, issue date or year, issuer (argument, or "của <cơ quan>" / issuer code
in the number), and title for title-only references (the reference evaluation's `resolve_document`). Still more than one →
`Resolution(None, "number_ambiguous", candidates)`. Local numbers (QĐ-UBND, NQ-HĐND) are usually ambiguous without
an issuer: adapters pass the issuer the customer's corpus knows.

### 5.5 annotate / order

`annotate(hits, on, ref_of=None, policy)`: `ref_of(hit)` returns a pack doc_id, a reference string, or
`(reference, issuer)`; default: `vv_doc_id` (the only field read as a pack id), else `ref`/`reference`/`number`/
`so_ky_hieu`, else the title. A customer's own `doc_id` is never read: ViLeOn's ids are numeric strings, and so are
many chunk ids. Badge = `[Hiệu lực tại {on}: {text}]` (the reference evaluation); unresolved: `[Hiệu lực tại {on}: không xác định
được văn bản]`; ambiguous: `[Hiệu lực tại {on}: số hiệu trùng nhiều văn bản, cần cơ quan ban hành]`. `demote` is a
stable partition (ended / not_issued / suspended last), `filter` drops them; forthcoming, unknown and conflict stay.

### 5.6 check_answer / repair_prompt

Port the reference evaluation's `citations.py` (`extract_text_citations`, `answer_citations`). For each cited document (and
article): resolve with the date, state on `on`, flag (types.Flag); `phantom_article` when the pack lists the
document's articles (any segment, annexes included), the number is absent and the document has no amendment events;
`suggestion` names the successors in force on `on`, else the latest one with its state. `repair_prompt(report)`:
one Vietnamese instruction to revise the answer to the law in force on `on` (or to say why the old law still
governs a past event), listing each stale citation and its successor; None when the report is ok.

### 5.7 changes_since

Events with `effective_date` in [since, until] from both sources (vbpl replacement/repeal events take the affected
document's end date). For cache invalidation and answer-bank audits.

## 6. Adapters (extras; the core never imports them)

- **mcp** (`vn-legal-validity mcp [--http --port]`): tools `check_validity(reference, date?)`,
  `find_successors(reference, date?)`, `amendment_history(reference, after?, until?)`, `resolve_reference(reference,
  issuer?)`, `annotate_results(results, date?)`, `check_citations(answer, date?)`, `pack_info()`. Vietnamese
  descriptions; stdio and streamable HTTP.
- **server** (`vn-legal-validity serve`; bearer-token auth, `/livez`, `/readyz`, `/metrics`, hot reload since 0.2.0,
  see docs/production.md): FastAPI `/healthz`, `/v1/pack`, `/v1/resolve`, `/v1/state`, `/v1/annotate`,
  `/v1/check`, `/v1/changes`; `deploy/Dockerfile` (slim, non-root, group-0 readable for OpenShift, pack mounted at
  `/packs` or baked by build arg); `deploy/helm/vn-legal-validity` (no fixed runAsUser, probes, resources, pack from a
  PVC or an init container that verifies sha256).
- **milvus**: `validity_fields()` (`vv_doc_id`, `vv_valid_from`, `vv_valid_to` as yyyymmdd ints, 0 = none or
  unknown), `enrich(rows, ref_of)`, `filter_expr(on, keep_unknown=True, keep_conflicts=True)` that hides documents
  known ended, suspended or not issued on `on`, and `changed_rows(since)` for refresh; expression semantics tested in
  Python, and against milvus-lite when it is installed.
- **langchain** (`ValidityMiddleware`, LangChain v1 / Deep Agents): `wrap_tool_call` appends the validity of the
  documents a search tool returned (structured artifact via `ref_of`, else references extracted from the text);
  `after_agent` runs `check_answer` on the final answer, stores the report in state and, per `on_stale`
  (`report` | `append_note` | `repair`), adds a Vietnamese note or sends one repair turn. Contract tests with a fake
  chat model; a Deep Agents smoke test when deepagents is installed.

## 7. CLI

`pack build|info`, `selftest`, `state`, `resolve`, `check`, `audit` (JSONL answers → flags + stale-citation rate,
the reference evaluation's definition: among answers that cite something), `coverage` (CSV/Parquet/JSONL of a customer's
documents → resolved, ambiguous, known-state shares by type; runs on the customer's side), `changes`, `serve`, `mcp`.

## 8. Tests, conformance, performance

- Synthetic data only (hand-made tables in `tests/`); never TVPL question, answer or article text, never real
  evidence sentences. No network, no API keys.
- Conformance: profile `vileon` is checked against the reference evaluation on the real KG (every document on
  seven dates, successors, a 5,000-reference resolution sample); that check is not part of this repository.
- Performance (M-series laptop): load the fused pack < 3 s; `state` < 50 µs; `annotate` of 10 hits < 5 ms p99;
  `check_answer` on 2,000 characters < 10 ms (`bench/latency.py`).

