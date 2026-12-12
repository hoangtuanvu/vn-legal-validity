"""Helpers shared by the adapters: dates as agents and users write them, how a hit names its document, and the
Vietnamese texts an agent reads. Pure Python; any ValidityIndexProtocol works."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

from vn_legal_validity import dates as _dates
from vn_legal_validity.citations import split_provision, unit_name
from vn_legal_validity.types import (
    AnnotatedHit,
    ArticleChange,
    ArticleValidity,
    CitationCheck,
    CitationReport,
    Event,
    Resolution,
    Validity,
    ValidityIndexProtocol,
)

REF_KEYS = ("ref", "reference", "number", "so_ky_hieu")

# Input limits shared by the REST service and the MCP server.
MAX_REFERENCE_CHARS = 300      # a reference or an issuer
MAX_ANSWER_CHARS = 200_000     # an answer to check
MAX_HITS = 1_000               # search results to annotate in one call
ISSUER_KEYS = ("issuer", "co_quan_ban_hanh")

FLAG_VI = {"ok": "còn hiệu lực", "ended": "đã hết hiệu lực", "not_issued": "chưa được ban hành tại ngày này",
           "forthcoming": "đã ban hành nhưng chưa có hiệu lực", "suspended": "đang ngưng hiệu lực",
           "conflict": "dữ liệu các nguồn mâu thuẫn, cần kiểm tra", "unknown": "chưa rõ hiệu lực",
           "ambiguous": "số hiệu trùng nhiều văn bản", "not_found": "không tìm thấy văn bản",
           "phantom_article": "văn bản không có điều này",
           "superseded_mention": "văn bản cũ được nhắc kèm văn bản thay thế hoặc ghi rõ đã hết hiệu lực (không tính là "
                                 "dẫn chiếu sai)",
           "article_repealed": "điều, khoản này đã bị bãi bỏ",
           "article_amended": "điều, khoản này đã được sửa đổi, bổ sung (cần lưu ý)",
           "article_unverified": "văn bản đã được sửa đổi một phần, chưa xác định được điều, khoản này có bị thay đổi "
                                 "không (cần lưu ý)"}
# The fused profiles' labels where a citation's article verdict says more than the flag (profile vileon keeps v0.3's
# words): a unit an amendment adds only after the date, and an answer that itself says the cited unit was repealed
# while its document is in force (DOC-10: not an old document)
NOT_YET_VI = "điều, khoản này chưa có tại ngày này"
ARTICLE_MENTION_VI = "câu trả lời đã nêu rõ điều, khoản này đã bị bãi bỏ (không tính là dẫn chiếu sai)"
KIND_VI = {"replaced": "thay thế", "repealed": "bãi bỏ", "amended": "sửa đổi, bổ sung",
           "partially_repealed": "bãi bỏ một phần", "partially_expired": "hết hiệu lực một phần"}
OP_VI = {"repealed": "bãi bỏ", "amended": "sửa đổi, bổ sung", "added": "bổ sung", "wording": "sửa đổi từ ngữ"}
MAX_UNITS_LISTED = 20          # units listed per operation in an amendment history line


def today() -> str:
    """Vietnam's date (vn_legal_validity.dates.today)."""
    return _dates.today()


def norm_date(value: object) -> str | None:
    """The core's date reader (YYYY-MM-DD, D/M/YYYY or DD-MM-YYYY; a datetime keeps its date) -> ISO; None or blank
    -> None (the caller's default); anything else -> ValueError with a Vietnamese message."""
    if value is None or not str(value).strip():
        return None
    try:
        return _dates.as_date(value if isinstance(value, dt.date) else str(value).strip())
    except _dates.DateError:
        raise ValueError(f"ngày không hợp lệ: {str(value).strip()!r} (dùng YYYY-MM-DD, D/M/YYYY hoặc DD-MM-YYYY)") \
            from None


def hit_ref(hit: Any) -> str | tuple[str, str]:
    """What a hit refers to: a pack ``doc_id``, a reference string, or ``(reference, issuer)``.

    Strings are references. Mappings and objects: ``vv_doc_id`` (a pack id) wins; else the first of ref, reference,
    number, so_ky_hieu, with issuer or co_quan_ban_hanh when present; else the title. A customer's own ``doc_id`` or
    ``id`` is passed through, never resolved: ViLeOn's ids are numeric strings, and so are many chunk ids.
    """
    if isinstance(hit, str):
        return hit

    def get(key: str) -> Any:
        return hit.get(key) if isinstance(hit, Mapping) else getattr(hit, key, None)

    if get("vv_doc_id"):
        return str(get("vv_doc_id"))
    ref = next((str(get(k)) for k in REF_KEYS if get(k)), None)
    if ref is None:
        return str(get("title") or "")
    issuer = next((str(get(k)) for k in ISSUER_KEYS if get(k)), None)
    return (ref, issuer) if issuer else ref


def resolve_provision(index: ValidityIndexProtocol, reference: str, on: str, issuer: str | None = None
                      ) -> tuple[Resolution, str | None, str | None, str | None]:
    """A reference that may name a provision first ("Điều 6 Nghị định 100/2019/NĐ-CP"): the document part resolved,
    and the article, clause and point (None when it names none). Profile ``vileon`` resolves the reference whole, as
    v0.3 did (the reference evaluation's reading: RC-3), and names no provision."""
    if getattr(index, "fused", True) is False:
        return index.resolve(reference, on=on, issuer=issuer), None, None, None
    document, article, clause, point = split_provision(reference)
    return index.resolve(document, on=on, issuer=issuer), article, clause, point


def article_of(index: ValidityIndexProtocol, doc_id: str, article: str | None, clause: str | None,
               point: str | None, on: str) -> ArticleValidity | None:
    """The provision's state, when one is named and the index has the article level (v0.4: an ArticleIndexProtocol in
    a fused profile; profile ``vileon`` keeps the reference evaluation's document-level answers, so it gives none)."""
    state = getattr(index, "article_state", None)
    if not article or state is None or getattr(index, "fused", True) is False:
        return None
    return state(doc_id, article, clause=clause, point=point, on=on)


def describe_article(av: ArticleValidity) -> str:
    """One or two lines for the agent: the provision's state on the date, and what to do about it."""
    line = av.text if av.text.endswith(".") else f"{av.text}."
    advice = {"repealed": "Không dẫn chiếu quy định đã bị bãi bỏ; tìm quy định thay thế nếu có.",
              "amended": "Hãy dẫn chiếu nội dung đã được sửa đổi, bổ sung.",
              "unverified": "Hãy kiểm tra điều, khoản này trên văn bản sửa đổi hoặc văn bản hợp nhất trước khi dẫn chiếu.",
              "not_yet": "Quy định này chưa có hiệu lực tại ngày cần xét.",
              "absent": "Văn bản không có điều này: kiểm tra lại số điều."}.get(av.state)
    return f"Chi tiết theo điều, khoản: {line}" + (f"\n{advice}" if advice else "")


def describe_unit_changes(changes: Sequence[ArticleChange]) -> str:
    """'bãi bỏ: Điều 5, Điều 6; sửa đổi, bổ sung: khoản 2 Điều 7': numbers and operations only."""
    by_op: dict[str, list[str]] = {}
    for ch in changes:
        by_op.setdefault(ch.op, []).append(unit_name(ch.article_no, ch.clause, ch.point))
    parts = []
    for op in sorted(by_op, key=lambda o: (list(OP_VI).index(o) if o in OP_VI else len(OP_VI), o)):
        units = list(dict.fromkeys(by_op[op]))
        more = len(units) - MAX_UNITS_LISTED
        parts.append(f"{OP_VI.get(op, op)}: {', '.join(units[:MAX_UNITS_LISTED])}"
                     + (f" và {more} điều, khoản, điểm khác" if more > 0 else ""))
    return "; ".join(parts)


def label_of(index: ValidityIndexProtocol, doc_id: str, on: str) -> str:
    try:
        return index.state(doc_id, on).label
    except LookupError:
        return doc_id


def describe_validity(v: Validity) -> str:
    lines = [f"{v.label} [{v.doc_id}]: {v.text}"]
    if v.partial:
        lines.append("Lưu ý: văn bản đã được sửa đổi hoặc hết hiệu lực một phần; hãy kiểm tra điều được trích.")
    if v.state == "conflict":
        lines.append("Các nguồn dữ liệu mâu thuẫn: "
                     + "; ".join(f"{s.source} {s.field}={s.value} (dữ liệu ngày {s.as_of})" for s in v.sources))
    if v.stale_data:
        lines.append(f"Lưu ý: dữ liệu hiệu lực cập nhật đến {v.data_as_of}; sau ngày đó có thể có thay đổi chưa được "
                     "ghi nhận.")
    return "\n".join(lines)


def describe_act(r: Resolution) -> str | None:
    """A line for a reference that named an act stored as several documents (method ``..._act_group``), else None."""
    if not r.doc_id or not r.method.endswith("_act_group") or len(r.candidates) < 2:
        return None
    return (f"Văn bản được lưu thành {len(r.candidates)} bản ghi trong dữ liệu ({', '.join(r.candidates)}); hiệu lực "
            "được xét chung cho cả văn bản.")


def describe_unresolved(ref: str, r: Resolution, index: ValidityIndexProtocol, on: str) -> str:
    if r.method.endswith("ambiguous") and r.candidates:
        title = r.method == "title_ambiguous"
        lines = [f"{'Tên và năm' if title else 'Số hiệu'} trong '{ref}' khớp {len(r.candidates)} văn bản:"]
        lines += [f"- {c}: {label_of(index, c, on)}" for c in r.candidates]
        lines.append("Hãy ghi rõ số hiệu văn bản." if title else
                     "Hãy chỉ rõ cơ quan ban hành (tham số issuer) hoặc dùng mã văn bản.")
        return "\n".join(lines)
    return f"Không xác định được văn bản từ '{ref}' (cách khớp: {r.method})."


def describe_successors(index: ValidityIndexProtocol, doc_id: str, on: str) -> str:
    label = label_of(index, doc_id, on)
    succ = index.successors(doc_id, on=on)
    if not succ:
        return f"{label} [{doc_id}]: không có văn bản thay thế hoặc bãi bỏ trong dữ liệu."
    lines = [f"{label} [{doc_id}] đã bị thay thế hoặc bãi bỏ bởi:"]
    for s in succ:
        lines.append(f"- {s.label} [{s.doc_id}] ({KIND_VI.get(s.kind, s.kind)}, từ {s.effective_date or 'ngày không rõ'}"
                     f", {s.hops} bước): {index.state(s.doc_id, on).text}")
    return "\n".join(lines)


def describe_amendments(index: ValidityIndexProtocol, doc_id: str, events: Sequence[Event], *, after: str | None,
                        until: str) -> str:
    label = label_of(index, doc_id, until)
    span = f" từ {after} đến {until}" if after else f" đến {until}"
    if not events:
        return f"{label} [{doc_id}]: không có sửa đổi, bổ sung, bãi bỏ hay thay thế nào trong dữ liệu{span}."
    lines = [f"{label} [{doc_id}]: {len(events)} thay đổi{span}:"]
    changes_of = getattr(index, "article_changes", None)       # the article level (v0.4), when the index has it
    coverage_of = getattr(index, "article_coverage", None)
    listed: set[str] = set()
    for e in events:
        acting = label_of(index, e.acting_doc_id, until) if e.acting_doc_id else "văn bản không rõ"
        quote = f' — "{e.evidence}"' if e.evidence else ""
        lines.append(f"- {e.effective_date or 'ngày không rõ'}: {KIND_VI.get(e.kind, e.kind)} bởi {acting}{quote}")
        if changes_of is None or not e.acting_doc_id or e.acting_doc_id in listed:
            continue
        listed.add(e.acting_doc_id)
        changes = changes_of(doc_id, acting_doc_id=e.acting_doc_id, until=until)
        status = coverage_of(doc_id, e.acting_doc_id) if coverage_of is not None else None
        if changes:
            lines.append(f"  Chi tiết theo điều, khoản: {describe_unit_changes(changes)}"
                         + ("" if status == "parsed" else " (có thể chưa đầy đủ)"))
        elif status == "parsed":
            lines.append("  Chi tiết theo điều, khoản: không thay đổi điều, khoản nào của văn bản này.")
        elif status is not None:
            lines.append("  Chi tiết theo điều, khoản: chưa có dữ liệu.")
    return "\n".join(lines)


def _display(hit: Any) -> str:
    if isinstance(hit, str):
        return hit
    ref = hit_ref(hit)
    text = ref[0] if isinstance(ref, tuple) else ref
    title = hit.get("title") if isinstance(hit, Mapping) else getattr(hit, "title", None)
    if title and title != text:
        text = f"{title} ({text})"
    hid = hit.get("id") if isinstance(hit, Mapping) else getattr(hit, "id", None)
    return f"{text} (id {hid})" if hid is not None else text


def describe_annotations(annotated: Sequence[AnnotatedHit], on: str) -> str:
    if not annotated:
        return f"Không có kết quả nào để ghi chú hiệu lực (ngày xét {on})."
    return "\n".join(f"{a.rank}. {_display(a.hit)} {a.badge}" for a in annotated)


def flag_label(c: CitationCheck) -> str:
    """A citation's verdict in words (the fused profiles): the flag's label, or what its article verdict says more
    precisely (an article added only after the date; an answer that says the unit it cites was repealed)."""
    av = getattr(c, "article_validity", None)
    if c.flag == "phantom_article" and av is not None and av.state == "not_yet":
        return NOT_YET_VI
    if c.flag == "superseded_mention" and av is not None and c.validity is not None and c.validity.state == "in_force":
        return ARTICLE_MENTION_VI
    return FLAG_VI.get(c.flag, c.flag)


def describe_report(report: CitationReport, index: ValidityIndexProtocol) -> str:
    if not report.citations:
        return f"Không tìm thấy trích dẫn văn bản nào trong câu trả lời (ngày xét {report.on})."
    lines = [f"Kiểm tra {len(report.citations)} trích dẫn tại ngày {report.on}:"]
    fused = getattr(index, "fused", True)     # profile vileon names the article alone, in v0.3's words
    for c in report.citations:
        art = (f"{unit_name(c.article, c.clause, c.point) if fused else f'Điều {c.article}'} " if c.article else "")
        lines.append(f"- {art}{c.text}: {flag_label(c) if fused else FLAG_VI.get(c.flag, c.flag)}"
                     + (f". {c.suggestion}" if c.suggestion else ""))
    prompt = index.repair_prompt(report)
    if prompt:
        lines += ["", "Gợi ý sửa câu trả lời:", prompt]
    elif report.ok:
        lines.append("Không có trích dẫn hết hiệu lực, ngưng hiệu lực hay chưa ban hành.")
    cautions = getattr(report, "cautions", ())
    if cautions:
        lines.append(f"Cần lưu ý {len(cautions)} trích dẫn: điều, khoản đã được sửa đổi hoặc chưa xác định được theo "
                     "từng điều (không phải dẫn chiếu sai; hãy kiểm tra nội dung trước khi dẫn chiếu).")
    return "\n".join(lines)
