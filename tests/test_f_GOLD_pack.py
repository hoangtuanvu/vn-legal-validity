"""Finding GOLD-2 (fixed): the manifest's fallback reason for a parser value that is not a reason code was
'unrecognised', a one-letter twin of the parser's 'unrecognized' (an instruction it could not read)."""

from __future__ import annotations

import pytest

from vn_legal_validity import article_events
from vn_legal_validity.amendments import REASONS


def test_the_fallback_reason_is_not_a_near_twin_of_a_parser_reason() -> None:
    # unparsed_by_reason would then hold both "unrecognised" (a parser returned something that is not a reason code)
    # and "unrecognized" (an instruction in a form the parser does not know): two meanings a reader can't tell apart.
    fallback = article_events._reason("Not a code")
    assert fallback == article_events.INVALID_REASON == "invalid_reason"
    assert fallback not in REASONS
    assert {fallback.replace("s", "z"), fallback.replace("z", "s")}.isdisjoint(REASONS)


@pytest.mark.parametrize("value", ["Điều 5 được sửa đổi như sau", None, 7, "", "UPPER_CASE", "x" * 41, "a-b"])
def test_anything_that_is_not_a_snake_case_code_counts_as_the_fallback(value) -> None:
    assert article_events._reason(value) == article_events.INVALID_REASON


@pytest.mark.parametrize("code", sorted(REASONS))
def test_every_parser_reason_is_counted_as_itself(code) -> None:
    assert article_events._reason(code) == code
