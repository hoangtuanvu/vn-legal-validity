#!/usr/bin/env python3
"""The KG query demo: a page that shows an agent (or a preset) querying the legal data with read-only SQL, every
document in a result badged with its validity on the question's date. Local use only: anyone who can reach the port
can run queries and, with --live, spend model tokens.

    uv run python examples/kg_query_demo/app.py --pack <pack> --kg <ViLeOn KG folder>          # presets, no model
    uv run --with 'langchain-openai>=1.0' python examples/kg_query_demo/app.py --pack <pack> --kg <dir> --live

See README.md. Needs the query, server and agent-test groups (duckdb, fastapi, uvicorn, langchain, deepagents).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import re
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from presets import PRESETS
from pydantic import BaseModel, Field
from runs import classify_notes, live_run, model_name, scripted_run

from vn_legal_validity import ValidityIndex
from vn_legal_validity.adapters.query import DEFAULT_ROWS, EDGE_NOTE, KGStore, QueryRefused
from vn_legal_validity.dates import norm_date

HERE = Path(__file__).resolve().parent
ENV_KEYS = ("DEMO_MODEL", "DEMO_BASE_URL", "DEMO_API_KEY")
SCRIPTED_ONLY = "Scripted mode runs the presets; start the demo with --live to ask your own questions."
AS_OF_MESSAGE = "as_of must be the question's date, as YYYY-MM-DD or D/M/YYYY."
LOOPBACK = ("127.0.0.1", "localhost", "::1")
_URL = re.compile(r"\b\w+://\S+")
_KEY = re.compile(r"\b(?:sk|pk)-[\w-]{8,}|[\w-]{24,}")     # API keys and other long tokens
log = logging.getLogger("kg_query_demo")


class QueryBody(BaseModel):
    sql: str
    as_of: str
    max_rows: int | None = None


class AskBody(BaseModel):
    preset: str | None = None
    question: str | None = Field(None, max_length=2000)
    as_of: str
    mode: Literal["live", "scripted"] | None = None     # default: live when a model is configured


def _line(event: dict[str, Any]) -> bytes:
    return (json.dumps(event, ensure_ascii=False, default=str) + "\n").encode()


def _hostname(netloc: str) -> str:
    """The name in a Host header or an origin, without its port: 127.0.0.1:8770, [::1]:8770, localhost."""
    if netloc.startswith("["):
        return netloc[1:].partition("]")[0].lower()
    return (netloc.rpartition(":")[0] if netloc.count(":") == 1 else netloc).lower()


def _redacted(e: BaseException, secrets: Iterable[str]) -> str:
    """An error for the log: its type, and its message without the given secrets, URLs or key-like strings."""
    text = str(e)
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[secret]")
    return f"{type(e).__name__}: {_KEY.sub('[key]', _URL.sub('[url]', text))[:300]}"


def create_app(store: KGStore, index: ValidityIndex, *, model: Any = None, hosts: Iterable[str] = (),
               secrets: Iterable[str] = ()) -> FastAPI:
    """The demo's app. It answers only to this machine's names and ``hosts`` (the --host value), takes a POST only
    from its own page, and logs a failed run with ``secrets`` (the model's key and URL) taken out."""
    app = FastAPI(title="KG query demo", docs_url=None, redoc_url=None, openapi_url=None)
    allowed = {h.strip("[]").lower() for h in (*LOOPBACK, *hosts)}
    secrets = tuple(secrets)

    @app.middleware("http")
    async def same_origin(request: Request, call_next: Any) -> Response:
        """DNS rebinding: another name that resolves to this machine sends its own Host. A page of another site posts
        with its own Origin. No page may frame this one."""
        host = request.headers.get("host", "")
        if _hostname(host) not in allowed:
            return PlainTextResponse("Unknown host: open the demo at the address it printed.", status_code=400)
        origin = request.headers.get("origin")
        if request.method == "POST" and origin is not None and urlsplit(origin).netloc.lower() != host.lower():
            return PlainTextResponse("Requests from another site are refused.", status_code=403)
        response: Response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        return response
    presets = {p.id: p for p in PRESETS}
    info = index.info()
    kg = None
    if "kg_documents" in store.views:
        documents = store.query("SELECT count(*) AS n FROM kg_documents", info["data_as_of"] or "2000-01-01").rows[0][0]
        kg = {"loaded": True, "documents": documents, "edges_note": EDGE_NOTE.removeprefix("Note: ")}

    @app.get("/api/info")
    def get_info() -> dict[str, Any]:
        return {"pack": store.name, "profile": store.profile, "data_as_of": info["data_as_of"],
                "views": list(store.views), "kg": kg, "live": model is not None,
                "model": {"configured": model is not None, "name": model_name(model)},
                "presets": [{"id": p.id, "group": p.group, "persona": p.persona, "title": p.title,
                             "question": p.question, "as_of": p.as_of, "sql": p.sql} for p in PRESETS]}

    @app.post("/api/query")
    def post_query(body: QueryBody) -> Any:
        try:
            res = store.query(body.sql, body.as_of, max_rows=DEFAULT_ROWS if body.max_rows is None else body.max_rows)
        except QueryRefused as e:
            return JSONResponse({"refused": e.rule, "message": str(e)}, status_code=400)
        return classify_notes(res.as_dict())

    def events(body: AskBody) -> Iterator[dict[str, Any]]:
        on = norm_date(body.as_of)[0] if len(body.as_of) <= 40 else None     # before any model call
        if on is None:
            yield {"type": "error", "message": AS_OF_MESSAGE}
            return
        preset = presets.get(body.preset) if body.preset else None
        if body.preset and preset is None:
            yield {"type": "error", "message": f"No preset {body.preset!r}."}
            return
        if (body.mode or ("live" if model is not None else "scripted")) == "live":
            question = body.question or (preset.question if preset else "")
            if model is None:
                yield {"type": "error", "message": "Live mode needs a model: start the demo with --live."}
            elif not question.strip():
                yield {"type": "error", "message": "Pick a preset or write a question."}
            else:
                yield from guarded(live_run(store, index, question, on, model))
        elif preset is None:
            yield {"type": "error", "message": SCRIPTED_ONLY}
        else:
            yield from guarded(scripted_run(store, dataclasses.replace(preset, as_of=on)))

    def guarded(run: Iterator[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        """A failing run ends in one short error event; the log gets the error's type and its redacted message."""
        try:
            yield from run
        except Exception as e:
            log.error("run failed: %s", _redacted(e, secrets))
            yield {"type": "error", "message": "The run failed; the server log has the details."}

    @app.post("/api/ask")
    def post_ask(body: AskBody) -> StreamingResponse:
        return StreamingResponse((_line(e) for e in events(body)), media_type="application/x-ndjson")

    app.mount("/", StaticFiles(directory=HERE / "static", html=True), name="static")
    return app


def read_env(path: Path) -> dict[str, str]:
    """KEY=VALUE lines of an env file (quotes and comments allowed); a missing file is an empty one."""
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines() if path.is_file() else []:
        key, sep, value = raw.strip().partition("=")
        if sep and not key.startswith("#"):
            out[key.strip()] = value.strip().strip("\"'")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pack", help="a pack (default: $VN_LEGAL_VALIDITY_PACK)")
    ap.add_argument("--kg", type=Path, help="the operator's ViLeOn KG folder (Parquet)")
    ap.add_argument("--views-cache", type=Path, help="where the views file is built")
    ap.add_argument("--live", action="store_true", help="also run a model (settings in the env file)")
    ap.add_argument("--env-file", type=Path, default=HERE / ".env", help="default: .env beside app.py")
    ap.add_argument("--host", default="127.0.0.1", help="default: this machine only")
    ap.add_argument("--port", type=int, default=8770)
    args = ap.parse_args(argv)

    env = read_env(args.env_file) if args.live else {}      # read once, here
    if args.live and not all(env.get(k) for k in ENV_KEYS):
        print(f"--live needs {', '.join(ENV_KEYS)} in {args.env_file}", file=sys.stderr)
        return 2
    model = None
    if args.live:
        try:
            from langchain.chat_models import init_chat_model

            model = init_chat_model(env["DEMO_MODEL"], model_provider="openai", base_url=env["DEMO_BASE_URL"],
                                    api_key=env["DEMO_API_KEY"])
        except Exception as e:      # the message of an ImportError names the package to add; others may name settings
            print(f"could not create the model: {e if isinstance(e, ImportError) else type(e).__name__}",
                  file=sys.stderr)
            return 2
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"warning: {args.host} is not this machine only: anyone who can reach the port can run queries"
              + (" and spend model tokens" if model else ""), file=sys.stderr)
    import uvicorn

    index = ValidityIndex.load(args.pack)
    store = KGStore.open(index, kg_dir=args.kg, cache_dir=args.views_cache)
    try:
        app = create_app(store, index, model=model, hosts=(args.host,),
                         secrets=(env.get("DEMO_API_KEY", ""), env.get("DEMO_BASE_URL", "")))
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
