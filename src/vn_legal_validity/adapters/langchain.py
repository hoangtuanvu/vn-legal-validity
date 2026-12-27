"""Middleware for LangChain v1 agents and Deep Agents: validity badges on search results, a citation check on the
answer (docs/design.md §6).

    from vn_legal_validity import ValidityIndex
    from vn_legal_validity.adapters.langchain import ValidityMiddleware

    index = ValidityIndex.load("vileon-2.0.0+vbpl-8977887")
    validity = ValidityMiddleware(index, search_tools={"search_law"}, on_stale="repair",
                                  ref_of=lambda hit: (hit["so_ky_hieu"], hit.get("co_quan")))
    agent = create_deep_agent(model=..., tools=[search_law], middleware=[validity])   # or create_agent(...)
    agent.invoke({"messages": [...], "as_of": "2026-12-09"})   # as_of: the question's date (default today)

- ``wrap_tool_call`` / ``awrap_tool_call``: after a search tool runs, one validity line per document it returned is
  appended to the tool result the model reads ("<label> [Hiệu lực tại <date>: ...]"). Hits come from a structured
  artifact (``response_format="content_and_artifact"``) through ``ref_of``, or else from the references written in
  the text. ``policy`` "demote"/"filter" reorders or filters the artifact; give ``render`` (annotated hits -> text)
  to rewrite the content too, with each badge next to its hit (the recommended layout). Without ``render``
  the content still shows every hit, so every hit is badged and the dropped or demoted ones are marked as such.
- The question's date: ``as_of`` in the input or the runtime context, or ``date_of``; default Vietnam's today. A
  date that cannot be read raises ``DateError``: ``fail_open`` never turns the guard off silently.
- ``after_agent``: checks the citations of the final answer (``index.check_answer``) and stores a JSON report in
  ``state["validity_report"]``. The report's ``resolution`` counts how this invocation's search hits resolved
  (resolved / ambiguous / not_found / no_reference, plus ``hits``); ``on_report(report)`` receives each report for
  in-process monitoring (a failing callback is logged, never raised). ``on_stale``: "report" changes nothing else; "append_note" appends a Vietnamese note
  to the answer; "repair" sends one repair turn (``index.repair_prompt`` as a user message, then back to the model)
  and, if the revised answer is still stale, appends the note. One repair per invocation, never more. Stale includes
  a repealed article (``article_repealed``, v0.4). Cautions (``article_amended``, ``article_unverified``) never ask
  for a repair; "append_note" and "repair" mention them in the note.

Needs the ``langchain`` extra. The core never imports this module.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Collection, Iterable, Sequence
from typing import TYPE_CHECKING, Annotated, Any, Literal, NotRequired

try:
    from langchain.agents.middleware.types import AgentMiddleware, AgentState, PrivateStateAttr, hook_config
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from langchain_core.tools import BaseTool, StructuredTool
except ImportError as e:  # pragma: no cover - exercised only without the extra
    raise ImportError("vn_legal_validity.adapters.langchain needs the langchain extra: "
                      "pip install 'vn-legal-validity[langchain]'") from e

from vn_legal_validity import dates as _dates
from vn_legal_validity import resolutions as _resolutions
from vn_legal_validity.adapters._common import NOT_YET_VI
from vn_legal_validity.citations import unit_name
from vn_legal_validity.types import AnnotatedHit, CitationReport, Policy, ValidityIndexProtocol

if TYPE_CHECKING:   # query.py imports duckdb: only the query extra needs it
    from vn_legal_validity.adapters.query import KGStore

log = logging.getLogger(__name__)

OnStale = Literal["report", "append_note", "repair"]
RefOf = Callable[[Any], "str | tuple[str, str | None]"]
DateOf = Callable[[Any, Any], "str | None"]
Render = Callable[[Sequence[AnnotatedHit]], str]

REPAIR_ID_PREFIX = "vn-legal-validity-repair-"
KWARG = "vn_legal_validity"   # what the middleware records on a tool message it annotated (additional_kwargs)
BLOCK_HEAD = "Hiệu lực tại ngày {on} của các văn bản trong kết quả:"
NOTE_HEAD = "Lưu ý về hiệu lực (kiểm tra tự động, tính tại ngày {on}):"
NOTE_TAIL = "Đề nghị đối chiếu văn bản đang có hiệu lực trước khi áp dụng."
STALE_STATES = frozenset({"ended", "not_issued", "suspended"})
FLAG_VI = {"ended": "đã hết hiệu lực", "not_issued": "chưa được ban hành vào ngày này",
           "suspended": "đang bị ngưng hiệu lực", "phantom_article": "văn bản không có điều này",
           "article_repealed": "điều, khoản này đã bị bãi bỏ",
           "article_amended": "cần lưu ý: điều, khoản này đã được sửa đổi, bổ sung",
           "article_unverified": "cần lưu ý: văn bản đã được sửa đổi một phần, chưa xác định được điều, khoản này có "
                                 "bị thay đổi không"}
_ON_STALE = ("report", "append_note", "repair")
_POLICIES = ("annotate_only", "demote", "filter")


class ValidityState(AgentState):
    """State keys the middleware adds. ``as_of`` is input; ``validity_report`` is output."""

    as_of: NotRequired[str]
    validity_report: NotRequired[dict[str, Any] | None]
    validity_repairs: NotRequired[Annotated[int, PrivateStateAttr]]


def _today() -> str:
    """Vietnam's date (vn_legal_validity.dates.today)."""
    return _dates.today()


def _text(content: Any) -> str:
    """The text of a message's content (a string, or a list of content blocks)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b if isinstance(b, str) else str(b.get("text", "")) for b in content
                         if isinstance(b, str) or (isinstance(b, dict) and b.get("type") == "text"))
    return ""


def _append(content: Any, text: str) -> Any:
    if isinstance(content, list):
        return [*content, {"type": "text", "text": text}]
    return f"{content or ''}{text}"


def report_to_dict(report: CitationReport, *, after_repair: bool = False) -> dict[str, Any]:
    """A JSON-safe view of a CitationReport (state may be checkpointed)."""
    validities = [c.validity for c in report.citations if c.validity is not None]
    return {
        "on": report.on,
        "ok": report.ok,
        "after_repair": after_repair,
        "pack": validities[0].pack if validities else None,
        "data_as_of": max((v.data_as_of for v in validities), default=None),
        "stale_data": any(v.stale_data for v in validities),
        "stale": [c.text for c in report.stale],
        "cautions": [c.text for c in report.cautions],
        "citations": [{"text": c.text, "start": c.start, "end": c.end, "article": c.article,
                       "clause": c.clause, "point": c.point,
                       "article_state": c.article_validity.state if c.article_validity else None,
                       "doc_id": c.resolution.doc_id, "method": c.resolution.method,
                       "candidates": list(c.resolution.candidates),
                       "label": c.validity.label if c.validity else None,
                       "state": c.validity.state if c.validity else None,
                       "flag": c.flag, "suggestion": c.suggestion} for c in report.citations],
    }


def stale_note(report: CitationReport, *, units: bool = True) -> str | None:
    """The Vietnamese note for an answer whose citations are stale, point to an article that does not exist or was
    repealed, or carry a caution (an article amended, or not verifiable article by article). ``units``: name the
    clause and point of a cited provision, and a provision with an article verdict (the fused profiles) first ("-
    khoản 2 Điều 6 Nghị định …: …"); False gives v0.3's lines word for word, their punctuation too (the middleware
    passes False for an index in profile vileon: D4)."""
    bad = [c for c in report.citations if c.flag in FLAG_VI]
    if not bad:
        return None
    lines = ["", "", "---", NOTE_HEAD.format(on=report.on)]
    for c in bad:
        name = c.validity.label if c.validity else c.text
        if not units:
            art = f" Điều {c.article}" if c.article else ""
            lines.append(f"- {name}{art}: {FLAG_VI[c.flag]}." + (f" {c.suggestion}." if c.suggestion else ""))
            continue
        av = getattr(c, "article_validity", None)
        unit = unit_name(c.article, c.clause, c.point) if c.article else ""
        head = (f"{unit} {name}" if av is not None else f"{name} {unit}") if unit else name
        label = NOT_YET_VI if c.flag == "phantom_article" and av is not None and av.state == "not_yet" \
            else FLAG_VI[c.flag]
        lines.append(f"- {head}: {label}." + (f" {c.suggestion.rstrip('.')}." if c.suggestion else ""))
    lines.append(NOTE_TAIL)
    return "\n".join(lines)


class ValidityMiddleware(AgentMiddleware):
    """See the module docstring. ``index`` is any ValidityIndexProtocol (``vn_legal_validity.ValidityIndex``)."""

    state_schema = ValidityState

    def __init__(self, index: ValidityIndexProtocol, *, search_tools: Collection[str], ref_of: RefOf | None = None,
                 date_of: DateOf | None = None, policy: Policy = "annotate_only", check_answers: bool = True,
                 on_stale: OnStale = "report", render: Render | None = None, fail_open: bool = True,
                 on_report: Callable[[dict[str, Any]], None] | None = None) -> None:
        super().__init__()
        if on_stale not in _ON_STALE:
            raise ValueError(f"on_stale must be one of {_ON_STALE}, not {on_stale!r}")
        if policy not in _POLICIES:
            raise ValueError(f"policy must be one of {_POLICIES}, not {policy!r}")
        self.index = index
        self.search_tools = frozenset(search_tools)
        self.ref_of = ref_of
        self.date_of = date_of
        self.policy: Policy = policy
        self.check_answers = check_answers
        self.on_stale: OnStale = on_stale
        self.render = render
        self.fail_open = fail_open
        self.on_report = on_report
        self.tools = []

    # ------------------------------------------------------------------ the question's date
    def _on(self, state: Any, runtime: Any) -> str:
        if self.date_of is not None:
            on = self.date_of(state, runtime)
        else:
            on = state.get("as_of") if isinstance(state, dict) else None
            ctx = getattr(runtime, "context", None)
            if not on and isinstance(ctx, dict):
                on = ctx.get("as_of")
            elif not on and ctx is not None:
                on = getattr(ctx, "as_of", None)
        # a date the core cannot read raises DateError here, outside any fail-open handler: a malformed as_of must
        # never switch the guard off silently
        return _dates.as_date(on) if on else _today()

    # ------------------------------------------------------------------ search results
    def _ref_text(self, hit: Any) -> str:
        if self.ref_of is not None:
            ref = self.ref_of(hit)
            return str(ref[0] if isinstance(ref, tuple) else ref)
        if isinstance(hit, dict):
            for key in ("vv_doc_id", "ref", "reference", "number", "so_ky_hieu"):
                if hit.get(key):
                    return str(hit[key])
        return str(hit)

    def _block(self, annotated: Sequence[AnnotatedHit], refs: Sequence[str], on: str,
               policy: Policy = "annotate_only") -> str:
        lines, seen = [], set()
        for a, ref in zip(annotated, refs, strict=True):
            key = a.validity.doc_id if a.validity else (a.resolution.method, ref)
            if key in seen:
                continue
            seen.add(key)
            mark = ""
            if policy != "annotate_only" and a.validity is not None and a.validity.state in STALE_STATES:
                mark = (" (đã bỏ khỏi kết quả: không áp dụng tại ngày này)" if policy == "filter"
                        else " (đã xếp xuống cuối kết quả: không áp dụng tại ngày này)")
            lines.append(f"- {a.validity.label if a.validity else ref} {a.badge}{mark}")
        return "\n\n" + "\n".join([BLOCK_HEAD.format(on=on), *lines]) if lines else ""

    def _annotate_result(self, request: Any, result: Any) -> Any:
        if not isinstance(result, ToolMessage) or (request.tool_call or {}).get("name") not in self.search_tools:
            return result
        on = self._on(request.state, request.runtime)
        try:
            return self._annotated(request, result, on)
        except Exception:
            if not self.fail_open:
                raise
            log.warning("vn-legal-validity: could not annotate the result of %s; left as is",
                        request.tool_call.get("name"), exc_info=True)
            return result

    def _annotated(self, request: Any, result: ToolMessage, on: str) -> ToolMessage:
        artifact = result.artifact
        if isinstance(artifact, list | tuple) and artifact:
            annotated = self.index.annotate(list(artifact), on, ref_of=self.ref_of, policy=self.policy)
            # every hit the tool returned, also the ones the policy drops (they resolved: that is why they drop)
            every = annotated if self.policy == "annotate_only" else \
                self.index.annotate(list(artifact), on, ref_of=self.ref_of)
            update: dict[str, Any] = {"artifact": [a.hit for a in annotated],
                                      "additional_kwargs": self._recorded(result, every)}
            if self.render is not None:
                update["content"] = self.render(annotated)
            else:
                # the content still shows every hit (only render can rewrite it): badge them all, and say which ones
                # the policy dropped from or moved down in the artifact
                refs = [self._ref_text(a.hit) for a in every]
                update["content"] = _append(result.content, self._block(every, refs, on, self.policy))
            return result.model_copy(update=update)
        text = _text(result.content)
        hits: list[dict[str, str]] = []
        seen: set[str] = set()
        for c in self.index.check_answer(text, on).citations:
            key = c.resolution.doc_id or c.text
            if key not in seen:
                seen.add(key)
                hits.append({"vv_doc_id": c.resolution.doc_id} if c.resolution.doc_id else {"ref": c.text})
        if not hits:
            return result
        annotated = self.index.annotate(hits, on)
        refs = [h.get("vv_doc_id") or h["ref"] for h in hits]
        return result.model_copy(update={"content": _append(result.content, self._block(annotated, refs, on)),
                                         "additional_kwargs": self._recorded(result, annotated)})

    @staticmethod
    def _recorded(result: ToolMessage, annotated: Sequence[AnnotatedHit]) -> dict[str, Any]:
        """The tool message's additional_kwargs plus the resolution counts of its hits (the report sums them)."""
        counts = _resolutions.count(a.resolution for a in annotated)
        return {**(result.additional_kwargs or {}), KWARG: {"resolution": counts}}

    def wrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        return self._annotate_result(request, handler(request))

    async def awrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        return self._annotate_result(request, await handler(request))

    # ------------------------------------------------------------------ the answer
    def before_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return {"validity_repairs": 0, "validity_report": None}

    async def abefore_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return self.before_agent(state, runtime)

    def _final_answer(self, state: Any) -> AIMessage | None:
        messages: Iterable[Any] = state.get("messages") or []
        messages = list(messages)
        if not messages or not isinstance(messages[-1], AIMessage) or messages[-1].tool_calls:
            return None  # ended on a tool (return_direct) or a structured response: nothing to check
        return messages[-1]

    def _check(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        if not self.check_answers:
            return None
        final = self._final_answer(state)
        if final is None:
            return None
        repairs = int(state.get("validity_repairs") or 0)
        on = self._on(state, runtime)    # raises on a malformed date, even when failing open
        try:
            report = self.index.check_answer(_text(final.content), on)
        except Exception:
            if not self.fail_open:
                raise
            log.warning("vn-legal-validity: could not check the answer's citations", exc_info=True)
            return None
        summary = report_to_dict(report, after_repair=repairs > 0)
        summary["resolution"] = self._resolution_counts(state)
        update: dict[str, Any] = {"validity_report": summary}
        if self.on_stale == "report":
            return self._emit(summary, update)
        if not report.ok and self.on_stale == "repair" and repairs == 0:   # stale (article_repealed too), not cautions
            prompt = self.index.repair_prompt(report)
            if prompt:
                summary["repair_requested"] = True
                return self._emit(summary, {**update, "validity_repairs": 1, "jump_to": "model",
                                            "messages": [HumanMessage(content=prompt,
                                                                      id=f"{REPAIR_ID_PREFIX}{uuid.uuid4().hex}")]})
        note = stale_note(report, units=getattr(self.index, "fused", True))
        if note is None:
            return self._emit(summary, update)
        summary["note_appended"] = True
        noted = (final.model_copy(update={"content": _append(final.content, note)}) if final.id
                 else AIMessage(content=note.lstrip()))
        return self._emit(summary, {**update, "messages": [noted]})

    @staticmethod
    def _run_messages(state: Any) -> list[Any]:
        """The messages of this invocation: after the last human message that is not the middleware's repair turn."""
        messages = list(state.get("messages") or [])
        for i in range(len(messages) - 1, -1, -1):
            m = messages[i]
            if isinstance(m, HumanMessage) and not (m.id or "").startswith(REPAIR_ID_PREFIX):
                return messages[i + 1:]
        return messages

    def _resolution_counts(self, state: Any) -> dict[str, int]:
        """How the search hits this invocation annotated resolved (resolutions.py), with their total."""
        total = dict.fromkeys(_resolutions.OUTCOMES, 0)
        for m in self._run_messages(state):
            if isinstance(m, ToolMessage):
                got = ((m.additional_kwargs or {}).get(KWARG) or {}).get("resolution") or {}
                for k in total:
                    total[k] += int(got.get(k, 0))
        return {**total, "hits": sum(total.values())}

    def _emit(self, summary: dict[str, Any], update: dict[str, Any]) -> dict[str, Any]:
        """Hand the report to ``on_report`` (monitoring); a failing callback is logged and never stops the agent."""
        if self.on_report is not None:
            try:
                self.on_report(summary)
            except Exception:
                log.warning("vn-legal-validity: on_report failed; the agent goes on", exc_info=True)
        return update

    @hook_config(can_jump_to=["model"])
    def after_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return self._check(state, runtime)

    @hook_config(can_jump_to=["model"])
    async def aafter_agent(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return self._check(state, runtime)


def kg_tools(store: KGStore) -> list[BaseTool]:
    """`describe_kg` and `query_kg` over one KGStore (the same two tools the MCP server serves; needs the query
    extra to build the store, not to import this module). A refused query comes back as text for the model."""
    from vn_legal_validity.adapters.query import DESCRIBE_KG_DOC, QUERY_KG_DOC, QueryRefused

    def describe_kg() -> str:
        return store.describe()

    def query_kg(sql: str, as_of: str, max_rows: int = 50) -> tuple[str, dict[str, Any]]:
        try:
            result = store.query(sql, as_of, max_rows=max_rows)
        except QueryRefused as e:
            return f"{e} [{e.rule}]", {"refused": e.rule, "message": str(e)}
        return result.text, result.as_dict()

    return [StructuredTool.from_function(describe_kg, name="describe_kg", description=DESCRIBE_KG_DOC),
            StructuredTool.from_function(query_kg, name="query_kg", description=QUERY_KG_DOC,
                                         response_format="content_and_artifact")]


__all__ = ["KWARG", "REPAIR_ID_PREFIX", "ValidityMiddleware", "ValidityState", "kg_tools", "report_to_dict",
           "stale_note"]
