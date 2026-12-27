"""The demo's event streams: a scripted run (a preset's SQL through the store, no model) and a live Deep Agents run.
Both yield the events POST /api/ask streams, as plain dicts."""

from __future__ import annotations

import itertools
import logging
import re
import time
from collections.abc import Iterator
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from presets import Preset

from vn_legal_validity import ValidityIndex
from vn_legal_validity.adapters.langchain import ValidityMiddleware, kg_tools, report_to_dict
from vn_legal_validity.adapters.query import EDGE_NOTE, KGStore, QueryRefused

log = logging.getLogger("kg_query_demo")

TOOLS = ("describe_kg", "query_kg")
SYSTEM_PROMPT = """Bạn là trợ lý tra cứu văn bản pháp luật Việt Nam, chỉ dùng hai công cụ describe_kg và query_kg.
1. Gọi describe_kg trước, một lần, để đọc các bảng, cột và quy tắc.
2. Dùng query_kg với một câu SELECT; truyền as_of đúng bằng ngày của câu hỏi (YYYY-MM-DD).
3. Luôn chọn cột doc_id để mỗi dòng có trạng thái hiệu lực; không tự suy ra hiệu lực từ ngày tháng.
4. Nếu một truy vấn bị từ chối, đọc lý do và sửa lại câu SELECT.
5. Trả lời bằng tiếng Việt, ngắn gọn, bằng văn bản thuần: không dùng Markdown (không **, #, bảng), mỗi ý một dòng.
6. Nêu số hiệu từng văn bản kèm trạng thái hiệu lực của nó tại ngày hỏi."""
_STALE_NOTE = re.compile(r"Note: \d{4}-\d\d-\d\d is \d+ days after the data ")      # the wording is query.py's own
_CITATION_KEYS = ("text", "doc_id", "state", "label", "flag", "suggestion")
MAX_MODEL_CALLS = 30                # one live run's, a subagent's calls included
BUDGET_MESSAGE = f"The run stopped after {MAX_MODEL_CALLS} model calls: ask a narrower question."


class _OverBudget(Exception):
    pass


class _Budget(BaseCallbackHandler):
    """Counts a live run's chat-model calls, a subagent's too (it gets the run's callbacks), and stops the run at the
    first call past MAX_MODEL_CALLS."""

    raise_error = True                      # an error here stops the run instead of being logged and skipped

    def __init__(self) -> None:
        self.calls = itertools.count(1)     # one next() at a time: subagents may call the model from several threads

    def on_chat_model_start(self, serialized: dict[str, Any], messages: list[list[Any]], **kwargs: Any) -> None:
        if next(self.calls) > MAX_MODEL_CALLS:
            raise _OverBudget


def model_name(model: Any) -> str | None:
    name = getattr(model, "model_name", None) or getattr(model, "model", None)
    return name if isinstance(name, str) else None


def classify_notes(table: dict[str, Any]) -> dict[str, Any]:
    """The table with each note as {kind, text}, so the page renders by kind and never reads the prose."""
    notes = [{"kind": "coverage" if n == EDGE_NOTE else "stale" if _STALE_NOTE.match(n) else "info",
              "text": n.removeprefix("Note: ")} for n in table["notes"]]
    return {**table, "notes": notes}


def _answer(index: ValidityIndex, text: str, as_of: str, report: dict[str, Any] | None = None) -> dict[str, Any]:
    report = report or report_to_dict(index.check_answer(text, as_of))
    return {"type": "answer", "text": text,
            "citations": [{k: c.get(k) for k in _CITATION_KEYS} for c in report["citations"]]}


def _ms(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def _refused(tool: str, rule: str, message: str) -> dict[str, Any]:
    return {"type": "result", "tool": tool, "text": f"{message} [{rule}]", "table": None,
            "refused": {"rule": rule, "message": message}}


def scripted_run(store: KGStore, preset: Preset) -> Iterator[dict[str, Any]]:
    """The preset's SQL through query_kg, then its answer template filled from the rows. No model."""
    started = time.monotonic()
    yield {"type": "step", "tool": "query_kg", "args": {"sql": preset.query_sql, "as_of": preset.as_of}}
    try:
        res = store.query(preset.query_sql, preset.as_of)
    except QueryRefused as e:
        yield _refused("query_kg", e.rule, str(e))
        facts: dict[str, Any] = {"n": 0, "first": "không có", "rule": e.rule}
    else:
        yield {"type": "result", "tool": "query_kg", "text": res.text, "table": classify_notes(res.as_dict()),
               "refused": None}
        plain = [i for i, c in enumerate(res.columns) if not c.lower().endswith(("doc_id", "__state"))]
        first = res.rows[0][plain[0]] if res.rows and plain else None
        facts = {"n": res.total if res.total is not None else res.shown,
                 "first": "không có" if first is None else first, "rule": ""}
    yield _answer(store.index, preset.answer.format(**facts), preset.as_of)
    yield {"type": "done", "ms": _ms(started), "mode": "scripted", "model": None}


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(b if isinstance(b, str) else str(b.get("text", "")) for b in content
                         if isinstance(b, str) or (isinstance(b, dict) and b.get("type") == "text"))
    return str(content or "")


def _message_events(m: Any) -> Iterator[dict[str, Any]]:
    if isinstance(m, AIMessage):
        for call in m.tool_calls:
            if call["name"] in TOOLS:
                yield {"type": "step", "tool": call["name"], "args": call["args"]}
    elif isinstance(m, ToolMessage) and m.name in TOOLS:
        art = m.artifact if isinstance(m.artifact, dict) else {}
        if "refused" in art:
            yield _refused(m.name, art["refused"], art["message"])
        else:
            yield {"type": "result", "tool": m.name, "text": _text(m.content), "refused": None,
                   "table": classify_notes(art) if "columns" in art else None}


def live_run(store: KGStore, index: ValidityIndex, question: str, as_of: str, model: Any) -> Iterator[dict[str, Any]]:
    """A Deep Agents run over describe_kg and query_kg, streamed as it goes; the citation check is the middleware's."""
    from deepagents import create_deep_agent

    started = time.monotonic()
    reports: list[dict[str, Any]] = []
    agent = create_deep_agent(model=model, tools=kg_tools(store), system_prompt=SYSTEM_PROMPT,
                              middleware=[ValidityMiddleware(index, search_tools=set(), on_stale="report",
                                                             on_report=reports.append)])
    state: dict[str, Any] = {}
    seen = 0
    try:
        for state in agent.stream({"messages": [HumanMessage(f"{question}\n\n(Ngày hỏi: {as_of})")], "as_of": as_of},
                                  stream_mode="values", config={"recursion_limit": 40, "callbacks": [_Budget()]}):
            messages = state["messages"]
            for m in messages[seen:]:
                yield from _message_events(m)
            seen = len(messages)
    except _OverBudget:
        yield {"type": "error", "message": BUDGET_MESSAGE}
        return
    final = state["messages"][-1] if state.get("messages") else None
    if not isinstance(final, AIMessage) or final.tool_calls or not _text(final.content).strip():
        yield {"type": "error", "message": "The model ended without a written answer."}
        return
    yield _answer(index, _text(final.content), as_of, reports[-1] if reports else None)
    yield {"type": "done", "ms": _ms(started), "mode": "live", "model": model_name(model)}
