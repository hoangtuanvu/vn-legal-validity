# Notebooks

Eight notebooks that show what the validity layer does, on the real pack. The saved outputs come from
`vileon-2.0.0+vbpl-8977887` (ViLeOn 2.0.0, data as of 2026-11-08; vbpl.vn metadata of 2026-08-08), run on
2026-12-09; each notebook's first cell says so.

| Notebook | What it shows |
|---|---|
| `00_quickstart` | `doctor`; loading a pack; resolving a law, a decree and a local decision (with and without its issuer); the Labour Codes 2012/2019 and the Land Laws 2013/2024 on several dates; one verdict with its successors and provenance; data age |
| `01_validity_aware_retrieval` | search hits under `annotate_only`, `demote` and `filter`, side by side; the badges an agent reads; the same hits on an earlier date; why relevance and validity differ |
| `02_citation_guard` | `check_answer` on a stale citation, a transition sentence, a title and year, an ambiguous local number, an article that does not exist and a past event; the repair prompt; auditing an answer bank |
| `03_coverage_and_conflicts` | documents by source and scope; states today by source; unknown and conflict shares with and without vbpl.vn; change events per year (chart and table); conflict examples; coverage of a customer-style document list, without and with issuers |
| `04_agent_middleware` | the offline scripted-model agent of `examples/agent_e2e.py`: the validity lines on the search result, the stale citation caught, one repair turn, the final report |
| `05_service` | the REST service in-process with token auth: probes, a lookup, a citation check, metrics; the MCP tools through an in-memory client |
| `06_freshness` | what vbpl.vn changes in ViLeOn's verdicts; the `pack diff` report; change events for cache invalidation; the accuracy-audit sheet with a toy scoring |
| `07_your_own_data` | an adopter's own status table over the base pack (`pack overlay`), made the pack in use (`--activate` moves `current`); a routine next-day refresh; a broken export refused (exit 4); rollback with `pack activate`; a service following `current` (`--watch`). Invented exports: real documents appear as counts only, every per-document example is a synthetic decision (951-953/2026); outputs of 2026-12-10 |

## Run them

```bash
uv sync --group notebooks
export VN_LEGAL_VALIDITY_PACK=<pack path or name>            # else the newest local pack
uv run --with jupyterlab jupyter lab notebooks/            # interactively
```

Every notebook runs offline: no model, no key, no network. `04` uses a scripted chat model; `05` runs the service
in-process and generates its own throwaway token.

## Refresh the saved outputs

```bash
VN_LEGAL_VALIDITY_PACK=<real pack> uv run python notebooks/execute.py    # all, or name some: 03_coverage_and_conflicts
uv run pytest tests/test_notebooks.py                                    # executed, no error, no path or token
```

What a committed output never holds: a local path, a token, a traceback, question or answer text from a Q&A site,
or a model's score. Tables stay short (at most 20 rows).

## Tests

`pytest -m notebooks` (the CI job `notebooks`) runs every notebook top to bottom against the synthetic pack of
`tests/conftest.py`; examples that need real documents say so and skip there. The hygiene checks on the committed
copies run in the normal suite.
