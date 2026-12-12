"""Findings of the builder's fixes in the core area (index.py), since fixed. Every document, number and
title here is invented (tests/test_twins.py's synthetic acts)."""

from __future__ import annotations

from tests.test_twins import twin_world
from vn_legal_validity import article_events as AE


# FIX-BLD-1 fixed: index._act_groups passes the titles to article_events.groups_of, and the index's
# two-acts rule is the builder's (article_events.two_acts).
def test_the_index_keeps_two_acts_sharing_a_number_and_a_day_apart_as_the_builder_does(fused_pack) -> None:
    tw = twin_world(fused_pack)
    assert AE.two_acts(tw.docs[d].title for d in ("C748a", "vbpl:C748b", "vbpl:C748c"))     # the builder's rule
    assert tw.act_group("C748a") == ("C748a",)        # the article level never shares another act's events
