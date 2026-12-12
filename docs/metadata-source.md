# An adopter's own validity metadata (third source)

ViLeOn's validity data is a snapshot (2026-11-08) and vbpl.vn's mirror is older (2026-08-08). An adopter that crawls
legal documents itself usually knows newer statuses. `pack overlay` adds that knowledge to a built pack as a third
source, so the layer stays fresh between pack releases, with every verdict still traceable to its source. The
step-by-step guide for operators (in Vietnamese): [adopter-guide.vi.md](adopter-guide.vi.md).

```bash
# after each export: lay it over the base pack; --activate gates it and points `current` at it
vn-legal-validity pack overlay vileon-2.0.0+vbpl-8977887 --metadata corpus-status.csv --metadata-as-of 2026-12-01 \
    --activate --keep 7
vn-legal-validity serve --pack current --watch        # the service follows `current` by itself
```

`pack overlay` needs the base pack only, not ViLeOn's or vbpl.vn's sources, and gives the pack `pack build --metadata`
gives from those sources (tests/test_overlay.py compares them table by table, byte for byte, and verdict by verdict).
Each export replaces the previous one: an overlay given as the base (`current`, say) stands for the pack it lies over,
so exports never stack. The same base, file and options find the pack they made before. Building from the sources in
one step remains possible:

```bash
vn-legal-validity pack build --vileon <ViLeOn build/kg> --vbpl <vbpl data dir> --vbpl-revision <rev> \
    --metadata corpus-status.csv --metadata-as-of 2026-12-01 --metadata-name "corpus export 2026-12-01"
```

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
| `issuer` | yes for local documents | the body that issued it: a province's or a council's numbers (…/QĐ-UBND, …/NQ-HĐND) repeat across provinces, so these rows join by issuer (below); also used for documents the pack does not know yet and for issuer-aware lookups |
| `doc_type`, `title` | optional | for documents the pack does not know yet |
| `id` | optional | the adopter's own id, kept as provenance (never read as a pack id) |

Dates: `YYYY-MM-DD`, `D/M/YYYY` or `DD-MM-YYYY`. vbpl.vn's statuses map as: Còn hiệu lực → `in_force`; Hết hiệu lực toàn
bộ, Không còn phù hợp → `ended`; Hết hiệu lực một phần → `partly_ended`; Ngưng hiệu lực → `suspended`; Chưa có hiệu lực
→ `not_yet_effective`; Chưa xác định → `unknown`.

A row without a number is skipped and counted. A bad status or date, or a row with no `as_of`, fails the whole
build with the row numbers, so a broken export never reaches a pack.

## How rows join the pack

One to one, never fuzzy. A row that joins no document becomes a metadata-only document `meta:<id>`, which the layer
can resolve and date like any other.

- **Central numbers** (…/NĐ-CP, …/TT-BTC, …/QH15: the number's type names the body): the rule of ViLeOn ↔ vbpl.
  Number + issue date first; else a number that only one pack document and only one row carry, when their issue years
  agree (or a date is missing).
- **Local numbers** (a province's or a council's: …/QĐ-UBND, …/NQ-HĐND, …/CT-UBND; also any number a local pack
  document or a local issuer carries). The same number exists in many provinces (25/2024/QĐ-UBND for dozens of them),
  so the issuer decides:
  1. Number + issue date, unless the row's and the document's issuers name two different bodies; one to one among
     those pairs. Without an issuer, the exact date alone still joins when it names one document.
  2. Else number + issue year (or a date missing), with an issuer on **both** sides naming the same body; one to one
     among those pairs. A row from province A joins A's document even when the pack also holds B's with that number,
     and never B's alone.

  Two issuers name the same body when, set aside "tỉnh" / "thành phố" right after UBND or HĐND (or at the start), one
  is a whole-word phrase of the other, without diacritics or punctuation, with "Ủy ban nhân dân" = "UBND" and "Hội
  đồng nhân dân" = "HĐND", and a few common spellings (TP.HCM, Đắk Lắk / Đắc Lắc, Bắc Kạn / Bắc Cạn, Kon Tum). So
  "UBND An Giang", "UBND tỉnh An Giang" and "Ủy ban nhân dân tỉnh An Giang" are one body; "UBND tỉnh Hưng Yên" and
  "UBND thành phố Hưng Yên" are two (a province and a city); a field that says only "UBND" names none. A joint
  document's issuers ("Bộ Tài chính, Bộ Y tế") count one by one.

An act stored as several pack documents (a ViLeOn document and vbpl.vn records that the crosswalk could not pair,
docs/design.md §11.7) is one candidate, its canonical document: a row that joins it gives its facts to every document
of the act, and successor numbers can name such an act. `stats.metadata.matched` counts rows; `matched_act_documents`
counts the other documents of the acts that received a row's facts.

`pack overlay` and `pack build --metadata` print and record (`stats.metadata`) the rows kept apart this way:
`kept_apart_issuer_differs` (a document had the number but another body's issuer) and `kept_apart_no_issuer` (an
issuer was missing where it would decide), with examples in `stats.metadata.crosswalk`. Rows kept apart become new
documents, so a reference to that number then needs the issuer to resolve; fill in the issuer, or the issue date.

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
8. The rules beside the statuses (0.4.0, docs/design.md §5.3) apply here too, and the metadata counts as a source
   that affirms: a vbpl.vn repeal link makes a document `conflict` only when no in-force claim of ViLeOn or of the
   metadata was made as of the link's date or later, and an act that only amends an ended act stays in force when
   the metadata says so as of a date after that end.

Profile `vileon` ignores the metadata, and a pack built without it is unchanged.

## The manifest

The pack records the source (`name: metadata`, the file name or `--metadata-name`, its sha256, `as_of` = the newest
row), the join statistics (matched, metadata-only documents, rejected year mismatches, successor events) and
`format_version: 2` (readers must know the `meta_*` columns).

## Activation: `--activate`, `pack activate`, `current`

- The pack in use is the link `current` in the packs directory. It holds the pack's name only, so it resolves wherever
  the directory is mounted, and it is switched atomically. `serve --pack current --watch` (and `mcp`) reload when it
  moves; commands without `--pack` use it.
- The first activation (no `current` yet, or one without adopter metadata) checks integrity only: format, checksums,
  drift, every profile loads, the known answers hold. The change is printed, not limited: the whole effect of the
  adopter's data is change at that point.
- Later activations also bound the change against the pack in use: state flips ≤ 0.5% of all documents
  (`--max-flip-share`), ≤ 10% of the documents the adopter's data covers (`--max-metadata-flip-share`), ≤ 20 new
  conflicts (`--max-new-conflicts`), no removed document (`--max-removed-share`). A broken export (every row "ended",
  a shifted column) fails the second bound whatever the corpus size; a day's crawl stays far below it.
- Exit codes: 0 done (also when that very pack is already active); 1 failed (a bad export or a missing base: nothing
  is built); 2 a usage error; 4 built but not activated: a person runs the printed `pack diff`, then `pack activate`
  the new pack or fixes the export.
- `pack activate NAME` points `current` at a verified pack: an override after review, or a rollback. `--keep N` deletes
  the base's older overlays beyond the N newest, never the active one, the previous one or a base pack.
- Resources, measured on 2026-12-12 on the image's base (python:3.12-slim-bookworm) under a 1 GiB limit: a peak of
  650-651 MiB over the 0.3.2 pack and 660-662 MiB over the 0.4.0 pack (before the CLI set its allocator
  option and turned transparent huge pages off: about 850 MiB, and a 768 MiB limit was killed); about 15 MiB of disk
  per overlay.

## Whose data it is

A pack built with an adopter's metadata contains the adopter's data. It stays with the adopter: never publish or
share it, and never build it on a machine the adopter does not control.
