"""Validity fields for Milvus rows and a date filter (extra: milvus for ``add_validity_fields``; the rest is pure
Python). docs/recipes/milvus.md.

At indexing time ``enrich`` adds six scalar fields to each row (a chunk of a legal document); at query time
``filter_expr(on)`` hides the rows whose document is known to have ended, to be suspended or not to be issued yet on
that date. Forthcoming documents (issued, not yet effective), unknown ones and conflicts stay visible by default: the
filter never turns "the data cannot tell" into "not in force". ``changed_rows`` gives the new fields of the documents
touched by change events since a date, for a periodic refresh (upsert).

Fields (dates as yyyymmdd ints, 0 = none or unknown):
- ``vv_doc_id``: the pack's document id ("" when the reference is unresolved or ambiguous);
- ``vv_valid_from``: the issue date (rows are hidden before it: citing them would be an anachronism);
- ``vv_valid_to``: the first day the document is no longer in force (ended or suspended); 0 when it never is;
- ``vv_unknown``: the pack cannot date the document (or the reference did not resolve);
- ``vv_conflict``: the sources disagree on some date (also when they agree later): with ``keep_conflicts`` (the
  default) such a row is never hidden for having ended;
- ``vv_as_of``: the data date of the pack that computed the fields.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from vn_legal_validity.adapters._common import hit_ref, norm_date, today
from vn_legal_validity.types import ValidityIndexProtocol

_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FAR_PAST = dt.date(1800, 1, 1)
_FAR_FUTURE = dt.date(9999, 12, 31)
_GONE = ("ended", "suspended")


@dataclass(frozen=True)
class FieldSpec:
    name: str
    dtype: str            # pymilvus DataType name
    max_length: int | None
    description: str


VALIDITY_FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("vv_doc_id", "VARCHAR", 64, "vn-legal-validity document id ('' when unresolved or ambiguous)"),
    FieldSpec("vv_valid_from", "INT32", None, "issue date yyyymmdd, 0 unknown"),
    FieldSpec("vv_valid_to", "INT32", None, "first day not in force yyyymmdd, 0 none, unknown or conflict"),
    FieldSpec("vv_unknown", "BOOL", None, "the pack cannot date this document"),
    FieldSpec("vv_conflict", "BOOL", None, "the sources disagree"),
    FieldSpec("vv_as_of", "INT32", None, "data date of the pack used, yyyymmdd"),
)


def validity_fields() -> list[FieldSpec]:
    return list(VALIDITY_FIELDS)


def add_validity_fields(schema: Any) -> Any:
    """Add the fields to a pymilvus schema (``MilvusClient.create_schema()`` or ``CollectionSchema``)."""
    from pymilvus import DataType

    for f in VALIDITY_FIELDS:
        extra = {"max_length": f.max_length} if f.max_length else {}
        schema.add_field(field_name=f.name, datatype=getattr(DataType, f.dtype), description=f.description, **extra)
    return schema


def _ymd(day: dt.date | str | None) -> int:
    if not day:
        return 0
    return int(day.strftime("%Y%m%d")) if isinstance(day, dt.date) else int(str(day).replace("-", ""))


def _first_day(pred: Callable[[dt.date], bool], lo: dt.date, hi: dt.date) -> dt.date | None:
    """The first day in [lo, hi] on which a predicate that switches once from false to true holds; None if never."""
    if not pred(hi):
        return None
    if pred(lo):
        return lo
    a, b = lo.toordinal(), hi.toordinal()
    while b - a > 1:
        mid = (a + b) // 2
        if pred(dt.date.fromordinal(mid)):
            b = mid
        else:
            a = mid
    return dt.date.fromordinal(b)


def fields_for(index: ValidityIndexProtocol, doc_id: str) -> dict[str, Any]:
    """The validity fields of one pack document, from ``state`` alone (any ValidityIndexProtocol)."""

    def state_on(day: dt.date) -> str:
        return index.state(doc_id, day.isoformat()).state

    far = index.state(doc_id, _FAR_FUTURE.isoformat())
    issued = None
    if state_on(_FAR_PAST) == "not_issued":  # the issue date is known: find it (not_issued switches off there)
        issued = _first_day(lambda d: state_on(d) != "not_issued", _FAR_PAST, _FAR_FUTURE)
    valid_to = 0
    if far.state in _GONE:
        valid_to = _ymd(far.end) if far.end else _ymd(
            _first_day(lambda d: state_on(d) in _GONE, issued or _FAR_PAST, _FAR_FUTURE))
    return {"vv_doc_id": doc_id, "vv_valid_from": _ymd(issued), "vv_valid_to": valid_to,
            "vv_unknown": far.state == "unknown", "vv_conflict": _ever_conflict(index, doc_id, far),
            "vv_as_of": _ymd(far.data_as_of)}


def _ever_conflict(index: ValidityIndexProtocol, doc_id: str, far: Any) -> bool:
    """Is the document ``conflict`` on some date? A conflict starts on one of the dates its facts carry (an end date,
    a start, a snapshot), so probing those days and their neighbours finds it from ``state`` alone."""
    if far.state == "conflict":
        return True
    days = {d for d in (far.start, far.end, getattr(far, "issued", None), far.data_as_of) if d}
    days |= {x for src in far.sources for x in (src.value, src.as_of) if isinstance(x, str) and _ISO_DAY.match(x)}
    for d in sorted(days):
        base = dt.date.fromisoformat(d)
        for delta in (-1, 0, 1):
            day = base + dt.timedelta(days=delta)
            if _FAR_PAST <= day <= _FAR_FUTURE and index.state(doc_id, day.isoformat()).state == "conflict":
                return True
    return False


def enrich(rows: Iterable[dict[str, Any]], index: ValidityIndexProtocol,
           ref_of: Callable[[Any], str | tuple[str, str | None]] | None = None,
           on: str | None = None) -> list[dict[str, Any]]:
    """Copies of the rows with the validity fields added. ``ref_of(row)`` names the row's document (default:
    ``hit_ref``: doc_id, else ref/number/so_ky_hieu with issuer/co_quan_ban_hanh). Fields are computed once per
    document. ``on`` is the date used to resolve references (default today)."""
    day = norm_date(on) or today()
    as_of = _ymd(index.info().get("data_as_of"))
    unresolved = {"vv_doc_id": "", "vv_valid_from": 0, "vv_valid_to": 0, "vv_unknown": True, "vv_conflict": False,
                  "vv_as_of": as_of}
    cache: dict[str, dict[str, Any]] = {}
    out = []
    for row in rows:
        ref = (ref_of or hit_ref)(row)
        ref, issuer = ref if isinstance(ref, tuple) else (ref, None)
        r = index.resolve(ref, on=day, issuer=issuer)
        if r.doc_id and r.doc_id not in cache:
            cache[r.doc_id] = fields_for(index, r.doc_id)
        out.append({**row, **(cache[r.doc_id] if r.doc_id else unresolved)})
    return out


def filter_expr(on: str | None = None, *, keep_unknown: bool = True, keep_conflicts: bool = True) -> str:
    """A Milvus boolean expression that hides rows whose document is ended, suspended or not issued on ``on``. With
    ``keep_conflicts`` (default) a document the sources disagree about is never hidden for having ended."""
    d = _ymd(norm_date(on) or today())
    ended = f"(vv_valid_to > 0 and vv_valid_to <= {d})"
    if keep_conflicts:
        ended = f"({ended} and vv_conflict == false)"
    expr = f"(not ({ended} or vv_valid_from > {d}))"
    if not keep_unknown:
        expr += " and (vv_unknown == false)"
    if not keep_conflicts:
        expr += " and (vv_conflict == false)"
    return expr


def changed_rows(index: ValidityIndexProtocol, since: str, until: str | None = None) -> dict[str, dict[str, Any]]:
    """New fields for the documents affected by change events effective in [since, until]: upsert the rows whose
    ``vv_doc_id`` is a key (query them with ``vv_doc_id in [...]``)."""
    start = norm_date(since)
    end = norm_date(until)
    if start is None:
        raise ValueError("ngày không hợp lệ: since is required")
    affected = sorted({e.affected_doc_id for e in index.changes_since(start, until=end)})
    return {doc_id: fields_for(index, doc_id) for doc_id in affected}
