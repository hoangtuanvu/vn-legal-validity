# Changelog

Versions follow docs/release.md (semver; the contract in `types.py` is v1; packs carry a `format_version`).

## 0.5.0 (2026-12-27)

Queryable validity (docs/design.md §12): lists, counts and joins over many documents with one read-only SQL tool, with
validity always from `ValidityIndex`.

### Added
- `ValidityIndex.timeline(doc_id)`: a document's maximal intervals of one state, each equal to what `state()` returns on
  every date inside it.
- `vn_legal_validity.views.build_views(index)`: the validity views (docs, validity_segments, successions, events,
  articles, article_events, kg_info), core, polars only.
- The `query` extra (duckdb) and `adapters/query.py`: `KGStore`, a read-only DuckDB over the views and an optional local
  ViLeOn KG (`--kg DIR`), behind a guard (one SELECT, an allow-list, limits), with a state badge on every doc id.
- MCP tools `describe_kg` and `query_kg`, opt-in with `vn-legal-validity mcp --query [--kg DIR] [--views-cache DIR]`.
- `kg_tools(store)` in the `langchain` adapter: the same two tools for Deep Agents, in process.
- `examples/kg_query_demo/`: a local demo page for the query layer, scripted presets with no model and live Deep Agents
  runs, every result badged with its validity.
- docs/recipes/query.md: the views, the badges, the refusals, the limits and the security model.

### Security
- Known, not fixed upstream: an advisory against Pillow 13.0.0 and earlier (CVE-2026-137940: integer division and
  modulo in `ImageMath` can crash the process on a crafted TIFF), published 2026-12-22, with no fixed Pillow release
  yet. Pillow reaches only the `notebooks` dependency group (through matplotlib, for the charts in notebook 03), never
  an install of this package, which never imports it. The dependency audit skips that id until a fixed Pillow is locked.

## 0.4.0 (2026-12-12)

Article-level validity (docs/design.md §11): a citation of a repealed, amended or unverifiable article of a partly
changed law is no longer a plain `ok`, while the law itself stays in force (`in_force` with `partial`). An act stored as
several pack documents behaves as one act (§11.7), and the document level weighs what the sources say beside the
record statuses (§5.3). All of it applies to the fused profiles; profile `vileon` answers as 0.3.2 did, on every
surface.

### Added
- The pack `vileon-2.0.0+vbpl-8977887+art-705ade5` is published (README, Install): the 0.3.2 pack's sources plus
  the document links and the article files, built by 0.4.0. The 0.3.2 pack `vileon-2.0.0+vbpl-8977887` stays
  available.
- `pack build --texts DIR [--texts-revision COMMIT]` reads the amending documents' texts (the Hugging Face dataset
  `tmquan/thuvienphapluat-vn-vbpl`, revision-pinned) with a rules-only parser (`vn_legal_validity.amendments`, method
  `amend-parse-v3`) and writes two optional pack files: `article_events.parquet` (one row per changed article, clause or
  point: numbers, an operation, a date; the optional columns `attached`, a unit of a regulation issued with the
  document, `narrowed`, a change that covers part of the unit only, `evidence_only`, a change no document-level event
  links, and `uncertain_from`, the earlier of two dates the sources give) and `amendment_parses.parquet` (per amending
  pair, whether it is known article by article). The manifest lists them, records the texts source (revision, every
  shard's sha256, the licence wording of NOTICE.md) and `stats.articles` (statuses, reasons, drops, routes, act groups,
  `attached`, `narrowed`, `evidence_only`, `effective_from`, `acting_without_issue_date`, `target_less`,
  `amending_issued_earlier`); the pack name gets `+art-<rev7>`. No text from the documents reaches a pack (NOTICE.md).
- `document_links.parquet` (optional, with any build that reads vbpl.vn's relationships): the vbpl.vn "Bãi bỏ" (repealed
  by) relationships no change event accounts for, two pack document ids and the relationship's name per row
  (`stats.document_links`; 2,657 of 32,479 rows on the 2026-12 inputs). Read only by the fused profiles (Changed: the
  document level beside the statuses); `format_version` stays 1 and the released 0.3.2 ignores the file (its answers on
  the 2026-12 build are byte for byte the same with and without it). An overlay copies it from its base.
- An amending act without a text of its own gets the text of the ViLeOn document of its act group, else the one text
  whose header gives its number, issue date, type and (local numbers) issuer; `pack info` shows how texts were matched.
- `ValidityIndex.article_state(doc_id, article, clause=, point=, on=)` → `ArticleValidity` (`in_force`, `amended`,
  `repealed`, `not_yet`, `absent`, `unverified`, `not_applicable`), with `article_changes`, `article_coverage`,
  `act_group` and `short_label`; the types `ArticleChange` (with `attached`), `ArticleValidity`, `ArticleState`,
  `ARTICLE_OPS` and `ArticleIndexProtocol` (exported; `ValidityIndexProtocol` keeps the members of 0.3).
- Flags `article_repealed` (stale: `ARTICLE_STALE_FLAGS`), `article_amended` and `article_unverified` (cautions:
  `CAUTION_FLAGS`, `CitationReport.cautions`); `CitationCheck.clause`, `.point` and `.article_validity` (null in profile
  `vileon`); `AnnotatedHit.article_validity`.
- `state` with a reference that names a provision prints the article's verdict (`--json`: `"article"`); MCP
  `check_validity` and REST `/v1/state` (new `article`, `clause`, `point` parameters) return it; `annotate` (library,
  MCP, REST) gives a hit naming a provision its verdict and badge line; MCP `amendment_history` lists each act's
  article-level changes; REST `/v1/check` adds `caution_count` and per-citation `clause`, `point`, `article_validity`;
  REST article changes carry `attached`; `audit` adds article-level columns (`article_repealed_rate`, caution counts) in
  the fused profiles.
- `vn_legal_validity.citations`: `fused_citations`, `normalize_answer`, `changed_articles`, `ascii_digits`, `MAX_RANGE`,
  `MAX_SHARED`; `answer_citations` takes keyword-only `fused` and `changed`; `parse_contract(text, *, fused=False)` (the
  default is the reference evaluation's reading); `adapters.langchain.stale_note` takes `units`. `amendments.ParsedChange.narrowed`
  and `amendments.ParseResult.effective_from` (the text's own effect date).
- `pack gate` checks `article events removed` and `parsed pairs lost` when both packs have the article level (default
  bounds 5%; `--max-article-removed-share`, `--max-parsed-lost-share`) and prints the article events' and the coverage's
  change; it runs the publish guard on the files a pack lists (checks `article files` and `document links`), so a pack
  the guard refuses fails the gate and never activates as an overlay. `pack diff` counts article events as rows keyed by
  the builder's key and adds `amendment_parses` (statuses, parsed pairs lost and gained).
- `pack upstream` lists the texts dataset's documents shards; `ci/run.sh refresh` rebuilds a Layer-2 stable pack with
  the texts fetched at the pinned commit, each shard's sha256 checked (`TEXTS_CACHE_DIR` keeps them); `HF_ENDPOINT` and
  `VN_LEGAL_VALIDITY_VILEON_GIT` name mirrors; `AUTO_MAX_ARTICLE_REMOVED_SHARE`, `AUTO_MAX_PARSED_LOST_SHARE`.
- `selftest` and `pack gate` check the known answer (Điều 6 Nghị định 100/2019/NĐ-CP on 2025-06-01 → `article_repealed`)
  when the pack has article events and holds that document.
- `doctor`: an `allocator` check and a `huge pages` check; JSON `requirements` gains `documents`, `article_events`,
  `allocator` and `huge_pages` (`{"process", "host"}`). `bench/requirements.py floor` (the 32 MiB container ladder),
  `--cpus 0`, `--env`; `bench/memory.py --polars-defaults`.
- `VN_LEGAL_VALIDITY_THP`: `system` (also `on`, `keep`, `1`, `true`, `yes`) keeps the host's transparent-huge-page setting
  for the service and the CLI (Changed: Memory).

### Changed
- **Layer 1** (fused profiles, a pack without the article files, 0.3.2's included): a citation of an article of a document in force
  that was partly changed by the date is `article_unverified` (a caution, `check` exits 0) instead of `ok`, naming the
  five latest amending acts and their dates (an act listed under two records once; "(không rõ văn bản sửa đổi)" for a
  partial status no event explains). One existence rule at both layers: an article numbered above the highest of the
  document's list, in a document no act had amended by the date, is `phantom_article` (a number missing from the middle
  of the list is treated as listed), and a partial status without amending events makes a caution, not a phantom.
- **The article evaluation** (fused profiles; docs/design.md §11.2): an act that rewrites a unit and repeals it leaves
  it `article_amended`; a wording sweep never brings a repealed unit back; a repeal the data cannot order (two acts of
  one date and issue date, one act repealing a unit and parts of it, a change without a date) is `article_unverified`,
  never `article_repealed`; a repealed unit is named with the repeal that ended it, and a unit repealed then brought
  back says both; an article the original lists is never `not_yet`; a number below the highest of the document's list is
  treated as listed, and a lettered number on a listed base is never `absent`; undated changes take effect from their
  act's effective date (an adopter's metadata included), else its issue date; an amending link from an act issued and in
  effect before the document is ignored at the article level.
- **What the article level never decides alone** (fused profiles):
  - an act none of whose sources gives an issue date (it may be a draft: 29 acting documents on the 2026-12 inputs, 13
    of them with 199 changes) never decides `article_repealed`, `phantom_article` or the order of an instant: its
    changes are cautions that name it ("… chưa có số hiệu và ngày ban hành trong dữ liệu, có thể là dự thảo"), and the
    document level is unchanged;
  - a change whose acting text gives another effect date than the metadata is certain only from the later date and a
    caution between the two, its line naming both ("từ 2025-10-31 hoặc từ 2026-01-01 …"; 370 changes of 81 acting
    documents on the 2026-12 build);
  - a change the parser read for a pack document that no document-level event links is kept as evidence only
    (`evidence_only`: 3,551 rows on the 2026-12 build): it never decides a verdict, but from its date it turns a
    verified `ok` of the unit it touches (every unit, when its own cannot be placed) into `article_unverified`, naming
    the act ("… nhưng dữ liệu chưa ghi nhận X là văn bản sửa đổi …");
  - a narrowed change (the parser read part of the unit only) is never a rewrite, so the same act's outright repeal of
    the unit wins; alone it reads "đã được sửa đổi, bổ sung hoặc bãi bỏ một phần".
- **Regulations issued with a document:** a change to Điều 1-5 of a "Quy chế / Quy định … ban hành kèm theo" a document
  is a caution naming the regulation and asking which of the two articles the citation means (it was reported
  `attached_regulation` and made the pair partial); above Điều 5 such a change counts as any other. A regulation's name
  may hold ";" or quotes and run up to 400 characters, and a unit of a decision whose title issues a regulation with
  articles of its own is the regulation's; a unit placed in the decision itself by its bare type stays the decision's
  own.
- **Acknowledgments** change the flag and the suggestion only (`ArticleValidity` is the data's); new phrasings: "(được
  /đã được) bổ sung bởi/theo/tại …", "(bổ sung năm 2024)", "(được bổ sung, sửa đổi bởi …)", a law named "… năm 2017". A
  repeal, a doubt (an act without an issue date, a change between two dates) and an evidence row's repeal are never
  excused. An answer that states the repeal ("… đã bị bãi bỏ từ …", "(đã bị bãi bỏ)", "hết hiệu lực từ …") gets
  `superseded_mention`, not `article_repealed`; MCP and the LangChain note label it "câu trả lời đã nêu rõ điều, khoản
  này đã bị bãi bỏ (không tính là dẫn chiếu sai)" (a document-level mention keeps 0.3's label).
- **Reading citations** (fused profiles; profile `vileon` reads answers exactly as 0.3.2 did): the path in either order,
  "Điều 4A", "điểm a1", lists and ranges of articles, clauses and points, law types in capitals, a provision in brackets
  after its law (even when another law follows), and the Latin "Ð"/"ð" as "Đ"/"đ" (also in document numbers). Unit
  numbers are canonical ("Điều 06", "khoản 02", `{"article": "06"}` cite Điều 6 and khoản 2), any Unicode decimal digit
  reads as its ASCII digit (full-width, Arabic-Indic: "Nghị định １００/２０１９/NĐ-CP" resolves), and Markdown emphasis or
  code marks, quotes, brackets, commas, dashes and "của/tại/thuộc/trong" between a unit and its law keep the article;
  "Điều 5." and "Điều 5:" stay headings, hyphen ranges stay unread. Bounded: 50 units per law reference one by one,
  longer lists and ranges as their ends plus the articles the pack knows changed, 150 shared units per answer.
  References for `state`, `resolve`, MCP, `/v1/state` and `/v1/resolve` may name the article first or use "Ð"; profile
  `vileon` resolves such a reference whole on every surface.
- **Acts stored as several documents** (fused profiles): a number that names only the documents of one act resolves
  (methods ending `_act_group`, `candidates` = the act's documents); every document of the act has the act's state,
  start and end, partial flag, successors, amendments, sources and label. On the 0.3.2 pack 1,363 documents change
  state on 2026-12-09 (1,332 by the act rules, 31 by the body rule below), mostly `unknown` → known and stale in-force
  copies → ended; MCP and CLI say "one act stored as N documents". Documents without a number are never one act; two
  acts sharing a number, a day and a body (titles of two acts) are two; each issuing body's twin records are one act
  beside another body's document of that number. An act's facts are computed once per act, so `state` stays within its
  target (p99 23.7-28.7 µs over 20,000 documents of the 2026-12 build).
- **The document level beside the statuses** (fused profiles; docs/design.md §5.3); none of these rules ever makes a
  document `ended` by itself:
  - a vbpl.vn "Bãi bỏ" link from an act in force on its date that contradicts an in-force state resting only on
    vbpl.vn's records makes the document `conflict` from the acting act's effective date, with "bị bãi bỏ (toàn bộ hoặc
    một phần) bởi X từ D" in its text and the link among its sources (1,615 documents on 2026-12-09 on the 2026-12
    build); ViLeOn's or an adopter's in-force claim as of that date or later keeps `in_force`;
  - an act whose recorded content only amends one act X reads `unknown` once X has ended ("chỉ sửa đổi, bổ sung X; X đã
    hết hiệu lực từ D"), unless a source affirms it later (266 documents on 2026-12-09);
  - an ended vbpl.vn record without an end date takes the earliest qualifying dated ending event of its act: in force
    before, ended after (the end of 2,094 documents is now dated; on 2019-01-01 that changes the state of 1,899 of them,
    mostly `unknown` → in force or ended). A citation of such a document gets the reason in its suggestion, and the
    audit sheet shows the link among the sources.
- **`pack build`, crosswalk:** the unique-number stage leaves two documents apart when the sources show two acts (a
  number without a type code with two type families, or titles that share at most half their subject words): 21 of 463
  such pairs; the vbpl.vn row becomes its own document, and 16 documents change state on 2026-12-09. `stats.crosswalk`
  gains `rejected_type_mismatch`, `rejected_title_mismatch`, `two_acts_examples`. A vbpl.vn number written with its
  label ("Số: …") is keyed without it, and of one act's labelled and unlabelled records the unlabelled one pairs: 19
  vbpl.vn records of the 0.3.2 pack now live inside their ViLeOn documents (a consumer that stored `vbpl:<id>` ids
  refreshes them with `pack diff --changed-ids`).
- **`pack overlay` / `build --metadata`:** a row for an act stored as several documents joins the act and its facts
  reach every document of it; successor numbers can name such an act; `stats.metadata.matched_act_documents`. An overlay
  keeps its base's article files and document links.
- **The parser** (`amend-parse-v3`): a change covers only what was read. A repeal applies only to units read in full: an
  object that holds anything else (content words, a scope, an exception, another verb's clause, title words, a lower
  unit in a notation the parser does not read) makes it `amended`, flagged `narrowed`, on the smallest unit read in
  full; an addition it cannot confirm as a new unit (a first clause "added" to an article) is `amended`. It reads "Thay
  <unit> bằng …", "Hủy <units>", "Thay đổi (một số) cụm từ", article letters, an old lettered "khoản c" (the point c),
  upper-case point letters, old-style items, wrapped unit lists and repeal lines, ranges without "từ", "Bổ sung Điều 28b
  vào sau Điều 28a", headings run together with their first item or wrapped inside a place name, items glued after a
  quote, lower units shared by a list of articles, document numbers in lower case or with split codes, an instruction's
  own date where it is written, and the text's own effect date (the main one, never an exception's); never repeals a
  part of a unit whole; units an exception spares (in mid-sentence too), units, verbs and places a cited title
  describes, and the act's own closing article are no change; renumbering is reported (`renumbered`) and no repeal
  stands where numbers move; the recall guard reports amending lines it does not read (`unrecognized`), instructions
  hidden in new text included; a chapter or section named as an object records `chapter`/`section`, and a document
  repealed or replaced in full outside the amending articles `whole_document`, so such pairs read `partial`; an
  instruction whose target was lost makes every pair of its act at most `partial`. `REASONS`: `unrecognized` and
  `renumbered` added. Every Unicode space is a space and invisible format characters are dropped. Parse memory follows
  distinct units; `logical_lines` and the glued-item search are linear.
- `--texts-revision` takes a commit only (7 to 40 hexadecimal characters, either case); with a snapshot folder it may be
  the folder's name or a prefix of it; the pack records it in lower case. A name that moves is refused.
- `pack publish` / `pack archive` refuse more: a listed file that is not a pack file (or a base file left out), one
  article file without the other, a base column outside the pack's contract, any value in `events.evidence` or
  `articles.heading` whatever `evidence_included` says (a 0.2.0-built pack is not publishable), parquet footer keys
  other than `ARROW:schema` or metadata in the Arrow schema, text in `stats.articles`, an optional column of another
  type or form, document links that hold anything but pack ids and the relationship's name; a file they cannot read is a
  problem named in one line, never a traceback. The optional columns travel, and so does a pack without them.
- `pack promote --auto` waits for a person when article events removed or parsed pairs lost exceed 0.5%, when the
  article level appears for the first time, or when the gate report predates the coverage counts; overlay activation
  applies the same bounds. A pack that does not load is reported by `pack gate` (a failed `compared` check), never a
  crash; the `article level` check tells an overlay made by an older version to be rebuilt.
- `pack diff` verifies both packs' checksums first; reads the flag columns as the index does; counts an operation or a
  status of no known form as `other`; counts evidence rows apart (`evidence`), never among the changes or the gate's
  bounds. Its key has no `narrowed` or `uncertain_from`: a rebuild that moves only those shows no row change.
- `pack upstream`: the texts source is due only when a documents shard changed (a card commit is not a rebuild); a
  recorded revision that pins no commit (under 7 hex characters, or a name) is always due. Tree pages are followed only
  on the Hugging Face endpoint, and an answer of an unexpected shape makes the source unreachable (exit 3).
- `pack pull` refuses an archive member the published manifest does not name, an archive that unpacks to more than the
  download bound (both before writing it) and a published manifest without its file list.
- `audit-pack sample`: a document of an act stored as several documents shows the act's start.
- **Memory:** `serve`, `mcp`, `doctor` and every one-shot CLI command set `_RJEM_MALLOC_CONF=dirty_decay_ms:0,
  muzzy_decay_ms:0` before polars loads, unless the environment sets it (an empty value too: polars then keeps its
  defaults): polars gives freed memory back at once. On Linux they also turn transparent huge pages off for their own
  process (`prctl(PR_SET_THP_DISABLE)`; the processes they start inherit it, the host's setting is untouched; the
  library never touches its host process), unless `VN_LEGAL_VALIDITY_THP=system`. Measured in Linux containers with 18
  CPUs: the smallest serving limit 576 → 416 MiB, a hot reload 864 → 640 MiB, the load peak 665 → 463 MiB, `selftest`
  544-576 → 384 MiB; answers and latency unchanged. On a host whose huge-page mode is `always` every documented floor
  holds (66 of 69 runs over both layers and three images, the 3 failures a `doctor` check since fixed; then 24 of 24 at
  the Layer-2 floors with the final wheel and the 2026-12 Layer-2 build), where keeping the huge pages killed hot
  reloads and `selftest` at their floors. The article level is held in compact columns (~21 MiB resident for 82,595
  events); the service returns freed heap to the OS after its first load. footprint, `doctor` and the reload guard count
  a pack by rows (documents, article events) and use these measurements: minimum 416 MiB, serve 512, hot reload 640,
  recommended 1,024 for 169,632 documents, +25 MiB per 100,000 article events (+50 for a reload), +160 / +224 MiB when
  polars keeps its default allocator options. `doctor`'s minimum is the measured floor itself (`footprint.floor_mib`):
  416 MiB for both measured packs (384 MiB with one CPU), counting article events only beyond the 94,318 rows of the
  measured Layer-2 build.
- `doctor` prints each check as it completes, a `....  load` line before loading and the verdict last; it checks the
  memory limit before reading the pack's tables and before loading, against the measured floor: in a 384 MiB container
  with 18 CPUs "needs ≥ 416 MiB", exit 1, no OOM kill; with one CPU it is ready there. It loads the pack itself only
  from the floor + 64 MiB (480 MiB; 448 MiB with one CPU; + 128 MiB when huge pages stay on for its process): below, the
  `load` line is INFO and says why. A `huge pages` line says what applies (a warning when they stay on and the host's
  mode is `always`).
- `check`, MCP `check_citations` and the LangChain note name a cited article "Điều N" in profile `vileon`, as 0.3.2 did.
  `changes`: an unreadable or blank `--since`/`--until` prints one line and exits 2. `state`/`resolve` without a pack
  exit 2 (1 stays "not resolved"), in every profile.
- REST: in the fused profiles `/v1/state` answers 400 to `clause`/`point` without an article and to an `article`,
  `clause` or `point` over 16 characters, and `clause`/`point` given with a reference that names an article refine that
  article (they were ignored); `/v1/resolve` resolves the document of "Điều N <law>". Profile `vileon` ignores the three
  parameters and resolves references whole, as 0.3.2 did: it answers every request 0.3.2 answered, the same way. The
  OpenAPI document lists every route's 400, 401, 404, 413 and 503 answers with their `{"detail": …}` body.
- **Texts** (fused profiles): a suggestion starts with a capital; a provision of a document that does not apply on the
  date says "…, nên điều (khoản, điểm) này cũng theo hiệu lực của văn bản"; the changed parts are sorted and named
  within the cited unit ("khoản 2 Điều 17 … có điểm b, điểm e đã được …"); MCP's article line reads "Chi tiết theo điều,
  khoản:" and counts "và N điều, khoản, điểm khác"; a unit an amendment adds only after the date is "điều, khoản này
  chưa có tại ngày này" in MCP and the LangChain note; the LangChain note names the provision first; a short label drops
  a type word or "số:" that vbpl.vn's number field repeats ("Luật 934/2024/QH15", not "Luật số: 934/2024/QH15"); an
  unlisted article's line says "đã được sửa đổi một phần" only when the document is partly changed by the date. `audit`
  says "in 1 answer". MCP's instructions and tool descriptions are 0.4.0's in every profile, and the REST access-log
  line carries a `cautions` count.
- Profile `vileon` is unchanged (conformance): no article-level output anywhere, the same extraction and the same
  answers on every surface (the library, the CLI's text, exit codes and JSON, MCP, REST, LangChain, `audit`: 5,701 of
  5,701 outputs identical to 0.3.2's; JSON and REST only gain keys whose value is null, false, 0 or empty), and the 600
  reference reports byte-identical.

### Fixed
- An answer whose JSON block nests deeper than the decoder allows no longer crashes `check` (no valid block); answers
  with many unclosed fences, and citations of an ended document, are checked in linear time; a list of articles that
  share one law reference no longer rescans the answer per citation.
- A damaged texts shard stops `pack build --texts` with an error naming the shard (was a polars traceback).
- `pack gate` with a current pack that no longer loads reported a traceback.
- MCP's `serverInfo.version` was empty; it is the package's version.
- A hot reload on a Python built without `ctypes` raised `ImportError` while giving memory back; it now skips that step.
- `pack pull` crashed (`TypeError`) on an archive and a published manifest that agree on a `files` entry that is not a
  mapping; it refuses it.
- Two builds of the same inputs now give the same manifest but for `built_at` (`stats.articles` held the build's
  seconds), and `--texts-revision` is recorded in lower case (one revision, one pack name).

### Security
- Pre-existing in 0.3.2, fixed: the refresh job's `$VILEON_KG_TOKEN` followed redirects to any origin (a registry hands
  downloads to object storage, so the token could reach it); the registry token survived a redirect from https to plain
  http on the same host (then sent in clear text); `pack pull` unpacked an archive without a byte bound (a small archive
  could fill the disk before the checks); the refresh job unpacked the KG archive without a bound and in memory. A token
  now goes only to its URL's origin over https and is dropped on any other redirect; both archives unpack member by
  member within a byte bound. No token was ever printed or logged.
- New in 0.4.0 and fixed before release: the texts dataset's tree listing followed a `Link: rel="next"` to any URL (now
  only pages on the Hugging Face endpoint); the publish guard's Arrow schema reader took exponential time on a schema
  with shared children (now linear and bounded, failing closed).
- Known, not fixed upstream: four advisories against orjson 3.13.0 and earlier (PYSEC-2026-4403 to 4406: key
  substitution by hash collisions and a use-after-free in `loads`, heap overflows in `dumps`), published 2026-12-08 to
  10, with no fixed orjson release yet. orjson reaches an install only through the optional `langchain` extra
  (`langgraph-sdk`, `langsmith`); this package never calls it. The dependency audit skips those four ids until a fixed
  orjson is locked.

### Notes
- **0.3.2's memory figures were too low for Linux hosts with many CPUs.** 0.3.2's README, requirements, runbook, adopter
  guide and Helm comment said a container serves at a 448 MiB limit, a hot reload needs 768 MiB and a library or CLI
  process ~450 MiB; they were measured with one CPU. Measured on 2026-12-11 in Linux containers that see 18 CPUs (the
  chart sets no CPU limit, so pods see every CPU of the node), on a host whose transparent-huge-page mode is `always`,
  0.3.2 is killed for memory at 448 MiB, needs 528-544 MiB to serve (544 MiB on python:3.12-slim-bookworm, the image's
  base), 512-544 MiB for `selftest` or a batch of `check` runs, and a hot reload at 768 MiB is killed (it peaks at ~850
  MiB); its `doctor` and reload guard do not see it. If you run 0.3.2, give a service a limit of at least 576 MiB (1 GiB
  if it reloads in place, or change packs with a rolling update) and a CLI or library process 576 MiB; the chart's
  defaults (request 512Mi, limit 1536Mi) already serve and reload. 0.4.0 sets polars' allocator option and turns
  transparent huge pages off for its own processes: 416 MiB to serve, 640 MiB for a hot reload (704 MiB with the article
  files), 384 MiB for a CLI command (docs/requirements.md).
- **How right the article level is.** On the 2026-12 build, 578 of 586 verdicts audited on real data are right or a
  caution, 0.986 [0.973, 0.993] (Wilson 95%; no right verdict turned wrong); by the verdict shown: `article_repealed`
  142/144 = 0.986 [0.951, 0.996], `phantom_article` 108/108 = 1.000 [0.966, 1.000], `ended` 86/87 = 0.989 [0.938,
  0.998], a verified `ok` 62/62 = 1.000 [0.942, 1.000]. Of 67 wrong verdicts found on real data while testing, 64 are
  now right or a caution, 2 give no verdict and 1 is still wrong: a point rewritten by "Bổ sung điểm …" is read as added
  (docs/design.md §11.6). Precision costs coverage: 2,595 of the 8,057 documents in force and partly changed on
  2026-12-09 (32.2%) are known article by article, and 10,825 of the 26,119 amending pairs (docs/design.md §11.4).
- **The parser against hand-labelled gold.** Development split: 149 of 149. The held-out test split, read once before
  the last fixes: precision 125/126 = 0.992 [0.956, 0.999], recall 125/154 = 0.812 [0.743, 0.866]; repealed and added:
  precision 28/28, recall 28/40. Scored once more after the fixes, post hoc (not a held-out figure: the fixes were made
  knowing the first result): precision 152/152 = 1.000 [0.975, 1.000], recall 152/154 = 0.987 [0.954, 0.996]; repealed
  and added 40/40 and 40/40.
- **The document level against 0.3.2**, with the precision measured against the sources (Wilson 95%): acts stored as
  several documents change 1,363 documents' state on the 0.3.2 pack on 2026-12-09; audited on the 2026-12 build, in
  force → ended 36/36, unknown → ended 16/16, unknown → in force 13/15 = 0.867 [0.621, 0.963] (2 undecidable), other
  13/13. The rules beside the statuses, pooled 118/121 = 0.975 [0.930, 0.992]: a repeal link 50/53 = 0.943 [0.846,
  0.981] (the wrong ones: a link to another province's act of the same number and year, about 4% of the link conflicts;
  a caution on an act still in force), an act that only amends an ended act 15/15 = 1.000 [0.796, 1.000], a dated
  dateless end 53/53 = 1.000 [0.932, 1.000]. On the 2026-12 build on 2026-12-09: unknown 10,503 of 169,634, `conflict`
  2,784 (1,615 of them a repeal link).
- **600 real-shaped answers** (each citing six random articles of random documents, half of them partly changed; 3,458
  citations read by 0.3.2, 3,456 by 0.4.0), checked by 0.3.2 and by 0.4.0 on the 2026-12 Layer-2 build in profile
  `vileon+vbpl`: `ok` 849 → 290, `phantom_article` 103 → 267 (172 of them 0.3.2's `ok`: articles above a document's
  list), `article_unverified` 0 → 362, `article_amended` 0 → 41, `article_repealed` 0 → 10, `ended` 367 → 404; the
  answers that exit 1 went from 415 to 466.
- **The first pack with document links** brings conflicts in bulk: against the 0.3.2 pack, new conflicts 1,173 →
  2,784 (+1,611, every one a link) on 2026-12-09, above the gate's default bound (+117). Run that gate with an explicit
  `--max-new-conflicts` after reading the diff; the auto policy refuses the pack, so a person promotes it
  (docs/updates.md).
- `pack info` shows the state counts the pack's builder computed (`builder_version` in the manifest); an older version
  answers with its own rules and may count differently (0.3.2's answers on a 0.4.0 pack do not reproduce its counts).
- A pack with the article files loads in 0.3.2, which ignores them and the document links (`format_version` stays 1).
  `pack overlay` of 0.3.2 drops them: rebuild overlays with 0.4.0.
- The texts dataset's card licenses its metadata under CC BY 4.0; the document bodies are © thuvienphapluat.vn, and a
  pack keeps only numbers, operation codes, dates and ids derived from them (NOTICE.md).
- Not measured: the memory floors on x86_64 hardware or with more than 18 CPUs; kernels without `PR_SET_THP_DISABLE`
  (before Linux 3.15) or sandboxes that refuse `prctl` (doctor reports it).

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
  killed), 512 MiB is recommended, a hot reload needs at least 768 MiB; library use needs ~450 MiB free (too low on
  Linux hosts with many CPUs: see 0.4.0, Notes).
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
