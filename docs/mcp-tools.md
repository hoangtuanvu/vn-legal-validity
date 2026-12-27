# MCP tools

`vn-legal-validity mcp` serves these tools over stdio, or over streamable HTTP at `/mcp` with `--http` (extra `mcp`;
setup in [recipes/mcp.md](recipes/mcp.md)). Outputs are Vietnamese plain text written for a model; the REST service
([openapi.json](openapi.json)) is the structured interface. The server's instructions tell the client that the date
matters, that "chưa rõ hiệu lực" never means in force, and that a shared number needs the issuer.

Common arguments:

- `reference`: a document as written ("Bộ luật Lao động 10/2012/QH13", "Nghị định 15/2020/NĐ-CP", "Luật Đất đai
  2013") or a pack id, optionally with a provision in either order ("khoản 2 Điều 5 …", "Điều 5 khoản 2 …", "Điều 4A
  …"); a Latin "Ð" reads as "Đ". In the fused profiles the provision is read apart from its document (unit numbers
  canonical: "Điều 06" is Điều 6; any Unicode digit reads as ASCII); profile `vileon` reads the reference whole, as
  0.3 did.
- `date`: the date of the question or of the facts: YYYY-MM-DD, D/M/YYYY or DD-MM-YYYY; default today in Vietnam
  (UTC+7). A question about a 2020 transaction is answered with the law in force in 2020.
- `issuer`: the issuing body, when several documents share the number (local QĐ-UBND, NQ-HĐND). Without it the tools
  list the candidates instead of guessing.

Limits (as the REST service): `reference` and `issuer` up to 300 characters, `answer` up to 200,000 characters, at
most 1,000 `results` per call. Beyond them, and for a bad date, the tool returns an error whose message (Vietnamese)
says why. Over HTTP every call needs `Authorization: Bearer <token>` when the service has tokens.

| Tool | Arguments | Returns |
|---|---|---|
| `check_validity` | `reference`, `date`?, `issuer`? | the document's state on the date (in force, ended, forthcoming, not issued, suspended, conflicting sources, unknown) with its dates and successors; notes for partly amended documents, for an act stored as several records ("Văn bản được lưu thành N bản ghi trong dữ liệu …; hiệu lực được xét chung cho cả văn bản") and for data older than 30 days; when the reference names an article ("Điều 6 Nghị định …", "khoản 2 Điều 5 …"), that article's verdict on the date ("Chi tiết theo điều, khoản: …": repealed, amended, added later, unverified …; fused profiles only) |
| `find_successors` | `reference`, `date`?, `issuer`? | the documents that replaced or repealed it, each with its own state on the date |
| `amendment_history` | `reference`, `date`?, `after`?, `issuer`? | amendments, partial repeals and partial expiries up to `date` (from `after`), with the acting documents and, when the pack has article-level data, each act's changes by article, clause and point (numbers and operations only; "Chi tiết theo điều, khoản: …", beyond 20 units "… và N điều, khoản, điểm khác") |
| `resolve_reference` | `reference`, `date`?, `issuer`? | the pack document the reference means and how it matched (an act stored as several records resolves to the act and says so), or the candidates that share the number or name |
| `annotate_results` | `results`, `date`?, `policy`? | one line per search result with a validity badge, after `policy`: `annotate_only` (keep the order), `demote` (ended, suspended and not-issued last), `filter` (drop them); a result that names a provision gets that provision's line in its badge (fused profiles with the article files; the policy stays the document's) |
| `check_citations` | `answer`, `date`? | each citation in the answer with its verdict and the successor to cite instead, then a repair instruction when one is stale |
| `pack_info` | – | the pack as JSON: name, profile, sources and licences, data date, counts |
| `describe_kg` | – | opt-in (`--query`): the guide to the SQL views: tables, columns, states, coverage and example queries |
| `query_kg` | `sql`, `as_of`, `max_rows`? | opt-in (`--query`): the result of one read-only SELECT on the date `as_of` (required), as a text table; each doc id column is followed by its `__state` on that date |

### Query tools (opt-in)

`describe_kg` and `query_kg` are served only with `--query` (extra `query`, optionally `--kg DIR` for a local ViLeOn KG
copy), so an existing deployment gains no SQL tool unless you ask. Use the typed tools for a named document and
`query_kg` for lists, counts and joins; call `describe_kg` once before the first query. `as_of` has no default. A query
is one SELECT over the published views; anything else is refused with a message naming the rule. Views, limits, refusals
and the security model: [recipes/query.md](recipes/query.md).

The server reports the package's version in `serverInfo.version`.

`results` items: a reference string, or an object with `ref` / `reference` / `number` / `so_ky_hieu` (plus `issuer` or
`co_quan_ban_hanh`) or `vv_doc_id` (a pack id); `id` and `title` are shown back; your own `doc_id` is never read as a
pack id.

`check_citations` verdicts: còn hiệu lực (ok) · đã hết hiệu lực (ended) · chưa được ban hành tại ngày này
(not_issued) · đã ban hành nhưng chưa có hiệu lực (forthcoming) · đang ngưng hiệu lực (suspended) · dữ liệu các nguồn
mâu thuẫn (conflict) · chưa rõ hiệu lực (unknown) · số hiệu trùng nhiều văn bản (ambiguous) · không tìm thấy văn bản
(not_found) · văn bản không có điều này (phantom_article; in the fused profiles a unit an amendment adds only later
reads "điều, khoản này chưa có tại ngày này") · văn bản cũ được nhắc kèm văn bản thay thế hoặc ghi rõ đã hết hiệu
lực (superseded_mention, not counted as stale; an answer that itself says a cited provision was repealed, "… đã bị
bãi bỏ từ …", reads "câu trả lời đã nêu rõ điều, khoản này đã bị bãi bỏ" in the fused profiles) · điều, khoản này đã
bị bãi bỏ (article_repealed) · điều, khoản này đã được sửa đổi, bổ sung (article_amended, a caution) · văn bản đã
được sửa đổi một phần, chưa xác định được điều, khoản này có bị thay đổi không (article_unverified, a caution). Stale:
ended, not_issued, suspended, article_repealed. Cautions are counted apart and never ask for a repair (docs/design.md
§11). The line after a caution says why: the amending acts not known article by article, a change of an act the
data cannot show was issued ("… chưa có số hiệu và ngày ban hành trong dữ liệu, có thể là dự thảo"), a change
between two dates the sources give ("từ 2025-10-31 hoặc từ 2026-01-01 …"), or an act whose text changes the
provision but that the data does not record as an amending act ("… nhưng dữ liệu chưa ghi nhận X là văn bản sửa
đổi …"). A change to Điều 1-5 of a regulation issued with a document is a caution that names the regulation and asks
which of the two articles the citation means. `conflict` may come from a vbpl.vn repeal link ("bị bãi bỏ (toàn bộ hoặc
một phần) bởi X từ D") and `unknown` from an act that only amends an ended act; the suggestion says which. Profile
`vileon` gives no article verdict and names a cited article "Điều N", as 0.3 did.

Example:

```
check_citations(answer="Theo Điều 35 Bộ luật Lao động 10/2012/QH13 ...", date="2026-12-09")
Kiểm tra 1 trích dẫn tại ngày 2026-12-09:
- Điều 35 Bộ luật Lao động 10/2012/QH13: đã hết hiệu lực. Văn bản thay thế còn hiệu lực tại ngày 2026-12-09:
  Bộ luật Lao động (45/2019/QH14)
```
