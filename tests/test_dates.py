"""Dates: "today" is Vietnam's date wherever the server runs; every entry point reads dates the same way."""

from __future__ import annotations

import datetime as dt

import pytest

from vn_legal_validity import dates

LATE_UTC = dt.datetime(2026, 12, 31, 18, 0, tzinfo=dt.UTC)   # 01:00 on 2027-01-01 in Hà Nội


@pytest.fixture
def late_utc(monkeypatch):
    monkeypatch.setattr(dates, "_utcnow", lambda: LATE_UTC)


def test_today_is_vietnams_date(late_utc) -> None:
    assert dates.today() == "2027-01-01" and dates.as_date(None) == "2027-01-01" and dates.as_date(" ") == "2027-01-01"


def test_adapters_default_to_vietnams_date(late_utc) -> None:
    from vn_legal_validity.adapters import _common

    assert _common.today() == "2027-01-01"
    pytest.importorskip("langchain")
    from tests.fakes import FakeIndex
    from vn_legal_validity.adapters.langchain import ValidityMiddleware
    mw = ValidityMiddleware(FakeIndex(), search_tools={"search"})
    assert mw._on({"messages": []}, None) == "2027-01-01"


def test_public_entry_points_normalise_dates(idx_f) -> None:
    assert dates.as_date(dt.datetime(2026, 12, 9, 23, 30)) == "2026-12-09"
    assert idx_f.doc_state("F04", "2026-9-1") == idx_f.doc_state("F04", "2026-09-01") == "in_force"
    assert idx_f.in_force("F04", "1/9/2026") is True and idx_f.in_force("F04", "01-09-2026") is True
    assert "tại ngày 2026-09-01" in idx_f.validity_text("F04", "2026-9-1")
    assert idx_f.badge("F04", "1/9/2026").startswith("[Hiệu lực tại 2026-09-01:")
    assert [e.kind for e in idx_f.amendments("400", after="2025-1-1", until="1/1/2026")] == ["amended"]
    with pytest.raises(dates.DateError):
        idx_f.doc_state("F04", "2026-13-45")


def test_adapters_read_dates_like_the_core() -> None:
    from vn_legal_validity.adapters._common import norm_date

    assert norm_date("09-12-2026") == "2026-12-09" and norm_date("9/12/2026") == "2026-12-09" and norm_date(" ") is None
    with pytest.raises(ValueError, match="ngày không hợp lệ"):
        norm_date("2026-02-30")
