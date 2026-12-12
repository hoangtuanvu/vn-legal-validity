# Recipe: Deep Agents and LangChain v1 agents

`ValidityMiddleware` adds the validity layer to an agent without changing its tools or its prompt:

1. **Search results.** After your search tool runs, the model reads one line per document it returned:
   `Bộ luật Lao động 10/2012/QH13 [Hiệu lực tại 2026-12-09: hết hiệu lực …; thay thế bởi Bộ luật Lao động 45/2019/QH14]`.
2. **The answer.** When the agent finishes, the citations of its final answer are checked (`check_answer`) and a JSON
   report goes to `state["validity_report"]`. You choose what happens when a citation is stale (`on_stale`).

Tested with LangChain 1.5.3 (langchain-core 1.9.2, LangGraph 1.3.0) and deepagents 0.7.46; needs LangChain ≥ 1.4.

## Install

```bash
pip install 'vn-legal-validity[langchain]'
export VN_LEGAL_VALIDITY_PACK=vileon-2.0.0+vbpl-8977887   # or pass the pack directory to ValidityIndex.load
```

## Wire it

```python
from deepagents import create_deep_agent
from vn_legal_validity import ValidityIndex
from vn_legal_validity.adapters.langchain import ValidityMiddleware

index = ValidityIndex.load("vileon-2.0.0+vbpl-8977887")
validity = ValidityMiddleware(
    index,
    search_tools={"search_law"},                                  # names of your search tools
    ref_of=lambda hit: (hit["so_ky_hieu"], hit.get("co_quan")),   # number + issuer from your hit
    on_stale="repair",
)
agent = create_deep_agent(model=model, tools=[search_law, ...], middleware=[validity])
result = agent.invoke({"messages": [{"role": "user", "content": question}], "as_of": "2026-12-09"})
result["validity_report"]   # {"on", "ok", "after_repair", "pack", "data_as_of", "stale_data", "stale", "citations": [...]}
```

`langchain.agents.create_agent(model, tools=[...], middleware=[validity])` works the same way.

## Map your search hits

- **Structured hits (recommended).** Return them as the tool's artifact
  (`@tool(response_format="content_and_artifact")`, returning `(text, hits)`). `ref_of(hit)` gives the document
  reference: a pack id (the default reads it from `vv_doc_id` only, never from your own `doc_id`), a number as
  written (`"45/2019/QH14"`), or `(number, issuer)`.
- **Give the issuer for local documents.** Numbers such as `25/2024/QĐ-UBND` exist in many provinces. Without the
  issuer the line says `số hiệu trùng nhiều văn bản, cần cơ quan ban hành` instead of guessing. Your corpus knows
  the issuer: pass it.
- **Text only.** Without an artifact, the references written in the tool's text are extracted (each document once).
- **Layout.** By default the lines go in one block after the result. To put each badge under its hit (the recommended
  layout), pass `render=lambda annotated: ...`. It receives the annotated hits in order (`hit`,
  `badge`, `rank`) and returns the text the model reads.
- **Order.** `policy="annotate_only"` (default, the measured setting) keeps your ranker's order. `"demote"` moves
  ended, suspended and not-yet-issued documents last; `"filter"` drops them. Both reorder the artifact; give `render`
  if the text should follow. Forthcoming, unknown and conflicting documents are never dropped.

## The question's date

`as_of` in the input state (YYYY-MM-DD, D/M/YYYY or DD-MM-YYYY), `as_of` in the runtime context, or your own
`date_of=lambda state, runtime: ...`. The default is today. A question about a past event (a contract signed in
2019) should pass that date: the law in force then is the right citation, and it is not flagged.

## Choose `on_stale`

| Value | What happens when the final answer cites a stale document | Cost |
|---|---|---|
| `report` (default) | Nothing visible; the report is in state for logs, dashboards or your UI | none |
| `append_note` | A Vietnamese note is appended to the answer: each stale citation, why, and its successor | none |
| `repair` | One repair turn: `index.repair_prompt(report)` goes to the model as a user message and the agent continues; if the revised answer is still stale, the note is appended | one more model turn, only when stale |

- One repair per invocation. A counter in state (reset by `before_agent`) stops a second one.
- Article level (0.4.0, fused profiles): a repealed article (`article_repealed`) is stale and is repaired like an
  ended document; an article that was amended or that the pack cannot tell article by article (`article_amended`,
  `article_unverified`) is a caution: with `append_note` or `repair` an answer whose only findings are cautions gets
  the note and never a repair turn. In the fused profiles the note names the cited provision first ("- khoản 2 Điều 6
  Nghị định …: …"); `stale_note(report, units=False)` gives 0.3's note word for word, and profile `vileon` names the
  article alone, as 0.3 did. A unit an amendment adds only after the date reads "điều, khoản này chưa có tại ngày
  này"; an answer that itself says a cited provision was repealed is a mention, never stale.
- The repair message has an id starting with `vn-legal-validity-repair-`, so your UI and logs can tell it apart.
- **Streaming UIs.** The check runs after the model has finished its answer. If you stream tokens to the user, the
  first (stale) answer is already on screen when the repair starts. Either buffer the final answer until the agent
  ends, show the repaired answer in place of the first one, or use `append_note`.

## Operations

- `fail_open=True` (default): if the index fails, the tool result and the answer pass through unchanged and a warning
  is logged (logger `vn_legal_validity.adapters.langchain`). Use `fail_open=False` in tests.
- The report is plain JSON, so checkpointers (for example Postgres) store it.
- Sub-agents get the middleware only if you pass it to them as well.
- Before and after enabling the middleware, run `vn-legal-validity audit` on a sample of your agent's answers to measure
  the stale-citation rate (see `audit-coverage.md`).

## Try it offline

```bash
uv run python examples/agent_e2e.py           # scripted model, synthetic corpus, fake index
uv run python examples/agent_e2e.py --deep    # the same with Deep Agents
```
