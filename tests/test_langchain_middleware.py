"""ValidityMiddleware inside LangChain v1 create_agent (and Deep Agents) with a scripted chat model: no network.

The model is scripted; each test gives it exactly the turns the agent should take and checks none is left over, so
an extra or a missing model call fails the test.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator

import pytest

pytest.importorskip("langchain")

from langchain.agents import create_agent  # noqa: E402
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402
from langchain_core.tools import tool  # noqa: E402

from tests.fakes import FakeIndex  # noqa: E402
from vn_legal_validity.adapters.langchain import REPAIR_ID_PREFIX, ValidityMiddleware  # noqa: E402

ON = "2026-12-09"
QUESTION = "Người lao động muốn đơn phương chấm dứt hợp đồng thì phải báo trước bao lâu?"
STALE = "Theo Điều 37 Bộ luật Lao động 10/2012/QH13, người lao động phải báo trước."
CURRENT = "Theo Điều 35 Bộ luật Lao động 45/2019/QH14, người lao động phải báo trước."

# A synthetic search corpus: the customer's own ids, numbers and issuers (no real legal text).
CORPUS = [
    {"id": "kb-001", "so_ky_hieu": "10/2012/QH13", "co_quan": "Quốc hội", "title": "Bộ luật Lao động 2012",
     "snippet": "đoạn trích tổng hợp về báo trước khi chấm dứt hợp đồng"},
    {"id": "kb-002", "so_ky_hieu": "45/2019/QH14", "co_quan": "Quốc hội", "title": "Bộ luật Lao động 2019",
     "snippet": "đoạn trích tổng hợp về thời hạn báo trước"},
    {"id": "kb-003", "so_ky_hieu": "25/2024/QĐ-UBND", "co_quan": "UBND tỉnh A", "title": "Quyết định của tỉnh A",
     "snippet": "đoạn trích tổng hợp của một quyết định địa phương"},
]


@tool(response_format="content_and_artifact")
def search_law(query: str) -> tuple[str, list[dict]]:
    """Tìm văn bản pháp luật trong kho của ứng dụng (dữ liệu tổng hợp)."""
    lines = [f"{i}. {h['title']} ({h['so_ky_hieu']}): {h['snippet']}" for i, h in enumerate(CORPUS, 1)]
    return "\n".join(lines), [dict(h) for h in CORPUS]


@tool
def search_text(query: str) -> str:
    """Tìm văn bản, trả về văn bản thuần."""
    return ("Bộ luật Lao động 10/2012/QH13: đoạn trích tổng hợp. Xem thêm Bộ luật Lao động 10/2012/QH13.\n"
            "Bộ luật Lao động 45/2019/QH14: đoạn trích tổng hợp.")


@tool
def calculator(expression: str) -> str:
    """Không phải công cụ tìm kiếm."""
    return "42 (ghi chú: 10/2012/QH13)"


class ScriptedModel(GenericFakeChatModel):
    """GenericFakeChatModel that accepts bind_tools, as create_agent binds the agent's tools."""

    def bind_tools(self, tools, **kwargs):  # noqa: ARG002
        return self


def call(name: str, args: dict | None = None) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args or {"query": QUESTION}, "id": "call_1",
                                              "type": "tool_call"}])


def run(turns: list[AIMessage | str], tools: list, mw: ValidityMiddleware, *, as_of: str | None = ON,
        use_async: bool = False) -> dict:
    script: Iterator = iter(turns)
    agent = create_agent(ScriptedModel(messages=script), tools=tools, middleware=[mw])
    inputs: dict = {"messages": [HumanMessage(QUESTION)]}
    if as_of:
        inputs["as_of"] = as_of
    out = asyncio.run(agent.ainvoke(inputs)) if use_async else agent.invoke(inputs)
    assert next(script, None) is None, "the agent took fewer model turns than scripted"
    return out


def tool_text(out: dict, name: str) -> str:
    msg = next(m for m in out["messages"] if isinstance(m, ToolMessage) and m.name == name)
    return msg.content if isinstance(msg.content, str) else " ".join(b.get("text", "") for b in msg.content)


def answers(out: dict) -> list[AIMessage]:
    return [m for m in out["messages"] if isinstance(m, AIMessage) and not m.tool_calls]


def test_text_search_result_gets_one_badge_line_per_document() -> None:
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_text"}, fail_open=False)
    out = run([call("search_text"), CURRENT], [search_text], mw)
    text = tool_text(out, "search_text")
    block = text.split("Hiệu lực tại ngày 2026-12-09 của các văn bản trong kết quả:")[1]
    lines = [ln for ln in block.strip().splitlines() if ln.startswith("- ")]
    assert len(lines) == 2  # 10/2012/QH13 is cited twice in the result, listed once
    assert "Bộ luật Lao động 10/2012/QH13 [Hiệu lực tại 2026-12-09: hết hiệu lực" in lines[0]
    assert "thay thế bởi Bộ luật Lao động 45/2019/QH14" in lines[0]
    assert "Bộ luật Lao động 45/2019/QH14 [Hiệu lực tại 2026-12-09: còn hiệu lực" in lines[1]


def test_structured_hits_use_ref_of_and_the_issuer_settles_local_numbers() -> None:
    with_issuer = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, fail_open=False,
                                     ref_of=lambda h: (h["so_ky_hieu"], h["co_quan"]))
    text = tool_text(run([call("search_law"), CURRENT], [search_law], with_issuer), "search_law")
    assert "Quyết định 25/2024/QĐ-UBND (tỉnh A) [Hiệu lực tại 2026-12-09: còn hiệu lực" in text
    no_issuer = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, fail_open=False,
                                   ref_of=lambda h: h["so_ky_hieu"])
    text = tool_text(run([call("search_law"), CURRENT], [search_law], no_issuer), "search_law")
    assert "25/2024/QĐ-UBND [Hiệu lực tại 2026-12-09: số hiệu trùng nhiều văn bản, cần cơ quan ban hành]" in text


def test_demote_reorders_the_artifact_and_render_rewrites_the_content() -> None:
    def render(annotated) -> str:
        return "\n".join(f"{a.rank}. {a.hit['so_ky_hieu']} {a.badge}" for a in annotated)

    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, fail_open=False, policy="demote",
                            ref_of=lambda h: (h["so_ky_hieu"], h["co_quan"]), render=render)
    out = run([call("search_law"), CURRENT], [search_law], mw)
    msg = next(m for m in out["messages"] if isinstance(m, ToolMessage))
    assert [h["so_ky_hieu"] for h in msg.artifact] == ["45/2019/QH14", "25/2024/QĐ-UBND", "10/2012/QH13"]
    assert msg.content.splitlines()[0].startswith("1. 45/2019/QH14 [Hiệu lực tại")
    assert msg.content.splitlines()[-1].startswith("3. 10/2012/QH13 [Hiệu lực tại 2026-12-09: hết hiệu lực")


def test_other_tools_are_left_alone() -> None:
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, fail_open=False)
    out = run([call("calculator", {"expression": "6*7"}), CURRENT], [calculator], mw)
    assert tool_text(out, "calculator") == "42 (ghi chú: 10/2012/QH13)"


def test_report_mode_stores_the_report_and_keeps_the_answer() -> None:
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, fail_open=False, on_stale="report")
    out = run([call("search_law"), STALE], [search_law], mw)
    report = out["validity_report"]
    assert report["ok"] is False and report["on"] == ON and report["stale"] == ["10/2012/QH13"]
    assert report["citations"][0]["flag"] == "ended" and report["citations"][0]["article"] == "37"
    assert [a.content for a in answers(out)] == [STALE]


def test_append_note_replaces_the_answer_with_a_noted_one() -> None:
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, fail_open=False, on_stale="append_note")
    out = run([call("search_law"), STALE], [search_law], mw)
    final = answers(out)
    assert len(final) == 1 and final[0].content.startswith(STALE)
    note = final[0].content[len(STALE):]
    assert "Lưu ý về hiệu lực (kiểm tra tự động, tính tại ngày 2026-12-09)" in note
    assert "Bộ luật Lao động 10/2012/QH13 Điều 37: đã hết hiệu lực" in note and "45/2019/QH14" in note
    assert out["validity_report"]["note_appended"] is True


def test_repair_sends_exactly_one_repair_turn() -> None:
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, fail_open=False, on_stale="repair")
    out = run([call("search_law"), STALE, CURRENT], [search_law], mw)
    repairs = [m for m in out["messages"] if isinstance(m, HumanMessage) and (m.id or "").startswith(REPAIR_ID_PREFIX)]
    assert len(repairs) == 1 and "10/2012/QH13" in repairs[0].content
    assert [a.content for a in answers(out)] == [STALE, CURRENT]
    assert out["validity_report"]["ok"] is True and out["validity_report"]["after_repair"] is True


def test_repair_happens_once_then_falls_back_to_a_note() -> None:
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, fail_open=False, on_stale="repair")
    out = run([call("search_law"), STALE, STALE], [search_law], mw)  # a third stale answer would need a 4th turn
    final = answers(out)
    assert len(final) == 2 and "Lưu ý về hiệu lực" in final[-1].content
    assert out["validity_report"]["after_repair"] is True and out["validity_report"]["note_appended"] is True


def test_clean_answers_need_no_repair_and_the_date_comes_from_state() -> None:
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, fail_open=False, on_stale="repair")
    out = run([call("search_law"), CURRENT], [search_law], mw)
    assert out["validity_report"]["ok"] is True and out["validity_report"]["after_repair"] is False
    # Asked about 2020, the 2012 Code was the law in force: citing it is right, no repair.
    out = run([call("search_law"), STALE], [search_law], mw, as_of="2020-06-01")
    assert out["validity_report"]["ok"] is True and out["validity_report"]["on"] == "2020-06-01"


def test_async_agents_get_badges_and_the_repair_turn() -> None:
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_text"}, fail_open=False, on_stale="repair")
    out = run([call("search_text"), STALE, CURRENT], [search_text], mw, use_async=True)
    assert "Hiệu lực tại ngày 2026-12-09 của các văn bản trong kết quả:" in tool_text(out, "search_text")
    assert out["validity_report"]["ok"] is True and out["validity_report"]["after_repair"] is True


class BrokenIndex(FakeIndex):
    def annotate(self, *args, **kwargs):
        raise RuntimeError("index down")


def test_fail_open_keeps_the_tool_result_and_logs(caplog) -> None:
    mw = ValidityMiddleware(BrokenIndex(), search_tools={"search_text"}, on_stale="report")
    with caplog.at_level(logging.WARNING, logger="vn_legal_validity.adapters.langchain"):
        out = run([call("search_text"), CURRENT], [search_text], mw)
    assert "Hiệu lực tại ngày" not in tool_text(out, "search_text")
    assert any("index down" in r.getMessage() or r.exc_info for r in caplog.records)
    strict = ValidityMiddleware(BrokenIndex(), search_tools={"search_text"}, fail_open=False)
    with pytest.raises(RuntimeError, match="index down"):
        run([call("search_text"), CURRENT], [search_text], strict)


def test_invalid_options_are_refused() -> None:
    with pytest.raises(ValueError, match="on_stale"):
        ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, on_stale="rewrite")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="policy"):
        ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, policy="drop")  # type: ignore[arg-type]


def test_deep_agents_smoke() -> None:
    deepagents = pytest.importorskip("deepagents")
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, fail_open=False, on_stale="repair",
                            ref_of=lambda h: (h["so_ky_hieu"], h["co_quan"]))
    script = iter([call("search_law"), STALE, CURRENT])
    agent = deepagents.create_deep_agent(model=ScriptedModel(messages=script), tools=[search_law], middleware=[mw])
    out = agent.invoke({"messages": [HumanMessage(QUESTION)], "as_of": ON})
    assert next(script, None) is None
    assert "Hiệu lực tại ngày 2026-12-09 của các văn bản trong kết quả:" in tool_text(out, "search_law")
    assert out["validity_report"]["ok"] is True and out["validity_report"]["after_repair"] is True


def _local(h: dict) -> tuple[str, str]:
    return h["so_ky_hieu"], h["co_quan"]


def test_filter_without_render_still_badges_every_hit_the_model_reads() -> None:
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, policy="filter", ref_of=_local)
    out = run([call("search_law"), CURRENT], [search_law], mw)
    msg = next(m for m in out["messages"] if isinstance(m, ToolMessage) and m.name == "search_law")
    line = next(ln for ln in tool_text(out, "search_law").splitlines() if ln.startswith("- Bộ luật Lao động 10/2012"))
    assert "[Hiệu lực tại 2026-12-09: hết hiệu lực" in line and "đã bỏ khỏi kết quả" in line
    assert [h["so_ky_hieu"] for h in msg.artifact] == ["45/2019/QH14", "25/2024/QĐ-UBND"]


def test_demote_without_render_marks_the_demoted_hits() -> None:
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, policy="demote", ref_of=_local)
    text = tool_text(run([call("search_law"), CURRENT], [search_law], mw), "search_law")
    line = next(ln for ln in text.splitlines() if ln.startswith("- Bộ luật Lao động 10/2012"))
    assert "đã xếp xuống cuối kết quả" in line
    assert all("xếp xuống" not in ln for ln in text.splitlines() if ln.startswith("- Bộ luật Lao động 45/2019"))


def test_a_malformed_as_of_fails_loudly_even_when_failing_open() -> None:
    from vn_legal_validity.dates import DateError

    mw = ValidityMiddleware(FakeIndex(), search_tools={"search_law"}, on_stale="report")   # fail_open=True
    with pytest.raises(DateError):
        run([call("search_law"), CURRENT], [search_law], mw, as_of="2026-13-45")
