"""MCP server over any ValidityIndexProtocol (extra: mcp): the validity layer as tools for any agent, e.g. a customer's
MCP knowledge hub or Deep Agents through langchain-mcp-adapters (docs/recipes/mcp.md).

    vn-legal-validity mcp --pack <pack>                       # stdio
    vn-legal-validity mcp --pack <pack> --http --port 8765     # streamable HTTP at /mcp

Every tool takes an optional ``date`` (YYYY-MM-DD or D/M/YYYY, default today): validity is relative to the date of
the question or of the facts, not to "now". Outputs are Vietnamese text for the agent; the REST service
(adapters/server.py) is the structured interface. Tools and limits: docs/mcp-tools.md.

Over HTTP (``http_app``), the same operations as the REST service (vn_legal_validity.service): optional bearer tokens on
the MCP endpoint, ``/livez``, ``/readyz``, ``/healthz`` and ``/metrics`` open, request ids, one JSON access-log line per
request, a request-body cap, and SIGHUP reloading the pack.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from pydantic import Field

from vn_legal_validity.adapters._common import (
    MAX_ANSWER_CHARS,
    MAX_HITS,
    MAX_REFERENCE_CHARS,
    describe_amendments,
    describe_annotations,
    describe_report,
    describe_successors,
    describe_unresolved,
    describe_validity,
    hit_ref,
    norm_date,
    today,
)
from vn_legal_validity.service import MAX_BODY_BYTES, Auth, IndexHolder, Metrics, OpsMiddleware
from vn_legal_validity.types import ValidityIndexProtocol

TOOL_NAMES = ("check_validity", "find_successors", "amendment_history", "resolve_reference", "annotate_results",
              "check_citations", "pack_info")
OPS_ROUTES = ("/livez", "/readyz", "/healthz", "/metrics")

INSTRUCTIONS = (
    "Kiểm tra hiệu lực văn bản pháp luật Việt Nam theo ngày (dữ liệu ViLeOn và vbpl.vn, không dùng mô hình ngôn ngữ). "
    "Luôn truyền ngày của câu hỏi hoặc của sự việc (date); mặc định là hôm nay. 'Chưa rõ hiệu lực' không có nghĩa là "
    "còn hiệu lực. Số hiệu trùng nhau (thường là văn bản địa phương) cần thêm cơ quan ban hành (issuer)."
)

Reference = Annotated[str, Field(description="Văn bản như được viết, ví dụ 'Bộ luật Lao động 10/2012/QH13', "
                                             "'Nghị định 15/2020/NĐ-CP', hoặc mã văn bản trong gói dữ liệu")]
Date = Annotated[str | None, Field(description="Ngày cần xét, YYYY-MM-DD hoặc D/M/YYYY (mặc định: hôm nay)")]
Issuer = Annotated[str | None, Field(description="Cơ quan ban hành, khi số hiệu trùng nhiều văn bản")]


def build_server(index: ValidityIndexProtocol | IndexHolder, *, name: str = "vn-legal-validity",
                 metrics: Metrics | None = None) -> Any:
    """The MCP server over an index, or over an IndexHolder (each tool call reads the index being served once)."""
    holder = index if isinstance(index, IndexHolder) else IndexHolder(index)
    try:  # mcp 2.x renamed FastMCP to MCPServer
        from mcp.server.mcpserver import MCPServer
        from mcp.server.mcpserver.exceptions import ToolError
    except ImportError:  # pragma: no cover - mcp 1.x, or the optional extra is missing
        try:
            from mcp.server.fastmcp import FastMCP as MCPServer
            from mcp.server.fastmcp.exceptions import ToolError
        except ImportError as e:
            raise RuntimeError("the MCP server needs the optional extra: pip install 'vn-legal-validity[mcp]'") from e
    mcp = MCPServer(name, instructions=INSTRUCTIONS)

    def current() -> ValidityIndexProtocol:
        idx = holder.current            # read once per call: a reload never changes the index under a call
        if idx is None:
            raise ToolError("Chưa nạp gói dữ liệu hiệu lực.")
        return idx

    def cap(value: str | None, limit: int, what: str) -> None:
        """The REST service's limits, as a tool error the agent can read."""
        if value is not None and len(value) > limit:
            raise ToolError(f"{what} quá dài: {len(value):,} ký tự (tối đa {limit:,}).")

    def ref_args(reference: str, issuer: str | None) -> None:
        cap(reference, MAX_REFERENCE_CHARS, "Tham chiếu văn bản")
        cap(issuer, MAX_REFERENCE_CHARS, "Tên cơ quan ban hành")

    def on_(date: str | None) -> str:
        try:
            return norm_date(date) or today()
        except ValueError as e:  # an anticipated failure: the client sees the message (a crash shows a generic one)
            raise ToolError(str(e)) from None

    def counted(tool: str, resolutions: list[Any]) -> None:
        if metrics is not None:
            metrics.count_resolutions(tool, resolutions)

    @mcp.tool()
    def check_validity(reference: Reference, date: Date = None, issuer: Issuer = None) -> str:
        """Hiệu lực của một văn bản tại một ngày (còn, hết, chưa có hiệu lực, chưa ban hành, ngưng, mâu thuẫn hay chưa
        rõ), kèm ngày hiệu lực và văn bản thay thế."""
        ref_args(reference, issuer)
        on = on_(date)
        index = current()
        r = index.resolve(reference, on=on, issuer=issuer)
        counted("check_validity", [r])
        return describe_validity(index.state(r.doc_id, on)) if r.doc_id else describe_unresolved(reference, r, index, on)

    @mcp.tool()
    def find_successors(reference: Reference, date: Date = None, issuer: Issuer = None) -> str:
        """Văn bản đã thay thế hoặc bãi bỏ một văn bản, và hiệu lực của chúng tại ngày cần xét."""
        ref_args(reference, issuer)
        on = on_(date)
        index = current()
        r = index.resolve(reference, on=on, issuer=issuer)
        counted("find_successors", [r])
        return describe_successors(index, r.doc_id, on) if r.doc_id else describe_unresolved(reference, r, index, on)

    @mcp.tool()
    def amendment_history(reference: Reference, date: Date = None,
                          after: Annotated[str | None, Field(description="Chỉ lấy thay đổi từ ngày này")] = None,
                          issuer: Issuer = None) -> str:
        """Lịch sử sửa đổi, bổ sung, bãi bỏ một phần của một văn bản đến ngày cần xét."""
        ref_args(reference, issuer)
        on = on_(date)
        since = on_(after) if after else None
        index = current()
        r = index.resolve(reference, on=on, issuer=issuer)
        counted("amendment_history", [r])
        if not r.doc_id:
            return describe_unresolved(reference, r, index, on)
        events = index.amendments(r.doc_id, after=since, until=on)
        return describe_amendments(index, r.doc_id, events, after=since, until=on)

    @mcp.tool()
    def resolve_reference(reference: Reference, date: Date = None, issuer: Issuer = None) -> str:
        """Xác định văn bản cụ thể từ một tham chiếu (số hiệu, loại, tên); liệt kê các văn bản trùng số hiệu."""
        ref_args(reference, issuer)
        on = on_(date)
        index = current()
        r = index.resolve(reference, on=on, issuer=issuer)
        counted("resolve_reference", [r])
        if not r.doc_id:
            return describe_unresolved(reference, r, index, on)
        return f"'{reference}' là văn bản [{r.doc_id}] (cách khớp: {r.method}).\n{describe_validity(index.state(r.doc_id, on))}"

    @mcp.tool()
    def annotate_results(
        results: Annotated[list[dict[str, Any] | str], Field(
            description="Kết quả tìm kiếm: chuỗi số hiệu, hoặc đối tượng có ref/number/so_ky_hieu (kèm issuer nếu có), "
                        "vv_doc_id (mã văn bản trong gói dữ liệu), id và title tuỳ ý")],
        date: Date = None,
        policy: Annotated[Literal["annotate_only", "demote", "filter"], Field(
            description="annotate_only: giữ thứ tự; demote: đưa văn bản hết hiệu lực xuống cuối; filter: bỏ chúng")
        ] = "annotate_only",
    ) -> str:
        """Ghi chú hiệu lực tại ngày cần xét cho từng kết quả tìm kiếm (cách đã đo được là có tác dụng nhất)."""
        if len(results) > MAX_HITS:
            raise ToolError(f"Quá nhiều kết quả: {len(results):,} (tối đa {MAX_HITS:,} mỗi lần gọi).")
        on = on_(date)
        annotated = current().annotate(results, on, ref_of=hit_ref, policy=policy)
        counted("annotate_results", [a.resolution for a in annotated])
        return describe_annotations(annotated, on)

    @mcp.tool()
    def check_citations(answer: Annotated[str, Field(description="Câu trả lời cần kiểm tra trích dẫn")],
                        date: Date = None) -> str:
        """Kiểm tra các trích dẫn văn bản trong một câu trả lời: hết hiệu lực, chưa ban hành, trùng số hiệu, không tồn
        tại hoặc điều không có; kèm văn bản thay thế và gợi ý sửa."""
        cap(answer, MAX_ANSWER_CHARS, "Câu trả lời")
        on = on_(date)
        index = current()
        report = index.check_answer(answer, on)
        if metrics is not None:
            metrics.count_flags(c.flag for c in report.citations)
        counted("check_citations", [c.resolution for c in report.citations])
        return describe_report(report, index)

    @mcp.tool()
    def pack_info() -> str:
        """Thông tin gói dữ liệu hiệu lực: tên, nguồn, ngày cập nhật, số văn bản."""
        return json.dumps(current().info(), ensure_ascii=False, indent=1, default=str)

    return mcp


def http_app(server: Any, holder: IndexHolder, *, path: str = "/mcp", stateless: bool = False,
             transport_security: Any = None, host: str = "0.0.0.0", auth: Auth | None = None,
             metrics: Metrics | None = None, max_body_bytes: int = MAX_BODY_BYTES) -> Any:
    """The server's streamable-HTTP app with ``/livez``, ``/readyz``, ``/healthz`` and ``/metrics``, wrapped in
    OpsMiddleware: the bearer token guards everything but those four, plus request ids, the access log, the body cap.
    ``host`` is the bind address: for 127.0.0.1 or localhost the MCP SDK turns on DNS-rebinding protection itself.
    Call it once per server (it registers the routes on the server)."""
    from starlette.requests import Request
    from starlette.responses import JSONResponse, PlainTextResponse

    metrics = metrics or Metrics("mcp")

    async def livez(request: Request) -> JSONResponse:
        return JSONResponse({"status": "alive"})

    async def readyz(request: Request) -> JSONResponse:
        if not holder.ready:
            return JSONResponse({"status": "not ready", "pack": holder.name, "error": holder.last_error},
                                status_code=503)
        info = holder.current.info()
        return JSONResponse({"status": "ready", "pack": info.get("name", holder.name),
                             "data_as_of": info.get("data_as_of"), "loaded_at": holder.loaded_at})

    async def healthz(request: Request) -> JSONResponse:
        if not holder.ready:
            return JSONResponse({"status": "not ready", "pack": holder.name}, status_code=503)
        info = holder.current.info()
        return JSONResponse({"status": "ok", "pack": info.get("name", holder.name),
                             "data_as_of": info.get("data_as_of")})

    async def prometheus(request: Request) -> PlainTextResponse:
        return PlainTextResponse(metrics.render(holder), media_type="text/plain; version=0.0.4; charset=utf-8")

    for route, endpoint in zip(OPS_ROUTES, (livez, readyz, healthz, prometheus), strict=True):
        server.custom_route(route, methods=["GET"], include_in_schema=False)(endpoint)
    app = server.streamable_http_app(streamable_http_path=path, stateless_http=stateless,
                                     transport_security=transport_security, host=host,
                                     max_request_body_size=max_body_bytes)
    return OpsMiddleware(app, service="mcp", auth=auth, metrics=metrics, routes=OPS_ROUTES, prefixes=(path,),
                         max_body_bytes=max_body_bytes)
