# Recipe: validity inside a Milvus search

Hide what is known not to apply on the question's date **inside** the vector search, before ranking, and keep the
badges (`annotate`) for what remains. Extra `milvus` (only for `add_validity_fields`; the rest is pure Python).

## 1. Schema

```python
from pymilvus import MilvusClient
from vn_legal_validity.adapters.milvus import add_validity_fields

schema = MilvusClient.create_schema(auto_id=False)
# ... your fields: id, vector, text, so_ky_hieu, co_quan_ban_hanh, ...
add_validity_fields(schema)
```

| Field | Type | Meaning |
|---|---|---|
| `vv_doc_id` | VARCHAR(64) | the pack's document id; "" when the reference did not resolve or is ambiguous |
| `vv_valid_from` | INT32 | issue date (yyyymmdd); rows are hidden before it (citing them would be an anachronism) |
| `vv_valid_to` | INT32 | first day not in force: ended or suspended; 0 = none, unknown or conflict |
| `vv_unknown` | BOOL | the pack cannot date the document |
| `vv_conflict` | BOOL | the sources disagree on some date; with `keep_conflicts` (default) the row is never hidden for having ended |
| `vv_as_of` | INT32 | data date of the pack that computed the fields |

For an existing collection, add the fields if your Milvus version can add fields to a collection; otherwise they go
in at the next re-index.

## 2. Indexing time

```python
from vn_legal_validity import ValidityIndex
from vn_legal_validity.adapters.milvus import enrich

index = ValidityIndex.load("/path/to/vileon-2.0.0+vbpl-8977887")
rows = enrich(rows, index)       # each row names its document by so_ky_hieu (+ co_quan_ban_hanh), ref, or vv_doc_id (a pack id; never your doc_id)
client.insert("laws", rows)
```

`enrich` computes the fields once per document (not per chunk), from `state` alone. Pass `ref_of=` when your rows
name documents another way; return `(number, issuer)` for local documents, whose numbers are often shared across
provinces.

## 3. Query time

```python
from vn_legal_validity.adapters.milvus import filter_expr

day = "2026-12-09"                         # the date of the question or of the facts, not always today
expr = f"({your_filter}) and {filter_expr(day)}" if your_filter else filter_expr(day)
hits = client.search("laws", data=[query_vector], filter=expr, limit=50, output_fields=[...])
```

`filter_expr(day)` hides rows whose document is known to be ended, suspended or not issued on that day. It keeps
forthcoming documents (issued, not yet effective: the question may be about them), unknown ones and conflicts:
"the data cannot tell" never becomes "not in force". Stricter: `keep_unknown=False`, `keep_conflicts=False`.

Then re-rank (Nemotron Rerank) and add badges with `index.annotate(hits, day)` or the REST/MCP adapters: relevance
and validity are separate signals, and the badges tell the model why a document is or is not current.

## 4. Refresh

```python
from vn_legal_validity.adapters.milvus import changed_rows

changed = changed_rows(index, since=last_refresh)                  # {doc_id: new fields}
ids = list(changed)
for row in client.query("laws", filter=f"vv_doc_id in {ids!r}", output_fields=["*"]):
    client.upsert("laws", [row | changed[row["vv_doc_id"]]])
```

Run it after each pack update (for example weekly). When the pack's data date changes (`vv_as_of`), re-enrich
everything: dateless statuses and new documents are not change events.

## Semantics, checked

`tests/test_milvus_adapter.py` evaluates the generated expressions in Python and on milvus-lite and checks that
they agree. Note: the contract's `Validity` has no issue date, so `enrich` finds it by probing `state` (a binary
search on the day `not_issued` stops); an `issue_date` field in the contract would make that a lookup.
