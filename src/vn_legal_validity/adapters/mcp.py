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
import logging
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import Field

from vn_legal_validity import __version__
from vn_legal_validity.adapters._common import (
    MAX_ANSWER_CHARS,
    MAX_HITS,
    MAX_REFERENCE_CHARS,
    article_of,
    describe_act,
    describe_amendments,
    describe_annotations,
    describe_article,
    describe_report,
    describe_successors,
    describe_unresolved,
    describe_validity,
    hit_ref,
    norm_date,
    resolve_provision,
    today,
)
from vn_legal_validity.service import MAX_BODY_BYTES, Auth, IndexHolder, Metrics, OpsMiddleware
from vn_legal_validity.types import ValidityIndexProtocol

if TYPE_CHECKING:
    from vn_legal_validity.adapters.query import KGStores

log = logging.getLogger("vn_legal_validity.mcp")

ARTICLE_INFO_KEYS = ("article_level", "article_events")     # what ValidityIndex.info added in v0.4
TOOL_NAMES = ("check_validity", "find_successors", "amendment_history", "resolve_reference", "annotate_results",
              "check_citations", "pack_info")
OPS_ROUTES = ("/livez", "/readyz", "/healthz", "/metrics")

INSTRUCTIONS = (
    "Kiểm tra hiệu lực văn bản pháp luật Việt Nam theo ngày (dữ liệu ViLeOn và vbpl.vn, không dùng mô hình ngôn ngữ). "
    "Luôn truyền ngày của câu hỏi hoặc của sự việc (date); mặc định là hôm nay. 'Chưa rõ hiệu lực' không có nghĩa là "
    "còn hiệu lực. Số hiệu trùng nhau (thường là văn bản địa phương) cần thêm cơ quan ban hành (issuer). Văn bản còn "
    "hiệu lực vẫn có thể đã bị sửa đổi, bổ sung hoặc bãi bỏ một phần: khi dẫn chiếu một điều, hãy nêu điều đó trong "
    "tham chiếu (ví dụ 'Điều 6 Nghị định 100/2019/NĐ-CP') để kiểm tra chính điều, khoản đó."
)

Reference = Annotated[str, Field(description="Văn bản như được viết, ví dụ 'Bộ luật Lao động 10/2012/QH13', "
                                             "'Nghị định 15/2020/NĐ-CP', hoặc mã văn bản trong gói dữ liệu; có thể "
                                             "nêu điều, khoản trước ('Điều 6 Nghị định 100/2019/NĐ-CP', 'khoản 2 Điều "
                                             "5 Luật ...')")]
Date = Annotated[str | None, Field(description="Ngày cần xét, YYYY-MM-DD hoặc D/M/YYYY (mặc định: hôm nay)")]
Issuer = Annotated[str | None, Field(description="Cơ quan ban hành, khi số hiệu trùng nhiều văn bản")]
QUERY_INSTRUCTIONS = (" Với danh sách, số lượng hoặc liên kết giữa nhiều văn bản, đọc describe_kg rồi dùng query_kg "
                      "(as_of là ngày của câu hỏi); với một văn bản cụ thể, dùng check_validity trước.")


def build_server(index: ValidityIndexProtocol | IndexHolder, *, name: str = "vn-legal-validity",
                 metrics: Metrics | None = None, kg: KGStores | None = None) -> Any:
    """The MCP server over an index, or over an IndexHolder (each tool call reads the index being served once).
    With ``kg`` (adapters/query.py), two more tools: describe_kg and query_kg, whose views follow the holder's
    reloads."""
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
    try:        # the package's version in serverInfo, so a client, a registry or a log can tell releases apart (CT-7)
        mcp = MCPServer(name, instructions=INSTRUCTIONS + (QUERY_INSTRUCTIONS if kg else ""), version=__version__)
    except TypeError:  # pragma: no cover - mcp 1.x's FastMCP takes no version (it reports the SDK's)
        mcp = MCPServer(name, instructions=INSTRUCTIONS + (QUERY_INSTRUCTIONS if kg else ""))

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
        rõ), kèm ngày hiệu lực và văn bản thay thế. Khi tham chiếu nêu điều, khoản ('Điều 6 Nghị định
        100/2019/NĐ-CP'), kèm hiệu lực của chính điều, khoản đó: đã bị bãi bỏ, đã được sửa đổi, bổ sung, chưa có,
        không có, hay chưa xác định được (văn bản đã sửa đổi một phần nhưng dữ liệu chưa cho biết theo từng điều)."""
        ref_args(reference, issuer)
        on = on_(date)
        index = current()
        r, article, clause, point = resolve_provision(index, reference, on, issuer)
        counted("check_validity", [r])
        if not r.doc_id:
            return describe_unresolved(reference, r, index, on)
        lines = [describe_validity(index.state(r.doc_id, on)), describe_act(r)]
        av = article_of(index, r.doc_id, article, clause, point, on)
        lines.append(describe_article(av) if av is not None else None)
        return "\n".join(x for x in lines if x)

    @mcp.tool()
    def find_successors(reference: Reference, date: Date = None, issuer: Issuer = None) -> str:
        """Văn bản đã thay thế hoặc bãi bỏ một văn bản, và hiệu lực của chúng tại ngày cần xét."""
        ref_args(reference, issuer)
        on = on_(date)
        index = current()
        r = resolve_provision(index, reference, on, issuer)[0]
        counted("find_successors", [r])
        return describe_successors(index, r.doc_id, on) if r.doc_id else describe_unresolved(reference, r, index, on)

    @mcp.tool()
    def amendment_history(reference: Reference, date: Date = None,
                          after: Annotated[str | None, Field(description="Chỉ lấy thay đổi từ ngày này")] = None,
                          issuer: Issuer = None) -> str:
        """Lịch sử sửa đổi, bổ sung, bãi bỏ một phần của một văn bản đến ngày cần xét; khi dữ liệu có, kèm các điều,
        khoản, điểm mà mỗi văn bản sửa đổi đã thay đổi (số hiệu và loại thay đổi: bãi bỏ, sửa đổi, bổ sung)."""
        ref_args(reference, issuer)
        on = on_(date)
        since = on_(after) if after else None
        index = current()
        r = resolve_provision(index, reference, on, issuer)[0]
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
        r = resolve_provision(index, reference, on, issuer)[0]
        counted("resolve_reference", [r])
        if not r.doc_id:
            return describe_unresolved(reference, r, index, on)
        act = describe_act(r)
        return (f"'{reference}' là văn bản [{r.doc_id}] (cách khớp: {r.method}).\n"
                + (f"{act}\n" if act else "") + describe_validity(index.state(r.doc_id, on)))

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
        tại, điều không có hoặc điều, khoản đã bị bãi bỏ (cần sửa); điều, khoản đã được sửa đổi, bổ sung hoặc chưa xác
        định được theo từng điều (cần lưu ý); kèm văn bản thay thế và gợi ý sửa."""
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
        index = current()
        info = index.info()
        if getattr(index, "fused", True) is False:      # profile vileon has no article level: v0.3's text (D4)
            info = {k: v for k, v in info.items() if k not in ARTICLE_INFO_KEYS}
        return json.dumps(info, ensure_ascii=False, indent=1, default=str)

    if kg is not None:
        _register_query_tools(mcp, kg, current, metrics, ToolError)
        holder.on_reload.append(kg.serve)       # a reload retires the store it replaces, though no call comes
    return mcp


def _register_query_tools(mcp: Any, kg: KGStores, current: Any, metrics: Metrics | None, tool_error: Any) -> None:
    from vn_legal_validity.adapters.query import DESCRIBE_KG_DOC, QUERY_KG_DOC, QueryRefused

    def counted(outcome: str, rows: int = 0) -> None:
        if metrics is not None:
            metrics.count_query(outcome, rows)

    def answer(call: Any) -> Any:
        """One call's result, or the tool error the agent reads: never a stack trace or the SQL text. A failure of
        either tool (a views build that failed after a reload included) is counted by its rule."""
        try:
            return call(kg.get(current()))      # the index being served, read once per call: a reload never answers old
        except QueryRefused as e:
            counted(e.rule)
            raise tool_error(f"{e} [{e.rule}]") from None
        except Exception:
            counted("error")
            log.exception("the KG tool failed")
            raise tool_error("The query failed: try a simpler one. [error]") from None

    @mcp.tool(description=DESCRIBE_KG_DOC)
    def describe_kg() -> str:
        return str(answer(lambda store: store.describe()))

    @mcp.tool(description=QUERY_KG_DOC)
    def query_kg(sql: Annotated[str, Field(description="Một câu SELECT (DuckDB)")],
                 as_of: Annotated[str, Field(description="Ngày của câu hỏi, YYYY-MM-DD (bắt buộc)")],
                 max_rows: Annotated[int, Field(description="Số dòng tối đa trả về")] = 50) -> str:
        result = answer(lambda store: store.query(sql, as_of, max_rows=max_rows))
        counted("ok", result.shown)
        return str(result.text)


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
