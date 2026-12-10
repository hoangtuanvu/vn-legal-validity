"""Fixtures hold synthetic text only: no real article heading or provision text (the repository's data rule)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# real headings of the articles the fixtures cite by number (they must stay out of fixtures)
REAL_HEADINGS = ("Nghỉ hằng năm", "Quyền đơn phương chấm dứt hợp đồng lao động")


def test_fixtures_and_examples_hold_no_real_article_headings() -> None:
    files = [p for d in ("tests", "examples") for p in (ROOT / d).glob("*.py") if p.name != Path(__file__).name]
    hits = [(p.name, h) for p in files for h in REAL_HEADINGS if h.lower() in p.read_text(encoding="utf-8").lower()]
    assert hits == []
