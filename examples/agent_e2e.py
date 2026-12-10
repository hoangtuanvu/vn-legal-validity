#!/usr/bin/env python3
"""A local, offline run shaped like a production legal assistant: an agent, a search tool over a tiny synthetic corpus, and ValidityMiddleware.

    uv run python examples/agent_e2e.py                  # FakeIndex (tests/fakes.py): no data needed
    uv run python examples/agent_e2e.py --pack <pack>    # the real ValidityIndex, once the core is built
    uv run python examples/agent_e2e.py --deep           # Deep Agents instead of create_agent (if installed)

The model is scripted (no LLM, no network): it searches, answers citing the 2012 Labour Code (ended 2021-01-01),
gets one repair turn from the middleware, and answers again citing the 2019 Code. The run prints (1) the validity
lines appended to the search result the model reads, (2) the first answer and the stale citation the check caught,
(3) the repair turn, (4) the final answer and the report stored in state["validity_report"].
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool

from vn_legal_validity.adapters.langchain import REPAIR_ID_PREFIX, ValidityMiddleware

ROOT = Path(__file__).resolve().parents[1]
QUESTION = "Người lao động muốn đơn phương chấm dứt hợp đồng thì phải báo trước bao lâu?"
STALE = "Theo Điều 37 Bộ luật Lao động 10/2012/QH13, người lao động phải báo trước cho người sử dụng lao động."
CURRENT = "Theo Điều 35 Bộ luật Lao động 45/2019/QH14, người lao động phải báo trước cho người sử dụng lao động."

# The application's own corpus: its ids, numbers and issuers. The snippets are synthetic, not legal text.
CORPUS = [
    {"id": "kb-001", "so_ky_hieu": "10/2012/QH13", "co_quan": "Quốc hội", "title": "Bộ luật Lao động 2012",
     "snippet": "(đoạn trích tổng hợp) quy định về báo trước khi đơn phương chấm dứt hợp đồng"},
    {"id": "kb-002", "so_ky_hieu": "45/2019/QH14", "co_quan": "Quốc hội", "title": "Bộ luật Lao động 2019",
     "snippet": "(đoạn trích tổng hợp) quy định về thời hạn báo trước"},
    {"id": "kb-003", "so_ky_hieu": "25/2024/QĐ-UBND", "co_quan": "UBND tỉnh A", "title": "Quyết định của tỉnh A",
     "snippet": "(đoạn trích tổng hợp) một quyết định địa phương cùng chủ đề"},
]


@tool(response_format="content_and_artifact")
def search_law(query: str) -> tuple[str, list[dict]]:
    """Tìm văn bản pháp luật trong kho của ứng dụng."""
    lines = [f"{i}. {h['title']} ({h['so_ky_hieu']}): {h['snippet']}" for i, h in enumerate(CORPUS, 1)]
    return "\n".join(lines), [dict(h) for h in CORPUS]


class ScriptedModel(GenericFakeChatModel):
    """A scripted chat model that accepts bind_tools (no LLM, no network)."""

    def bind_tools(self, tools, **kwargs):  # noqa: ARG002
        return self


def script() -> list[AIMessage]:
    return [AIMessage(content="", tool_calls=[{"name": "search_law", "args": {"query": QUESTION}, "id": "call_1",
                                               "type": "tool_call"}]),
            AIMessage(content=STALE), AIMessage(content=CURRENT)]


def load_index(pack: str | None):
    if pack:
        from vn_legal_validity import ValidityIndex

        return ValidityIndex.load(pack)
    sys.path.insert(0, str(ROOT))
    from tests.fakes import FakeIndex

    return FakeIndex()


def build_agent(index, *, deep: bool):
    validity = ValidityMiddleware(index, search_tools={"search_law"}, on_stale="repair", fail_open=False,
                                  ref_of=lambda hit: (hit["so_ky_hieu"], hit["co_quan"]))
    model = ScriptedModel(messages=iter(script()))
    if deep:
        from deepagents import create_deep_agent

        return create_deep_agent(model=model, tools=[search_law], middleware=[validity])
    return create_agent(model, tools=[search_law], middleware=[validity])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pack", help="a real pack (default: the synthetic FakeIndex)")
    ap.add_argument("--deep", action="store_true", help="use Deep Agents (create_deep_agent)")
    ap.add_argument("--on", default="2026-12-09", help="the question's date (default: 2026-12-09)")
    ap.add_argument("--check", action="store_true", help="exit 1 unless the run shows badge, catch and repair")
    args = ap.parse_args(argv)

    agent = build_agent(load_index(args.pack), deep=args.deep)
    out = agent.invoke({"messages": [HumanMessage(QUESTION)], "as_of": args.on})
    msgs = out["messages"]
    tool_msg = next(m for m in msgs if isinstance(m, ToolMessage))
    answers = [m for m in msgs if isinstance(m, AIMessage) and not m.tool_calls]
    repairs = [m for m in msgs if isinstance(m, HumanMessage) and (m.id or "").startswith(REPAIR_ID_PREFIX)]
    report = out.get("validity_report") or {}

    print("== Search result the model reads ==", tool_msg.content, "", sep="\n")
    print("== First answer ==", answers[0].content, "", sep="\n")
    for m in repairs:
        print("== Repair turn sent by the middleware ==", m.content, "", sep="\n")
    print("== Final answer ==", answers[-1].content, "", sep="\n")
    print("== Validity report ==", json.dumps({k: report.get(k) for k in ("on", "ok", "after_repair", "pack",
                                                                          "data_as_of", "stale")},
                                              ensure_ascii=False, indent=1), sep="\n")
    if args.check:
        shown = "Hiệu lực tại ngày" in str(tool_msg.content) and "hết hiệu lực" in str(tool_msg.content)
        if not (shown and len(repairs) == 1 and len(answers) == 2 and report.get("ok") and report.get("after_repair")):
            print("check failed: expected a badge, one repair turn and a clean final report", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
