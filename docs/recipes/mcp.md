# Recipe: the validity layer as MCP tools

`vn-legal-validity mcp` serves seven tools (nine with `--query`, see [query.md](query.md)) over stdio or streamable HTTP (extra `mcp`). Outputs are Vietnamese text
for the agent; every tool takes an optional `date` (YYYY-MM-DD, D/M/YYYY or DD-MM-YYYY, default today in Vietnam),
because validity is relative to the date of the question or of the facts, not to "now".

| Tool | Use it to |
|---|---|
| `annotate_results(results, date?, policy?)` | add a validity badge to each search result (`policy`: `annotate_only`, `demote`, `filter`) |
| `check_citations(answer, date?)` | check every citation of a draft answer before it is returned; get the successors and a repair instruction |
| `check_validity(reference, date?, issuer?)` | answer "is this document in force on that date, and what replaced it" |
| `find_successors(reference, date?, issuer?)` | the documents that replaced or repealed one, with their own validity |
| `amendment_history(reference, date?, after?, issuer?)` | amendments, partial repeals and partial expiries up to the date |
| `resolve_reference(reference, date?, issuer?)` | which document a reference means; lists the documents that share a number |
| `pack_info()` | the data pack: name, sources, data date, counts |

Recommended: wire `annotate_results` into retrieval (or use the Deep Agents middleware, extra `langchain`) and
`check_citations` before answering; treat the other tools as optional.

## Run

```bash
pip install 'vn-legal-validity[mcp]'
vn-legal-validity mcp --pack /path/to/vileon-2.0.0+vbpl-8977887                        # stdio
vn-legal-validity mcp --pack /path/to/pack --http --host 0.0.0.0 --port 8765 --stateless   # http://<host>:8765/mcp
```

- Behind a load balancer use `--stateless`.
- Over HTTP, the REST service's production settings apply ([rest.md](rest.md)): bearer tokens from
  `VN_LEGAL_VALIDITY_API_TOKENS(_FILE)` on `/mcp` (**401** without one), `/livez`, `/readyz`, `/healthz` and `/metrics`
  open, JSON access logs without payload text, a 4 MiB body cap, SIGHUP reloading the pack. Exposed beyond localhost,
  add `--allowed-host <host:port>` (repeatable) to turn on DNS-rebinding protection.
- Over stdio there is no auth (one local client) and nothing is logged on stdout (it carries the protocol).
- Every tool, argument, limit and output: [docs/mcp-tools.md](../mcp-tools.md).
- In Kubernetes/OpenShift: the Helm chart's `mcp.enabled=true` adds an MCP container next to the REST one
  ([rest.md](rest.md)).

## Claude Code / Claude Desktop (stdio)

```json
{"mcpServers": {"vn-legal-validity": {"command": "vn-legal-validity",
                                    "args": ["mcp", "--pack", "/path/to/vileon-2.0.0+vbpl-8977887"]}}}
```

## A customer's MCP knowledge hub

Register the HTTP endpoint (`http://vn-legal-validity.<namespace>.svc:8765/mcp`, streamable HTTP) as one more server
in the hub, with the header `Authorization: Bearer <token>` when the service has tokens. Agents then see the seven tools (nine with `--query`, [query.md](query.md)) with their Vietnamese descriptions. Two rules to put in the agent's
instructions:

- Xác định ngày của sự việc hoặc câu hỏi và truyền vào `date`; câu hỏi về một sự việc năm 2020 phải áp luật có hiệu
  lực năm 2020.
- Trước khi trả lời, gọi `check_citations` với bản nháp; nếu có trích dẫn hết hiệu lực, sửa theo gợi ý một lần.

Local documents (QĐ-UBND, NQ-HĐND) often share a number across provinces: pass `issuer` (the hub usually knows it
from the document's metadata), otherwise the tools list the candidates instead of guessing.

## Deep Agents through langchain-mcp-adapters

```python
from deepagents import create_deep_agent
from langchain_mcp_adapters.client import MultiServerMCPClient

client = MultiServerMCPClient({"vileon": {"transport": "streamable_http",
                                          "url": "http://vn-legal-validity:8765/mcp",
                                          "headers": {"Authorization": f"Bearer {token}"}}})
validity_tools = await client.get_tools()          # check the adapter's API against your installed version
agent = create_deep_agent(model=model, tools=[*your_tools, *validity_tools], system_prompt=instructions)
```

Prefer the middleware (`vn_legal_validity.adapters.langchain`, extra `langchain`) when the agent runs in the same
process as the pack: it annotates your own search tool's results and checks the final answer without the model
having to call anything.

## Example outputs

```
check_validity("Bộ luật Lao động 10/2012/QH13", date="2026-12-09")
Bộ luật Lao động 10/2012/QH13 [..]: hết hiệu lực tại ngày 2026-12-09; hiệu lực từ 2013-05-01; hết hiệu lực từ
2021-01-01; thay thế bởi Bộ luật Lao động 45/2019/QH14

check_citations("Theo Điều 35 Bộ luật Lao động 10/2012/QH13 ...", date="2026-12-09")
Kiểm tra 1 trích dẫn tại ngày 2026-12-09:
- Điều 35 10/2012/QH13: đã hết hiệu lực. Thay bằng Bộ luật Lao động 45/2019/QH14
```

The exact wording of the validity line comes from the core (`Validity.text`).

Limits (as the REST service): an answer up to 200,000 characters, 1,000 results per `annotate_results`,
references and issuers up to 300 characters; beyond them a tool error explains the limit in Vietnamese.
