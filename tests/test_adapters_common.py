"""Shared adapter helpers: dates as agents and users write them, and how a hit names its document."""

from __future__ import annotations

import pytest

from vn_legal_validity.adapters._common import hit_ref, norm_date


def test_norm_date_accepts_iso_and_vietnamese_forms() -> None:
    assert norm_date("2026-12-09") == "2026-12-09"
    assert norm_date("9/12/2026") == "2026-12-09"
    assert norm_date("2026-1-5") == "2026-01-05"
    assert norm_date(None) is None and norm_date("  ") is None


@pytest.mark.parametrize("bad", ["2026-02-30", "31/13/2026", "hôm qua", "20261209"])
def test_norm_date_rejects_what_is_not_a_date(bad: str) -> None:
    with pytest.raises(ValueError, match="ngày không hợp lệ"):
        norm_date(bad)


def test_hit_ref_prefers_pack_ids_and_carries_the_issuer() -> None:
    assert hit_ref("10/2012/QH13") == "10/2012/QH13"
    assert hit_ref({"vv_doc_id": "D1", "ref": "x"}) == "D1"
    # a customer's own doc_id (often numeric, like ViLeOn's ids) is never read as a pack id
    assert hit_ref({"doc_id": "649675", "ref": "45/2019/QH14"}) == "45/2019/QH14"
    assert hit_ref({"doc_id": "649675", "title": "Bộ luật Lao động"}) == "Bộ luật Lao động"
    assert hit_ref({"so_ky_hieu": "25/2024/QĐ-UBND", "co_quan_ban_hanh": "UBND tỉnh A"}) == ("25/2024/QĐ-UBND",
                                                                                             "UBND tỉnh A")
    assert hit_ref({"ref": "45/2019/QH14", "issuer": None}) == "45/2019/QH14"
    assert hit_ref({"title": "Bộ luật Lao động"}) == "Bộ luật Lao động"
