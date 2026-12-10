"""Dates: ISO strings everywhere. Input as YYYY-MM-DD, D/M/YYYY or DD-MM-YYYY (the reference evaluation's ``tools._norm_date``)."""

from __future__ import annotations

import datetime as dt
import functools
import re

_DATE_FORMS = (re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$"), re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$"),
               re.compile(r"^(\d{1,2})-(\d{1,2})-(\d{4})$"))


class DateError(ValueError):
    """A date the layer cannot read. ``str(e)`` is a Vietnamese message an agent can act on."""


def norm_date(value) -> tuple[str | None, str]:
    """(ISO date, "") for YYYY-MM-DD, D/M/YYYY or DD-MM-YYYY; (None, Vietnamese error) for anything else, so a bad
    string is never compared with ISO dates. (Ported verbatim from the reference evaluation's ``tools._norm_date``.)"""
    text = str(value or "").strip()
    for i, rx in enumerate(_DATE_FORMS):
        m = rx.match(text)
        if m:
            y, mo, d = (int(m.group(1)), int(m.group(2)), int(m.group(3))) if i == 0 else \
                (int(m.group(3)), int(m.group(2)), int(m.group(1)))
            try:
                return dt.date(y, mo, d).isoformat(), ""
            except ValueError:
                break
    return None, f"ERROR: ngày '{text}' không hợp lệ; dùng dạng YYYY-MM-DD (ví dụ 2015-01-01) hoặc D/M/YYYY."


VN_TZ = dt.timezone(dt.timedelta(hours=7), "ICT")   # Vietnam: UTC+07:00, no daylight saving


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def today() -> str:
    """Vietnam's date: "today" for a Vietnamese legal question, whatever the server's time zone (a UTC container is a
    day behind from 17:00 to 24:00 UTC, which matters on every 1 January and 1 July effective date)."""
    return _utcnow().astimezone(VN_TZ).date().isoformat()


def as_date(value=None) -> str:
    """The ISO date for ``value`` (default: today). Raises :class:`DateError` when malformed."""
    if value is None or (isinstance(value, str) and value.strip() == ""):
        return today()
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    return _parse_str(value) if isinstance(value, str) else _parse(value)


@functools.lru_cache(maxsize=8192)
def _parse_str(value: str) -> str:
    """Date strings repeat (a question's date, today): parse each once. Pure, so the cache is safe."""
    return _parse(value)


def _parse(value) -> str:
    iso, err = norm_date(value)
    if iso is None:
        raise DateError(err)
    return iso


def dmy_to_iso(value) -> str | None:
    """vbpl.vn's 'dd/mm/yyyy' -> ISO; None when absent or malformed."""
    if not value:
        return None
    iso, _ = norm_date(value)
    return iso


def add_days(iso: str, days: int) -> str:
    return (dt.date.fromisoformat(iso) + dt.timedelta(days=days)).isoformat()
