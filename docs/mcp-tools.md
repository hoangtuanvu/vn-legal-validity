# MCP tools

`vn-legal-validity mcp` serves these tools over stdio, or over streamable HTTP at `/mcp` with `--http` (extra `mcp`;
setup in [recipes/mcp.md](recipes/mcp.md)). Outputs are Vietnamese plain text written for a model; the REST service
([openapi.json](openapi.json)) is the structured interface. The server's instructions tell the client that the date
matters, that "chưa rõ hiệu lực" never means in force, and that a shared number needs the issuer.

Common arguments:

- `reference`: a document as written ("Bộ luật Lao động 10/2012/QH13", "Nghị định 15/2020/NĐ-CP", "Luật Đất đai
  2013") or a pack id.
- `date`: the date of the question or of the facts: YYYY-MM-DD, D/M/YYYY or DD-MM-YYYY; default today in Vietnam
  (UTC+7). A question about a 2020 transaction is answered with the law in force in 2020.
- `issuer`: the issuing body, when several documents share the number (local QĐ-UBND, NQ-HĐND). Without it the tools
  list the candidates instead of guessing.

Limits (as the REST service): `reference` and `issuer` up to 300 characters, `answer` up to 200,000 characters, at
most 1,000 `results` per call. Beyond them, and for a bad date, the tool returns an error whose message (Vietnamese)
says why. Over HTTP every call needs `Authorization: Bearer <token>` when the service has tokens.

| Tool | Arguments | Returns |
|---|---|---|
| `check_validity` | `reference`, `date`?, `issuer`? | the document's state on the date (in force, ended, forthcoming, not issued, suspended, conflicting sources, unknown) with its dates and successors; notes for partly amended documents and for data older than 30 days |
| `find_successors` | `reference`, `date`?, `issuer`? | the documents that replaced or repealed it, each with its own state on the date |
| `amendment_history` | `reference`, `date`?, `after`?, `issuer`? | amendments, partial repeals and partial expiries up to `date` (from `after`), with the acting documents |
| `resolve_reference` | `reference`, `date`?, `issuer`? | the pack document the reference means and how it matched, or the candidates that share the number or name |
| `annotate_results` | `results`, `date`?, `policy`? | one line per search result with a validity badge, after `policy`: `annotate_only` (keep the order), `demote` (ended, suspended and not-issued last), `filter` (drop them) |
| `check_citations` | `answer`, `date`? | each citation in the answer with its verdict and the successor to cite instead, then a repair instruction when one is stale |
| `pack_info` | – | the pack as JSON: name, profile, sources and licences, data date, counts |

`results` items: a reference string, or an object with `ref` / `reference` / `number` / `so_ky_hieu` (plus `issuer` or
`co_quan_ban_hanh`) or `vv_doc_id` (a pack id); `id` and `title` are shown back; your own `doc_id` is never read as a
pack id.

`check_citations` verdicts: còn hiệu lực (ok) · đã hết hiệu lực (ended) · chưa được ban hành tại ngày này
(not_issued) · đã ban hành nhưng chưa có hiệu lực (forthcoming) · đang ngưng hiệu lực (suspended) · dữ liệu các nguồn
mâu thuẫn (conflict) · chưa rõ hiệu lực (unknown) · số hiệu trùng nhiều văn bản (ambiguous) · không tìm thấy văn bản
(not_found) · văn bản không có điều này (phantom_article) · văn bản cũ được nhắc kèm văn bản thay thế
(superseded_mention, not counted as stale). Stale: ended, not_issued, suspended.

Example:

```
check_citations(answer="Theo Điều 35 Bộ luật Lao động 10/2012/QH13 ...", date="2026-12-09")
Kiểm tra 1 trích dẫn tại ngày 2026-12-09:
- Điều 35 Bộ luật Lao động 10/2012/QH13: đã hết hiệu lực. Văn bản thay thế còn hiệu lực tại ngày 2026-12-09:
  Bộ luật Lao động (45/2019/QH14)
```
