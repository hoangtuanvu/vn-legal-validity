"""The REST service over any ValidityIndexProtocol (FakeIndex), and once over a real pack when one is given."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from tests.fakes import FakeIndex  # noqa: E402
from vn_legal_validity.adapters.server import create_app  # noqa: E402

ON = "2026-12-09"


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(FakeIndex()))


def test_health_and_pack(client: TestClient) -> None:
    body = client.get("/healthz").json()
    assert body["status"] == "ok" and body["pack"] == "fake-0" and body["data_as_of"] == "2026-11-08"
    assert client.get("/v1/pack").json()["documents"] == 7


def test_resolve_answers_even_when_the_number_is_ambiguous(client: TestClient) -> None:
    assert client.get("/v1/resolve", params={"ref": "10/2012/QH13"}).json() == {"doc_id": "D1", "method": "number",
                                                                               "candidates": []}
    body = client.get("/v1/resolve", params={"ref": "25/2024/QĐ-UBND"}).json()
    assert body["doc_id"] is None and body["method"] == "number_ambiguous" and body["candidates"] == ["D4A", "D4B"]
    assert client.get("/v1/resolve", params={"ref": "25/2024/QĐ-UBND", "issuer": "UBND tỉnh B"}).json()["doc_id"] == "D4B"


def test_state_by_pack_id_or_by_reference(client: TestClient) -> None:
    body = client.get("/v1/state", params={"doc_id": "D1", "on": "9/12/2026"}).json()
    v = body["validity"]
    assert body["resolution"] == {"doc_id": "D1", "method": "doc_id", "candidates": []}
    assert v["on"] == ON and v["state"] == "ended" and v["in_force"] is False and v["successors"][0]["doc_id"] == "D2"
    body = client.get("/v1/state", params={"ref": "không có số hiệu", "on": ON}).json()
    assert body["validity"] is None and body["resolution"]["method"] == "no_number"


@pytest.mark.parametrize(("params", "status"), [({"doc_id": "NOPE"}, 404), ({"doc_id": "D1", "on": "2026-02-30"}, 400),
                                                ({}, 400)])
def test_state_errors(client: TestClient, params: dict, status: int) -> None:
    assert client.get("/v1/state", params=params).status_code == status


def test_annotate_demotes_ended_laws_and_uses_the_issuer(client: TestClient) -> None:
    hits = [{"ref": "10/2012/QH13", "id": 1}, {"ref": "45/2019/QH14", "id": 2},
            {"ref": "25/2024/QĐ-UBND", "issuer": "UBND tỉnh B", "id": 3}, "99/2026/QH15"]
    out = client.post("/v1/annotate", json={"hits": hits, "on": ON, "policy": "demote"}).json()
    assert [o["rank"] for o in out] == [1, 2, 3, 4] and out[-1]["hit"]["id"] == 1
    third = next(o for o in out if isinstance(o["hit"], dict) and o["hit"].get("id") == 3)
    assert third["resolution"]["doc_id"] == "D4B"
    assert all(o["badge"].startswith(f"[Hiệu lực tại {ON}:") for o in out)
    assert client.post("/v1/annotate", json={"hits": hits, "on": "32/1/2026"}).status_code == 400


def test_check_reports_stale_citations_with_a_repair_prompt(client: TestClient) -> None:
    body = client.post("/v1/check", json={"answer": "Theo Điều 35 Bộ luật Lao động 10/2012/QH13.", "on": ON}).json()
    assert body["ok"] is False and body["stale_count"] == 1 and body["repair_prompt"]
    assert body["citations"][0]["flag"] == "ended" and body["citations"][0]["validity"]["state"] == "ended"
    assert client.post("/v1/check", json={"answer": "Theo 45/2019/QH14.", "on": ON}).json()["repair_prompt"] is None


def test_changes(client: TestClient) -> None:
    assert [e["event_id"] for e in client.get("/v1/changes", params={"since": "2020-01-01"}).json()] == ["E1"]
    assert client.get("/v1/changes", params={"since": "tháng trước"}).status_code == 400


@pytest.mark.skipif(not os.environ.get("VN_LEGAL_VALIDITY_PACK"), reason="needs a real pack (VN_LEGAL_VALIDITY_PACK)")
def test_a_real_pack_answers_a_known_question() -> None:
    try:
        from vn_legal_validity import ValidityIndex
    except ImportError:
        pytest.skip("the core index is not in this build")
    c = TestClient(create_app(ValidityIndex.load(os.environ["VN_LEGAL_VALIDITY_PACK"])))
    body = c.get("/v1/state", params={"ref": "Bộ luật Lao động 10/2012/QH13", "on": ON}).json()
    assert body["validity"]["state"] == "ended"


def test_changes_needs_a_since_date(client: TestClient) -> None:
    assert client.get("/v1/changes", params={"since": ""}).status_code == 400
    assert client.get("/v1/changes", params={"since": "  "}).status_code == 400


TRANSITION = "Bộ luật Lao động 10/2012/QH13 đã được thay thế bởi Bộ luật Lao động 45/2019/QH14 từ ngày 01/01/2021."


def test_check_reports_a_superseded_mention(idx_f) -> None:
    res = TestClient(create_app(idx_f)).post("/v1/check", json={"answer": TRANSITION, "on": ON})
    assert res.status_code == 200
    body = res.json()
    assert [c["flag"] for c in body["citations"]] == ["superseded_mention", "ok"] and body["ok"] is True


def test_references_and_issuers_are_capped(client: TestClient) -> None:
    assert client.get("/v1/resolve", params={"ref": "x" * 301}).status_code == 422
    assert client.get("/v1/resolve", params={"ref": "10/2012/QH13", "issuer": "y" * 301}).status_code == 422
    assert client.get("/v1/state", params={"ref": "10/2012/QH13", "issuer": "y" * 301}).status_code == 422
