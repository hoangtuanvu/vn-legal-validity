"""MCP over streamable HTTP in production: probes and /metrics open, the MCP endpoint behind a bearer token, tools that
read the index through the holder (a reload is seen by the next call), citation flags counted, and one real round trip
with the MCP client over loopback. FakeIndex only."""

from __future__ import annotations

import socket
import threading
import time

import pytest

pytest.importorskip("mcp")
pytest.importorskip("httpx")
import anyio  # noqa: E402
import uvicorn  # noqa: E402
from mcp import Client  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from tests.fakes import FakeIndex  # noqa: E402
from vn_legal_validity.adapters.mcp import build_server, http_app  # noqa: E402
from vn_legal_validity.service import Auth, IndexHolder, Metrics  # noqa: E402

TOKEN = "tok-0123456789abcdef"
ON = "2026-12-09"
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
PING = {"jsonrpc": "2.0", "id": 1, "method": "ping"}


class NamedFake(FakeIndex):
    def __init__(self, name: str) -> None:
        self.name = name


def _app(*, auth: Auth | None = None, holder: IndexHolder | None = None, metrics: Metrics | None = None):
    holder = holder or IndexHolder(FakeIndex())
    metrics = metrics or Metrics("mcp")
    return http_app(build_server(holder, metrics=metrics), holder, auth=auth, metrics=metrics, stateless=True,
                    host="0.0.0.0")


def test_probes_and_metrics_are_open_and_the_mcp_endpoint_needs_the_token() -> None:
    with TestClient(_app(auth=Auth([TOKEN]))) as c:
        for path in ("/livez", "/readyz", "/healthz", "/metrics"):
            assert c.get(path).status_code == 200, path
        r = c.post("/mcp", json=PING, headers=MCP_HEADERS)
        assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Bearer")
        assert len(r.headers["x-request-id"]) == 32
        r = c.post("/mcp", json=PING, headers={**MCP_HEADERS, "Authorization": f"Bearer {TOKEN}"})
        assert r.status_code != 401
        text = c.get("/metrics").text
        assert 'vn_legal_validity_requests_total{route="/mcp",method="POST",status="401"} 1' in text
        assert 'service="mcp"' in text


def test_readyz_is_503_until_the_pack_is_verified() -> None:
    with TestClient(_app(holder=IndexHolder(FakeIndex(), verified=False))) as c:
        assert c.get("/livez").status_code == 200
        assert c.get("/readyz").status_code == 503 and c.get("/healthz").status_code == 503


def test_tools_read_the_holder_and_count_flags() -> None:
    metrics = Metrics("mcp")
    holder = IndexHolder(NamedFake("fake-0"), loader=lambda ref: NamedFake("fake-1"))
    server = build_server(holder, metrics=metrics)

    async def go() -> list[str]:
        async with Client(server) as client:
            before = await client.call_tool("pack_info", {})
            holder.reload()
            after = await client.call_tool("pack_info", {})
            report = await client.call_tool("check_citations",
                                            {"answer": "Theo Bộ luật Lao động 10/2012/QH13, ...", "date": ON})
            return ["\n".join(c.text for c in r.content) for r in (before, after, report)]

    before, after, report = anyio.run(go)
    assert '"fake-0"' in before and '"fake-1"' in after and "hết hiệu lực" in report
    assert 'vn_legal_validity_citations_total{flag="ended"} 1' in metrics.render(holder)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_a_round_trip_over_http_needs_the_token() -> None:
    httpx2 = pytest.importorskip("httpx2")
    from mcp.client.streamable_http import streamable_http_client

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(_app(auth=Auth([TOKEN])), host="127.0.0.1", port=port, log_level="warning",
                                           lifespan="on"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    url = f"http://127.0.0.1:{port}/mcp"

    async def call(headers: dict[str, str]) -> tuple[list[str], str]:
        with anyio.fail_after(15):
            async with httpx2.AsyncClient(headers=headers) as http, \
                    Client(streamable_http_client(url, http_client=http)) as client:
                tools = await client.list_tools()
                res = await client.call_tool("check_validity", {"reference": "10/2012/QH13", "date": ON})
                return [t.name for t in tools.tools], "\n".join(c.text for c in res.content)

    try:
        assert server.started
        names, text = anyio.run(call, {"Authorization": f"Bearer {TOKEN}"})
        assert "check_validity" in names and "hết hiệu lực" in text
        with pytest.raises(Exception):  # noqa: B017 - the client's error type for a 401 is not part of its API
            anyio.run(call, {})
    finally:
        server.should_exit = True
        thread.join(10)


def test_the_tools_document_names_every_tool_and_argument() -> None:
    from pathlib import Path

    from vn_legal_validity.adapters.mcp import TOOL_NAMES

    doc = (Path(__file__).resolve().parents[1] / "docs" / "mcp-tools.md").read_text(encoding="utf-8")

    async def tools() -> list:
        async with Client(build_server(FakeIndex())) as client:
            return (await client.list_tools()).tools

    listed = anyio.run(tools)
    assert {t.name for t in listed} == set(TOOL_NAMES)
    for t in listed:
        assert f"`{t.name}`" in doc, t.name
        schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {}   # mcp 2.x / 1.x
        for arg in schema.get("properties") or {}:
            assert f"`{arg}`" in doc, (t.name, arg)
