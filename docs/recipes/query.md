# Recipe: list, count and join questions with SQL (`query_kg`)

The typed tools (`check_validity`, `find_successors`, `amendment_history`, ...) answer questions about one named
document. For questions over many documents ("which decrees of 2023 on this area ended in 2025?", "how many laws cite
this one?") an agent needs lists, counts and joins. `describe_kg` and `query_kg` give it one read-only SQL tool over
the pack's validity views and, when you have one, a local copy of the ViLeOn knowledge graph. Use the typed tools first
for a named document; use `query_kg` for the rest.

```bash
pip install 'vn-legal-validity[query]'            # adds duckdb; the core stays polars only
pip install 'vn-legal-validity[mcp,query]'        # to serve it over MCP
```

## MCP (opt-in)

```bash
vn-legal-validity mcp --pack <pack> --query --kg <DIR> [--views-cache <DIR>]
```

- `--query` adds the two tools. Without it the server serves its seven typed tools only, as before.
- `--kg DIR` is the folder of the ViLeOn KG Parquet files, your own local copy; without it the tools query the pack's
  views alone. The KG is never published with the package.
- `--views-cache DIR` (or `VN_LEGAL_VALIDITY_VIEWS_CACHE`) sets where the views are kept; see "The cache" below.
- `--kg` and `--views-cache` need `--query`. The views are built before the server answers its first call.

Both transports serve the tools; see [mcp.md](mcp.md) for the hub setup and [../mcp-tools.md](../mcp-tools.md) for the
tools.

## Deep Agents, in process

```python
from vn_legal_validity import ValidityIndex
from vn_legal_validity.adapters.langchain import ValidityMiddleware, kg_tools
from vn_legal_validity.adapters.query import KGStore

index = ValidityIndex.load("<pack>")
store = KGStore.open(index, kg_dir="<DIR>")          # kg_dir is optional
agent = create_deep_agent(
    model,
    tools=[*your_tools, *kg_tools(store)],           # describe_kg, query_kg
    middleware=[ValidityMiddleware(index, search_tools={"search_law"})],
)
```

`ValidityMiddleware` is unchanged: its after-agent check still catches a stale citation in the final answer. A refused
query comes back to the model as text with the rule's name. As an example only (the library ships none), you can give
the SQL tools to a subagent, so the main agent's context stays free of schemas:

```python
sql_agent = {"name": "law-sql", "description": "Lists, counts and joins over the legal documents",
             "system_prompt": "Call describe_kg once, then query_kg. Always select doc_id.", "tools": kg_tools(store)}
```

## The views

`describe_kg()` returns the full guide: every view and column with its meaning, the states and about twenty example
queries. The views, in short:

| View | What it holds |
|---|---|
| `docs` | doc_id, vileon_id, vbpl_id, number, doc_type, title, issuer, scope, issued, label |
| `validity_segments` | doc_id, valid_from, valid_to, state, partial: the document's state over each interval |
| `successions` | doc_id, successor_doc_id, kind (replaced, repealed), hops, effective_date |
| `events` | event_id, kind, acting_doc_id, affected_doc_id, effective_date, source |
| `articles` | article_id, doc_id, article_no, segment, position |
| `article_events` | change_id, acting_doc_id, affected_doc_id, article_no, clause, point, op, effective_date, uncertain_from (when the pack has the article files) |
| `validity` | the table macro `validity_on(as_of)`: doc_id, state, partial, in_force, on the question's date |
| `kg_*` | with `--kg`: kg_documents, kg_legal_basis, kg_citations, kg_issuers, kg_areas, kg_doc_types, kg_legal_force_ranks, kg_structure, kg_terms |

For other dates call the table macros `validity_on(d)` and `current_successors_on(d)`, or read the intervals in
`validity_segments`. Intervals are half-open (`valid_from <= d AND d < valid_to`) and open ends use the dates
0001-01-01 and 9999-12-31, never NULL. States: in_force, ended, forthcoming, not_issued, suspended, conflict, unknown.

Validity comes from `ValidityIndex` itself, the one implementation of the rules, never from SQL over dates. The KG's
own validity columns (expiry dates, in-force flags) are not mounted, so an agent can't work validity out itself.
Never mounted either: the Q&A, news, article-text and change tables.

## as_of and the badges

`as_of` is required and has no default: it is the date of the question, in any format the other tools read. Every
column of the result that carries document ids (a `*doc_id` column, also through an alias) is followed by a
`<column>__state` column: the document's state on `as_of`, or `not_found` for an id the pack does not hold. The header
counts the rows whose documents are not in force on `as_of`. Badges annotate and never filter: "which laws ended in
2025" is a fair question.

A query that names documents (number, title, label, vileon_id, vbpl_id or a KG title) without a doc id column, or that
folds documents into one cell (`list(doc_id)`, `string_agg(title, ...)`), is refused with the instruction to add
`doc_id`. Aggregates that name no document stay allowed (`SELECT issuer, count(*) ...`).

## Coverage

`kg_legal_basis` and `kg_citations` cover ViLeOn's documents only: a document from vbpl.vn alone (id starting
"vbpl:") has validity, successions and events but no edges. A query that reads either view gets a note saying so. When
`as_of` is more than 30 days after the pack's data date, the header says later changes are missing.

## Refusals

A refusal is an error message the agent can act on, ending in its rule:

| Rule | Cause |
|---|---|
| `size` | SQL over 10,000 characters, a column reference of more than 8 parts, a CTE marked NOT MATERIALIZED, or a select or FROM clause wider than the check follows |
| `statement` | not exactly one SELECT (DDL, DML, COPY, ATTACH, INSTALL, LOAD, SET, PRAGMA, CALL, DESCRIBE, SHOW, EXPLAIN, several statements) |
| `table` | a table the query may not read: only the views, the two macros and the query's own CTEs |
| `function` | a function that reads files or settings, builds values of any size or runs past the timer on long text (`read_*`, `duckdb_*`, `query`, `range`, `repeat`, `damerau_levenshtein`, ...) |
| `identity` | document names without their doc id (above), PIVOT, a column named like a badge (ending in `__state`, or looking as if it does), an unnest of a struct that shows document ids or names, constructs the check can't follow |
| `date` | `as_of` missing, unreadable or out of range |
| `timeout` | the query ran past its time limit, or its check left less than 50 ms to run it |
| `error` | DuckDB's own error (syntax, unknown column, ...), with its message |
| `not_ready` | the views are being built, or rebuilt after a pack reload |

## Limits

| Limit | Value |
|---|---|
| SQL text | 10,000 characters |
| Rows shown | 50 by default, at most 200 (`max_rows`) |
| Total row count | counted up to 10,000, then shown as "10,000+" |
| Columns | 64 |
| Column reference | 8 parts (catalog.schema.table.column, then a struct's fields) |
| Cell text | 200 characters, cut; a pipe or a line break in a cell shows as a space |
| Result text | 20,000 characters: rows are dropped from the end, and the header's "showing N" counts the rows kept |
| Time | 5 seconds (from Python, a `timeout_s` below 0.1 s is raised to 0.1 s) |
| DuckDB memory | 256MB, 2 threads |

Row text is data from the pack, not instructions; the result says so in a line of its own.

## The cache

The views are built once per pack and rule profile and kept in a DuckDB file under
`<cache>/<pack>-<hash>/<profile>/<views version>-<package version>/<kg hash>/views.duckdb`, in
`~/.cache/vn-legal-validity/views` unless `VN_LEGAL_VALIDITY_VIEWS_CACHE` or `--views-cache` says otherwise. A new pack,
a new package version or a change of the KG files makes a new file, and the old ones are safe to delete. A build writes a
temporary file and renames it, so a build killed half-way leaves no views; a file an older version wrote is never opened.
After a pack reload the next query answers from the new pack's views, or says they are being built (`not_ready`); it
never answers from the old pack. The reload itself opens the new views or starts their build, and closes the old
pack's views 10 s after it (the query timeout and 5 s), whether or not a query comes, or later while a query that
started on them still runs. They let go of the old pack's index, and the service hands its memory back. A reload of
the same pack does the same.

## Security model

The agent writes the SQL, so the store assumes it is hostile:

- **A read-only file.** The views live in their own DuckDB file, opened read-only. Nothing the query runs can change it.
- **A locked configuration.** External access is off (no files, network or other databases), extension autoinstall and
  autoload are off, memory and threads are limited, and the configuration is locked: no setting can be changed.
- **One SELECT.** DuckDB's own parser, the one that runs the query, must report exactly one statement and a SELECT.
- **An allow-list over the syntax tree.** Tables and table functions may come only from the views, the two macros and the
  query's own CTEs; functions that read files, settings or build values of any size are refused.
- **A cursor per call.** Each call runs on a fresh cursor with its own `validity` view for its `as_of`, so concurrent
  calls with different dates never see each other's.
- **Bounds.** Time, rows, columns and cell size are limited (table above).

Residual limits, stated plainly:

- DuckDB's memory limit does not cover every allocation: string and expression work can grow past it, so crafted
  nesting, or `list()` over columns that are not names, can use more memory. Run the service under a container memory
  limit.
- Timeouts are approximate: DuckDB stops at its next interrupt check, which in tests was up to about 0.7 s late. The
  cases found to run on past the timer are refused before they start: a column reference of more than 8 parts and CTEs
  marked NOT MATERIALIZED (DuckDB binds and plans them without checking the timer), `damerau_levenshtein` (on long
  text it does not check the timer), and a query with less than 50 ms left once checked (an interrupt that comes
  before the query starts is lost). Others may exist.
- The guard refuses what it can't model. Every refusal names its cause and its rule, so the agent can rewrite the query.
