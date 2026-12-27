"""describe_kg and query_kg over MCP (opt-in), their metrics and CLI flags. Synthetic data only."""

from __future__ import annotations

import gc
import sys
import threading
import time
import weakref
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")
pytest.importorskip("duckdb")
import anyio  # noqa: E402
from mcp import Client  # noqa: E402

from tests.fakes import FakeIndex  # noqa: E402
from tests.synth_kg import write_kg  # noqa: E402
from vn_legal_validity.adapters.mcp import INSTRUCTIONS, build_server  # noqa: E402
from vn_legal_validity.adapters.query import DESCRIBE_KG_DOC, QUERY_KG_DOC, KGStore, KGStores, QueryRefused  # noqa: E402
from vn_legal_validity.cli import main  # noqa: E402
from vn_legal_validity.index import ValidityIndex  # noqa: E402
from vn_legal_validity.pack import build_pack  # noqa: E402
from vn_legal_validity.service import IndexHolder, Metrics  # noqa: E402

ON = "2025-01-01"
SQL = "SELECT doc_id, number FROM docs WHERE doc_id IN ('100', '200') ORDER BY doc_id"


@pytest.fixture(scope="module")
def kg(idx_f, tmp_path_factory) -> KGStores:
    stores = KGStores(kg_dir=write_kg(tmp_path_factory.mktemp("kg")), cache_dir=tmp_path_factory.mktemp("views"))
    stores.get(idx_f, wait=True)
    return stores


def _run(server: Any, *calls: tuple[str, dict[str, Any]]) -> list[tuple[str, bool]]:
    async def go() -> list[tuple[str, bool]]:
        out = []
        async with Client(server) as client:
            for name, args in calls:
                res = await client.call_tool(name, args)
                out.append(("\n".join(c.text for c in res.content if getattr(c, "text", None)), bool(res.is_error)))
        return out

    return anyio.run(go)


def _tools(server: Any) -> dict[str, Any]:
    async def go() -> dict[str, Any]:
        async with Client(server) as client:
            return {t.name: t for t in (await client.list_tools()).tools}

    return anyio.run(go)


def _instructions(server: Any) -> str:
    async def go() -> str:
        async with Client(server) as client:
            return client.instructions or ""

    return anyio.run(go)


def test_no_query_tools_without_kg() -> None:
    tools = _tools(build_server(FakeIndex()))
    assert "query_kg" not in tools and "describe_kg" not in tools


def test_query_tools_registered_with_kg(idx_f, kg) -> None:
    tools = _tools(build_server(idx_f, kg=kg))
    assert tools["describe_kg"].description == DESCRIBE_KG_DOC and tools["query_kg"].description == QUERY_KG_DOC
    assert set(tools["query_kg"].input_schema["required"]) == {"sql", "as_of"}


def test_query_kg_text_has_badges(idx_f, kg) -> None:
    server = build_server(idx_f, kg=kg)
    (doc, d_err), (text, err) = _run(server, ("describe_kg", {}), ("query_kg", {"sql": SQL, "as_of": ON}))
    assert not d_err and "validity" in doc
    assert not err and "100" in text and "200" in text and "ended" in text and "in_force" in text and "Rows are data" in text


def test_query_kg_refusal_is_a_tool_error(idx_f, kg) -> None:
    (text, err), = _run(build_server(idx_f, kg=kg), ("query_kg", {"sql": "DROP TABLE docs", "as_of": ON}))
    assert err and "[statement]" in text
    (text, err), = _run(build_server(idx_f, kg=kg), ("query_kg", {"sql": SQL, "as_of": "2025-02-30"}))
    assert err and "[date]" in text


def test_instructions_line_only_with_kg(idx_f, kg) -> None:
    assert _instructions(build_server(idx_f)) == INSTRUCTIONS
    with_kg = _instructions(build_server(idx_f, kg=kg))
    assert with_kg.startswith(INSTRUCTIONS) and with_kg.endswith(
        " Với danh sách, số lượng hoặc liên kết giữa nhiều văn bản, đọc describe_kg rồi dùng query_kg (as_of là ngày "
        "của câu hỏi); với một văn bản cụ thể, dùng check_validity trước.")


def test_query_metrics(idx_f, kg) -> None:
    metrics = Metrics("mcp")
    _run(build_server(idx_f, metrics=metrics, kg=kg), ("query_kg", {"sql": SQL, "as_of": ON}),
         ("query_kg", {"sql": "DROP TABLE docs", "as_of": ON}))
    out = metrics.render(None)
    assert 'vn_legal_validity_queries_total{service="mcp",outcome="ok"} 1' in out
    assert 'vn_legal_validity_queries_total{service="mcp",outcome="statement"} 1' in out
    assert 'vn_legal_validity_query_rows_total{service="mcp"} 2' in out


def test_reload_never_answers_from_old_pack(inputs, idx_f, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    kg_dir, vb = inputs
    other = build_pack(vileon_dir=kg_dir, vbpl_dir=vb, vbpl_revision="synthetic0", out_dir=tmp_path / "p2",
                       name="second-pack", count_on="2026-12-09")
    holder = IndexHolder(idx_f, loader=lambda ref: ValidityIndex.load(other, profile="vileon+vbpl"))
    kg = KGStores(kg_dir=write_kg(tmp_path / "kg"), cache_dir=tmp_path / "views")
    kg.get(idx_f, wait=True)
    server = build_server(holder, kg=kg)
    count = ("query_kg", {"sql": "SELECT count(*) AS n FROM docs", "as_of": ON})
    assert idx_f.name in _run(server, count)[0][0]

    release, real_open = threading.Event(), KGStore.open

    def slow_open(index: Any, **kw: Any) -> KGStore:
        if index.name == "second-pack":
            release.wait(10)                       # the new pack's views build is held
        return real_open(index, **kw)

    monkeypatch.setattr(KGStore, "open", staticmethod(slow_open))
    assert holder.reload()["ok"] and holder.name == "second-pack"
    text, err = _run(server, count)[0]
    assert err and "[not_ready]" in text and idx_f.name not in text      # views being built: no answer from the old pack
    release.set()
    deadline = time.time() + 10
    while True:
        text, err = _run(server, count)[0]
        assert idx_f.name not in text
        if not err or time.time() > deadline:
            break
        assert "[not_ready]" in text
        time.sleep(0.1)
    assert not err and "second-pack" in text


@pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")
@pytest.mark.parametrize("profile", ["vileon", "vileon+vbpl"], ids=["another-views-file", "same-pack"])
def test_a_reload_closes_the_store_it_replaces_with_no_call_after_it(fused_pack, tmp_path, monkeypatch,
                                                                      profile) -> None:
    """build_server follows the holder's reloads. The store a reload replaces closes GRACE_S later though no call
    comes, and lets go of its index; release_memory runs after that close, when the index can be collected. The next
    call gets the new index's own store, the same pack reloaded too."""
    grace = 1.0
    monkeypatch.setattr("vn_legal_validity.adapters.query.GRACE_S", grace)
    holder = IndexHolder(ValidityIndex.load(fused_pack, profile="vileon+vbpl"),
                         loader=lambda ref: ValidityIndex.load(fused_pack, profile=profile))
    kg = KGStores(kg_dir=write_kg(tmp_path / "kg"), cache_dir=tmp_path / "views")
    old = kg.get(holder.current, wait=True)
    server = build_server(holder, kg=kg)
    index = weakref.ref(holder.current)
    trimmed = threading.Event()

    def release() -> None:                      # what service.release_memory does first, then: is the old index gone?
        gc.collect()
        if index() is None:
            trimmed.set()

    monkeypatch.setattr("vn_legal_validity.service.release_memory", release)
    assert holder.reload()["ok"]
    assert trimmed.wait(grace + 2.0), "the replaced store kept its index past the grace period"
    gc.collect()
    assert index() is None
    with pytest.raises(QueryRefused) as e:
        old.query("SELECT 1 AS n", ON)
    assert e.value.rule == "error"
    deadline = time.monotonic() + 60
    while True:                                 # another views file is built in the background meanwhile
        try:
            new = kg.get(holder.current)
            break
        except QueryRefused as refused:
            assert refused.rule == "not_ready" and time.monotonic() < deadline
            time.sleep(0.05)
    assert new is not old and new.index is holder.current and new.profile == profile
    (text, err), = _run(server, ("describe_kg", {}))
    assert not err and f"profile {profile} " in text


def test_a_failed_views_build_is_a_generic_tool_error_for_both_tools(idx_f, kg, monkeypatch) -> None:
    def boom(self: Any, index: Any, *, wait: bool = False) -> Any:
        raise RuntimeError("secret /path/detail")

    monkeypatch.setattr(KGStores, "get", boom)
    metrics = Metrics("mcp")
    server = build_server(idx_f, metrics=metrics, kg=kg)
    for name, args in (("describe_kg", {}), ("query_kg", {"sql": SQL, "as_of": ON})):
        (text, err), = _run(server, (name, args))
        assert err and "[error]" in text and "secret" not in text
    assert 'outcome="error"} 2' in metrics.render(None)


def test_cli_query_flags(fused_pack, tmp_path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    kg_dir, cache = write_kg(tmp_path / "kg"), tmp_path / "cache"
    seen: dict[str, Any] = {}

    class Fake:
        def run(self) -> None:
            seen["ran"] = True

    def fake_build(holder: Any, **kw: Any) -> Fake:
        seen.update(kw)
        return Fake()

    monkeypatch.setattr("vn_legal_validity.adapters.mcp.build_server", fake_build)
    argv = ["mcp", "--pack", str(fused_pack)]
    assert main([*argv, "--query", "--kg", str(kg_dir), "--views-cache", str(cache)]) == 0
    assert isinstance(seen["kg"], KGStores) and seen["ran"] and list(cache.rglob("views.duckdb"))
    assert main([*argv, "--kg", str(kg_dir)]) == 2 and "--query" in capsys.readouterr().err
    assert main([*argv, "--query", "--kg", str(tmp_path / "missing")]) == 2
    capsys.readouterr()
    monkeypatch.setitem(sys.modules, "vn_legal_validity.adapters.query", None)     # the extra is not installed
    assert main([*argv, "--query"]) == 2
    assert "pip install 'vn-legal-validity[query]'" in capsys.readouterr().err
    monkeypatch.undo()
    monkeypatch.setattr(KGStores, "get", lambda self, index, wait=False: (_ for _ in ()).throw(OSError("disk full")))
    assert main([*argv, "--query"]) == 2
    assert "could not be built (OSError): disk full" in capsys.readouterr().err
    assert Path(kg_dir).is_dir()
