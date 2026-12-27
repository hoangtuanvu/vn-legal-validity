# vn-legal-validity: design (v0.1, 2026-12-09)

The validity layer for Vietnamese legal AI: for a document and a date, is it in force, what replaced it, and do an
answer's citations hold up. Deterministic: no LLM, no network at run time.

## 4. Data pack

A directory `<packs>/<name>/` (default `~/.cache/vn-legal-validity/packs`, or `VN_LEGAL_VALIDITY_PACKS`):

| File | Rows | Columns (minimum) |
|---|---|---|
| `manifest.json` | – | name, format_version 1, built_at, builder_version, profiles, snapshots {vileon, vbpl}, sources [{name, dataset, revision, licence, attribution, input sha256}], files {name: sha256}, evidence_included |
| `documents.parquet` | ViLeOn ∪ vbpl (no translations) | doc_id, source, vileon_id, vbpl_id, number, number_key, vbpl_key, doc_type, title, title_core, issuer, scope (central/local), vileon_issue_date, vileon_effective_date, vileon_expiry_date, vileon_validity, vileon_status_text_conflict, vbpl_issue_date, vbpl_effective_date, vbpl_end_date, vbpl_status |
| `events.parquet` | change events | event_id, source, kind, acting_doc_id, affected_doc_id, effective_date, evidence (null unless --evidence), relationship (vbpl.vn's relationship name, or null) |
| `articles.parquet` | ViLeOn articles | article_id, doc_id, article_no, segment, heading (kept empty), position |
| `article_events.parquet` (optional, `--texts`; §11) | article-level changes | change_id, acting_doc_id, affected_doc_id, article_no, clause, point, op (amended, added, repealed, wording), effective_date, acting_article_no, method; optional Booleans `attached` (a unit of a regulation issued with the affected document, §11.1), `narrowed` (a change that covers part of the unit only, §11.1) and `evidence_only` (a change no document-level event links: evidence, never a change, §11.1), and `uncertain_from` (Utf8 `YYYY-MM-DD` or null: the earlier of two dates the sources give, §11.1). A missing column or a null value reads as false (none) |
| `amendment_parses.parquet` (optional, `--texts`; §11) | amending pairs | acting_doc_id, affected_doc_id, status (parsed, partial, no_items, no_text, unresolved), n_changes, method |
| `document_links.parquet` (optional; §5.3) | vbpl.vn "Bãi bỏ" links no event accounts for | acting_doc_id, affected_doc_id, relationship ("Bãi bỏ"); written when the build keeps one |

- The two article-level files come together. When present, the manifest lists them in `files` (checksummed like the
  others), adds a `texts` source (dataset, revision, licence, attribution, each shard's sha256) and
  `stats.articles`, and the name gets `+art-<revision[:7]>`. The document links come with any build that has
  vbpl.vn's relationships (`stats.document_links`: `relationships`, `rows`, `kept`, `with_event`, `affected_ended`,
  `dropped_lower_rank`, `unknown_document`, `self`; the 2026-12 inputs: 32,479 rows, 2,657 kept); an overlay copies
  them from its base, and a rebuild without links removes a stale copy. `format_version` stays 1: a reader that does
  not know the files reads the pack as before (the released 0.3.2 answers byte for byte the same on the 2026-12
  build with and without its links); profile `vileon` never reads the links.
- The manifest's only run-dependent value is `built_at`: two builds of the same inputs give the same manifest
  otherwise. Its `state_counts` are the builder's: an older reader answers with its own rules and may count
  differently (0.3.2's `pack info` prints the 0.4.0 builder's counts, which 0.3.2's own answers do not reproduce).

- `doc_id`: ViLeOn's id for ViLeOn documents (matched vbpl rows are attached through `vbpl_id`), `vbpl:<id>` for
  vbpl-only documents.
- Crosswalk as in Phase 0: number key + issue date, else a key unique on both sides; never a fuzzy match. The
  unique-number stage (the issue days differ or one is missing) leaves two documents apart when the sources show two
  acts: a number without a type code (…/QH12) whose two documents name two type families (a law and a resolution),
  or titles that share at most half of their subject words. On the 2026-12 inputs this refuses 21 of the 463 such
  pairs, each two acts by the documents' own text headers; the ViLeOn document keeps its own facts and the vbpl.vn
  row becomes its own document (`stats.crosswalk.rejected_type_mismatch`, `rejected_title_mismatch`). The same-day
  stage is trusted with the types and titles as given.
- A vbpl.vn number written with its label ("Số: 923/2016/QĐ-UBND", "Số hiệu: …") is keyed without it (`vbpl_key`), so a
  text's number and the crosswalk find it; the number shown keeps vbpl.vn's spelling. When vbpl.vn keeps one act twice,
  as a labelled and an unlabelled record, the unlabelled one pairs with the ViLeOn document. Against the 0.3.2 pack,
  19 vbpl.vn records now live inside their ViLeOn documents (`pack gate` counts them as removed documents; a consumer
  that stored `vbpl:<id>` ids refreshes them with `pack diff --changed-ids`, docs/updates.md §6).
- vbpl relationships become events only for kinds whose direction is verified: on the pairs ViLeOn also knows,
  the mapped direction must agree ≥ 95% (report the table of kinds, counts and agreement in the pack manifest).
- Names: `vileon-2.0.0+vbpl-8977887` (both sources), `vileon-2.0.0+vbpl-8977887+art-705ade5` (with the article
  files). Build: `vn-legal-validity pack build --vileon <build/kg> [--vbpl <dir with metadata.parquet,
  relationships.parquet>] [--texts <tmquan/thuvienphapluat-vn-vbpl snapshot dir> [--texts-revision <rev>]]
  [--evidence] --out <packs>`; an adopter's overlay adds `+meta-<digest[:7]>` (docs/metadata-source.md).

## 5. Core contract and semantics

Types: `src/vn_legal_validity/types.py` (contract v0.1); `ValidityIndex` implements `ValidityIndexProtocol`.

### 5.1 Profiles

- `vileon`: ViLeOn facts only, with the reference evaluation's rules verbatim (the reference evaluation's `kg.py`: `end_date`, `doc_state`,
  `in_force`, `successors`, `current_successors`, `amendments`, `validity_text`, `resolve_number`,
  `resolve_document`; the reference evaluation's `tools.py` badge). Conformance-locked to the reference evaluation (§8).
- `vileon+vbpl` (default when the pack has vbpl): §5.3.

### 5.2 Dates

`on` accepts `YYYY-MM-DD`, `D/M/YYYY` or `DD-MM-YYYY` (the reference evaluation's `tools._norm_date`); default today in Vietnam
(UTC+7). A dateless status from a source applies from that source's snapshot on (as the reference evaluation does for ViLeOn).
`stale_data` is true when `on` is more than 30 days after `data_as_of`.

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
6. **Beside the statuses** (0.4.0; the fused profiles only: profile `vileon` never reads any of it). Three rules weigh
   what the sources say beside the record statuses; none ever makes a document `ended` by itself.
   - **A repeal link.** A vbpl.vn "Bãi bỏ" relationship that no change event accounts for (`document_links.parquet`,
     §4) contradicts an in-force state that rests only on vbpl.vn's records (the record that speaks for vbpl.vn says
     "Còn hiệu lực"; ViLeOn is silent or says unknown and dates no end): from the acting act's effective date the
     document is `conflict`, its text says "bị bãi bỏ (toàn bộ hoặc một phần) bởi X từ D" and `sources` holds a
     vbpl.vn source with the field `relationship:Bãi bỏ`. Half of vbpl.vn's "Bãi bỏ" rows repeal a part of the act
     only, so a link is a caution, never an end. Not applied when ViLeOn or an adopter's metadata claims the document
     in force as of the link's date or later, when the record says partly ended, when an event of the acting act on
     this act says what the link means, when the date precedes the document's issue date or the acting act was issued
     before the document (another act of that number), or when the acting act was not in force itself on that date.
   - **An act that only amends an ended act.** An act whose recorded content only amends one act X (every amending
     event it makes targets X, it links no other act, and a title of its names X's number first after "sửa đổi" or
     "bổ sung", with X's issue date when the title dates it) reads `unknown` from X's dated end, with "chỉ sửa đổi,
     bổ sung X; X đã hết hiệu lực từ D", unless a source affirms it in force after that end (ViLeOn's explicit
     in-force status or an adopter's claim made later, an end of its own dated later, another act's change to it
     after that end) or one of its amendments of X is dated after X's end.
   - **A dateless end dated by an event.** An ended vbpl.vn record without an end date takes the earliest qualifying
     dated ending event (replaced, repealed, superseded) on any record of its act: vbpl.vn's events only (ViLeOn's
     speak through ViLeOn's own end), dated on or before vbpl.vn's snapshot, not before the act's issue date, from an
     act issued after it, and not before another act's amendment of it (an amendment on the same day does not count).
     The document is in force before that date and ended from it; dates that disagree leave `conflict` between the
     earliest and the latest; ViLeOn's own dated end wins. `end_date`, `state`, the successor walk and the suggestions
     use it.

   On the 2026-12 build, on 2026-12-09: 1,615 documents are `conflict` by a repeal link and 266 `unknown` as acts
   that only amend an ended act; the third rule dates the end of 2,094 documents, which changes the state of 1,899
   of them on 2019-01-01 (mostly `unknown` → in force or ended) and of none on 2026-12-09 (after vbpl.vn's snapshot a
   dateless ended record reads ended already). Checked against the acting acts' texts and the records of vbpl.vn and
   thuvienphapluat.vn, pooled: 118/121 = 0.975 [0.930, 0.992] (Wilson 95%); the repeal link 50/53 = 0.943 [0.846,
   0.981] (the wrong ones: a link to another province's act of the same number and year, a caution on an act still in
   force), the amends-only rule 15/15 = 1.000 [0.796, 1.000], the dated end 53/53 = 1.000 [0.932, 1.000]. A citation
   of such a document gets the reason in its suggestion: "Văn bản bị bãi bỏ (toàn bộ hoặc một phần) bởi X từ D theo
   vbpl.vn, trong khi các nguồn khác ghi còn hiệu lực: kiểm tra trước khi dẫn chiếu.", "Văn bản chỉ sửa đổi, bổ sung
   X; X đã hết hiệu lực từ D: kiểm tra xem văn bản còn được áp dụng hay không trước khi dẫn chiếu."

Every row of this table gets a synthetic test. The pack builder reports per-state counts on 2026-12-09 for both
profiles and 20 example conflicts with their sources.

### 5.4 Resolution

`resolve(ref, on=None, issuer=None)`: number key → candidates across both sources (deduplicated by the crosswalk);
narrow by document type named in the text, issue date or year, issuer (argument, or "của <cơ quan>" / issuer code
in the number), and title for title-only references (the reference evaluation's `resolve_document`). Still more than one →
`Resolution(None, "number_ambiguous", candidates)`. Local numbers (QĐ-UBND, NQ-HĐND) are usually ambiguous without
an issuer: adapters pass the issuer the customer's corpus knows.

In the fused profiles (0.4.0) a reference whose candidates are all documents of one act stored as several pack documents
(a ViLeOn document and vbpl.vn records the crosswalk could not pair, §11.7) resolves to the act: `doc_id` is its
canonical document, `method` ends in `_act_group` (`number_act_group`, `number+type_act_group`, …) and `candidates`
lists all its documents, canonical first. Candidates of two acts stay `number_ambiguous`. Profile `vileon` resolves as
the reference evaluation does.

A reference that names a provision ("Điều 6 Nghị định …", "khoản 2 Điều 5 …") is split in the fused profiles: the
document part resolves (CLI `resolve`, REST `/v1/resolve`, MCP `resolve_reference`) and `state`, `/v1/state` and MCP
`check_validity` add the provision's verdict. Profile `vileon` resolves such a reference whole on every surface, as
0.3 did.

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
governs a past event), listing each stale citation and its successor; None when the report is ok. Since 0.4.0 a
cited article of a document that applies is also judged at the article level in the fused profiles (§11); profile
`vileon` keeps exactly the rules above.

### 5.7 changes_since

Events with `effective_date` in [since, until] from both sources (vbpl replacement/repeal events take the affected
document's end date). For cache invalidation and answer-bank audits.

## 6. Adapters (extras; the core never imports them)

- **mcp** (`vn-legal-validity mcp [--http --port]`): tools `check_validity(reference, date?, issuer?)`,
  `find_successors(reference, date?, issuer?)`, `amendment_history(reference, date?, after?, issuer?)`,
  `resolve_reference(reference, date?, issuer?)`, `annotate_results(results, date?, policy?)`,
  `check_citations(answer, date?)`, `pack_info()` (arguments, limits and outputs: docs/mcp-tools.md). Vietnamese
  descriptions; stdio and streamable HTTP; `serverInfo.version` is the package's version.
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

Exit codes: 0 done; 1 a finding (`check`: a stale or phantom citation; `state`/`resolve`: the reference is not
resolved; `doctor`: not ready; `audit` reports rates and exits 0); 2 a usage error (a bad argument, an unreadable or blank date, no pack to load).
`check` prints cautions with their suggestion and exits 0 on them. Profile `vileon` names a cited article "Điều N"
(as 0.3); the fused profiles name the path ("khoản 2 Điều N"). Since 0.4.0 every one-shot command sets polars'
allocator to give freed memory back at once, as the services do (an operator's `_RJEM_MALLOC_CONF` wins), and on
Linux turns transparent huge pages off for its own process unless `VN_LEGAL_VALIDITY_THP=system` (docs/requirements.md
§2.6).

## 8. Tests, conformance, performance

- Synthetic data only (hand-made tables in `tests/`); never TVPL question, answer or article text, never real
  evidence sentences. No network, no API keys.
- Conformance: profile `vileon` is checked against the reference evaluation on the real KG (every document on
  seven dates, successors, a 5,000-reference resolution sample); that check is not part of this repository.
- Performance (M-series laptop): load the fused pack < 3 s; `state` < 50 µs; `annotate` of 10 hits < 5 ms p99;
  `check_answer` on 2,000 characters < 10 ms (`bench/latency.py`). Measured with 0.4.0 on the 2026-12 Layer-2 build
  (169,634 documents; 3 fresh processes on a shared Apple-silicon Mac): load 1.28-1.54 s, `state` p50 7.2-8.0 µs and
  p99 23.7-28.7 µs, `annotate` of 10 hits p99 0.167-0.186 ms, `check_answer` on 2,000 characters p99 2.79-4.64 ms:
  every target met. (An earlier 0.4.0 tree fused an act's facts on every call and missed the `state` target at
  87.1-96.5 µs p99; an act's facts are now computed once per act.)

## 11. Article-level validity (0.4.0)

Validity per document says `in_force` with `partial` for a partly changed law, so a citation of a repealed article
of it passed. Verified example: Nghị định 168/2024/NĐ-CP, Điều 52 ("Sửa đổi, bổ sung một số điều của Nghị định số
100/2019/NĐ-CP …"), khoản 8 điểm d repeals Điều 5 to Điều 11 of Nghị định 100/2019/NĐ-CP, in force from 2025-01-01.
On 2025-06-01, "Điều 6 Nghị định 100/2019/NĐ-CP" was `ok` (0.3); it is now `article_repealed`: "Điều 6 Nghị định
100/2019/NĐ-CP bị bãi bỏ từ 2025-01-01 (Điều 52 Nghị định 168/2024/NĐ-CP)." The decree itself stays `in_force` with
`partial`: the article level never treats a whole document as ended because some of its articles were repealed or
amended.

Everything in this section applies to the fused profiles (`vileon+vbpl`, the default, and the `+metadata` ones).
Profile `vileon` has no article level at all: no article verdict in `check`, `state`, MCP or REST, and
`article_state` raises `ValueError` (conformance with the reference evaluation, §5.1).

Two layers:

1. **Layer 1** (no article files, as in the 0.3.2 pack; no new data). A citation of an article of a document that is in
   force but was partly changed by the date is `article_unverified` (a caution) instead of `ok`; the caution names
   the five latest amending acts and their dates. The existence rule of §11.2 applies too: an article numbered above
   the highest article of the document's list, in a document no act had amended by the date, is `phantom_article`; a
   number missing from the middle of the list is treated as listed.
2. **Layer 2** (`pack build --texts`). The amending documents' texts are read article by article into the two
   article-level files of §4; the check, `state`, MCP, REST and `ValidityIndex.article_state` use them. A pack without
   them is answered at Layer 1.

The pack with the article files, `vileon-2.0.0+vbpl-8977887+art-705ade5`, is published (NOTICE.md); building one yourself
takes about 7 minutes and 1.36 GiB of memory with the 2026-12 inputs, after a 2.8 GB download of the texts (§11.4).

### 11.1 Data (Layer 2)

- **Texts.** `--texts DIR` is a snapshot of the Hugging Face dataset `tmquan/thuvienphapluat-vn-vbpl` (96 shards
  `documents-NNNNN-of-MMMMM.parquet`; `id` is the pack doc_id of a ViLeOn document; `vn_text` the raw, hard-wrapped
  text). `--texts-revision` is a commit (7 to 40 hexadecimal characters, either case; a branch or tag name is refused).
  With a snapshot folder it defaults to the folder's 40-hex name, and a revision given must be that name or a prefix of
  it; the pack records the revision in lower case (the folder's full name when there is one). Only the acting
  documents' texts are parsed, shard by shard, each dropped at once; a missing shard, a broken link or a shard that
  cannot be decoded stops the build with the shard's name.
- **Which text an amending act gets** (`stats.articles.texts.routes`): its own, by id (ViLeOn documents); else the
  text of the ViLeOn document of its act group (`by_twin`, §11.7); else the one text whose header (read from the first
  3,000 characters only: "Số: …" after the national motto, the issue date, the type line, the issuer lines) gives its
  number, issue date, type family and, for a local number, issuing body (`by_crosswalk`). Different texts that fit, a
  text two acts claim or another document's own text give no text (`ambiguous`). The pack keeps none of the header
  facts.
- **Parser** (`vn_legal_validity.amendments.parse_document`, method `amend-parse-v3`): rules only, no LLM, no I/O,
  deterministic. It reads amending articles ("Điều 52. Sửa đổi, bổ sung một số điều của Nghị định số …"): the heading,
  a chapter heading or the title names the target, an instruction that names its own document overrides it;
  numbered and lettered instructions (an unmarked instruction among a numbered item's lettered items stays in that
  item; old-style items "1- …", run-on items), passive and older active forms ("Khoản 2 Điều 5 được sửa đổi", "Điều 5
  sửa đổi như sau"), "Thay <unit> bằng …", "Hủy <units>", "Thay đổi (một số) cụm từ" (wording), unit lists and
  ranges (with or without "từ"), units shared by a list of articles ("điểm c khoản 4 của các Điều 6, 7"), article
  letters ("Điều 4A", "Điều 11.a"), an old lettered "khoản c" (the point c), upper-case point letters ("điểm Đ"),
  "Bổ sung Điều 28b vào sau Điều 28a" (Điều 28b added, Điều 28a unchanged), wrapped lists and wrapped repeal lines,
  headings run together with their first item, glued to the acting text's next heading or wrapped inside a place name
  before "ban hành kèm theo … số …", repeals and expiries in closing articles, and an instruction's own date where it
  is written ("Kể từ ngày …, bãi bỏ …", "… hết hiệu lực kể từ ngày …"). Quoted new text after "như sau:" is skipped,
  with or without its closing quote; an instruction hidden in unquoted new text ends it. Document numbers are read in
  lower case, with a code split by spaces, or with a hyphen or a space after the year; every Unicode space is a space
  and invisible format characters are removed first. The work stays linear in the text's length.
- **A change covers only what was read** (precision first). A repeal applies only to units the parser read in full.
  When the instruction's object holds anything else (content words or quoted text, a scope "đối với …", an exception
  "trừ …", another verb's clause, title words, a lower unit in a notation the parser does not read: Roman numerals,
  decimals, "Khoản 3,4", sub-points, "tiết", "khổ thứ"), the change is `amended` on the smallest unit read in full
  and flagged `narrowed`: a caution, never `article_repealed` of it. The same for additions: an addition the parser
  cannot confirm as a new unit ("Bổ sung thêm … vào khoản 3", a first clause "added" to an article, which rewrites it)
  is `amended`, never `added`; a later clause or a point stays `added`. A narrowed change is never a rewrite, so the
  same act's outright repeal of the unit wins (§11.2 rule 4).
- **Precision conventions.** One change per unit (article, clause?, point?); a parent that only introduces
  sub-instructions yields nothing itself; an added unit carries its own number; replacing, adding or dropping words is
  `wording`. "Một phần" before a document weakens none of the units it lists; units an exception spares are no change,
  in mid-sentence too ("… thay thế Quyết định số X …, trừ điểm d khoản 3 Điều 1"); units, verbs and places that a cited
  document's title describes ("về việc sửa đổi, bổ sung … tại Điều 1 Nghị quyết số …", provincial issuers, closing
  articles' sentences included) are no change; a section or chapter right after an article list only locates it;
  the acting text's own closing article, even swallowed by an open quote, is never an instruction.
- **Reason codes.** An instruction that yields no change gets one: `annex`, `section`, `chapter`, `no_unit`,
  `no_target_doc`, `self_reference` ("của Luật này"), `whole_document`, `ambiguous`, `unknown_verb`, `unrecognized`
  (the recall guard: a line with an amending verb next to a unit that the parser does not read, outside new text) and
  `renumbered` ("Chuyển khoản 11 thành khoản 10", "Điều 9 nay là Điều 10", or a closing "Đánh số lại tương ứng Điều 5
  và Điều 6"; the change model has no renumbering, so no repeal stands in an article whose numbers move or whose number
  a moved one takes). A chapter or section named as an object records `chapter` or `section` even beside units that
  were read, and a document a text repeals or replaces in full outside its amending articles records `whole_document`.
  Any reason makes the pair `partial`. Packs made with `amend-parse-v1` may also count `attached_regulation`, which
  later versions no longer emit.
- **Regulations issued with a document.** A unit of a "Quy chế / Điều lệ / Quy định / Quy trình / Chế độ … ban hành
  kèm (theo) <X>" (named right after the units, by the article heading, a chapter heading or the title; the name may
  hold ";" or quotes and run up to 400 characters, and annexes may be listed with the units) is a change of X with
  `attached` true, at every article number; so is a unit of X named with X's title when that title says X issues a
  regulation with articles of its own ("… ban hành Quy chế / Quy định / Điều lệ / Quy trình / Nội quy …"), while a unit
  placed in the decision itself by its bare type ("Sửa đổi Điều 3 Quyết định, như sau") stays the decision's own. The
  regulation's Điều 1-5 share their numbers with X's own first articles; §11.2 rule 8 says what a reader does with
  them. A law named inside a regulation's own name ("Quy định chi tiết … của Luật Nhà ở … ban hành kèm theo Quyết định
  số Y") is a word of the name, never the target.
- **The text's own effect date.** The parser reads the acting text's whole-document effect sentence ("<loại văn bản>
  này có hiệu lực (thi hành) (kể) từ ngày …": the main date, never an exception's; a council's "… đã được … thông qua
  ngày … và có hiệu lực từ ngày …" gives the second date; a sentence that PDF extraction cut apart, "có hi ệu lực …",
  still reads) as `ParseResult.effective_from`. An exception that names this text's own amending unit dates that
  change ("(được sửa đổi, bổ sung tại khoản 2 Điều 1 của Thông tư này)").
- **Keeping rule** (precision first): a parsed change is kept as a change only when its target resolves to a pack act
  (by number key, then issue date, type, and the acting document's event links; a target named without a number only
  among the acts the acting document's events link) and a document-level change event (any kind, either source) links
  the acting act to it. A change whose target resolves but that no event links is kept as an evidence row
  (`evidence_only`): never a change, never counted among the changes or in coverage, never deciding a verdict; it only
  withholds a verified ok (§11.2 rule 3). It is left out instead when the text's own facts name another document: an
  issue date written more than 31 days from every issue date of the act, a type of another family, a linked record
  whose "Số:" label had hidden its number, or a local number of another issuing body when the acting act predates the
  province mergers of 2025-07-01 (`stats.articles.evidence_only.contradicted`). Every other dropped change is counted
  in `stats.articles` (unanchored, unresolved, self, duplicate, invalid; a parser's reason that is not a code counts as
  `invalid_reason`); nothing is dropped silently. The builder's duplicate key includes `attached` and `narrowed`, so a
  regulation's Điều 2 and the document's own Điều 2 are both kept. Amending links whose acting act was issued before
  the document are kept and counted (`stats.articles.amending_issued_earlier`); the index decides (§11.2 rule 1).
- **Effective date** of a change: the instruction's own date; else, when the acting text gives its own effect date
  and it differs from the acting document's effective date (ViLeOn's, else vbpl.vn's; for an act with neither, its
  issue date), the later of the two, with the earlier as `uncertain_from` (§11.2 rule 3 reads the window between them
  as a caution); else the acting document's effective date; else none.
- **Acts the data cannot show were issued.** The build counts the acting documents none of whose records has an issue
  date in any source (`stats.articles.acting_without_issue_date`: documents, those with changes, their changes and
  evidence rows); such an act may be a draft. §11.2 rule 1 says what the index does with them.
- **Target-less instructions.** An instruction whose target the parser lost (`no_target_doc`, or a reason under a
  target with neither number nor title) makes every pair of its acting act at most `partial`: any of the act's other
  targets may be the lost one (`stats.articles.target_less`: instructions, texts, pairs capped).
- **Coverage** (`amendment_parses`): one row per (acting, affected) pair with a document-level amending event (kinds
  amended, partially_repealed, partially_expired; either source) or kept changes. `parsed`: instructions were found
  for this target and all became changes, and no instruction of the text lost its target; `partial`: some did not
  (a reason, a chapter, a section, the whole document), or the act has a target-less instruction; `no_items`: a text,
  nothing for this target; `no_text`; `unresolved`: the parser's targets were other documents. A pair inside one act
  is skipped; evidence rows never make or change a pair.
- Only numbers, operation codes, dates, the three flags and pack ids reach the pack; `pack publish` and `pack gate`
  check every value's form, the columns and types, and that no other text travels (docs/release.md).
- `stats.articles` (the manifest) counts changes only in `changes`, `by_op`, `attached` and `narrowed`, and apart from
  them `evidence_only` (`rows`, `pairs`, `by_op`, `duplicate`, `contradicted`), `effective_from` (`texts`, `invalid`,
  `agree`, `text_later`, `text_earlier`, `dated_by_text`, `changes`, `acting_documents`, `evidence_rows`),
  `acting_without_issue_date` and `target_less`.

### 11.2 Semantics (`ValidityIndex.article_state` and the check)

A unit is (article a, clause c?, point p?); (a) ⊇ (a, c) ⊇ (a, c, p), and a point directly under an article is
contained only by the article. A change is relevant to a cited unit U when its unit contains U (ancestor or self) or
is a part of it. The evaluation applies these rules in order; the same rules answer at Layer 1, where every amending
act is a gap.

1. **Amending acts by the date:** document-level events of amending kinds on any document of the act (§11.7), not
   from the act itself, and not from an act issued and in effect before the document (vbpl.vn records some links the
   wrong way round; either side's issue date can be a typo, so the act's latest date, the year its number gives
   included, must precede the document's earliest). An undated event is placed at its act's effective date (ViLeOn's,
   vbpl.vn's or an adopter's), else its issue date; with neither it cannot be placed. **An act the data cannot show
   was issued** (none of its documents has an issue date in any source; it may be a draft) never decides: its changes
   effective by the date are doubts, as an unplaceable change is (the unit is `unverified`, never `repealed`,
   `not_yet` or `absent`), it never takes part in an instant (rule 4), a later change of it is ignored, and the line
   names it: "… (Điều 2 <act>, chưa có số hiệu và ngày ban hành trong dữ liệu, có thể là dự thảo); dữ liệu chưa cho
   biết …" ("chưa có ngày ban hành trong dữ liệu" for a numbered act). The document level is unchanged.
2. **Coverage, from the data alone:** gaps are amending acts not known article by article (no `parsed` row for the
   act, or not placeable); a partial status that no amending event explains (vbpl.vn "Hết hiệu lực một phần", ViLeOn
   `in_force_amended`) is unexplained. Complete = no gap, nothing unexplained, no unplaceable relevant change.
3. **Changes:** the act's rows, each placed at its own date, else its act's effective date, else its issue date;
   rows from an act issued and in effect before the document are left out. Rows of the regulation issued with the
   document (`attached`) at an article number ≤ `ATTACHED_OWN_MAX` (5) are set aside for rule 8. **Two dates:** on
   dates in [`uncertain_from`, `effective_date`) a change is a doubt like an undated one (a repeal makes the unit
   uncertain; an amendment or an addition is a caution); before `uncertain_from` it is a later change (an addition is
   `not_yet`); from `effective_date` it is certain; its line names both dates ("từ 2025-10-31 hoặc từ 2026-01-01
   (Điều 1 …)"). **Evidence rows** (`evidence_only`) decide nothing and are never listed among the changes; from
   their date (or undated) they turn a verified `in_force` of the unit they touch (an ancestor or a part of it), or of
   every unit of the document when their own unit cannot be placed (not an addition and not in the article list),
   into `unverified`, with the line "<X> có nội dung bãi bỏ Điều 82 <Y> từ D, nhưng dữ liệu chưa ghi nhận <X> là văn
   bản sửa đổi <Y>". An answer that names such an act accounts for its amendments, never for its repeals.
4. **Fate:** the relevant changes, instant by instant (one date and acting issue date; between two acts of one date
   the later-issued one decides). A repeal of U or of a unit containing it kills U; a later change to a part of U, or
   a non-repeal change to the repealed unit or a unit inside it that contains U, brings it back; rewording a unit
   that contains the repealed one, or the repealing act's own change to such a unit, does not. One act that rewrites a
   unit and repeals it (the repeal of the replaced text) leaves it amended; a `narrowed` change is no rewrite, so the
   same act's outright repeal of the unit wins (its line says "đã được sửa đổi, bổ sung hoặc bãi bỏ một phần" when it
   stands alone); a wording sweep never absorbs a repeal.
   Two acts of one date and one issue date that disagree, one act repealing a unit and parts of it at once, or a
   repeal or reviver whose date cannot be placed make the fate uncertain. Dead → `repealed`; alive → `amended`;
   uncertain → `unverified`.
5. **Existence** of U's article (when no change touched U by the date): `listed` in the document's article list (any
   document of the act); `gap`, a plain number below the highest of a list that starts at Điều 1 or 2 (the text has
   it, the list missed it); `suffix`, a lettered number on a listed base ("Điều 4a"); `unlisted`; unknown when the
   pack lists no articles for the act.
6. **`not_yet`:** the first later change to U or a unit containing it adds a new unit (an unlisted or lettered
   article, or any clause or point); an `added` change to a unit the original has is content, never `not_yet`.
7. **Otherwise:** `unlisted` → `absent` when coverage is complete and no change names the article, else `unverified`;
   an article that only the regulation issued with the document names is said to be the regulation's; `suffix` →
   `unverified`, never `absent`; `listed`, `gap`, unknown → `in_force` when complete or when the document was never
   partly changed, else `unverified`. No text ever says the original lacks a `gap` or `suffix` article.
8. **The regulation issued with the document:** an `attached` change effective by the date to an article ≤ 5
   never decides `repealed` and never yields `absent` or `not_yet`; it adds one line, "Điều N của văn bản ban hành kèm
   theo <X> <what changed>; cần xác định Điều N được dẫn chiếu là của chính <X> hay của văn bản ban hành kèm theo", and
   the state is `unverified` (a caution). The line never says the document's own article is unaffected: a decision's
   title that issues a regulation marks units attached by rule, and the change may be the decision's own. Above Điều 5
   an attached change counts as any other. Attached changes are recorded changes for coverage.
9. **The document first:** not in force on the date → `not_applicable`, with a line per document state, and the
   document-level flag decides; `absent` and `not_yet` still give `phantom_article` for a document in an `unknown`
   state or in `conflict`.

`ArticleValidity` is the data's answer: the state, the relevant changes (`ArticleChange`: acting document and its
article, unit, operation, date, `attached`), `complete`, the amending documents not known article by article
(`unparsed`) and one Vietnamese line. `article_changes(doc_id, acting_doc_id=, until=)` lists the changes of an act;
`article_coverage(doc_id, acting_doc_id)` says how one amending act is known. A third-party index implements
`ArticleIndexProtocol` (`article_state`, `article_changes`, `article_coverage`) to get article lines in the adapters;
`ValidityIndexProtocol` keeps the members of 0.3.

### 11.3 Flags and consumers

| Article state | Flag | Kind |
|---|---|---|
| `in_force` | `ok` | |
| `repealed` | `article_repealed` | stale (`ARTICLE_STALE_FLAGS`; `CitationReport.stale`; `check` exits 1; named in `repair_prompt` with the repeal that ended it and its date) |
| `amended` | `article_amended` | caution (`CAUTION_FLAGS`; `CitationReport.cautions`) |
| `unverified` | `article_unverified` | caution: partly changed and not known article by article; a repeal the data cannot order; a change of an act the data cannot show was issued, or between two dates the sources give (rules 1, 3); a change no event links (an evidence row, rule 3); or a change to the regulation issued with the document (rule 8) |
| `absent`, `not_yet` | `phantom_article` | as in 0.3 (`not_yet` says from when the article exists) |

- `STALE_FLAGS` (the document-level stale-citation metric) is unchanged; `CitationReport.ok` still means no stale and
  no phantom citation; cautions never ask for a repair and `check` exits 0 on them.
- **Acknowledged amendments.** When the answer says right after the citation that the provision was amended by a
  document ("(được sửa đổi, bổ sung bởi <văn bản>)", "(được bổ sung bởi …)", ", đã được sửa đổi theo …", "(sửa đổi,
  bổ sung năm 2017)", also after a law named "… năm 2017"), the acknowledgment changes only the flag and the
  suggestion: an amended unit whose every change is by an acknowledged act is `ok`, and gaps the answer acknowledges
  no longer make a caution. The `ArticleValidity` stays the data's. A repeal, an uncertain fate, a doubt (an act
  without an issue date, a change between two dates), an evidence row's repeal, an unlisted or lettered article and
  an attached change are never excused.
- **An answer that states the repeal** ("Điều 6 … đã bị bãi bỏ từ …", "(đã bị bãi bỏ)", ", nay đã bị bãi bỏ", "hết
  hiệu lực từ …", or the repealing act cited in the same sentence after a transition word) gets `superseded_mention`,
  not `article_repealed`; MCP and the LangChain note label it "câu trả lời đã nêu rõ điều, khoản này đã bị bãi bỏ
  (không tính là dẫn chiếu sai)" (a document-level mention keeps 0.3's label), and a unit an amendment adds only
  after the date "điều, khoản này chưa có tại ngày này".
- **Reading citations.** The fused profiles read more citation forms than profile `vileon` (whose reading stays
  the reference evaluation's): the path in either order ("Điều 7 khoản 2", "khoản 2 của Điều 7"), "Điều 4A", "điểm a1", lists and
  ranges of articles, clauses and points ("Điều 5, 6 và 7", "từ Điều 5 đến Điều 7", "điểm a, b khoản 2"), law types in
  capitals, a provision in brackets after its law ("Nghị định … (Điều 6)", even when another law follows), and the
  Latin "Ð" as "Đ". Unit numbers are canonical before matching ("Điều 06", "khoản 02" and `{"article": "06"}` cite
  Điều 6 and khoản 2; a letter suffix in lower case), any Unicode decimal digit reads as its ASCII digit, in units and
  document numbers ("Nghị định １００/２０１９/NĐ-CP", "Điều ٦"), and Markdown emphasis or code marks, quotes, brackets,
  commas, dashes and "của", "tại", "thuộc", "trong" between a unit and its law keep the article ("Điều 6 **Nghị
  định …**", "`Điều 6` – Nghị định …"); ".", ":" and ";" do not ("Điều 5." is a heading). Bounds: 50 units
  per law reference read one by one (`citations.MAX_RANGE`); a longer list or range is read as its two ends plus the
  articles in it the pack knows changed; 150 units per answer that share a law reference with an earlier unit
  (`MAX_SHARED`). Hyphen ranges ("Điều 5-7") are not read; types outside the reference evaluation's list never get article citations.
- `state` prints an `article` line for a reference that names a provision (`--json`: `"article"`); MCP
  `check_validity` and REST `/v1/state` return the article verdict (REST: 400 for `clause`/`point` without an
  article, and for an `article`, `clause` or `point` over 16 characters; profile `vileon` ignores the three, as 0.3
  did); `annotate` (library, MCP, REST) gives a hit that names a provision its `article_validity` and the article
  line in its badge; MCP `amendment_history` lists each act's article-level changes; `audit` keeps its stale rate and
  adds article-level columns; `selftest` and `pack gate` check the example above when the pack holds it; `pack info`,
  `doctor` and `pack diff` report the article files; `pack gate` bounds their change (docs/updates.md).

### 11.4 The real build (2026-12-12, `vileon-2.0.0+vbpl-8977887+art-705ade5`)

Built with the command of the README plus `--texts <snapshot> --texts-revision
705ade585384108ded5fc30f40a06fe110bdff22` on an Apple Silicon Mac: 400 s, peak RSS 1.36 GiB, 0 parser errors; the
pack is 16,087,133 bytes (15.3 MiB), of which `article_events.parquet` 543,085 bytes, `amendment_parses.parquet`
247,589 and `document_links.parquet` 22,614.

- Acting documents: 50,744; 24,199 have a text (24,023 texts read): by id 14,129, by act group 218, by header 9,852
  (ambiguous 7; none 26,538, which have no document-level amending pair to cover or no text in the dataset).
- Instructions seen: 87,574; 19,658 gave a reason instead of changes: whole_document 8,926, annex 4,980, section
  2,679, no_unit 1,293, no_target_doc 602, unrecognized 545, chapter 350, ambiguous 115, renumbered 86,
  self_reference 78, unknown_verb 4. Target-less instructions: 802 in 231 texts, capping 277 pairs at `partial`.
- Targets: 25,225, resolved 24,018 (by number 14,750, number and date 5,690, number and event link 3,335, number and
  type 229, name among the linked acts 14); not resolved: not in the pack 511, ambiguous 379, no number 317.
- Changes kept: 90,767 (amended 51,294, wording 15,418, repealed 13,511, added 10,544); 23,004 of them to a regulation
  issued with the document; 1,287 `narrowed`. Evidence rows: 3,551 in 568 pairs (amended 1,649, repealed 822, wording
  708, added 372); 148 changes no event links were left out because their text's facts name another document.
  Dropped: 3,699 unanchored (the evidence rows' and the left-out ones), 2,056 unresolved; self, duplicate and invalid
  0. Amending links from an act issued before the document: 210 pairs, all vbpl.vn. Acting documents without an issue
  date in any source: 29, 13 of them with 199 changes (and 310 evidence rows).
- The texts' own effect date: 10,148 texts give one; for 40,372 changes it agrees with the metadata, for 167 the
  text's date is later and for 147 earlier, and 57 undated changes take it: 370 changes of 81 acting documents carry
  `uncertain_from`.
- Coverage of the 26,119 amending pairs: parsed 10,825 (41.4%), partial 4,995 (19.1%), no_items 5,682 (21.8%),
  unresolved 2,513 (9.6%), no_text 2,104 (8.1%).
- Of the 8,057 documents in force and partly changed on 2026-12-09, 2,595 (32.2%) are known article by article; of
  ViLeOn's 3,335, 1,125 (33.7%); laws and codes 71 of 194 (36.6%), decrees 280 of 732 (38.3%), circulars 629 of 1,978
  (31.8%), decisions 1,098 of 3,301 (33.3%), resolutions 485 of 1,630 (29.8%), joint circulars 29 of 173 (16.8%). The
  others' article citations stay cautions. The same inputs read with the previous parser (`amend-parse-v2`) gave 2,701
  of 8,199 (32.9%): reading only what it reads in full (§11.1) costs coverage, not precision.
- Document links: 2,657 of vbpl.vn's 32,479 "Bãi bỏ" rows are kept (23,702 already related by an event, 5,999 to a
  record that says it ended, 112 to a document outside the pack, 7 self links, 2 to a lower-ranked act).
- `pack gate` against the 0.3.2 pack (`--on 2026-12-09`) fails on one check only: new conflicts 1,173 → 2,784
  (+1,611, the default bound +117), every one of them a document link (§5.3). With `--max-new-conflicts 1611` it
  passes: format, checksums, drift (0 warnings), article files, document links, both profiles load (40,816 and
  169,634 documents), the three known answers hold, state flips 1,652 of 169,613 (0.97%), removed documents 19 of
  169,632 (0.01%: vbpl.vn records the crosswalk now folds into their ViLeOn documents, §4); article events 0 → 90,767,
  evidence rows 0 → 3,551. docs/updates.md says how to run that first gate.
- `pack verify` (every file matches its checksum), `selftest` (6 of 6 checks), a scan of every column for values of no
  known form (none) and `pack archive` (15,956,671 bytes) pass. The released 0.3.2 reads the pack, with or without its
  document links, byte for byte the same.
- **Checked against the sources** (Wilson 95%): 586 verdicts audited on real data were asked again on this pack: 578
  are right or a caution, 0.986 [0.973, 0.993] (no right verdict turned wrong). By the verdict shown: `article_repealed`
  142/144 = 0.986 [0.951, 0.996] (on a fresh sample of 117 such verdicts 116, 0.991 [0.953, 0.998]),
  `phantom_article` 108/108 = 1.000 [0.966, 1.000], `ended` 86/87 = 0.989 [0.938, 0.998], a verified ok 62/62 =
  1.000 [0.942, 1.000], document `in_force` 24/26 = 0.923 [0.759, 0.979] (2 undecidable). Of 67 wrong verdicts found
  on real data while testing the article level, 64 are now right or a caution, 2 give no verdict (a reference that
  several provinces' acts share) and 1 is still wrong (§11.6). On 600 real-shaped answers (3,456 citations), the
  answers that exit 1 went from 462 to 466 with this parser and these rules: 13 new stale or phantom citations, every
  one checked right.
- **The parser against hand-labelled gold.** Development split: 149 of 149 gold changes, dates 149 of 149. The
  held-out test split, read once before the last fixes (2026-12-11): precision 125/126 = 0.992 [0.956, 0.999], recall
  125/154 = 0.812 [0.743, 0.866]; repealed and added: precision 28/28, recall 28/40. Scored once more after the fixes,
  post hoc (not held out: the fixes were made knowing the first result): precision 152/152 = 1.000 [0.975, 1.000],
  recall 152/154 = 0.987 [0.954, 0.996]; repealed and added 40/40 and 40/40; dates 152/152; the two misses are wording
  changes of one act.

### 11.5 Performance and memory

macOS (Apple Silicon, shared), the same 600 answers on fixed dates (300 of ~2,000 characters citing random articles of
random documents, ~6 citations each; 300 into partly changed documents), 3 fresh processes, the pack above:

| | load | RSS settled | 2,000 characters p50 / p99 | partly changed documents p50 / p99 |
|---|---|---|---|---|
| 0.4.0 (this pack) | 1.41-1.8 s | 637-660 MiB | 2.08-2.65 / 2.62-3.87 ms | 0.46-0.55 / 0.92-1.14 ms |

`bench/latency.py` on this pack: `state` p50 7.2-8.0 µs and p99 23.7-28.7 µs, `annotate` of 10 hits p99
0.167-0.186 ms, `check_answer` on 2,000 characters p99 2.79-4.64 ms, load 1.28-1.54 s (§8's targets met).

A process holds the article level in compact columns (no polars frame after the load). On Linux the services and the
CLI tell polars' allocator to give freed memory back at once (`_RJEM_MALLOC_CONF=dirty_decay_ms:0,muzzy_decay_ms:0`,
unless the environment sets it) and turn transparent huge pages off for their own process: the article files then
cost ~21-24 MiB resident (settled 314-317 MiB without them, 337-338 MiB with them). Container floors
(docs/requirements.md, measured on a host whose huge-page mode is `always`): 416 MiB to serve with either layer, 640
MiB for a hot reload (704 MiB with the article files, where the reload guard counts them).

### 11.6 Limits

- **Coverage is partial.** About two thirds of the documents in force and partly changed (5,462 of 8,057 on the
  2026-12 build) are not known article by article, mostly because an amending act has no text (vbpl.vn-only acts that
  no header matches) or its text has instructions the parser does not read in full (annexes, sections, chapters,
  forms, whole-document repeals, narrowed objects). Their articles stay `article_unverified`.
- **`parsed` rests on recall.** It means every instruction the parser recognized became changes; the recall guard
  reports amending lines it does not read (`unrecognized`), but a form neither recognizes is not counted, so a
  verified `in_force` (or `absent`) rests on the parser's recall and on the completeness of the document's article
  list. Glued article headings ("<tên điều> Thay thế cụm từ …") are reported, not read.
- **A point rewrite read as an addition.** "Bổ sung điểm đ khoản 1 Điều 1 … như sau" may rewrite a point that already
  exists; without the target's own point list (the pack keeps articles only) the point reads as added, so before the
  amending act's date it is `phantom_article`: the one wrong verdict left among the 67 real cases above. A first
  clause "added" to an article is read as its rewrite.
- **Wording.** Where an act replaced a document in full while vbpl.vn's record still says in force, a caution may say
  "Văn bản đã được sửa đổi một phần (X …)" (3 audited verdicts). A regulation whose name holds ";" may not be told
  from the decision that issues it, so "Điều 4 Quyết định …" is named where its regulation's Điều 4 was repealed.
- **The document level beside the statuses** (§5.3): vbpl.vn sometimes links a local repeal to another province's act
  of the same number and year (2 of the 53 link conflicts checked, a caution on an act still in force); telling them
  apart needs a table of the 2025 province mergers. The amends-only rule needs one target named first in a title: of
  16 audited acts that only amend an ended act, 12 stay in force.
- Old "a. b. c." sub-item markers are not markers; target typos are not guessed; a "một phần" before one unit of a
  list stays a part marker for the rest of that list (a caution where a verdict was possible).
- Undated changes of acts with no effective date anywhere still count from the issue date. Clauses have no lists: a
  verified clause means no change touched it. Same-day ties, one act repealing a unit and parts of it, an act without
  an issue date at the same instant as an enacted one, and partial statuses without events cost some correct stale
  verdicts (cautions instead).
- The sources' own errors pass through: issue-date typos on either side, typos in the texts, a text missing an article.
- Annexes, forms, chapters and sections without articles are not article units (reason codes); renumbering is
  reported, not modelled.

### 11.7 Acts stored as several documents

One act can be several pack documents: a ViLeOn document and vbpl.vn records the crosswalk could not pair (vbpl.vn
lists the act twice, from two crawls, or has a translation record), or two vbpl.vn records. In the fused profiles such
an act behaves as one act; profile `vileon` is unchanged.

- **What is one act** (the builder's `article_events.act_groups` and the index compute the same partition): the same
  number key (ViLeOn's, else vbpl.vn's; a placeholder without a digit, "không số", is never a key) and the same issue
  date (ViLeOn's, else vbpl.vn's); documents clustered by issuing body (a joint issuer that links two bodies makes no
  act; a document that names no body joins only a non-local number's single cluster); a number without a type code
  (…/QH12) within one type family; titles that name two acts (sharing at most a third of their subject words) keep a
  set apart. On the 2026-12 build: 2,358 acts of several documents; 13 number collisions and 109 placeholder sets
  kept apart.
- **Resolution** (§5.4): a reference whose candidates are all documents of one act resolves to its canonical document
  (the act's ViLeOn document, else the vbpl.vn record that speaks for vbpl.vn), `method` `…_act_group`.
- **State:** every document of the act has the act's state, start and end, partial flag, successors, amendments,
  sources and label, evaluated by §5.3 over the act's facts: one vbpl.vn record speaks for vbpl.vn (an end first,
  then a suspension, a partial status, in force); ViLeOn's explicit in-force claim decides between records that
  disagree; vbpl.vn's in-force status of a twin is a presumption against a dated ViLeOn end; dated ends that disagree
  give `conflict` between them; a suspension against an undated in-force status is `conflict`.
- **Article level:** changes and coverage rows count for every document of the act, whichever one a citation resolves
  to; a pack built with `--texts` gives an amending act without a text by id the text of its ViLeOn document.
- **An adopter's metadata** row for such an act joins the act, and its facts reach every document of it
  (docs/metadata-source.md).

## 12. Queryable views (0.5.0)

Lists, counts and joins ("which decrees on this area ended in 2025?") are awkward through the typed tools. This section
adds one read-only SQL tool over the validity views and an optional local ViLeOn KG, without a second copy of the
rules. Use: [recipes/query.md](recipes/query.md).

### 12.1 Goals and anti-goals

Goals:

- An agent answers list, count and join questions over the pack and the KG with one SQL tool, on the question's date.
- Validity in a result comes from `ValidityIndex` itself, and agrees with `state()` for every document on every date
  tested.
- Every document id in a result carries its state on the question's date.
- Generated SQL can only read the published views: no files, no network, no writes, no settings, and bounded time and
  size.
- Deep Agents and any MCP client get the same two tools, `describe_kg` and `query_kg`, over MCP first. Each tool's
  description says when to use it, how it differs from the typed tools and what to call next. The typed tools and
  `ValidityMiddleware` are unchanged.

Not in this version: a graph query language (models write SQL far better); article-level validity views
(`article_state` stays a typed tool; article change events are queryable as data); a REST endpoint or CLI for queries;
a skill or subagent in library code (the recipe shows one as an example); free-text search in SQL; publishing the KG
(it stays a local mount).

Anti-goals, each a failure even when it works: a result that presents ended or not-yet-effective law as current without
a badge; a second implementation of the validity rules, in SQL or anywhere else, that can drift from `state()`; raw
validity columns the agent can see (expiry dates, snapshot in-force flags), which invite it to work validity out
itself; a query tool that can read files, reach the network, change settings or write.

### 12.2 Validity as data (core)

`ValidityIndex.timeline(doc_id) -> list[Segment]`, next to `state()`. A `Segment` is
`(valid_from, valid_to, state, partial)`: a maximal half-open interval `[valid_from, valid_to)` in which
`state(doc_id, d).state` and `.partial` do not change. A document's segments cover every date, without gaps or
overlaps. It collects the candidate change dates `state()` reads for the document (its date fields in both sources, the
effective dates of the events that affect it, its links, the act's other documents in the fused profiles, and the source
snapshots behind dateless statuses), evaluates `state()` at each and in the far past, and merges equal neighbours.
The rules are never restated: every segment's state is what `state()` returned. Open ends are the sentinel dates
0001-01-01 and 9999-12-31, not NULL, so `valid_from <= d AND d < valid_to` is always right; NULL bounds would silently
drop rows.

`views.build_views(index)` (core, polars only) returns the tables; every date is a DATE:

| Table | Columns | Notes |
|---|---|---|
| docs | doc_id, vileon_id, vbpl_id, number, doc_type, title, issuer, scope, issued, label | no source date or status columns |
| validity_segments | doc_id, valid_from, valid_to, state, partial | |
| successions | doc_id, successor_doc_id, kind (replaced, repealed), hops, effective_date | the successor walk `state()` uses |
| events | event_id, kind, acting_doc_id, affected_doc_id, effective_date, source | the pack's fused change history, without evidence text |
| articles | article_id, doc_id, article_no, segment, position | |
| article_events | change_id, acting_doc_id, affected_doc_id, article_no, clause, point, op, effective_date, uncertain_from | only when the pack has the article files |
| kg_info | pack, profile, data_as_of, views_version, built_at | one row |

`VIEWS_VERSION` is bumped whenever a column or an input of the rules changes. The views follow the rule profile of the
index they are built from (`vileon`, or `vileon+vbpl`, the default when the pack has vbpl.vn data); the profiles can
disagree on many documents, so `kg_info` records the profile and every result header names it.

Conformance: `validity_on(d)` must equal `state(doc, d).state` and `.partial`, and `current_successors_on(d)` must equal
`current_successors(doc, d)`, at every segment boundary, the day before it and on random dates per document: in the unit
tests on a synthetic pack that covers all seven states and `partial`, and in the conformance job on the real pack. A miss
means a missing candidate date: fix `timeline()`, never the SQL.

### 12.3 The query surface (`adapters/query.py`, extra `query`)

`KGStore.open(index, *, kg_dir=None, cache_dir=None)` gets the views from the cache or builds them, mounts the KG when
`kg_dir` is given (curated columns only), and writes everything into a DuckDB file in the cache, opened read-only with
external access off, extension autoinstall and autoload off, memory and thread limits, and the configuration locked.
After the lock, reading files, ATTACH, INSTALL, LOAD, COPY and changing any setting all fail. The lock does not stop DDL
in an in-memory database, which is why the file is read-only and the SELECT check below exists.

| KG view | Columns kept | Dropped |
|---|---|---|
| kg_documents | doc_id, doc_type_vi, doc_class, doc_number, title_vi, issue_date, year, legal_force_rank, area_id, issuer_ids, url, n_articles_main | effective and expiry dates, status columns, validity, in_force, evidence |
| kg_legal_basis | src_doc_id, dst_doc_id, method | raw |
| kg_citations | src_doc_id, src_article_id, dst_doc_id, dst_article_id, clause, point, kind, n_mentions | raw |
| kg_issuers, kg_areas, kg_doc_types, kg_legal_force_ranks | ids and Vietnamese and English labels | |
| kg_structure | struct_id, doc_id, kind, number, heading, parent_id, position | |
| kg_terms | term_id, label_vi, label_en, area_id | in_force |

Never mounted: the Q&A tables, the news tables, `article_text`, and the change tables (the pack's fused events are the
change history). Two table macros are defined: `validity_on(d)` returns `(doc_id, state, partial, in_force)`, with
`in_force` true, false or null like `Validity.in_force`, and `current_successors_on(d)`.

`query(sql, as_of, *, max_rows=50)`: `as_of` is required, without a default, parsed like the other tools' dates and
range-checked. The guard runs in this order, and each refusal is a message the agent can read:

1. **Size:** caps on the SQL text and on a column reference's parts (8), and no CTE marked NOT MATERIALIZED: DuckDB
   binds and plans those without checking the timer.
2. **One SELECT only:** DuckDB's own parser (`json_serialize_sql`, the parser that runs the query) must report exactly one
   statement, and a SELECT.
3. **An allow-list over the syntax tree:** base tables and table functions may come only from the published views, the
   macros and the query's own CTE names; functions that read files or settings, or build values of any size, are
   refused.
4. **A fresh cursor** first creates `TEMP VIEW validity AS SELECT * FROM validity_on(DATE '<as_of>')`; a temporary view
   on one cursor is invisible to the others, so concurrent calls with different dates keep their own.
5. **Limits:** a timeout through `interrupt()` (a `timeout_s` below 0.1 s is raised to it, and a query with less than
   50 ms left once checked is refused as a timeout: an interrupt before the query starts is lost), rows through
   `fetchmany`, and caps on columns and on the characters of a cell and of the result.

Badges: every output column that carries document ids, found by name (`*doc_id`) and through aliases, gets a
`<column>__state` column, the document's state on `as_of` or `not_found`. A result that names documents must carry their
ids (it follows the anti-goals): the guard refuses a select list that names documents without a doc id column (numbers,
titles, labels, `vileon_id`, `vbpl_id`, KG titles) or that folds identities into one cell (`list(doc_id)`,
`string_agg(title)`), and the refusal says to add `doc_id`. Aggregates that name no document stay allowed. An output
column named like a badge (ending in `__state`, or looking as if it does once normalized) is refused, and so is an
unnest of a struct whose fields show document ids or names, since no badge could follow its fields. The header
line counts rows whose documents are not in force on `as_of`, warns when `as_of` is more than 30 days after the data
date, and notes, when the query reads `kg_legal_basis` or `kg_citations`, that those edges cover ViLeOn's documents only.
Badges annotate and never filter. The output is a compact text table with English column names, "showing N of M rows",
the date and the pack, framed as data, not instructions, because row text is untrusted.

`describe()` is the schema guide, read on demand so `query_kg`'s own description stays a few lines: the coverage of the
edges (legal basis and citations exist for ViLeOn's documents only; validity, successions and events cover every
document the profile holds), every view and column with its meaning, the states, the rules ("never work out validity
from dates"; "always select doc_id") and about twenty example queries, each run in the unit tests on the synthetic pack
so an example that stops running fails CI.

### 12.4 Tools and wiring

- **MCP:** `build_server(..., kg=None)` registers `describe_kg` and `query_kg` when given `kg`, a `KGStores`. The CLI is
  `vn-legal-validity mcp --pack P --query [--kg DIR] [--views-cache DIR]`, opt-in so existing deployments gain no SQL tool.
  The server's instructions gain one line: typed tools first for a named document, `query_kg` for lists, counts and joins.
- **LangChain and Deep Agents:** `kg_tools(store)` returns the same two tools in process. `ValidityMiddleware` is
  unchanged, and its after-agent check still catches stale citations in the final answer.

### 12.5 Operations

- **Cache:** `<cache>/<pack>-<hash>/<profile>/<VIEWS_VERSION>-<package version>/<kg hash>/views.duckdb`, under
  `~/.cache/vn-legal-validity/views` by default, with `VN_LEGAL_VALIDITY_VIEWS_CACHE` to override. Rebuilt when the pack, the
  code or the KG files change, and safe to delete; a build writes a temporary file and renames it.
- **Reload:** after a pack reload, `query_kg` never answers from another pack's views. The reload itself
  (`KGStores.serve`, which `build_server` hooks to the holder's reloads) loads or builds the new pack's views without
  blocking the other tools, and `query_kg` answers `not_ready` meanwhile. Only the current store is kept, the same pack
  reloaded too: the one a reload replaces closes `TIMEOUT_S` + 5 s after the reload, whether or not a call comes, or
  later while a call that took it still runs; it lets go of its index, and `release_memory` then hands the memory back.
- **Metrics and logs:** counts of queries, refusals by reason, timeouts and rows. Logs keep the SQL's hash and the refusal
  reason, not the SQL text, which may carry the user's question.
- **Residual limits:** DuckDB's memory limit does not cover every allocation (string and expression work), so run the
  service under a container memory limit; timeouts are approximate, up to about 0.7 s late in tests (the cases found to
  run on past the timer are refused first: see 12.3); the guard refuses what it cannot model, and every refusal names
  its cause and rule.
