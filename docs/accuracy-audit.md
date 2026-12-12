# Accuracy audit (human review of the pack's verdicts)

Before anyone claims the layer's verdicts are right, a person checks a
sample against the official record. The `ended` and `in_force` verdicts each need at least 30 judged rows and a
precision of at least 95%. (ViLeOn's own precision rests on 30 relations judged by its build agent, and nobody has
measured recall.)

## 1. Draw the sheet

```bash
vn-legal-validity audit-pack sample --n 200 --on 2026-12-09 --seed 20261209 --out out/audit-2026-12-09.csv
```

The sample is stratified by state, source (vileon, vbpl, both, metadata) and scope (central or local):
- in force and ended get about 35% of the rows each;
- conflict, unknown, suspended, forthcoming and not issued get the rest.

The same seed always gives the same sheet. The file is UTF-8 with a byte-order mark, so a spreadsheet app shows the
Vietnamese correctly. `out/` is gitignored, and the sheet stays local.

In the fused profiles a document of an act stored as several pack documents (docs/design.md §11.7) shows the act's
state, `start`, `end` and sources, so its row agrees with every document of the act. A `conflict` that a vbpl.vn
repeal link makes (docs/design.md §5.3) shows the link among the row's sources (`relationship:Bãi bỏ`): check the
repealing act's text for what it repeals; part of the act only is still `correct` for `conflict`.

## 2. Review each row

1. Search the number from `lookup_hint` on vbpl.vn (Cơ sở dữ liệu quốc gia về pháp luật) and open the document.
2. Read Tình trạng hiệu lực, Ngày có hiệu lực, Ngày hết hiệu lực and the related documents (thay thế, bãi bỏ, sửa
   đổi).
3. Judge `our_state` **on the date in the `on` column**, not today:

| `our_state` | `correct` when the official record shows that on that date the document… |
|---|---|
| `in_force` | was in force (an amended or partly repealed document still counts) |
| `ended` | had expired, been replaced or been repealed, on or before that date |
| `suspended` | was suspended (ngưng hiệu lực) |
| `forthcoming` | was issued but not yet effective |
| `not_issued` | was not issued yet |
| `conflict` | write the official state in `note`; `correct` if the record is itself unclear or contradicts at least one of our sources, `wrong` if every source plainly agrees with it |
| `unknown` | write the official state in `note`; `correct` if the record has no status either, `wrong` if it states one (we missed knowable data) |

4. Write `verdict`: `correct` (đúng), `wrong` (sai) or `unclear` (không rõ). A blank verdict means the row was not
   reviewed. Use `note` for the official state, dates, or a wrong successor in `successors`.

200 rows take about 4–6 hours. The `stratum` column lets several reviewers split the sheet.

## 3. Score it

```bash
vn-legal-validity audit-pack score out/audit-2026-12-09.csv            # Markdown; --json for machines
```

The score reports precision per state as `correct / (correct + wrong)`, leaving blank and unclear rows out, with
Wilson 95% intervals. The command exits 0 only when the gate passes. Record the result (precision, interval,
judged rows, date, reviewer) with the pack's name, for example in its release notes.
