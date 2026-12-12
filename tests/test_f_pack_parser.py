"""Findings of the pack and operations review in the parser area (amendments.py): the work the rules parser does on pathological
texts. Each test fails today and is marked xfail(strict) with its finding id (PACK-14, PACK-15). Invented texts only.

No real text comes near these inputs: over the 14,129 acting texts of the real build the slowest parse took 0.76 s
(p99 0.12 s), the largest text has 1.4 M characters and the longest line 1,839. They matter because the build parses
in its own process with no bound: one such text in a future revision would cost the build minutes and gigabytes.
"""

from __future__ import annotations

import time
import tracemalloc

import pytest

from tests.timing import limit
from vn_legal_validity.amendments import logical_lines, parse_document

HEAD = ("NGHỊ ĐỊNH Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP\n"
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 7/2031/NĐ-CP ngày 01 tháng 02 năm 2031\n")


def _peak_mib(text: str) -> tuple[float, int]:
    tracemalloc.start()
    try:
        result = parse_document(text)
        peak = tracemalloc.get_traced_memory()[1] / 2**20
    finally:
        tracemalloc.stop()
    return peak, sum(len(t.changes) for t in result.targets)


# PACK-14 (expansions kept every unit until the end, and each change carried its instruction's text): fixed in the
# parser: changes are deduplicated as they are emitted, a leaf instruction's units are freed once read, and the
# instruction texts behind changes are built only for inspection (_parse(sources=True))
@pytest.mark.parametrize(("text", "units"), [
    (HEAD + "1. Bãi bỏ từ Điều 1 đến Điều 300.\n" * 300, 300),                          # 10 KB, 90,000 units
    (HEAD + "1. Bãi bỏ " + ", ".join(f"Điều {i % 999 + 1}" for i in range(2000)) + ".", 999),   # 20 KB
], ids=["ranges", "unit_list"])
def test_expansions_parse_in_memory_bounded_by_the_distinct_units(text, units) -> None:
    peak, changes = _peak_mib(text)
    assert changes == units
    assert peak < 8, f"{peak:.1f} MiB traced for a {len(text):,}-character text"


# PACK-15 (logical_lines joined a paragraph line by line, quadratic): fixed in the parser: a paragraph's pieces are
# joined once, and only its ends are read while it grows
def test_one_long_paragraph_of_wrapped_lines_joins_in_linear_time() -> None:
    text = HEAD + "1. Sửa đổi khoản 1 Điều 2 như sau\n" + "\n".join(["và khoản 2 Điều 3"] * 80_000)   # 1.4 M chars
    t0 = time.perf_counter()
    lines = logical_lines(text)
    took = time.perf_counter() - t0
    assert len(lines) == 3
    assert took < limit(1.5), f"{took:.2f} s for {len(text):,} characters (linear: ~0.2 s)"
