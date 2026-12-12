# Recipe: coverage and audit, run on the customer's side

Two commands answer the questions to settle before and after adopting the layer. Both run where the data lives.
Only their aggregate summaries need to leave: no document numbers, titles or issuers, and no answer text.

## 1. Coverage: can the pack resolve and date our documents?

Input: the customer's list of documents (CSV/TSV, Parquet or JSONL), one row per document.

```bash
vn-legal-validity coverage documents.csv --number-col so_ky_hieu --type-col loai_van_ban \
    --issuer-col co_quan_ban_hanh --date-col ngay_ban_hanh --on 2026-12-09 --pack <pack> > coverage.md
```

- `--number-col` (required): the document number as written (`45/2019/QH14`).
- `--type-col`: the document type, put in front of the number and used to break down the results.
- `--issuer-col`: settles local numbers that several provinces share; without it they count as ambiguous.
- `--date-col`: the issue date, passed in the reference as `ngày <date>`.
- `--on`: the date for the validity states (default today). `--format json` gives the same numbers as JSON.

The summary reports these shares of rows, overall and by document type:
- resolved to one document;
- ambiguous;
- not found;
- no number;
- validity known (in force, ended, forthcoming, not issued, suspended).

It also gives the counts per state and per resolution method. Read it as follows:
- **Ambiguous is high:** pass the issuer column.
- **Not found is high:** the documents are outside the pack's sources (for example internal documents). Tell us the
  types.
- **Validity known is low on resolved rows:** the sources do not date these documents yet.

## 2. Audit: how often do the answers cite law that is no longer in force?

Input: answers as JSONL, one object per answer, with at least an id and the answer text. An agent's logs or a
published Q&A bank both work.

```bash
vn-legal-validity audit answers.jsonl --text-field answer --id-field id --date-field asked_on \
    --pack <pack> --per-answer per-answer.jsonl > audit.md
```

- `--date-field`: each answer's date (the date the question was asked or the answer published). Without it every
  answer is checked on `--on` (default today).
- **Stale-citation rate**, as the reference evaluation defines it: among answers that cite at least one document the pack can
  date, the share citing a document that had ended, was not yet issued, or was suspended on the answer's date.
  Answers that cite nothing, or only references the pack cannot resolve, are left out of the rate and counted apart.
- The summary also gives the citation-level rate and the count of each flag (`ok`, `ended`, `not_issued`,
  `forthcoming`, `suspended`, `conflict`, `unknown`, `ambiguous`, `not_found`, `phantom_article`, and since 0.4.0
  `article_repealed`, `article_amended`, `article_unverified`).
- Article level (0.4.0, docs/design.md §11): the stale-citation rate above keeps its definition (documents only);
  the summary adds the share of answers citing a repealed article (`article_repealed_rate`, and per citation
  `citation_article_repealed_rate`) and the cautions apart (`answers_with_caution`, `caution_citations`), with
  `article_level` saying whether the pack has the article files (without them, citations into partly changed laws
  are `article_unverified`). These columns come with the fused profiles (`audit` uses the pack's default profile,
  `vileon+vbpl` for a pack with vbpl.vn's metadata); in profile `vileon` the summary, its keys and its Markdown are
  0.3's exactly.
- `--per-answer` writes one line per answer: id, date, flags, and each stale reference with its suggested successor.
  It is for the customer's editors and stays inside. It holds references, not the answer text.

Run the audit before enabling `ValidityMiddleware` and again after, on the same questions, to measure the change.

## 3. Changes: what changed since the last run?

```bash
vn-legal-validity changes --since 2026-11-08 --format csv --pack <pack> > changes.csv
```

The output lists change events (replaced, repealed, amended …) with an effective date in the range. Use it to evict
cached answers that cite an affected document, and to re-audit only the answers that cite one. `--evidence` adds the
evidence sentences, which only local packs built with `--evidence` carry.
