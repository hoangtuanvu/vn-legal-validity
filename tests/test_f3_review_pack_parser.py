"""Findings of the pack review on the parser's code (amendments.py): work that grows faster than the text. Each
test reproduces one finding and is a strict xfail until it is fixed. Every string below is invented."""

from __future__ import annotations

import pytest

from vn_legal_validity import amendments as A

HEAD = ("Số: 7/2031/NĐ-CP\nNGHỊ ĐỊNH\nSửa đổi, bổ sung một số điều của Nghị định số 5/2030/NĐ-CP\n"
        "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 5/2030/NĐ-CP như sau:\n")
# The work one character of an ordinary text costs, in characters masked (_mask_quotes): 1.7 to 7.1 on the synthetic
# texts of tests/synth_texts.py and on 50-66 KB texts of many items, articles and quoted new texts (the review's report).
LINEAR_BOUND = 50


def _masked_chars(text: str, monkeypatch) -> int:
    """How many characters parse_document passes to _mask_quotes for ``text``."""
    seen = [0]
    real = A._mask_quotes

    def counting(t: str) -> str:
        seen[0] += len(t)
        return real(t)

    monkeypatch.setattr(A, "_mask_quotes", counting)
    A.parse_document(text)
    monkeypatch.setattr(A, "_mask_quotes", real)
    return seen[0]


@pytest.mark.parametrize("glued", ["” 2. x ", "” 2. Bãi bỏ Điều 6. “x"], ids=["markers-only", "real-items"])
def test_a_paragraph_of_many_quote_then_item_matches_is_read_in_linear_work(glued, monkeypatch) -> None:
    text = HEAD + "1. Sửa đổi khoản 1 Điều 3 như sau: “a” " + glued * 1000 + "\n"
    assert _masked_chars(text, monkeypatch) <= LINEAR_BOUND * len(text)
