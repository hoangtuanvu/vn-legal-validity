"""The MCP server over any ValidityIndexProtocol, called in-process (and once over stdio) with FakeIndex."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")
import anyio  # noqa: E402
from mcp import Client  # noqa: E402

from tests.fakes import FakeIndex  # noqa: E402
from vn_legal_validity.adapters.mcp import TOOL_NAMES, build_server  # noqa: E402

ON = "2026-12-09"
ROOT = Path(__file__).resolve().parents[1]
VI = "ạảấầậắằặẹẻẽếềệịọỏốồộớờợụủứừựỳỵỷỹđ"


def _call(name: str, args: dict[str, Any]) -> tuple[str, bool]:
    async def go() -> tuple[str, bool]:
        async with Client(build_server(FakeIndex())) as client:
            res = await client.call_tool(name, args)
            return "\n".join(c.text for c in res.content if getattr(c, "text", None)), bool(res.is_error)

    return anyio.run(go)


def _tools() -> list:
    async def go() -> list:
        async with Client(build_server(FakeIndex())) as client:
            return (await client.list_tools()).tools

    return anyio.run(go)


def test_seven_tools_with_vietnamese_descriptions_and_an_optional_date() -> None:
    tools = _tools()
    assert {t.name for t in tools} == set(TOOL_NAMES) and len(TOOL_NAMES) == 7
    assert all(t.description and any(ch in t.description.lower() for ch in VI) for t in tools)
    for t in tools:
        if t.name != "pack_info":
            assert "date" in t.input_schema["properties"] and "date" not in t.input_schema.get("required", [])


def test_check_validity_states_the_law_and_its_successor() -> None:
    text, err = _call("check_validity", {"reference": "Bộ luật Lao động 10/2012/QH13", "date": ON})
    assert not err and "hết hiệu lực" in text and "45/2019/QH14" in text and ON in text


def test_dates_default_to_today_and_a_bad_date_is_an_error() -> None:
    text, err = _call("check_validity", {"reference": "45/2019/QH14"})
    assert not err and dt.date.today().isoformat() in text
    text, err = _call("check_validity", {"reference": "45/2019/QH14", "date": "2026-02-30"})
    assert err and "ngày không hợp lệ" in text


def test_an_ambiguous_number_asks_for_the_issuer() -> None:
    text, err = _call("check_validity", {"reference": "Quyết định 25/2024/QĐ-UBND", "date": ON})
    assert not err and "D4A" in text and "D4B" in text and "issuer" in text
    text, _ = _call("resolve_reference", {"reference": "25/2024/QĐ-UBND", "issuer": "UBND tỉnh A", "date": ON})
    assert "D4A" in text and "D4B" not in text


def test_successors_and_amendments() -> None:
    text, _ = _call("find_successors", {"reference": "10/2012/QH13", "date": ON})
    assert "45/2019/QH14" in text and "còn hiệu lực" in text
    text, _ = _call("amendment_history", {"reference": "45/2019/QH14", "date": ON})
    assert "không có" in text.lower()


def test_annotate_results_demotes_ended_laws_and_check_citations_suggests_the_successor() -> None:
    results = [{"ref": "10/2012/QH13", "id": "a"}, "45/2019/QH14", {"ref": "99/2026/QH15"}]
    text, err = _call("annotate_results", {"results": results, "date": ON, "policy": "demote"})
    ranked = [ln for ln in text.splitlines() if ln[:2] in ("1.", "2.", "3.")]
    assert not err and "45/2019/QH14" in ranked[0] and "10/2012/QH13" in ranked[2] and "[Hiệu lực tại" in text
    text, err = _call("check_citations", {"answer": "Theo Điều 35 Bộ luật Lao động 10/2012/QH13 …", "date": ON})
    assert not err and "đã hết hiệu lực" in text and "45/2019/QH14" in text


def test_pack_info_is_json() -> None:
    text, err = _call("pack_info", {})
    assert not err and json.loads(text)["name"] == "fake-0"


def test_stdio_transport_lists_the_tools() -> None:
    from mcp import StdioServerParameters

    script = ("from tests.fakes import FakeIndex\nfrom vn_legal_validity.adapters.mcp import build_server\n"
              "build_server(FakeIndex()).run()\n")
    params = StdioServerParameters(command=sys.executable, args=["-c", script], cwd=str(ROOT))

    async def go() -> list[str]:
        with anyio.fail_after(60):
            async with Client(params) as client:
                return [t.name for t in (await client.list_tools()).tools]

    assert set(anyio.run(go)) == set(TOOL_NAMES)


def test_check_citations_names_a_superseded_mention_in_vietnamese(idx_f) -> None:
    async def go() -> str:
        async with Client(build_server(idx_f)) as client:
            res = await client.call_tool("check_citations", {
                "answer": "Bộ luật Lao động 10/2012/QH13 đã được thay thế bởi Bộ luật Lao động 45/2019/QH14.",
                "date": ON})
            return "\n".join(c.text for c in res.content if getattr(c, "text", None))

    text = anyio.run(go)
    assert "superseded_mention" not in text and "văn bản cũ được nhắc kèm văn bản thay thế" in text


def test_inputs_are_capped_like_the_rest_service() -> None:
    for name, args in (("check_validity", {"reference": "x" * 301}),
                       ("check_validity", {"reference": "10/2012/QH13", "issuer": "y" * 301}),
                       ("check_citations", {"answer": "z" * 200_001}),
                       ("annotate_results", {"results": ["10/2012/QH13"] * 1_001})):
        text, is_error = _call(name, args)
        assert is_error and ("quá dài" in text.lower() or "quá nhiều" in text.lower()), (name, text[:120])
