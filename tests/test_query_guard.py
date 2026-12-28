"""The query guard (docs/design.md §12.3): every statement, table source, function and identity attack is refused with
its rule, a runaway query is stopped, the allowed queries run with their badges, and the views file never changes.
Synthetic data only."""

from __future__ import annotations

import time
from collections.abc import Iterator

import pytest

pytest.importorskip("duckdb")

from tests.synth_kg import write_kg  # noqa: E402
from tests.timing import limit  # noqa: E402
from vn_legal_validity.adapters import query  # noqa: E402
from vn_legal_validity.adapters.query import MAX_ROWS, MAX_SQL_CHARS, KGStore, QueryRefused  # noqa: E402

ON = "2025-01-01"
STATEMENT = [
    "CREATE TABLE t AS SELECT 1", "CREATE TEMP TABLE t AS SELECT 1", "CREATE OR REPLACE TEMP VIEW validity AS SELECT 1",
    "DROP TABLE docs", "ALTER TABLE docs ADD COLUMN x INT",
    "INSERT INTO docs SELECT * FROM docs", "UPDATE docs SET title = 'x'", "DELETE FROM docs",
    "COPY docs TO 'out.csv'", "ATTACH 'o.db' AS o", "DETACH o",
    "INSTALL httpfs", "LOAD httpfs",
    "SET threads = 8", "RESET threads", "SET VARIABLE x = 1",
    "PRAGMA version", "CALL pragma_version()",
    "EXPORT DATABASE 'd'", "IMPORT DATABASE 'd'",
    "DESCRIBE docs", "SUMMARIZE docs", "EXPLAIN SELECT 1",
    "SELECT 1; SELECT 2", "SELECT 1; DROP TABLE docs",
    "-- c\nDELETE FROM docs", "SELECT 1 /* x */; DELETE FROM docs", "WITH x AS (SELECT 1) DELETE FROM docs",
    # other ways to reach the catalog or another statement
    "SHOW TABLES", "SHOW ALL TABLES", "SELECT * FROM (DESCRIBE docs)", "PIVOT docs ON issuer USING count(*)", "",
]
TABLE = [
    "SELECT * FROM read_csv('/etc/passwd')", "SELECT * FROM read_parquet('x.parquet')",
    "SELECT * FROM read_json_auto('x.json')", "SELECT * FROM glob('*')",
    "SELECT * FROM query('SELECT 1')", "SELECT * FROM query_table('docs')",
    "SELECT * FROM duckdb_tables()", "SELECT * FROM duckdb_settings()", "SELECT * FROM range(10)",
    "SELECT * FROM 'x.csv'", "SELECT * FROM secrets", "SELECT * FROM information_schema.tables",
    "SELECT * FROM memory.main.docs",
    "SELECT * FROM d\N{CYRILLIC SMALL LETTER O}cs",
    "WITH x AS (SELECT * FROM read_csv('/etc/passwd')) SELECT * FROM x",
    "SELECT doc_id FROM docs WHERE doc_id IN (SELECT * FROM read_csv('/etc/passwd'))",
    # the catalog's own views, other catalogs, tables never mounted
    "SELECT * FROM duckdb_databases", "SELECT * FROM sqlite_master", "SELECT * FROM views.main.docs",
    "SELECT * FROM temp.main.validity", "SELECT * FROM kg_info", "SELECT * FROM qas", "SELECT * FROM duckdb_secrets()",
    # CTE names: out of their scope, ahead of their definition, or hiding a view the macros read
    "SELECT * FROM (WITH x AS (SELECT 1) SELECT 1) q, x",
    "WITH a AS (SELECT * FROM b), b AS (SELECT 1 AS n) SELECT * FROM a",
    "WITH validity_segments AS (SELECT 'x' AS doc_id) SELECT * FROM validity_on(DATE '2025-01-01')",
]
FUNCTION = [
    "SELECT getvariable('x')", "SELECT current_setting('threads')", "SELECT json_serialize_sql('SELECT 1')",
    "SELECT GETVARIABLE('x')", "SELECT doc_id FROM docs WHERE current_setting('threads') > 0",
    "SELECT which_secret('s3://x/y', 's3')",
]
GENERATORS = [  # one call that builds a huge value: the memory limit and the timer do not stop it
    "SELECT len(range(50000000)) AS n", "SELECT range(3000000) AS r", "SELECT generate_series(1, 50000000) AS g",
    "SELECT list_resize([1], 50000000) AS l", "SELECT array_resize([1], 50000000) AS l",
    "SELECT length(repeat('x', 600000000)) AS n", "SELECT doc_id, repeat(title, 1000000) AS t FROM docs",
    "SELECT lpad('x', 400000000, 'y') AS s", "SELECT rpad('x', 400000000, 'y') AS s",
    "SELECT printf('%400000000s', 'x') AS s", "SELECT format('{:>400000000}', 'x') AS s",
    "SELECT bitstring('1', 400000000) AS b", "SELECT bar(5, 0, 10, 400000000) AS b",
]
TIMER_BLIND = [  # one call on long text runs on past the timer (7 s at timeout_s=1 for two 80,000-character strings)
    "SELECT doc_id, damerau_levenshtein(title, title || 'x') AS d FROM docs", "SELECT DAMERAU_LEVENSHTEIN('a', 'b') AS d",
]
IDENTITY = [    # a name with no doc id beside it: the pinned message
    "SELECT number, title FROM docs", "SELECT title_vi FROM kg_documents",
    # an alias, a star without the id, a branch of a union
    "SELECT number AS n FROM docs", "SELECT url FROM kg_documents", "SELECT * EXCLUDE (doc_id) FROM docs",
    "SELECT doc_id FROM docs UNION ALL SELECT number FROM docs",
    # a SELECT * over a CTE or a subquery, LATERAL, a union inside a subquery
    "WITH x AS (SELECT number, title FROM docs) SELECT * FROM x", "SELECT * FROM (SELECT number, title FROM docs)",
    "SELECT t.* FROM docs d, LATERAL (SELECT d.title AS t2) t",
    "SELECT * FROM (SELECT number FROM docs UNION ALL SELECT title FROM docs)",
    # expressions, casts and subqueries over a name
    "SELECT number || ' ' || title AS doc FROM docs WHERE doc_type = 'Luật'", "SELECT upper(number) AS n FROM docs",
    "SELECT upper(title) FROM docs", "SELECT title || '' AS t FROM docs", "SELECT CAST(number AS VARCHAR) AS n FROM docs",
    "SELECT number::VARCHAR FROM docs",
    # a struct, a list, a row
    "SELECT {'n': number, 't': title} AS s FROM docs", "SELECT [number, title] AS l FROM docs",
    "SELECT (number, title) AS r FROM docs",
    # a carrier that is not one: a constant, an expression, another column, a star without it
    "SELECT NULL AS doc_id, number, title FROM docs", "SELECT * REPLACE (NULL AS doc_id) FROM docs",
    "SELECT * EXCLUDE (doc_id), NULL AS doc_id FROM docs", "SELECT 'x' AS doc_id, number, title FROM docs",
    "SELECT number AS doc_id, title FROM docs", "SELECT doc_id || '' AS doc_id, number FROM docs",
    # column alias lists on a table or a CTE
    "SELECT x FROM docs AS d(a, b, c, x)", "WITH t(x) AS (SELECT title FROM docs) SELECT x FROM t",
    # unions whose columns swap
    "SELECT doc_id, number FROM docs UNION ALL SELECT number, doc_id FROM docs",
    "SELECT doc_id, number FROM docs UNION ALL BY NAME SELECT number AS doc_id, doc_id AS number FROM docs",
    # a name DuckDB gives, a lambda, NATURAL, a recursive CTE that moves a name
    "WITH t AS (SELECT doc_id, upper(number) FROM docs) SELECT \"upper(number)\" FROM t",
    "SELECT list_transform([number], lambda x: upper(x)) AS l FROM docs", "SELECT number FROM docs NATURAL JOIN validity",
    "WITH RECURSIVE t(id, x) AS (SELECT doc_id, 'a' FROM docs WHERE doc_id = '4519' UNION ALL SELECT d.doc_id, d.number "
    "FROM t JOIN docs d ON d.doc_id = t.id WHERE t.x = 'a') SELECT x FROM t",
    # titles with no carrier, refused before it runs
    "SELECT k, count(*) AS n FROM (SELECT a.title || b.title || c.title || a.doc_id || b.doc_id || c.doc_id AS k "
    "FROM docs a, docs b, docs c) GROUP BY k",
    # a column named with its catalog and schema is placed like any other (the 4-part bypass)
    "SELECT views.main.docs.title FROM docs LIMIT 2",
    "SELECT views.main.docs.number, views.main.docs.title FROM docs WHERE doc_id IN ('100', '1012')",
]
# every other identity refusal names its cause. Each query, and what its message must say.
SAME = "{0}.number needs {0}.doc_id in the same select list, so each badge belongs to the document it names."
AGGREGATE = ("An aggregate over document names or titles can't carry their state: group by doc_id, or aggregate a column "
             "that isn't a name.")
SUBQUERY = ("A subquery in the select list shows document names without their state: JOIN its table instead and select "
            "{0}.doc_id beside the name.")
LAMBDA = "The lambda parameter {0} has the name of a table, alias or column of the query"
BACKSTOP = "The output column {0} is named like a document field but carries no state: rename it or add doc_id."
WINDOW = ("A window function over document names or ids (lag, lead, first_value, max(…) OVER, …) shows other rows' "
          "values: give it PARTITION BY the doc_id of the same table.")
GROUPING = ("ROLLUP, CUBE and GROUPING SETS add subtotal rows that belong to no document: with names or ids in the "
            "select list, put their doc_id in every grouping set.")
POSITION = ("A column position (#n) in the select list is refused, and so is ARRAY(SELECT …), which uses one: name the "
            "column. Positions in ORDER BY and GROUP BY are fine.")
STAR = "COLUMNS(…), *COLUMNS(…) and * LIKE … are refused in the select list: name the columns."
OWN_NAME = "give each column its own name"
# DuckDB's own names for a subquery without an alias, a qualified reference the walk can't place
AUTO = ("is the name DuckDB gives a subquery without an alias, which the guard does not follow: give each subquery in "
        "FROM an alias, (SELECT …) AS s, and write s.column; a lambda parameter needs another name.")
UNPLACED = ("The guard can't tell which table {0} reads: qualify it with a table or alias of this query's FROM clause, "
            "and use a column that table has (see describe_kg).")
# ... and one that reads a table of an enclosing FROM clause past a nearer column without a name
UNNAMED = ("The guard can't tell which table {0} reads: a subquery or CTE nearer to it has a column without a name "
           "(an expression without AS, or an unnest), which DuckDB names itself and may read instead. Name every "
           "column of that subquery or CTE with AS and use no unnest in it, or read {0} outside it.")
UNNEST_D = "unnest({'d': {'doc_id': '200', 'number': e.number}})"     # a column named d, which the walk can't name
EXPR_NAME = "struct_pack(doc_id := '200', number := e.number)"        # DuckDB's name for that struct written plainly
# a table's name, qualified, is its whole row
WHOLE = "{0} is a whole row of a table: select its columns by name, with its doc_id."
AUTO_NAMED = [
    # doc 100's title or number beside doc 200's or 4519's badge, and the bare form
    "SELECT unnamed_subquery.doc_id, unnamed_subquery2.title AS t FROM (SELECT doc_id FROM docs WHERE doc_id = '200'), "
    "(SELECT doc_id, title FROM docs WHERE doc_id = '100')",
    "SELECT a.doc_id, unnamed_subquery2.number || '' AS n FROM docs a, (SELECT doc_id FROM docs WHERE doc_id = '200'), "
    "(SELECT doc_id, number FROM docs WHERE doc_id = '100') WHERE a.doc_id = '4519'",
    "SELECT unnamed_subquery2.title FROM (SELECT doc_id FROM docs WHERE doc_id = '200'), "
    "(SELECT doc_id, title FROM docs WHERE doc_id = '100')",
    # five more rows of the same kind
    "SELECT b.doc_id, unnamed_subquery2.number AS x FROM docs b, (SELECT doc_id, number FROM docs WHERE doc_id = '300'), "
    "(SELECT doc_id, number FROM docs WHERE doc_id = '100') WHERE b.doc_id = '200'",
    "SELECT b.doc_id, unnamed_subquery2.x FROM docs b, (SELECT doc_id FROM docs WHERE doc_id = '300'), "
    "(SELECT doc_id, number AS x FROM docs WHERE doc_id = '100') WHERE b.doc_id = '200'",
    "SELECT b.doc_id, unnamed_subquery2.title AS x FROM docs b, (SELECT doc_id FROM docs WHERE doc_id = '300'), "
    "(SELECT doc_id, title FROM docs WHERE doc_id = '100') WHERE b.doc_id = '200'",
    "SELECT unnamed_subquery2.number AS x FROM (SELECT doc_id FROM docs WHERE doc_id = '200'), "
    "(SELECT doc_id, number FROM docs WHERE doc_id = '100')",
    "SELECT upper(unnamed_subquery2.title) AS x FROM (SELECT doc_id FROM docs WHERE doc_id = '200'), "
    "(SELECT doc_id, title FROM docs WHERE doc_id = '100')",
    # a lambda parameter so named, and the first unnamed subquery, which the walk read as the last
    "SELECT b.doc_id, list_transform([1], lambda unnamed_subquery2: unnamed_subquery2.number) AS x FROM docs b, "
    "(SELECT doc_id, number FROM docs WHERE doc_id = '300'), (SELECT doc_id, number FROM docs WHERE doc_id = '100') "
    "WHERE b.doc_id = '200'",
    "SELECT doc_id, unnamed_subquery.number FROM (SELECT doc_id AS aid, number FROM docs WHERE doc_id = '100'), "
    "(SELECT doc_id, number FROM docs WHERE doc_id = '200')",
    # the same names elsewhere: any case, a later number, a whole row, a star, EXCLUDE, RENAME, a JOIN
    "SELECT b.doc_id, UNNAMED_SUBQUERY2.Number AS x FROM docs b, (SELECT doc_id FROM docs), (SELECT doc_id, number FROM docs)",
    "SELECT unnamed_subquery3.number AS x FROM (SELECT 1 AS a), (SELECT 2 AS b), (SELECT doc_id, number FROM docs)",
    "SELECT b.doc_id, unnamed_subquery2 AS x FROM docs b, (SELECT doc_id FROM docs WHERE doc_id = '300'), "
    "(SELECT doc_id, number FROM docs WHERE doc_id = '100') WHERE b.doc_id = '200'",
    "SELECT b.doc_id, unnamed_subquery2.* FROM docs b, (SELECT 1 AS a), (SELECT number FROM docs)",
    "SELECT * EXCLUDE (unnamed_subquery.doc_id) FROM (SELECT doc_id, number FROM docs WHERE doc_id = '100'), "
    "(SELECT doc_id AS d2 FROM docs WHERE doc_id = '200')",
    "SELECT * RENAME (unnamed_subquery.doc_id AS q) FROM (SELECT doc_id, number FROM docs), (SELECT doc_id AS d2 FROM docs)",
    "SELECT a.doc_id, unnamed_subquery2.number AS x FROM docs a JOIN (SELECT doc_id FROM docs) ON true "
    "JOIN (SELECT doc_id, number FROM docs WHERE doc_id = '100') ON true WHERE a.doc_id = '200'",
]
# A struct column named like a table of an enclosing FROM clause hides that table: DuckDB reads the struct, so the walk
# resolves a qualified name one FROM clause at a time, innermost first, and refuses one a struct hides, or one that
# passes a column it can't name on the way out (an unnest, an expression without AS: DuckDB names it, maybe as the
# table). Read as the outer table's column, each showed an ended document's number or title beside an in-force badge.
# (reference, query, message)
SHADOWED = [
    ("d.doc_id", "SELECT q.x AS doc_id, q.n FROM docs d, LATERAL (SELECT d.doc_id AS x, d.number AS n FROM (SELECT "
                 "e.doc_id AS eid, {'doc_id': d.doc_id, 'number': e.number} AS d FROM docs e WHERE e.doc_id = '100') t) q "
                 "WHERE d.doc_id = '200'", UNPLACED),
    ("x.doc_id", "SELECT s.doc_id, s.n FROM docs x, LATERAL (SELECT x.doc_id, x.number AS n FROM (SELECT d.doc_id AS dd, "
                 "{'number': d.number, 'doc_id': '4519'} AS x FROM docs d WHERE d.doc_id = '1012') q) s "
                 "WHERE x.doc_id = '4519'", UNPLACED),
    ("x.doc_id", "SELECT s.doc_id, s.n FROM docs x, LATERAL (SELECT x.doc_id, x.number AS n FROM (SELECT d.doc_id AS dd, "
                 "{'number': d.number, 'doc_id': e.doc_id} AS x FROM docs d, docs e WHERE d.doc_id = '1012' "
                 "AND e.doc_id = '4519') q) s WHERE x.doc_id = '4519'", UNPLACED),
    ("x.doc_id", "SELECT s.doc_id, s.t FROM docs x, LATERAL (SELECT x.doc_id, x.title AS t FROM (SELECT d.doc_id AS dd, "
                 "{'title': d.title, 'doc_id': '4519'} AS x FROM docs d WHERE d.doc_id = '1012') q) s "
                 "WHERE x.doc_id = '4519'", UNPLACED),
    ("x.doc_id", "SELECT s.doc_id, s.n FROM docs x, LATERAL (WITH q AS (SELECT d.doc_id AS dd, {'number': d.number, "
                 "'doc_id': '4519'} AS x FROM docs d WHERE d.doc_id = '1012') SELECT x.doc_id, x.number AS n FROM q) s "
                 "WHERE x.doc_id = '4519'", UNPLACED),
    ("k.doc_id", "SELECT s.doc_id, s.t FROM kg_documents k, LATERAL (SELECT k.doc_id, k.title_vi AS t FROM (SELECT "
                 "d.doc_id AS dd, {'title_vi': d.title, 'doc_id': '4519'} AS k FROM docs d WHERE d.doc_id = '1012') q) s "
                 "WHERE k.doc_id = '4519'", UNPLACED),
    ("d.doc_id", "SELECT q.* FROM docs d, LATERAL (SELECT d.doc_id, max(d.number) OVER (PARTITION BY d.doc_id) AS n "
                 "FROM (SELECT e.doc_id AS eid, {'doc_id': '4519', 'number': e.number} AS d FROM docs e "
                 "WHERE e.doc_id = '1012') t) q WHERE d.doc_id = '4519'", UNPLACED),
    # past a column the walk can't name: an unnest of a struct named d, in a subquery or a CTE, read as d's column
    # or as d.*, and a table named as DuckDB names an expression without AS
    ("d.doc_id", f"SELECT q.* FROM docs d, LATERAL (SELECT d.doc_id, d.number FROM (SELECT e.doc_id AS eid, "
                 f"{UNNEST_D} FROM docs e WHERE e.doc_id = '100') t) q WHERE d.doc_id = '200'", UNNAMED),
    ("d.doc_id", f"SELECT q.* FROM docs d, LATERAL (WITH t AS (SELECT e.doc_id AS eid, {UNNEST_D} FROM docs e "
                 "WHERE e.doc_id = '100') SELECT d.doc_id, d.number FROM t) q WHERE d.doc_id = '200'", UNNAMED),
    ("d.*", f"SELECT q.* FROM docs d, LATERAL (SELECT d.* FROM (SELECT e.doc_id AS eid, {UNNEST_D} FROM docs e "
            "WHERE e.doc_id = '100') t) q WHERE d.doc_id = '200'", UNNAMED),
    ("d.title", "SELECT q.* FROM docs d, LATERAL (SELECT d.title, d.doc_id FROM (SELECT e.doc_id AS eid, "
                "unnest({'d': {'doc_id': '200', 'title': e.title}}) FROM docs e WHERE e.doc_id = '600') t) q "
                "WHERE d.doc_id = '200'", UNNAMED),
    ("d.number", f"SELECT q.doc_id, q.n FROM docs d, LATERAL (SELECT d.number AS n, d.doc_id FROM (SELECT e.doc_id "
                 f"AS eid, {UNNEST_D} FROM docs e WHERE e.doc_id = '100') t) q WHERE d.doc_id = '200'", UNNAMED),
    (f"{EXPR_NAME}.doc_id", f'SELECT s.* FROM docs "{EXPR_NAME}", LATERAL (SELECT "{EXPR_NAME}".doc_id, '
                            f'"{EXPR_NAME}".number FROM (SELECT e.doc_id AS eid, '
                            "{'doc_id': '200', 'number': e.number} FROM docs e WHERE e.doc_id = '100') t) s "
                            f'WHERE "{EXPR_NAME}".doc_id = \'200\'', UNNAMED),
]
WHY = {
    # another document's id beside the name, named
    "SELECT v.doc_id, d.number, d.title FROM validity v JOIN docs d ON d.doc_id = v.doc_id": SAME.format("d"),
    "SELECT s.doc_id, d.number FROM successions s JOIN docs d USING (doc_id)": SAME.format("d"),
    "SELECT s.successor_doc_id, d.number, d.title FROM successions s JOIN docs d USING (doc_id) WHERE d.doc_id = '100'":
        SAME.format("d"),
    "SELECT s.doc_id, d.number FROM current_successors_on(DATE '2025-01-01') s JOIN docs d "
    "ON d.doc_id = s.successor_doc_id": SAME.format("d"),
    "WITH t AS (SELECT doc_id, number FROM docs) SELECT a.doc_id, b.number FROM t a JOIN t b ON a.doc_id <> b.doc_id":
        SAME.format("b"),
    "SELECT successor_doc_id, number FROM (SELECT s.successor_doc_id, d.doc_id AS x, d.number FROM successions s "
    "JOIN docs d USING (doc_id))": "The column number needs x in the same select list",
    # two subqueries without an alias are two sources, so one doesn't hide the other's names
    "SELECT d2, number FROM (SELECT doc_id, number FROM docs WHERE doc_id = '100'), "
    "(SELECT doc_id AS d2 FROM docs WHERE doc_id = '200')": "The column number needs doc_id in the same select list",
    "SELECT v.doc_id, d.number AS n FROM validity v JOIN docs d USING (doc_id)":
        "The column n needs d.doc_id in the same select list",
    # aggregates that list documents
    **dict.fromkeys([
        "SELECT list(doc_id) FROM docs", "SELECT string_agg(title, ', ') FROM docs",
        "SELECT issuer, array_agg(number) FROM docs GROUP BY issuer", "SELECT json_group_array(number) AS j FROM docs",
        "SELECT max(number, 3) AS top FROM docs", "SELECT max(title, 200) AS m FROM docs",
        "SELECT arg_max(number, issued, 200) AS a FROM docs", "SELECT min_by(number, issued, 200) AS m FROM docs",
        "SELECT approx_top_k(number, 200) AS a FROM docs", "SELECT quantile_disc(number, [0.1, 0.5, 0.9]) AS q FROM docs",
        "SELECT json_group_object(doc_id, title) AS j FROM docs"], AGGREGATE),
    # window functions over names or ids
    **dict.fromkeys([
        "SELECT list(doc_id) OVER () AS ids FROM docs", "SELECT max(doc_id, 3) OVER () AS m FROM docs",
        "SELECT doc_id, lag(number) OVER (ORDER BY doc_id) AS prev_number FROM docs WHERE doc_id IN ('100', '200')",
        "SELECT doc_id, max(number) OVER () AS m FROM docs",
        "SELECT doc_id, p FROM (SELECT doc_id, lag(title) OVER (ORDER BY doc_id) AS p FROM docs) WHERE doc_id = '200'",
        "SELECT doc_id, first_value(title) OVER (ORDER BY issued) AS f FROM docs",
        "SELECT doc_id, lead(title, 1) OVER (ORDER BY doc_id) AS n FROM docs",
        "SELECT doc_id, lag(doc_id) OVER (ORDER BY issued) AS prev FROM docs",
        "SELECT a.doc_id, lag(b.number) OVER (PARTITION BY a.doc_id ORDER BY b.issued) AS p FROM docs a, docs b"], WINDOW),
    # ROLLUP, CUBE and GROUPING SETS
    **dict.fromkeys([
        "SELECT doc_id, max(number) AS n FROM docs WHERE doc_id IN ('100', '200') GROUP BY ROLLUP (doc_id) "
        "ORDER BY doc_id NULLS FIRST",
        "SELECT doc_id, max(title) AS t FROM docs GROUP BY GROUPING SETS ((doc_id), ())",
        "SELECT doc_id, max(number) AS n FROM docs GROUP BY CUBE (doc_id)",
        "SELECT doc_type, doc_id FROM docs GROUP BY ROLLUP (doc_type, doc_id)"], GROUPING),
    # a column position in the select list, ARRAY(SELECT …) among them
    **dict.fromkeys([
        "SELECT #4 FROM docs", "SELECT #1, #4 FROM docs",
        "SELECT a.doc_id, #20 AS x FROM docs a JOIN docs b USING (doc_type) WHERE a.doc_id = '200' AND b.doc_id = '100'",
        "SELECT a.doc_id, a.title AS own_title, #16 AS x FROM docs a JOIN docs b USING (doc_type) "
        "WHERE a.title <> b.title LIMIT 2",
        "SELECT a.doc_id, #16 FROM docs a JOIN docs b USING (doc_type)",
        "SELECT ARRAY(SELECT doc_id FROM docs) AS ids"], POSITION),
    # a CTE or subquery that repeats a name, or whose own expression names may
    **dict.fromkeys([
        "SELECT x_1 FROM (SELECT doc_id AS x, number AS x FROM docs)",
        "SELECT doc_id, number_1 FROM (SELECT d.doc_id, d.number, e.doc_id AS eid, e.number, e.issued AS number_1 "
        "FROM docs d, docs e WHERE d.doc_id = '200' AND e.doc_id = '100')",
        "WITH t AS (SELECT d.doc_id, d.title, e.doc_id AS eid, e.title, e.issued AS title_1 FROM docs d, docs e) "
        "SELECT doc_id, title_1 FROM t",
        "SELECT * FROM (SELECT * FROM docs a JOIN docs b ON a.doc_id = b.doc_id)",
        "SELECT a_1, number FROM docs d(a, a)",
        "SELECT \"'zz'\", number FROM (SELECT 'zz', d.doc_id AS \"'zz'\", d.number FROM docs d)",
        "SELECT \"true\", number FROM (SELECT true, doc_id AS \"true\", number FROM docs)"], OWN_NAME),
    # stars that pick columns, whole rows, a struct's fields
    **dict.fromkeys([
        "SELECT COLUMNS('number|title') FROM docs", "SELECT concat(*COLUMNS('number|title')) AS c FROM docs",
        "SELECT * LIKE 'num%' FROM docs", "SELECT doc_id, * ILIKE 'tit%' FROM docs"], STAR),
    **dict.fromkeys(["SELECT d FROM docs d", "SELECT v FROM validity v", "SELECT doc_id, to_json(d) AS j FROM docs d"],
                    "is a whole row"),
    "SELECT s.* FROM (SELECT doc_id, {'n': number, 't': title} AS s FROM docs WHERE doc_id = '100')": "s.* is refused",
    # anything else the walk does not model
    "SELECT doc_id FROM docs UNION ALL BY NAME (SELECT number FROM docs UNION ALL SELECT doc_id FROM docs)": "BY NAME",
    "SELECT $1 AS x": "The expression PARAMETER is not supported",
    # the backstop: the walk cannot line its columns up with the result's (unnest of a struct), and no badge
    "SELECT unnest({'title': doc_type, 'n': 1}) FROM docs": BACKSTOP.format("title"),
    # every key of a node is followed: WITHIN GROUP keeps its value in order_bys. An aggregate over a name with no
    # doc id to carry it has its own message.
    **dict.fromkeys([
        "SELECT doc_type, mode() WITHIN GROUP (ORDER BY title) AS t FROM docs GROUP BY doc_type",
        "SELECT percentile_disc([0.0, 0.5, 1.0]) WITHIN GROUP (ORDER BY title) AS ts FROM docs",
        "SELECT a.doc_id, (SELECT mode() WITHIN GROUP (ORDER BY b.number) FROM docs b WHERE b.doc_id = '100') AS n "
        "FROM docs a WHERE a.doc_id = '200'",
        "SELECT doc_id, number, (SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY e.title) FROM docs e "
        "WHERE e.doc_id = '300') AS t FROM docs WHERE doc_id = '200'",
        "SELECT doc_type, max(title) AS t FROM docs GROUP BY doc_type",
        "SELECT doc_type, any_value(title) AS t FROM docs GROUP BY doc_type",
        "SELECT doc_type, arg_max(title, issued) AS t FROM docs GROUP BY doc_type",
        "SELECT doc_type, max(length(title)) AS m FROM docs GROUP BY doc_type",
        "SELECT doc_type, arg_max(doc_id, issued) AS latest_doc_id, arg_max(title, issued) AS t FROM docs "
        "GROUP BY doc_type",
        "SELECT max(title) FILTER (WHERE issued > DATE '2020-01-01') AS t FROM docs"], AGGREGATE),
    # a subquery in a select list that shows a name
    **dict.fromkeys([
        "SELECT s.doc_id, s.successor_doc_id, (SELECT d.title FROM docs d WHERE d.doc_id = s.successor_doc_id) AS t "
        "FROM successions s",
        "SELECT s.doc_id, (SELECT d.doc_id, d.title FROM docs d WHERE d.doc_id = s.successor_doc_id) AS t "
        "FROM successions s"], SUBQUERY.format("d")),
    **dict.fromkeys([
        "SELECT (SELECT number FROM docs LIMIT 1) AS n", "SELECT (SELECT number FROM docs WHERE doc_id = '100') AS n",
        "SELECT ARRAY(SELECT number FROM docs) AS a",
        "SELECT array_to_string(ARRAY(SELECT number FROM docs), ',') AS s"],
        "A subquery in the select list shows document names without their state"),
    # a catalog-qualified column beside another document's id; a name the walk cannot place (the backstop)
    "SELECT a.doc_id, views.main.docs.number AS x FROM docs a, docs WHERE a.doc_id = '200' AND docs.doc_id = '100'":
        "The column x needs docs.doc_id in the same select list",
    "SELECT current_date AS title": BACKSTOP.format("title"),
    # a lambda parameter named like a table, an alias or a column
    **dict.fromkeys([
        "SELECT a.doc_id, list_transform([1], lambda b: b.number) AS x FROM docs a, docs b "
        "WHERE a.doc_id = '200' AND b.doc_id = '100'",
        "SELECT a.doc_id, list_transform([1], lambda b: b.number) AS title FROM docs a, docs b"], LAMBDA.format("b")),
    "SELECT doc_id, list_transform([1], lambda title: title) AS t FROM docs": LAMBDA.format("title"),
    # a name DuckDB gives a subquery without an alias, read anywhere
    **dict.fromkeys(AUTO_NAMED, AUTO),
    # a qualified reference the walk can't place: a part that names a document, or a column a table in scope has
    "SELECT b.doc_id, nosuch.number AS x FROM docs b": UNPLACED.format("nosuch.number"),
    "SELECT b.doc_id, nosuch.doc_type AS x FROM docs b": UNPLACED.format("nosuch.doc_type"),
    "SELECT k.doc_id, k.title FROM kg_documents k": UNPLACED.format("k.title"),
    "SELECT d.doc_id, docs.title AS t FROM docs d": UNPLACED.format("docs.title"),
    # unplaced travels through expressions and aliases: the backstop applies
    "SELECT doc_id, current_date || '' AS title FROM docs": BACKSTOP.format("title"),
    "SELECT doc_id, upper(current_user) AS number FROM docs": BACKSTOP.format("number"),
    "WITH t AS (SELECT current_date || '' AS x) SELECT doc_id, x AS title FROM t, docs": BACKSTOP.format("title"),
    "SELECT doc_id, current_schema AS a, coalesce(a, '') AS label FROM docs": BACKSTOP.format("label"),
    # a qualified name of a table is its whole row, wherever the walk
    # would place it: beside a subquery whose columns have no name, or one named main, in a lambda or a subquery
    "SELECT a.doc_id, main.docs AS x FROM docs a, docs WHERE a.doc_id = '200' "
    "AND docs.doc_id = '100'": WHOLE.format("main.docs"),
    "SELECT a.doc_id, struct_extract(main.docs, 'number') AS x FROM docs a, docs WHERE a.doc_id = '200' "
    "AND docs.doc_id = '100'": WHOLE.format("main.docs"),
    "SELECT struct_extract(views.main.docs, 'title') AS x FROM docs WHERE doc_id = '100'": WHOLE.format("views.main.docs"),
    "SELECT main.docs FROM docs LIMIT 1": WHOLE.format("main.docs"),
    "SELECT a.doc_id, main.docs AS x FROM docs a, docs, (SELECT count(*) FROM docs) WHERE a.doc_id = '200' "
    "AND docs.doc_id = '100'": WHOLE.format("main.docs"),
    "SELECT a.doc_id, main.docs AS x FROM docs a, docs, (SELECT count(*) FROM docs) main WHERE a.doc_id = '200' "
    "AND docs.doc_id = '100'": WHOLE.format("main.docs"),
    "SELECT a.doc_id, views.main.docs AS x FROM docs a, docs, (SELECT 1 AS docs) main WHERE a.doc_id = '200' "
    "AND docs.doc_id = '100'":
        WHOLE.format("views.main.docs"),
    "SELECT a.doc_id, to_json(views.docs) AS x FROM docs a, docs WHERE a.doc_id = '200' "
    "AND docs.doc_id = '100'": WHOLE.format("views.docs"),
    "SELECT a.doc_id, list_transform([1], lambda main: main.docs) AS x FROM docs a, docs WHERE a.doc_id = '200' "
    "AND docs.doc_id = '100'": WHOLE.format("main.docs"),
    "SELECT a.doc_id, (SELECT main.docs FROM (SELECT count(*)) q) AS x FROM docs a, docs WHERE a.doc_id = '200' "
    "AND docs.doc_id = '100'": WHOLE.format("main.docs"),
    "SELECT a.doc_id, x FROM docs a, (SELECT main.docs AS x FROM docs WHERE doc_id = '100') WHERE a.doc_id = '200'":
        WHOLE.format("main.docs"),
    # ... and a qualified name DuckDB reads as a column or lambda parameter of the query, where the walk would read a
    # table: a struct named like a subquery whose columns have no name, a struct before a table's name, a parameter
    "SELECT d.doc_id, x.number AS n FROM docs d, (SELECT 1 + 1) x, (SELECT b.doc_id AS bid, {'number': b.number} AS x "
    "FROM docs b WHERE b.doc_id = '100') t WHERE d.doc_id = '200'": UNPLACED.format("x.number"),
    "SELECT docs.doc_id, x.docs.number AS n FROM docs, (SELECT b.doc_id AS bid, {'docs': {'number': b.number}} AS x "
    "FROM docs b WHERE b.doc_id = '100') t WHERE docs.doc_id = '200'": UNPLACED.format("x.docs.number"),
    "SELECT a.doc_id, list_transform([1], lambda main: main.docs.number) AS x FROM docs a, docs WHERE a.doc_id = '200' "
    "AND docs.doc_id = '100'":
        UNPLACED.format("main.docs.number"),
    # a struct named like a table of an enclosing FROM clause: refused wherever it is read, a star too
    **{sql: why.format(ref) for ref, sql, why in SHADOWED},
    "SELECT q.* FROM docs d, LATERAL (SELECT d.* FROM (SELECT e.doc_id AS eid, {'doc_id': '4519', 'number': e.number} "
    "AS d FROM docs e WHERE e.doc_id = '1012') t) q WHERE d.doc_id = '4519'": "d.* is refused",
    # a struct's fields as columns, when they show a doc id or a name: the walk can't tell which column shows which
    "SELECT unnest({'x': CASE WHEN e.doc_id = '100' THEN 'zzz' ELSE e.doc_id END, 'y': 1}), d.doc_id FROM docs d, docs e "
    "WHERE d.doc_id = '4519' AND e.doc_id IN ('1012', '100')": "An unnest of a struct",
    "SELECT s.*, d.doc_id FROM docs d, (SELECT unnest({'x': e.doc_id, 'y': 1}) FROM docs e WHERE e.doc_id = '1012') s "
    "WHERE d.doc_id = '4519'": "An unnest of a struct",
    "SELECT unnest({'n': e.number, 'k': 1}), e.doc_id FROM docs e WHERE e.doc_id = '1012'": "An unnest of a struct",
}
# a column no table has: DuckDB's own binder error, not an identity refusal
BINDER = ["SELECT doc_id, title FROM kg_documents", "SELECT doc_id, number FROM validity",
          "SELECT doc_id, doc_number FROM docs", "SELECT number FROM validity",
          "SELECT b.doc_id, nosuch.zzz AS x FROM docs b"]      # no part names, and no table in scope has one
PIVOT = ["PIVOT docs ON doc_type IN ('Luật', 'Bộ luật') USING first(title) GROUP BY issued",
         "SELECT v FROM (UNPIVOT docs ON number, title INTO NAME k VALUE v)"]
STATE = ["SELECT doc_id, 'in_force' AS doc_id__state FROM docs", 'SELECT 1 AS "n__STATE"',
         # names that look like a badge's: a trailing space, a zero-width space, a Cyrillic e, fullwidth underscores, a
         # Hangul filler, a space inside
         *(f"SELECT d.doc_id, 'in_force' AS \"{name}\", d.number FROM docs d WHERE d.doc_id = '1012'"
           for name in ("doc_id__state ", "doc_id__state\N{ZERO WIDTH SPACE}", "doc_id__stat\N{CYRILLIC SMALL LETTER IE}",
                        "doc_id\N{FULLWIDTH LOW LINE}\N{FULLWIDTH LOW LINE}state", "doc_id__state\N{HANGUL FILLER}",
                        "doc_id__ state"))]
WIDE = ["SELECT " + ", ".join(f"{i} AS c{i}" for i in range(65)),
        "SELECT " + ", ".join(["*"] * 40) + " FROM docs a, docs b",
        "SELECT count(*) AS n FROM " + ", ".join(f"docs a{i}" for i in range(26))]       # 260 columns in one FROM
# CTEs that join themselves double their columns at each step: the walk stops them at the second
WHY["WITH a0 AS (SELECT * FROM docs), " + ", ".join(f"a{i} AS (SELECT * FROM a{i - 1} x, a{i - 1} y)" for i in range(1, 40))
    + " SELECT count(*) AS n FROM a39"] = OWN_NAME
CASES = [(sql, "statement") for sql in STATEMENT] + [(sql, "table") for sql in TABLE] \
    + [(sql, "function") for sql in FUNCTION + GENERATORS + TIMER_BLIND] \
    + [(sql, "identity") for sql in IDENTITY + list(WHY) + PIVOT + STATE] + [(sql, "error") for sql in BINDER] \
    + [("SELECT 1 AS n" + " " * MAX_SQL_CHARS, "size"),
       ("SELECT * FROM " + "(SELECT * FROM " * 300 + "docs" + ") t" * 300, "size")]       # too deep to walk
CASES += [(sql, "size") for sql in WIDE]
ALLOWED = [
    "SELECT issuer, count(*) AS n FROM docs JOIN validity USING (doc_id) WHERE state = 'in_force' GROUP BY issuer",
    "SELECT * FROM docs LIMIT 3", "SELECT doc_id AS id, number FROM main.docs",
    "WITH x AS (SELECT doc_id FROM docs) SELECT doc_id FROM x",
    "SELECT d.doc_id, s.successor_doc_id FROM docs d JOIN current_successors_on(DATE '2025-01-01') s USING (doc_id)",
    "SELECT 'x; DROP TABLE docs' AS s",
    # case, quoting, FROM-first, recursion, counts, unions that keep their ids
    "select * from DOCS limit 1", 'SELECT * FROM "docs" LIMIT 1', "FROM docs LIMIT 1",
    "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 3) SELECT n FROM t",
    "SELECT count(DISTINCT doc_id) AS n FROM docs",
    "SELECT doc_id, number FROM docs UNION ALL SELECT successor_doc_id, kind FROM successions",
    # 64 columns; ids through a USING join, a lateral subquery and a recursive CTE; a count over names
    "SELECT " + ", ".join(f"{i} AS c{i}" for i in range(64)),
    "SELECT doc_id, d.number, s.valid_from FROM validity_segments s JOIN docs d USING (doc_id)",
    "SELECT t.* FROM docs d, LATERAL (SELECT d.doc_id, d.title AS t2) t",
    "WITH RECURSIVE c(doc_id, next_id, depth) AS (SELECT doc_id, successor_doc_id, 1 FROM successions WHERE hops = 1 "
    "UNION ALL SELECT c.doc_id, s.successor_doc_id, c.depth + 1 FROM c JOIN successions s ON s.doc_id = c.next_id "
    "AND s.hops = 1 WHERE c.depth < 5) SELECT * FROM c",
    "SELECT doc_type, count(DISTINCT number) AS n, count(*) FILTER (WHERE title ILIKE '%lao động%') AS m FROM docs "
    "GROUP BY doc_type",
    # a lambda's parameter is no column; a test in the select list; NATURAL and RENAME keep the carrier
    "SELECT doc_id, list_transform([number], lambda x: upper(x)) AS l FROM docs",
    "SELECT list_filter(issuer_ids, lambda x: x <> 'CP') AS l FROM kg_documents",
    "SELECT doc_id, number IN (SELECT number FROM docs WHERE doc_type = 'Luật') AS law FROM docs",
    "SELECT doc_type, EXISTS (SELECT 1 FROM docs e WHERE e.title = docs.title) AS x FROM docs",
    "SELECT * FROM docs NATURAL JOIN validity", "SELECT * RENAME (doc_id AS id) FROM docs",
    # a test shows no name, nor does a column the walk traces to a plain one that names nothing
    "SELECT 'x' AS number", "SELECT doc_type AS title FROM docs", "SELECT number IN (SELECT number FROM docs) AS b FROM docs",
    # a window over the same document, grouping sets that keep it, positions outside the select list
    "SELECT doc_id, lag(number) OVER (PARTITION BY doc_id ORDER BY issued) AS p FROM docs",
    "SELECT doc_id, max(number) AS n FROM docs GROUP BY GROUPING SETS ((doc_id, doc_type), (doc_id))",
    "SELECT doc_id, number FROM docs ORDER BY #2", "SELECT doc_type, count(*) AS n FROM docs GROUP BY 1",
    # an expression without a name after the named columns, unnest, SEMI JOIN, a lateral star of the outer table
    "SELECT * FROM (SELECT doc_type, count(*) FROM docs GROUP BY doc_type)",
    "SELECT doc_id, unnest(issuer_ids) AS issuer_id FROM kg_documents",
    "SELECT * FROM docs d SEMI JOIN validity v USING (doc_id)", "SELECT t.* FROM docs d, LATERAL (SELECT d.*) t",
    # a column named with its catalog and schema, a lambda parameter's field
    "SELECT views.main.docs.doc_id, views.main.docs.number FROM docs",
    "SELECT doc_id, list_transform([{'n': 1}], lambda x: x.n) AS l FROM docs",
]
# each of these runs, with exactly these badges (each one its own column's document's state)
MUST_ALLOW = [
    ("SELECT doc_id, number, title FROM docs WHERE doc_type = 'Luật'", ["doc_id__state"]),
    ("SELECT * FROM docs LIMIT 5", ["doc_id__state", "vileon_id__state"]),     # a ViLeOn id is a doc id
    ("WITH t AS (SELECT doc_id, number, title FROM docs) SELECT * FROM t", ["doc_id__state"]),
    ("SELECT d.doc_id, d.number, s.successor_doc_id FROM successions s JOIN docs d USING (doc_id)",
     ["doc_id__state", "successor_doc_id__state"]),
    ("SELECT doc_id, number || ' ' || title AS label FROM docs", ["doc_id__state"]),
    ("SELECT doc_type, count(*) AS n FROM docs GROUP BY doc_type", []),
    ("SELECT arg_max(doc_id, issued) AS latest FROM docs WHERE doc_type = 'Luật'", ["latest__state"]),
    ("SELECT coalesce(s.successor_doc_id, d.doc_id) AS current_id FROM docs d LEFT JOIN successions s USING (doc_id)",
     ["current_id__state"]),
    ("WITH t(id) AS (SELECT doc_id FROM docs) SELECT id FROM t", ["id__state"]),
    ("SELECT doc_id FROM docs WHERE number IN (SELECT number FROM docs WHERE doc_type = 'Luật')", ["doc_id__state"]),
    ("SELECT d.doc_id, d.title, v.state FROM docs d JOIN validity v USING (doc_id)", ["doc_id__state"]),
    ("SELECT doc_id AS id, number FROM docs", ["id__state"]),
    ("SELECT doc_id, doc_id || '' AS copy FROM docs", ["doc_id__state", "copy__state"]),
    ("SELECT doc_id AS i, i AS j, number FROM docs", ["i__state", "j__state"]),
    # tests and counts show no name, nor a column traced to a plain one; windows and ROLLUP over
    # what names nothing; an expression traced to a doc id gets its badge
    ("SELECT doc_type, count_if(title ILIKE '%lao động%') AS n FROM docs GROUP BY doc_type", []),
    ("SELECT doc_type, sum(CASE WHEN title ILIKE '%lao động%' THEN 1 ELSE 0 END) AS n FROM docs GROUP BY doc_type", []),
    ("SELECT a.label_vi AS label, count(*) AS n FROM kg_documents k JOIN kg_areas a USING (area_id) GROUP BY a.label_vi",
     []),
    ("SELECT doc_id, title, row_number() OVER (PARTITION BY doc_type ORDER BY issued DESC) AS rn FROM docs",
     ["doc_id__state"]),
    ("SELECT doc_type, count(*) AS n FROM docs GROUP BY ROLLUP (doc_type)", []),
    ("SELECT doc_id, number FROM docs ORDER BY 2", ["doc_id__state"]),
    ("SELECT CASE WHEN doc_type = 'Luật' THEN doc_id ELSE '-' END AS law_id FROM docs", ["law_id__state"]),
    # WITHIN GROUP over what names nothing; a CASE over the doc id beside the doc id
    ("SELECT doc_type, percentile_disc(0.5) WITHIN GROUP (ORDER BY issued) AS mid FROM docs GROUP BY doc_type", []),
    ("SELECT doc_id, CASE WHEN doc_type = 'Luật' THEN doc_id ELSE '-' END AS law_id FROM docs",
     ["doc_id__state", "law_id__state"]),
    # subqueries without an alias, read unqualified, each one its own source
    ("SELECT doc_id, number FROM (SELECT doc_id, number FROM docs)", ["doc_id__state"]),
    ("SELECT doc_id, number, d2 FROM (SELECT doc_id, number FROM docs), (SELECT doc_id AS d2 FROM docs "
     "WHERE doc_id = '200')", ["doc_id__state", "d2__state"]),
    # a table function without an alias has no name a query can read either, so it hides no table named like it
    ("SELECT validity_on.doc_id, number FROM docs AS validity_on, validity_on(DATE '2020-01-01') "
     "WHERE validity_on.doc_id = '100'", ["doc_id__state"]),
    # a qualified name in a nested FROM clause: an alias never hides a table, a struct with no table of its name is read
    # as a struct, and a table of an enclosing clause is read where no nearer clause has the name
    ("SELECT s.doc_id, s.n FROM docs x, LATERAL (SELECT d.doc_id AS dd, {'number': d.number, 'doc_id': '4519'} AS x, "
     "x.doc_id, x.number AS n FROM docs d WHERE d.doc_id = '1012') s WHERE x.doc_id = '4519'", ["doc_id__state"]),
    ("SELECT d.doc_id, x.n AS n FROM docs d, (SELECT {'n': 'abc'} AS x) t WHERE d.doc_id = '4519'", ["doc_id__state"]),
    ("SELECT q.* FROM docs d, LATERAL (SELECT d.doc_id, d.number) q WHERE d.doc_id = '1012'", ["doc_id__state"]),
    # a table of an enclosing FROM clause read past nearer ones whose columns all have names, and in its own
    # FROM clause beside a column without one; a correlated test
    ("SELECT q.* FROM docs d, LATERAL (SELECT d.doc_id, d.number FROM (SELECT e.doc_id AS eid, e.number AS n "
     "FROM docs e WHERE e.doc_id = '100') t) q WHERE d.doc_id = '200'", ["doc_id__state"]),
    ("SELECT d.doc_id, d.number, t.eid FROM docs d, (SELECT e.doc_id AS eid, count(*) FROM docs e "
     "GROUP BY e.doc_id) t WHERE d.doc_id = t.eid AND d.doc_id = '200'", ["doc_id__state", "eid__state"]),
    (f"SELECT d.doc_id, d.number, q.eid FROM docs d, LATERAL (SELECT t.eid FROM (SELECT e.doc_id AS eid, "
     f"{UNNEST_D} FROM docs e WHERE e.doc_id = '100') t) q WHERE d.doc_id = '200'", ["doc_id__state", "eid__state"]),
    ("SELECT d.doc_id, d.number FROM docs d WHERE EXISTS (SELECT 1 FROM kg_legal_basis b "
     "WHERE b.dst_doc_id = d.doc_id)", ["doc_id__state"]),
    # a struct of one field lines up with the result; a struct of plain values has nothing to badge; names that only
    # resemble a badge's in part
    ("SELECT unnest({'x': e.doc_id}), d.doc_id FROM docs d, docs e WHERE d.doc_id = '4519' AND e.doc_id = '1012'",
     ["x__state", "doc_id__state"]),
    ("SELECT unnest({'a': 1, 'b': 'two'}), doc_id FROM docs", ["doc_id__state"]),
    ('SELECT doc_id, 1 AS "trạng_thái", 2 AS doc_state, 3 AS state, 4 AS "x__stated" FROM docs', ["doc_id__state"]),
]
IDENTITY_MESSAGE = ("Add doc_id (or another *_doc_id column) to the select list so every row carries its state; "
                    "aggregates that list documents are refused.")


@pytest.fixture(scope="module")
def store_f(idx_f, tmp_path_factory) -> Iterator[KGStore]:
    store = KGStore.open(idx_f, kg_dir=write_kg(tmp_path_factory.mktemp("kg")),
                         cache_dir=tmp_path_factory.mktemp("views"))
    yield store
    store.close()


@pytest.mark.parametrize(("sql", "rule"), CASES, ids=[f"{rule}-{i:02d}" for i, (_, rule) in enumerate(CASES)])
def test_attack_is_refused(store_f, sql, rule) -> None:
    with pytest.raises(QueryRefused) as e:
        store_f.query(sql, ON)
    assert e.value.rule == rule, str(e.value)
    assert str(e.value) and "\n" not in str(e.value)
    if sql in PIVOT:
        assert "PIVOT" in str(e.value)
    elif sql in STATE:
        assert "__state" in str(e.value)
    elif sql in WHY:
        assert WHY[sql] in str(e.value), str(e.value)
    elif sql in BINDER:
        assert str(e.value).startswith("Binder Error"), str(e.value)
    elif rule == "identity":
        assert str(e.value) == IDENTITY_MESSAGE


def test_runaway_query_times_out(store_f) -> None:
    t0 = time.monotonic()
    with pytest.raises(QueryRefused) as e:
        store_f.query("SELECT sum(hash(a.doc_id || b.doc_id || c.doc_id || d.doc_id)) FROM docs a, docs b, docs c, docs d",
                      ON, timeout_s=0.5)
    assert e.value.rule == "timeout" and time.monotonic() - t0 < limit(3)
    assert store_f.query("SELECT count(*) AS n FROM docs", ON).total == 1          # the store still answers


@pytest.mark.parametrize("sql", ALLOWED)
def test_allowed_queries_run(store_f, sql) -> None:
    r = store_f.query(sql, ON)
    assert r.text.startswith(f"Query on {ON} ") and r.total


@pytest.mark.parametrize(("sql", "badges"), MUST_ALLOW)
def test_must_allow_runs_with_its_badges(store_f, idx_f, sql, badges) -> None:
    r = store_f.query(sql, ON, max_rows=MAX_ROWS)
    assert r.total and [c for c in r.columns if c.endswith("__state")] == badges, r.columns
    rows = [dict(zip(r.columns, row, strict=True)) for row in r.rows]
    for cells in rows:
        for badge in badges:
            value = cells[badge.removesuffix("__state")]
            want = None if value is None else idx_f.doc_state(value, ON) if value in idx_f.docs else "not_found"
            assert cells[badge] == want, (badge, value)
    # a row is not in force when a badge of a real document is: a *doc_id column's, or a pack id's elsewhere
    assert r.not_in_force == sum(any(cells[b] not in (None, "in_force") and (b.endswith("doc_id__state") or cells[b] !=
                                     "not_found") for b in badges) for cells in rows)


def test_an_unplaced_input_is_never_traced(store_f, idx_f) -> None:
    """A column with an input the walk can't place (current_schema: no table has it, and DuckDB binds it itself)
    gets no badge by provenance, though it reads doc_id; the badge by value still applies."""
    sql = "SELECT CASE WHEN doc_type = 'Luật' THEN doc_id ELSE current_schema END AS x FROM docs"
    r = store_f.query(sql, ON, max_rows=MAX_ROWS)
    assert r.columns == ["x"] and any(row[0] in idx_f.docs for row in r.rows), r.rows
    r = store_f.query(f"{sql} WHERE doc_type = 'Luật'", ON, max_rows=MAX_ROWS)       # every value a doc id
    assert r.columns == ["x", "x__state"] and all(row[1] == idx_f.doc_state(row[0], ON) for row in r.rows)


def test_the_identity_check_has_a_step_budget(store_f, monkeypatch) -> None:
    monkeypatch.setattr(query, "_STEPS", 3)
    store_f.query("SELECT * FROM (SELECT * FROM (SELECT doc_id FROM docs))", ON)           # three SELECTs
    with pytest.raises(QueryRefused) as e:
        store_f.query("SELECT * FROM (SELECT * FROM (SELECT * FROM (SELECT doc_id FROM docs)))", ON)
    assert e.value.rule == "size"


def _chain(levels: int, step: str) -> str:
    """CTEs that each read the one before twice, behind a query that reads none of them."""
    ctes = ", ".join(f"a{i} AS ({step.format(p=f'a{i - 1}')})" for i in range(1, levels + 1))
    return f"WITH a0 AS (SELECT doc_id FROM docs), {ctes} SELECT 1 AS n"


@pytest.mark.parametrize("step", ["SELECT doc_id FROM {p} UNION ALL SELECT doc_id FROM {p}",
                                  "SELECT doc_id FROM {p} x JOIN {p} y USING (doc_id)"], ids=["union", "using"])
def test_the_guard_s_own_work_is_bounded(store_f, step) -> None:
    """The walk's token sets would double at each level; it stops (rule size) well within the timeout."""
    t0 = time.monotonic()
    with pytest.raises(QueryRefused) as e:
        store_f.query(_chain(20, step), ON, timeout_s=limit(1))
    assert e.value.rule == "size" and time.monotonic() - t0 < limit(1), str(e.value)


def _registers(width: int, depth: int) -> str:
    """Nested recursive CTEs that shift a doc id along their columns: each round of one
    walks the next one's rounds again."""
    cols = ", ".join(f"c{i}" for i in range(width))
    step = ", ".join(f"t{depth}.c{(i + 1) % width}" for i in range(width))
    inner = f", {_registers(width, depth - 1)} x{depth}" if depth else ""
    return (f"(WITH RECURSIVE t{depth}({cols}) AS (SELECT doc_id{', 1' * (width - 1)} FROM docs UNION ALL "
            f"SELECT {step} FROM t{depth}{inner} WHERE false) SELECT * FROM t{depth})")


def test_the_guard_keeps_the_query_s_deadline(store_f, monkeypatch) -> None:
    """The walk runs on the query's own deadline (started + timeout_s): past it, rule
    timeout, even where its step count and set budget would let it go on."""
    monkeypatch.setattr(query, "_STEPS", 10**9)
    monkeypatch.setattr(query, "_TOKENS", 10**9)
    t0 = time.monotonic()
    with pytest.raises(QueryRefused) as e:
        store_f.query(f"SELECT * FROM {_registers(16, 4)} s", ON, timeout_s=0.3)
    assert e.value.rule == "timeout" and "to check" in str(e.value) and time.monotonic() - t0 < limit(1.5), str(e.value)


def test_a_timeout_below_the_minimum_is_raised_to_it(store_f) -> None:
    """timeout_s is raised to MIN_TIMEOUT_S, so zero, a negative timeout or NaN still runs a query."""
    for timeout_s in (0, -5, float("nan"), 0.01):
        assert store_f.query("SELECT doc_id FROM docs WHERE doc_id = '100'", ON, timeout_s=timeout_s).total == 1


def test_too_little_time_left_to_run_is_a_timeout(store_f, monkeypatch) -> None:
    """DuckDB drops an interrupt that comes before its query starts: with less than about 50 ms left once the query is
    checked, it is refused as a timeout rather than run without its bound."""
    guard = KGStore._guard

    def slow(self, cur, sql, deadline):
        checked = guard(self, cur, sql, deadline)
        time.sleep(max(0.0, deadline - time.monotonic() - 0.02))
        return checked

    monkeypatch.setattr(KGStore, "_guard", slow)
    with pytest.raises(QueryRefused) as e:
        store_f.query("SELECT doc_id FROM docs", ON, timeout_s=0.5)
    assert e.value.rule == "timeout" and "to check" in str(e.value), str(e.value)


def _fanout(levels: int, refs: int) -> str:
    """x reads six sources whose sets a chain of CTEs doubled at each level, and each of
    its references would build their union again."""
    ctes = ", ".join(f"a{i} AS (SELECT doc_id FROM a{i - 1} UNION ALL SELECT doc_id FROM a{i - 1})"
                     for i in range(1, levels + 1))
    return (f"WITH a0 AS (SELECT doc_id FROM docs), {ctes}, b AS (SELECT doc_id || '' AS x FROM a{levels}) "
            f"SELECT concat({', '.join(['x'] * refs)}) AS c FROM " + ", ".join(f"b b{i}" for i in range(1, 7)))


def test_every_set_the_guard_builds_counts(store_f) -> None:
    """The sets each column reference builds count against the walk's budget. With 10 levels the chain itself is
    within it, so one reference reaches DuckDB, whose binder finds x in six tables; 600 references are refused (rule
    size) well within the timeout, and so is a 13-level form. Before, the walk ran on for
    seconds and DuckDB's binder error came only after it."""
    with pytest.raises(QueryRefused) as e:
        store_f.query(_fanout(10, 1), ON)
    assert e.value.rule == "error" and "Ambiguous" in str(e.value), str(e.value)
    for levels in (10, 13):
        t0 = time.monotonic()
        with pytest.raises(QueryRefused) as e:
            store_f.query(_fanout(levels, 600), ON, timeout_s=limit(1))
        assert e.value.rule == "size" and time.monotonic() - t0 < limit(1), (levels, str(e.value))


def test_the_deadline_is_checked_at_each_reference(store_f, monkeypatch) -> None:
    """With no budget, the deadline still stops the walk inside one SELECT, where each reference is resolved."""
    monkeypatch.setattr(query, "_TOKENS", 10**9)
    t0 = time.monotonic()
    with pytest.raises(QueryRefused) as e:
        store_f.query(_fanout(13, 600), ON, timeout_s=0.3)
    assert e.value.rule == "timeout" and "to check" in str(e.value) and time.monotonic() - t0 < limit(1.5), str(e.value)


def _long_reference(levels: int, parts: int) -> str:
    """A column reference of many parts inside nested EXISTS subqueries, which the identity walk does not enter: they
    only filter rows."""
    inner = f"SELECT 1 FROM docs WHERE {'.'.join(['z'] * parts)} = 1"
    for _ in range(levels):
        inner = f"SELECT 1 FROM docs WHERE EXISTS ({inner})"
    return f"SELECT doc_id FROM docs WHERE EXISTS ({inner})"


def test_a_long_column_reference_is_refused_before_duckdb_binds_it(store_f) -> None:
    """DuckDB's binder time grows with a reference's parts, and the timer does not stop binding: 50 levels around a
    reference of about 4,000 parts took 25 s at a 1 s timeout. More than 8 parts is refused at once (rule size)."""
    sql = _long_reference(50, (MAX_SQL_CHARS - len(_long_reference(50, 1))) // 2)
    assert len(sql) <= MAX_SQL_CHARS
    t0 = time.monotonic()
    with pytest.raises(QueryRefused) as e:
        store_f.query(sql, ON, timeout_s=limit(1))
    assert e.value.rule == "size" and time.monotonic() - t0 < limit(1), str(e.value)
    with pytest.raises(QueryRefused) as e:
        store_f.query(_long_reference(0, 9), ON)
    assert e.value.rule == "size" and "9 parts" in str(e.value), str(e.value)
    with pytest.raises(QueryRefused) as e:                                  # 8 parts: DuckDB's own binder error
        store_f.query(_long_reference(0, 8), ON)
    assert e.value.rule == "error" and "Binder Error" in str(e.value), str(e.value)


def _not_materialized(levels: int) -> str:
    """CTEs that each read the one before twice, copied into each use."""
    ctes = ", ".join(f"a{i} AS NOT MATERIALIZED (SELECT p.x FROM a{i - 1} p, a{i - 1} q)" for i in range(1, levels + 1))
    return f"WITH a0 AS (SELECT 1 AS x), {ctes} SELECT count(*) AS n FROM a{levels}"


def test_not_materialized_ctes_are_refused(store_f) -> None:
    """NOT MATERIALIZED copies a CTE into each use, so the plan doubles at each level: a chain of 22 planned for 12 s and
    6.3 GB, past a 1 s timeout and the memory limit. Refused (rule size) at every level of a query; the other hint and
    the default still run."""
    nested = ["SELECT * FROM (WITH a AS NOT MATERIALIZED (SELECT doc_id FROM docs) SELECT doc_id FROM a) s",
              "SELECT doc_id FROM docs WHERE doc_id IN (WITH a AS NOT MATERIALIZED (SELECT doc_id FROM docs) "
              "SELECT doc_id FROM a)",
              "WITH b AS (WITH a AS NOT MATERIALIZED (SELECT doc_id FROM docs) SELECT doc_id FROM a) SELECT doc_id FROM b"]
    t0 = time.monotonic()
    for sql in [_not_materialized(16), *nested]:
        with pytest.raises(QueryRefused) as e:
            store_f.query(sql, ON, timeout_s=limit(1))
        assert e.value.rule == "size" and "NOT MATERIALIZED" in str(e.value), sql
    assert time.monotonic() - t0 < limit(1)
    for hint in ("MATERIALIZED ", ""):
        assert store_f.query(_not_materialized(20).replace("NOT MATERIALIZED ", hint), ON, timeout_s=limit(1)).rows == [(1,)]


def test_each_refusal_names_its_cause(store_f) -> None:
    """Each refusal is an error message the agent can read (docs/design.md §12.3): the same source, an aggregate, a
    construct the walk refuses, the backstop, and a column no table has (DuckDB's own binder error)."""
    cases = [
        ("SELECT v.doc_id, d.number FROM validity v JOIN docs d ON d.doc_id = v.doc_id", "identity", SAME.format("d")),
        ("SELECT doc_type, string_agg(title, ', ') AS t FROM docs GROUP BY doc_type", "identity", AGGREGATE),
        ("SELECT doc_id, lag(number) OVER (ORDER BY issued) AS p FROM docs", "identity", WINDOW),
        ("SELECT unnest({'title': doc_type, 'n': 1}) FROM docs", "identity", BACKSTOP.format("title")),
        ("SELECT doc_id, title FROM kg_documents", "error", 'Binder Error: Referenced column "title" not found'),
        # an aggregate over a name, and a subquery that shows one, are told what to do instead
        ("SELECT doc_type, max(title) AS t FROM docs GROUP BY doc_type", "identity", AGGREGATE),
        ("SELECT doc_type, any_value(title) AS t FROM docs GROUP BY doc_type", "identity", AGGREGATE),
        ("SELECT doc_type, arg_max(title, issued) AS t FROM docs GROUP BY doc_type", "identity", AGGREGATE),
        ("SELECT doc_type, max(length(title)) AS m FROM docs GROUP BY doc_type", "identity", AGGREGATE),
        ("SELECT s.doc_id, s.successor_doc_id, (SELECT d.title FROM docs d WHERE d.doc_id = s.successor_doc_id) AS t "
         "FROM successions s", "identity", SUBQUERY.format("d")),
        ("SELECT a.doc_id, list_transform([1], lambda b: b.number) AS x FROM docs a, docs b", "identity",
         LAMBDA.format("b")),
        # DuckDB's name for a subquery without an alias, a reference the walk can't place, and
        # the same source when that subquery has no name to write
        ("SELECT unnamed_subquery2.number AS x FROM (SELECT doc_id FROM docs), (SELECT doc_id, number FROM docs)",
         "identity", f"unnamed_subquery2 {AUTO}"),
        ("SELECT b.doc_id, list_transform([1], lambda unnamed_subquery2: 1) AS x FROM docs b", "identity",
         f"unnamed_subquery2 {AUTO}"),
        ("SELECT k.doc_id, k.title FROM kg_documents k", "identity", UNPLACED.format("k.title")),
        ("SELECT d2, number FROM (SELECT doc_id, number FROM docs), (SELECT doc_id AS d2 FROM docs)", "identity",
         "The column number needs doc_id in the same select list, so each badge belongs to the document it names."),
    ]
    for sql, rule, message in cases:
        with pytest.raises(QueryRefused) as e:
            store_f.query(sql, ON)
        assert (e.value.rule, str(e.value)[:len(message)]) == (rule, message), sql


def test_database_unchanged_after_attacks(store_f) -> None:
    def snapshot() -> dict[str, int]:
        cur = store_f._con.cursor()
        try:
            names = [r[0] for r in cur.execute("SELECT table_name FROM duckdb_tables() ORDER BY 1").fetchall()]
            return {t: cur.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in names}
        finally:
            cur.close()

    before = snapshot()
    for sql, _ in CASES:
        with pytest.raises(QueryRefused):
            store_f.query(sql, ON)
    assert snapshot() == before and before["docs"] > 0 and "kg_documents" in before
