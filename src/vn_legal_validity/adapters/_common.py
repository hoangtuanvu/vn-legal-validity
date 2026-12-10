"""Helpers shared by the adapters: dates as agents and users write them, how a hit names its document, and the
Vietnamese texts an agent reads. Pure Python; any ValidityIndexProtocol works."""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from typing import Any

from vn_legal_validity import dates as _dates
from vn_legal_validity.types import (
    AnnotatedHit,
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
                                 "dẫn chiếu sai)"}
KIND_VI = {"replaced": "thay thế", "repealed": "bãi bỏ", "amended": "sửa đổi, bổ sung",
           "partially_repealed": "bãi bỏ một phần", "partially_expired": "hết hiệu lực một phần"}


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
    for e in events:
        acting = label_of(index, e.acting_doc_id, until) if e.acting_doc_id else "văn bản không rõ"
        quote = f' — "{e.evidence}"' if e.evidence else ""
        lines.append(f"- {e.effective_date or 'ngày không rõ'}: {KIND_VI.get(e.kind, e.kind)} bởi {acting}{quote}")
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


def describe_report(report: CitationReport, index: ValidityIndexProtocol) -> str:
    if not report.citations:
        return f"Không tìm thấy trích dẫn văn bản nào trong câu trả lời (ngày xét {report.on})."
    lines = [f"Kiểm tra {len(report.citations)} trích dẫn tại ngày {report.on}:"]
    for c in report.citations:
        art = f"Điều {c.article} " if c.article else ""
        lines.append(f"- {art}{c.text}: {FLAG_VI.get(c.flag, c.flag)}" + (f". {c.suggestion}" if c.suggestion else ""))
    prompt = index.repair_prompt(report)
    if prompt:
        lines += ["", "Gợi ý sửa câu trả lời:", prompt]
    elif report.ok:
        lines.append("Không có trích dẫn hết hiệu lực, ngưng hiệu lực hay chưa ban hành.")
    return "\n".join(lines)
