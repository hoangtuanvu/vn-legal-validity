# KG query demo

A one-page demo of the query layer: a question about a date, read-only SQL through `query_kg`, and every document in
the result badged with its validity on that date. The badges come from the pack, never from the model.

Two modes:

- **Scripted** (no model): pick a preset, and the page runs its SQL through the same `query_kg` tool, then fills a
  fixed Vietnamese answer template from the rows. The guard presets show a refusal and its rule.
- **Live** (`--live`): a Deep Agents agent reads `describe_kg`, writes its own SQL with `query_kg`, and answers in
  Vietnamese. `ValidityMiddleware` checks the answer's citations and the page lists each one with its state.

The SQL tab runs any SELECT through the same guard, with no model.

**Local use only.** The server binds 127.0.0.1. Anyone who can reach the port can run queries and, with `--live`,
spend model tokens; do not expose it. It answers only to 127.0.0.1, localhost, ::1 and the `--host` value (another
Host header gets 400, which stops DNS rebinding), takes a POST only from its own page (another site's Origin gets 403),
and no page may frame it (`X-Frame-Options: DENY`). A live run stops after 30 model calls, a subagent's included,
with an error event.

## Run

Needs the `query`, `server` and agent groups (`uv sync` installs them for development).

```bash
# scripted presets, no model
uv run python examples/kg_query_demo/app.py --pack <pack> --kg <ViLeOn KG folder>

# live: an OpenAI-compatible endpoint (langchain-openai is not a project dependency)
cp examples/kg_query_demo/.env.example examples/kg_query_demo/.env      # then fill in the three keys
uv run --with 'langchain-openai>=1.0' python examples/kg_query_demo/app.py --pack <pack> --kg <dir> --live
```

Then open the address it prints (default `127.0.0.1:8770`). Options: `--views-cache DIR`, `--env-file FILE`
(default `.env` beside `app.py`, read once at start), `--host`, `--port`. Without `--kg` the kg_* tables are off.
`--live` without `DEMO_MODEL`, `DEMO_BASE_URL` and `DEMO_API_KEY` exits 2. The key and URL never reach the page or
the log: a failed run shows a short message, and the server log has the error's type and its message with the key, the
URL, any other URL and anything key-like masked.

## API

- `GET /api/info`: pack, profile, data date, tables, KG status, model status, presets.
- `POST /api/query` `{sql, as_of, max_rows?}`: the result table, or 400 `{refused, message}` with the guard's rule.
- `POST /api/ask` `{preset?, question?, as_of, mode?}`: NDJSON events `step`, `result`, `answer` (with the citation
  check), `error` and `done`. `as_of` is checked first: one that isn't a date (YYYY-MM-DD or D/M/YYYY, at most 40
  characters) ends the run with an `error` event, before any model call. A preset's `sql` may hold `{as_of}`, the
  question's date.

The page is plain HTML, CSS and JS in `static/`: no CDN, no web fonts, no external URL.
