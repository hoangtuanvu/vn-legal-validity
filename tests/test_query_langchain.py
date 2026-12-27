"""kg_tools: describe_kg and query_kg as LangChain tools over one KGStore. Synthetic data only."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("langchain")
duckdb = pytest.importorskip("duckdb")

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402

from tests.synth_kg import write_kg  # noqa: E402
from vn_legal_validity.adapters.langchain import ValidityMiddleware, kg_tools  # noqa: E402
from vn_legal_validity.adapters.query import DESCRIBE_KG_DOC, QUERY_KG_DOC, KGStore  # noqa: E402

ON = "2025-01-01"
SQL = "SELECT doc_id FROM kg_documents LIMIT 3"


@pytest.fixture(scope="module")
def store(idx_f, tmp_path_factory) -> Iterator[KGStore]:
    s = KGStore.open(idx_f, kg_dir=write_kg(tmp_path_factory.mktemp("kg")), cache_dir=tmp_path_factory.mktemp("views"))
    yield s
    s.close()


def _call(tool, name: str, args: dict, call_id: str = "c1") -> ToolMessage:
    return tool.invoke({"name": name, "args": args, "id": call_id, "type": "tool_call"})


def test_tool_names_and_args(store) -> None:
    describe, query = kg_tools(store)
    assert (describe.name, query.name) == ("describe_kg", "query_kg")
    assert (describe.description, query.description) == (DESCRIBE_KG_DOC, QUERY_KG_DOC)
    assert describe.args == {}
    assert set(query.args) == {"sql", "as_of", "max_rows"}
    schema = query.args_schema.model_json_schema()
    assert set(schema["required"]) == {"sql", "as_of"}    # as_of has no default
    assert schema["properties"]["max_rows"]["default"] == 50


def test_describe_kg_returns_the_guide(store) -> None:
    assert _call(kg_tools(store)[0], "describe_kg", {}).content == store.describe()


def test_query_kg_content_and_artifact(store) -> None:
    msg = _call(kg_tools(store)[1], "query_kg", {"sql": SQL, "as_of": ON})
    want = store.query(SQL, ON)
    assert isinstance(msg, ToolMessage)
    assert msg.content == want.text and "doc_id__state" in msg.content
    drop = lambda a: {k: v for k, v in a.items() if k != "elapsed_ms"}   # noqa: E731 - timing differs per run
    assert drop(msg.artifact) == drop(want.as_dict())


def test_max_rows_is_passed_on(store) -> None:
    msg = _call(kg_tools(store)[1], "query_kg", {"sql": "SELECT doc_id FROM kg_documents", "as_of": ON, "max_rows": 1})
    assert len(msg.artifact["rows"]) == 1


def test_refusal_comes_back_as_content(store) -> None:
    msg = _call(kg_tools(store)[1], "query_kg", {"sql": "DROP TABLE kg_documents", "as_of": ON})
    assert msg.content.endswith(" [statement]")
    assert msg.artifact["refused"] == "statement" and msg.artifact["message"] in msg.content


def test_import_needs_no_duckdb() -> None:
    """A fresh process with duckdb blocked still imports the module (the query extra is optional)."""
    code = ("import sys; sys.modules['duckdb'] = None\n"
            "from vn_legal_validity.adapters.langchain import kg_tools\n"
            "print(kg_tools.__name__)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                         cwd=Path(__file__).resolve().parents[1])
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "kg_tools"


def test_deep_agent_calls_kg_tools(store, idx_f) -> None:
    pytest.importorskip("deepagents")
    from deepagents import create_deep_agent

    class Scripted(GenericFakeChatModel):
        def bind_tools(self, tools, **kwargs):  # noqa: ARG002
            return self

    def call(name, args, i):
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": i, "type": "tool_call"}])

    model = Scripted(messages=iter([call("describe_kg", {}, "c1"), call("query_kg", {"sql": SQL, "as_of": ON}, "c2"),
                                    AIMessage(content="done")]))
    agent = create_deep_agent(model=model, tools=kg_tools(store),
                              middleware=[ValidityMiddleware(idx_f, search_tools=set())])
    out = agent.invoke({"messages": [HumanMessage("q")], "as_of": ON})
    tool_msgs = {m.name: m for m in out["messages"] if isinstance(m, ToolMessage)}
    assert "__state" in tool_msgs["query_kg"].content
    assert out["messages"][-1].content == "done"
