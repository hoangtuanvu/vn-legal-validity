"""A small, self-consistent fake of ValidityIndexProtocol for adapter tests (synthetic data; public law numbers only).

Documents (on 2026-12-09):
- D1  Bộ luật Lao động 10/2012/QH13: ended 2021-01-01, replaced by D2.
- D2  Bộ luật Lao động 45/2019/QH14: in force from 2021-01-01.
- D3  Luật Thử nghiệm 99/2026/QH15: issued 2026-11-01, effective 2027-07-01 (forthcoming).
- D4A / D4B  Quyết định 25/2024/QĐ-UBND of two provinces: ambiguous without an issuer; both in force.
- D5  Thông tư 01/2021/TT-BXX: sources disagree (conflict).
- D6  Nghị định 77/2015/NĐ-CP: nothing known (unknown).
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Iterable
from typing import Any

from vn_legal_validity.types import (
    STALE_FLAGS,
    AnnotatedHit,
    ArticleValidity,
    CitationCheck,
    CitationReport,
    Event,
    Policy,
    Resolution,
    Source,
    Successor,
    Validity,
)

_NUM = re.compile(r"\b(\d{1,4}/\d{4}/[A-ZĐa-zđ0-9\-]+)")
_ART = re.compile(r"Điều\s+(\d+)")

DOCS: dict[str, dict[str, Any]] = {
    "D1": {"label": "Bộ luật Lao động 10/2012/QH13", "number": "10/2012/QH13", "issuer": "Quốc hội",
           "issue": "2012-06-18", "start": "2013-05-01", "end": "2021-01-01", "articles": {str(i) for i in range(1, 243)}},
    "D2": {"label": "Bộ luật Lao động 45/2019/QH14", "number": "45/2019/QH14", "issuer": "Quốc hội",
           "issue": "2019-11-20", "start": "2021-01-01", "end": None, "articles": {str(i) for i in range(1, 221)}},
    "D3": {"label": "Luật Thử nghiệm 99/2026/QH15", "number": "99/2026/QH15", "issuer": "Quốc hội",
           "issue": "2026-11-01", "start": "2027-07-01", "end": None, "articles": None},
    "D4A": {"label": "Quyết định 25/2024/QĐ-UBND (tỉnh A)", "number": "25/2024/QĐ-UBND", "issuer": "UBND tỉnh A",
            "issue": "2024-10-30", "start": "2024-11-15", "end": None, "articles": None},
    "D4B": {"label": "Quyết định 25/2024/QĐ-UBND (tỉnh B)", "number": "25/2024/QĐ-UBND", "issuer": "UBND tỉnh B",
            "issue": "2024-03-02", "start": "2024-03-15", "end": None, "articles": None},
    "D5": {"label": "Thông tư 01/2021/TT-BXX", "number": "01/2021/TT-BXX", "issuer": "Bộ X",
           "issue": "2021-01-05", "start": "2021-02-20", "end": None, "articles": None, "conflict": True},
    "D6": {"label": "Nghị định 77/2015/NĐ-CP", "number": "77/2015/NĐ-CP", "issuer": "Chính phủ",
           "issue": None, "start": None, "end": None, "articles": None, "unknown": True},
}
EVENTS = [Event("E1", "fake", "replaced", "D2", "D1", "2021-01-01")]
STATE_VI = {"not_issued": "chưa ban hành", "forthcoming": "chưa có hiệu lực", "in_force": "còn hiệu lực",
            "ended": "hết hiệu lực", "suspended": "ngưng hiệu lực", "conflict": "dữ liệu mâu thuẫn",
            "unknown": "chưa rõ hiệu lực"}


def _key(number: str) -> str:
    return number.upper().replace("Đ", "D")


def _date(on: str | None) -> str:
    if not on:
        return dt.date.today().isoformat()
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})$", on)
    return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}" if m else on


class FakeIndex:
    name = "fake-0"

    def resolve(self, ref: str, *, on: str | None = None, issuer: str | None = None) -> Resolution:
        if ref in DOCS:
            return Resolution(ref, "doc_id")
        m = _NUM.search(ref or "")
        if not m:
            return Resolution(None, "no_number")
        cands = [d for d, x in DOCS.items() if _key(x["number"]) == _key(m.group(1))]
        if issuer:
            cands = [d for d in cands if DOCS[d]["issuer"] == issuer] or cands
        if not cands:
            return Resolution(None, "number_not_in_pack")
        if len(cands) > 1:
            return Resolution(None, "number_ambiguous", tuple(cands))
        return Resolution(cands[0], "number+issuer" if issuer else "number")

    def state(self, doc_id: str, on: str | None = None) -> Validity:
        on = _date(on)
        x = DOCS[doc_id]
        if x.get("unknown"):
            st = "unknown"
        elif x.get("conflict"):
            st = "conflict"
        elif x["issue"] and on < x["issue"]:
            st = "not_issued"
        elif x["start"] and on < x["start"]:
            st = "forthcoming"
        elif x["end"] and on >= x["end"]:
            st = "ended"
        else:
            st = "in_force"
        succ = tuple(self.successors(doc_id, on=on)) if st == "ended" else ()
        parts = [f"{STATE_VI[st]} tại ngày {on}"]
        if x["start"]:
            parts.append(f"hiệu lực từ {x['start']}")
        if x["end"]:
            parts.append(f"hết hiệu lực từ {x['end']}")
        parts += [f"thay thế bởi {s.label}" for s in succ]
        return Validity(doc_id, x["label"], on, st, x["start"], x["end"], False, succ,
                        (Source("fake", "status", st, "2026-11-08"),), self.name, "2026-11-08",
                        on > "2026-12-08", "; ".join(parts))

    def lookup(self, ref: str, on: str | None = None) -> tuple[Resolution, Validity | None]:
        r = self.resolve(ref, on=on)
        return r, (self.state(r.doc_id, on) if r.doc_id else None)

    def successors(self, doc_id: str, *, on: str | None = None) -> list[Successor]:
        return [Successor(e.acting_doc_id, e.kind, 1, e.effective_date, DOCS[e.acting_doc_id]["label"])
                for e in EVENTS if e.affected_doc_id == doc_id and e.acting_doc_id]

    def amendments(self, doc_id: str, *, after: str | None = None, until: str | None = None) -> list[Event]:
        return []

    def annotate(self, hits: Iterable[Any], on: str | None = None, *,
                 ref_of: Callable[[Any], str | tuple[str, str | None]] | None = None,
                 policy: Policy = "annotate_only") -> list[AnnotatedHit]:
        on = _date(on)
        out = []
        for hit in hits:
            ref = ref_of(hit) if ref_of else (hit.get("vv_doc_id") or hit.get("ref") if isinstance(hit, dict) else str(hit))
            ref, issuer = ref if isinstance(ref, tuple) else (ref, None)
            r = self.resolve(ref, on=on, issuer=issuer)
            v = self.state(r.doc_id, on) if r.doc_id else None
            if v:
                badge = f"[Hiệu lực tại {on}: {v.text}]"
            elif r.method == "number_ambiguous":
                badge = f"[Hiệu lực tại {on}: số hiệu trùng nhiều văn bản, cần cơ quan ban hành]"
            else:
                badge = f"[Hiệu lực tại {on}: không xác định được văn bản]"
            out.append((hit, r, v, badge))
        if policy != "annotate_only":
            dropped = [o for o in out if o[2] and o[2].state in STALE_FLAGS | {"not_issued"}]
            kept = [o for o in out if o not in dropped]
            out = kept if policy == "filter" else kept + dropped
        return [AnnotatedHit(h, r, v, b, i) for i, (h, r, v, b) in enumerate(out, 1)]

    def check_answer(self, text: str, on: str | None = None) -> CitationReport:
        on = _date(on)
        checks = []
        for m in _NUM.finditer(text or ""):
            r = self.resolve(m.group(1), on=on)
            v = self.state(r.doc_id, on) if r.doc_id else None
            art = _ART.search(text[max(0, m.start() - 40):m.start()])
            article = art.group(1) if art else None
            if v is None:
                flag = "ambiguous" if r.method == "number_ambiguous" else "not_found"
            elif article and DOCS[r.doc_id]["articles"] is not None and article not in DOCS[r.doc_id]["articles"]:
                flag = "phantom_article"
            else:
                flag = "ok" if v.state == "in_force" else v.state
            sugg = ("Thay bằng " + ", ".join(s.label for s in v.successors)) if v and v.successors else None
            checks.append(CitationCheck(m.group(1), m.start(), m.end(), article, r, v, flag, sugg))
        return CitationReport(on, tuple(checks))

    def article_state(self, doc_id: str, article: str, *, clause: str | None = None, point: str | None = None,
                      on: str | None = None) -> ArticleValidity:
        """A listed article is in force, an unlisted one absent; a document without an article list: unverified."""
        v = self.state(doc_id, on)
        arts = DOCS[doc_id]["articles"]
        a = re.sub(r"(?i)^điều\s+", "", str(article)).strip().lower()
        if v.state != "in_force":
            st = "not_applicable"
        elif arts is None:
            st = "unverified"
        else:
            st = "in_force" if a in arts else "absent"
        return ArticleValidity(doc_id, a, clause, point, v.on, st, (), arts is not None, (), v,
                               f"Điều {a} {v.label}: {st}")

    def repair_prompt(self, report: CitationReport) -> str | None:
        if report.ok:
            return None
        lines = [f"Câu trả lời trích văn bản không còn áp dụng tại ngày {report.on}:"]
        lines += [f"- {c.text}: {c.flag}" + (f" ({c.suggestion})" if c.suggestion else "") for c in report.stale]
        return "\n".join(lines)

    def changes_since(self, since: str, *, until: str | None = None) -> list[Event]:
        return [e for e in EVENTS if e.effective_date and since <= e.effective_date <= (until or "9999-12-31")]

    def info(self) -> dict[str, Any]:
        return {"name": self.name, "documents": len(DOCS), "data_as_of": "2026-11-08", "profile": "fake"}
