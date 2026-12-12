# Keeping packs fresh when upstream changes often

A pack is a snapshot of its sources. Each verdict carries `data_as_of`; after 30 days `stale_data` is true. This page
covers four things: how a new upstream release becomes a new pack in production, what is automated, what a person
approves, and how to roll back.

## 1. Sources and owners

| Source | Owner | How it changes | What we need from the owner |
|---|---|---|---|
| ViLeOn knowledge graph | ViLeOn's author | release tags on github.com/tmquan/ViLeOn | the built KG of each release as a downloadable archive (section 8) |
| vbpl.vn metadata (Hugging Face mirror `th1nhng0/vietnamese-legal-documents`) | the dataset's maintainer | new dataset revisions | nothing: revisions are public |
| An adopter's own crawl (`pack overlay --activate`, docs/adopter-guide.vi.md) | the adopter | the adopter's export | the adopter lays each export over the base pack itself; those packs are never published |
| Texts of the amending documents (Hugging Face `tmquan/thuvienphapluat-vn-vbpl`), only for packs with article-level data (`pack build --texts`, 0.4.0) | ViLeOn's author | new dataset commits; only a commit that changes a documents shard matters | nothing: commits are public |

## 2. The pipeline

```
pipeline schedule (REFRESH=1)
  └─ refresh job (ci/run.sh refresh, automatic)
       1. pack pull --channel stable            the pack in production
       2. pack upstream                          newer ViLeOn release or vbpl revision? no → stop
       3. ci/fetch_inputs.py                     ViLeOn KG archive ($VILEON_KG_URL) + vbpl files at that revision
       4. pack build                             input contract (E2): a renamed or missing column fails here;
                                                 new values, new columns, odd dates are recorded as drift
       5. pack diff --id-map --changed-ids       what changes, and which ids downstream must refresh
       6. pack gate stable new                   bounded change, no blocking drift, known answers hold
       7. pack publish --channel latest          the channel index is written last
  └─ promote-stable job (manual: a person)      pack promote --from-channel latest --channel stable
deployments
  ├─ Kubernetes: the Helm value pins pack name + manifest sha256 → rolling update
  └─ a single instance: serve --follow-channel stable picks it up by itself
```

The refresh job keeps `artifacts/` for 90 days: `upstream.json`, `diff.md`, `id-map.csv`, `changed-ids.csv` and
`gate.json`. These files are what the person approving a promotion reads.

**Packs with article-level data (Layer 2, docs/design.md §11).** When `stable` has the article files, `pack upstream`
also lists the texts dataset's documents shards at its latest commit (the tree API: path → sha256), and the texts are
due only when a shard differs from the ones the pack was built from (`sources[texts].inputs`); a commit that touches
only the dataset card or other files is no rebuild. The tree's next pages are followed only on the Hugging Face endpoint
(or `$HF_ENDPOINT`), and an answer of an unexpected shape makes the source unreachable (exit 3). A recorded revision
that pins no commit (shorter than 7 hexadecimal characters, or a name such as `main`) is always due. When something is
due, `ci/fetch_inputs.py` fetches every shard at that 40-hex commit (never a branch), checks each one's sha256 against
the tree's, and keeps them by sha256 in `TEXTS_CACHE_DIR` (re-checked on reuse); `ci/run.sh refresh` then builds with
`--texts`. Budget per due refresh, measured with the 2026-12 inputs on an Apple-silicon Mac: ~2.8 GB of download (none
when the cache holds the shards), 400 s and 1.36 GiB peak for the build, 5.5 s and ~650 MB for the gate; give the
refresh job ≥ 3 GiB and a persistent or cached `TEXTS_CACHE_DIR` (the CI job's runner size is not changed by this). A
damaged shard stops the build with an error that names it: download that shard again. `pack gate` fails a refreshed pack
that would drop the article files (check "article level").

## 3. Cadence playbook

| Upstream releases | Schedule the refresh | Automated | A person approves | Upstream release → production |
|---|---|---|---|---|
| Daily (e.g. a mirror refreshed every night) | daily, 02:00 | check, build, gate, publish to `latest` | promotion to `stable` in a weekly batch (or daily, if the team wants it); every gate failure | ≤ 1 week (≤ 1 day with daily promotion) |
| Weekly | weekly (Monday 02:00 Asia/Ho_Chi_Minh) | the same | each promotion, the same day; every gate failure | ≤ 1 working day |
| Monthly or per release | weekly anyway: a run with nothing new stops after the upstream check (about a minute) | the same | each promotion; every gate failure | ≤ 1 week after the release |

The machine time is small: a build takes about 10 s (about 7 minutes with the texts), a gate about 10 s, and the
downloads a few minutes. The time to production is the review.

## 4. What a person approves

Two tiers decide where a new pack goes:

| Tier | Decides | Rule |
|---|---|---|
| The gate (`pack gate`) | whether the pack reaches `latest` at all | format, checksums, no blocking drift, the article files and the document links pass the publish guard, every profile loads, the known answers hold; state flips ≤ 5%, new conflicts ≤ max(50, 10%), removed documents ≤ 1%; with the article level in both packs, article events removed ≤ 5% and parsed pairs lost ≤ 5% |
| The auto policy (`pack promote --auto`, `AUTO_PROMOTE=1`) | whether `stable` follows `latest` without a person | the gate passed for this very pack, with no gate warning and no drift warning; state flips ≤ 0.5%, new conflicts ≤ 20, no removed document; article events removed ≤ 0.5% and parsed pairs lost ≤ 0.5%; not the first pack with the article level |

Why these defaults: on the real pack about 20 of ~170,000 documents end a day (~0.01%), so 0.5% is several weeks of
normal change. A daily or weekly refresh is promoted by itself. A catch-up after months of upstream lag waits for a
person: the vbpl.vn mirror's four months, for example, hide ~1,700 endings (~1%, `pack info` shows the estimate). The
same goes for an export that changed in bulk. Conflicts appear a handful at a time, so more than 20 in one step
means two sources disagree in bulk. Removals are rare, so any removal deserves a look.

Tune the policy with CI variables: `AUTO_MAX_FLIP_SHARE` (default 0.005), `AUTO_MAX_NEW_CONFLICTS` (20),
`AUTO_MAX_REMOVED_SHARE` (0), `AUTO_MAX_ARTICLE_REMOVED_SHARE` (0.005), `AUTO_MAX_PARSED_LOST_SHARE` (0.005), and
`AUTO_ALLOW_DRIFT_WARNINGS=1` (blocking drift never passes). `pack gate` takes the article bounds as
`--max-article-removed-share` and `--max-parsed-lost-share`. A parser or texts upgrade above the auto bounds waits for
a person: one such upgrade removed 0.91% of the article events and lost 3.69% of the parsed pairs while adding far
more; the 0.4.0 parser (`amend-parse-v3`, which records a change only for what it read in full) against the build of
the same inputs before it removed 3,089 of 88,974 article events (3.47%; a moved date counts), added 4,882 and lost
493 of 10,949 parsed pairs (4.50%, gaining 369), inside the gate's 5% but far above the auto bounds. So does the
first pack with the article level. A gate report made before the coverage counts existed asks to rerun the gate with
this version. When the policy says no, the refresh job exits 4. Let CI allow that exit code; the manual
`promote-stable` job waits for a person. Every promotion is in the registry index's history, with `by: auto-promote`
or `by: promote`.

**The first pack with document links.** 0.4.0's builder also keeps vbpl.vn's "Bãi bỏ" (repealed by) relationships
that no event accounts for, as `document_links.parquet` (2,657 links in the 2026-12 build), and the fused profiles read
a link that contradicts an in-force status resting only on vbpl.vn's records as `conflict` (docs/design.md §5.3). The
first such pack therefore brings conflicts in bulk: against the 0.3.2 pack, 1,173 → 2,784 on 2026-12-09 (+1,611;
the default bound is +117), every one of them a link (state flips 1,652 of 169,613, 0.97%; 19 documents removed, the
vbpl.vn records the crosswalk now folds into their ViLeOn documents, design §4). Do not loosen the default: run that
one gate with an explicit `--max-new-conflicts` set to the count the gate reports as links (1,611 here), after a
person has read `diff.md`; the gate then passes, and a person promotes the pack (the auto policy refuses it, as it
refuses any first pack with the article level). Later refreshes need no explicit bound.

- **Promotion to `stable`:** with `AUTO_PROMOTE=1`, whenever the auto policy says no; without it, always. Read `diff.md`: the state flips by from→to with examples, documents and events
  added or removed, and the conflict delta. Spot-check a few flips on vbpl.vn. When many states flip, use `audit-pack
  sample` on the new pack (docs/accuracy-audit.md). Then run the manual `promote-stable` job, or
  `vn-legal-validity pack promote --from-channel latest --channel stable`.
- **A gate failure:** always. `gate.json` names the failed checks:
  - **state flips over 5%, new conflicts over max(50, 10% of the current), or removed documents over 1%:** an
    export or a mapping changed in bulk. Find out why before publishing anything.
  - **blocking drift:** an upstream release changed a column's form, emptied a column, brought an unknown value
    on more than 1% of a table's rows, or brought a new vbpl relationship kind that the data rule accepted.
  - **a known answer failed:** the 2021 Labour Code replacement (or, with the article files, the repeal of Điều 6
    Nghị định 100/2019/NĐ-CP) no longer holds. The data is wrong somewhere.
  - **article events removed or parsed pairs lost over 5%:** a parser or texts change dropped article-level data in
    bulk. `pack diff` counts article events as rows keyed by the builder's key (acting and affected document, unit,
    operation, date, acting article, `attached`), so a moved date is −1/+1; change ids are positional within a pack
    and never compared. `narrowed` and `uncertain_from` are not in the key: a rebuild that moves only those shows no
    row change (`pack info`'s `stats.articles` counts them). Evidence-only rows (changes no event links) are counted
    apart (`evidence`), never among the changes or the gate's bounds.
  - **`article files` or `document links` failed:** the publish guard refuses the listed files (a column outside
    the contract, a value of no known form, an unreadable file). Such a pack never travels; rebuild it.
  - **a pack that does not load** (one article file listed without the other, an unreadable file): reported as a failed
    `compared` check, never a traceback; `pack diff` checks both packs' checksums before comparing them. An overlay made
    by a version that does not know the article files lists none: rebuild it with this version (`pack overlay <its base>
    --metadata <your file>`).
- **A build that fails on the contract** (a renamed or missing column): the message names the closest columns
  present. Update `src/vn_legal_validity/schema.py` (and the builder) in a release of vn-legal-validity, then rebuild.

### When upstream adds values

A new ViLeOn validity class, change kind or vbpl.vn status is read safely until someone decides what it means:

- an unknown validity class or status is `unknown`, never "in force";
- an unknown change kind never ends a document.

To adopt the value:

1. Add it to the known values in `schema.py` and to the right list in `index.py` (for example `ENDED_AT_SNAPSHOT`,
   `VBPL_SUSPENDED`).
2. Add a synthetic test.
3. Release vn-legal-validity, then rebuild. The next gate shows the flips this causes.

## 5. Rolling out a stable pack

- **Kubernetes:** pin the pack in the Helm values (`pack.name` and the sha256 of its `manifest.json`;
  `vn-legal-validity pack channels --json` shows both). Change the pin through the deployment repository's usual
  review, and a rolling update replaces the pods. Pods never follow a channel on their own: a pinned pack makes
  every pod and every rollback exact.
- **A single instance** (a VM, `docker run`): `vn-legal-validity serve --follow-channel stable --check-every 6h` (and
  `mcp --http`). It checks the channel at start and then at each interval, pulls a new pack (verified), and swaps it
  in through the verified hot reload. A failed update keeps the current pack. Metrics:
  `vn_legal_validity_pack_follow_checks_total` and `vn_legal_validity_pack_follow_last_check_timestamp_seconds`. A
  reload briefly holds two packs (docs/production.md §7).
- **In process** (the library or the agent middleware inside an application): run `vn-legal-validity pack pull --channel
  stable` at start-up and load the result. Restart, or load a new `ValidityIndex`, on the application's own schedule.
- **An adopter's own data** ([adopter-guide.vi.md](adopter-guide.vi.md)): after each export, `pack overlay <base>
  --metadata <file> --activate --keep N` (a cron job, or the Helm chart's `refresh` CronJob) lays it over the base pack,
  gates the change with a routine refresh's thresholds and moves `current`; services started with `--pack current
  --watch` reload by themselves. Exit 4 means a person reviews; a new base pack (an upstream release) is picked up by
  naming it as the base of the next run.

## 6. Refreshing downstream: `changed-ids.csv`

A downstream index that stores pack ids must refresh the rows whose verdict or id changed. One example is the
Milvus adapter's `vv_doc_id`; another is an answer cache keyed by cited documents.
`pack diff OLD NEW --changed-ids changed-ids.csv` writes one row per such document:
`new_id,old_id,change,old_state,new_state`. The `change` value is one of:

- `state_changed`: the verdict changed. Re-enrich the row; evict cached answers that cite the document.
- `remapped`: the same document under a new id (an upstream renumbering). Re-enrich the row so it stores the new
  id; the verdict is unchanged.
- `added` / `removed`: documents that appeared or disappeared.

With Milvus:

1. Select the rows whose `vv_doc_id` is in the `old_id` column.
2. Run `vn_legal_validity.adapters.milvus.enrich(rows, new_index, ref_of)` on them.
3. Upsert.

`id-map.csv` (`old_id,new_id,method`) records how each old id was matched:

- `same_id`;
- `number+date+issuer`;
- `unique_number`, for a number unique among the unmatched documents with the same issue year.

The match is never fuzzy.

## 7. Rollback

Packs are immutable, so every published pack stays available.

- **The channel:** `vn-legal-validity pack promote <previous name> --channel stable`. The index keeps the history of
  every channel move.
- **Kubernetes:** revert the pin.
- **A single instance:** wait for its next check, or send SIGHUP once the channel points back.

## 8. Setting it up

1. **The first stable pack, by hand:** build it, then
   `vn-legal-validity pack publish <pack> --channel latest` (token in `VN_LEGAL_VALIDITY_GITLAB_TOKEN`), then
   `vn-legal-validity pack promote --from-channel latest --channel stable`.
2. **ViLeOn's KG as an archive.** This is the request to ViLeOn's author: per release, a `.tar.gz` holding
   `documents.parquet`, `changes.parquet`, `articles.parquet`, `sources.parquet` and
   `release.json` (`{"version", "as_of", "commit"}`), published where CI can download it (a release asset or a
   dataset). Until that exists:
   1. Build ViLeOn locally (`python -m vlonto.cli all` in ViLeOn's repository).
   2. Add a `release.json` and tar `build/kg`.
   3. Upload it where CI can download it (a release asset, a generic package registry or a dataset).
3. **The schedule.** A scheduled CI job running `ci/run.sh refresh` (cron `0 2 * * 1`, Asia/Ho_Chi_Minh), with
   these variables:
   - `REFRESH=1`;
   - `AUTO_PROMOTE=1`, to let a normal change reach `stable` without a person (section 4), optionally with the
     `AUTO_*` thresholds;
   - `VILEON_KG_URL`, the archive's URL;
   - `VILEON_KG_TOKEN`, masked, when the archive is private. It goes only to the URL's own origin over https: a
     redirect to another scheme, host or port, or to plain http, drops it. The archive is unpacked within a byte
     bound, member by member, never whole in memory.

   The refresh job reads the registry token from `VN_LEGAL_VALIDITY_PACK_TOKEN`.
4. **Alerts.** Alert on `vn_legal_validity_pack_age_seconds` and `vn_legal_validity_pack_estimated_unseen_endings`
   (docs/production.md §6), on a refresh job that fails twice in a row, and on `latest` staying ahead of `stable`
   for more than a week (`pack channels`).
