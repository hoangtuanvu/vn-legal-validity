"""The resolution signal: every Resolution in one of four outcomes, counted where references are resolved (REST,
MCP, the LangChain middleware), so a crawler or a mapping change shows up as a drop in the resolved share."""

from __future__ import annotations

import re

import pytest

from tests.fakes import FakeIndex
from vn_legal_validity import resolutions as R
from vn_legal_validity.service import Metrics
from vn_legal_validity.types import Resolution


@pytest.mark.parametrize(("doc_id", "method", "candidates", "outcome"), [
    ("D1", "number", (), "resolved"), ("D1", "doc_id", (), "resolved"), ("D1", "name+version_on_date", (), "resolved"),
    ("D1", "number+issuer+date", (), "resolved"),
    (None, "number_ambiguous", ("A", "B"), "ambiguous"), (None, "title_ambiguous", ("A", "B"), "ambiguous"),
    (None, "number_ambiguous", (), "ambiguous"),
    (None, "no_number", (), "no_reference"), (None, "no_number_no_name", (), "no_reference"), (None, "empty", (), "no_reference"),
    (None, "number_not_in_kg", (), "not_found"), (None, "number_not_in_pack", (), "not_found"),
    (None, "name_not_in_kg", (), "not_found"), (None, "name+year_not_found", (), "not_found"),
    (None, "name+no_version_on_date", (), "not_found"), (None, "something_new", (), "not_found"),
])
def test_every_method_falls_in_one_outcome(doc_id, method, candidates, outcome) -> None:
    assert R.outcome(Resolution(doc_id, method, candidates)) == outcome


def test_counts_have_every_outcome() -> None:
    got = R.count([Resolution("D1", "number"), Resolution(None, "no_number"), Resolution(None, "number_ambiguous", ("a", "b"))])
    assert got == {"resolved": 1, "ambiguous": 1, "not_found": 0, "no_reference": 1}


def _samples(text: str, route: str) -> dict[str, int]:
    pat = re.compile(r'^vn_legal_validity_resolutions_total\{route="' + re.escape(route) + r'",outcome="(\w+)"\} (\d+)$', re.M)
    return {o: int(n) for o, n in pat.findall(text)}


def test_metrics_emit_every_outcome_of_a_route_seen() -> None:
    m = Metrics("rest")
    m.count_resolutions("/v1/resolve", [Resolution("D1", "number"), Resolution(None, "number_not_in_kg")])
    text = m.render(None)
    assert "# TYPE vn_legal_validity_resolutions_total counter" in text
    assert _samples(text, "/v1/resolve") == {"resolved": 1, "ambiguous": 0, "not_found": 1, "no_reference": 0}


def test_rest_counts_resolve_state_annotate_and_check() -> None:
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    m = Metrics("rest")
    c = TestClient(create_app(FakeIndex(), metrics=m))
    assert c.get("/v1/resolve", params={"ref": "10/2012/QH13", "on": "2026-12-09"}).status_code == 200
    assert c.get("/v1/resolve", params={"ref": "25/2024/QĐ-UBND", "on": "2026-12-09"}).status_code == 200
    assert c.get("/v1/state", params={"ref": "9/9999/XX-YY", "on": "2026-12-09"}).status_code == 200
    c.post("/v1/annotate", json={"hits": [{"ref": "45/2019/QH14"}, {"ref": "không có số hiệu"}], "on": "2026-12-09"})
    c.post("/v1/check", json={"answer": "Theo 10/2012/QH13 và 25/2024/QĐ-UBND.", "on": "2026-12-09"})
    text = c.get("/metrics").text
    assert _samples(text, "/v1/resolve") == {"resolved": 1, "ambiguous": 1, "not_found": 0, "no_reference": 0}
    assert _samples(text, "/v1/state") == {"resolved": 0, "ambiguous": 0, "not_found": 1, "no_reference": 0}
    assert _samples(text, "/v1/annotate") == {"resolved": 1, "ambiguous": 0, "not_found": 0, "no_reference": 1}
    assert _samples(text, "/v1/check") == {"resolved": 1, "ambiguous": 1, "not_found": 0, "no_reference": 0}


def test_mcp_tools_count_by_tool_name() -> None:
    pytest.importorskip("mcp")
    import anyio
    from mcp import Client

    from vn_legal_validity.adapters.mcp import build_server

    m = Metrics("mcp")

    async def go() -> None:
        async with Client(build_server(FakeIndex(), metrics=m)) as client:
            await client.call_tool("check_validity", {"reference": "10/2012/QH13", "date": "2026-12-09"})
            await client.call_tool("resolve_reference", {"reference": "25/2024/QĐ-UBND"})
            await client.call_tool("annotate_results", {"results": ["45/2019/QH14", "9/9999/XX-YY"], "date": "2026-12-09"})
            await client.call_tool("check_citations", {"answer": "Theo 10/2012/QH13.", "date": "2026-12-09"})

    anyio.run(go)
    text = m.render(None)
    assert _samples(text, "check_validity")["resolved"] == 1
    assert _samples(text, "resolve_reference")["ambiguous"] == 1
    assert _samples(text, "annotate_results") == {"resolved": 1, "ambiguous": 0, "not_found": 1, "no_reference": 0}
    assert _samples(text, "check_citations")["resolved"] == 1


def test_the_middleware_report_counts_the_hits_it_annotated_and_calls_on_report() -> None:
    pytest.importorskip("langchain")
    from tests.test_langchain_middleware import CURRENT, call, run, search_law
    from vn_legal_validity.adapters.langchain import ValidityMiddleware

    seen: list[dict] = []
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, fail_open=False,
                            ref_of=lambda h: h["so_ky_hieu"], on_report=seen.append)
    out = run([call("search_law"), CURRENT], [search_law], mw)
    report = out["validity_report"]
    # the three synthetic hits: two numbers the fake knows, one local number shared by two provinces (no issuer)
    assert report["resolution"] == {"resolved": 2, "ambiguous": 1, "not_found": 0, "no_reference": 0, "hits": 3}
    assert len(seen) == 1 and seen[0]["resolution"] == report["resolution"] and seen[0]["ok"] is True


def test_a_failing_on_report_never_breaks_the_agent(caplog) -> None:
    pytest.importorskip("langchain")
    from tests.test_langchain_middleware import CURRENT, call, run, search_law
    from vn_legal_validity.adapters.langchain import ValidityMiddleware

    def boom(report: dict) -> None:
        raise RuntimeError("monitoring is down")

    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, ref_of=lambda h: h["so_ky_hieu"], on_report=boom)
    out = run([call("search_law"), CURRENT], [search_law], mw)
    assert out["validity_report"]["ok"] is True and "on_report" in caplog.text
