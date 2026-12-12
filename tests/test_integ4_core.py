"""The core's follow-ups left open by the fixes (FIX4-CORE-2) with the cases next to them.

REST /v1/state's article, clause and point parameters are bounded by the handler, in the fused profiles only:
profile vileon ignores them as v0.3 did (it had no such parameters), and the documented schema keeps its bound.
Invented documents only (tests/synth_articles.py's world).
"""

from __future__ import annotations

import pytest

from tests.synth_articles import world_index
from tests.test_citation_forms import EV_C, OK_C, ON, A
from vn_legal_validity.index import ValidityIndex


@pytest.fixture(scope="module")
def fused_idx(fused_pack) -> ValidityIndex:
    return world_index(fused_pack, events=[EV_C], parses=[OK_C],
                       changes=[("C803", "A801", "6", None, None, "repealed", "2025-01-01", "52")])


@pytest.fixture(scope="module")
def vileon_idx(fused_pack) -> ValidityIndex:
    return world_index(fused_pack, profile="vileon", events=[EV_C], changes=None, parses=None)


@pytest.mark.parametrize("param", ["article", "clause", "point"])
def test_an_over_long_unit_parameter_is_400_in_the_fused_profiles_and_ignored_in_profile_vileon(
        fused_idx, vileon_idx, param) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    params = {"ref": A, "on": ON, "article": "6", param: "6" * 17}
    r = TestClient(create_app(fused_idx)).get("/v1/state", params=params)
    assert r.status_code == 400 and "16" in r.json()["detail"]
    r = TestClient(create_app(vileon_idx)).get("/v1/state", params=params)
    assert r.status_code == 200 and r.json()["article"] is None


def test_a_unit_parameter_within_the_bound_still_answers_in_the_fused_profiles(fused_idx) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    r = TestClient(create_app(fused_idx)).get("/v1/state", params={"ref": A, "on": ON, "article": "6"})
    assert r.status_code == 200 and r.json()["article"]["state"] == "repealed"
