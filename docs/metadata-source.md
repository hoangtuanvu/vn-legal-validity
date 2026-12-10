# An adopter's own validity metadata (third source)

ViLeOn's validity data is a snapshot (2026-11-08) and vbpl.vn's mirror is older (2026-08-08). An adopter that crawls
legal documents itself usually knows newer statuses. `pack build --metadata` adds that knowledge as a third source,
so the layer stays fresh between pack releases, with every verdict still traceable to its source.

```bash
vn-legal-validity pack build --vileon <ViLeOn build/kg> --vbpl <vbpl data dir> --vbpl-revision <rev> \
    --metadata corpus-status.csv --metadata-as-of 2026-12-01 --metadata-name "corpus export 2026-12-01"
vn-legal-validity pack diff vileon-2.0.0+vbpl-8977887 vileon-2.0.0+vbpl-8977887+meta-<sha7> --on 2026-12-09
```

Review the diff (state flips, new conflicts) before the new pack goes live.

## File

CSV (UTF-8 with a header row), Parquet, or JSON Lines; one row per document.

| Column | Required | Meaning |
|---|---|---|
| `number` | yes | the document number as written (số hiệu), e.g. `25/2024/QĐ-UBND` |
| `status` | yes | `in_force`, `ended`, `partly_ended`, `suspended`, `not_yet_effective` or `unknown` |
| `as_of` | yes, or `--metadata-as-of` | the date the row's status was true (when it was crawled) |
| `issue_date` | recommended | issue date: it disambiguates numbers that several documents share |
| `effective_date`, `end_date` | if known | `end_date` for `ended` (without it, the end counts from `as_of`) |
| `successor_numbers` | if known | numbers of the documents that replace it (a list, or one string separated by `;`) |
| `issuer`, `doc_type`, `title` | optional | for documents the pack does not know yet, and for issuer-aware lookups |
| `id` | optional | the adopter's own id, kept as provenance (never read as a pack id) |

Dates: `YYYY-MM-DD` or `D/M/YYYY`. vbpl.vn's statuses map as: Còn hiệu lực → `in_force`; Hết hiệu lực toàn bộ, Không
còn phù hợp → `ended`; Hết hiệu lực một phần → `partly_ended`; Ngưng hiệu lực → `suspended`; Chưa có hiệu lực →
`not_yet_effective`; Chưa xác định → `unknown`.

A row without a number is skipped and counted. A bad status or date, or a row with no `as_of`, fails the whole
build with the row numbers, so a broken export never reaches a pack.

## How rows join the pack

One to one, never fuzzy (the same rule as ViLeOn ↔ vbpl): number + issue date first; else a number that only one
pack document and only one row carry, when their issue years agree (or a date is missing). A row that joins no
document becomes a metadata-only document `meta:<id>`, which the layer can resolve and date like any other.

## Precedence (profile `vileon+…+metadata`)

1. Dates: ViLeOn's, else vbpl's, else the metadata's (gaps only).
2. Where ViLeOn and vbpl cannot tell (`unknown`), the metadata decides.
3. A newer end beats an older in-force claim: vbpl said "in force" on 2026-08-08, the metadata says ended on
   2026-10-01 → `ended`.
4. An end contradicted by an explicit "in force" claim made at or after it is `conflict`, whichever source is newer:
   ViLeOn said "in force" on 2026-11-08 and the metadata says ended on 2026-10-01 → `conflict`; vbpl says ended on
   2024-01-01 and the metadata says "in force" as of 2026-12-01 → `conflict`. Every source shows in
   `Validity.sources`, and the Vietnamese text names them.
5. A presumption never beats an explicit status: ViLeOn's "presumed in force (amended)" loses to the metadata's end.
6. A conflict between ViLeOn and vbpl stays a conflict: the metadata never resolves it silently.
7. Successor numbers become `replaced` events when the number names exactly one document and no source links the
   pair yet.

Profile `vileon` ignores the metadata, and a pack built without it is unchanged.

## The manifest

The pack records the source (`name: metadata`, the file name or `--metadata-name`, its sha256, `as_of` = the newest
row), the join statistics (matched, metadata-only documents, rejected year mismatches, successor events) and
`format_version: 2` (readers must know the `meta_*` columns).

## Whose data it is

A pack built with an adopter's metadata contains the adopter's data. It stays with the adopter: never publish or
share it, and never build it on a machine the adopter does not control.
