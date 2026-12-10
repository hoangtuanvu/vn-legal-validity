"""The REST service in production: bearer auth, probes, metrics, request ids, access logs without payload text, the
request-body cap, admin reload, and the OpenAPI document kept in sync with docs/openapi.json. FakeIndex only."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from tests.fakes import FakeIndex  # noqa: E402
from vn_legal_validity.adapters.server import create_app  # noqa: E402
from vn_legal_validity.service import Auth, IndexHolder  # noqa: E402

TOKEN = "tok-0123456789abcdef"
ADMIN = "adm-0123456789abcdef"
ON = "2026-12-09"
ROOT = Path(__file__).resolve().parents[1]
BEARER = {"Authorization": f"Bearer {TOKEN}"}


class NamedFake(FakeIndex):
    def __init__(self, name: str) -> None:
        self.name = name


def test_probes_and_metrics_stay_open_when_auth_is_on() -> None:
    c = TestClient(create_app(FakeIndex(), auth=Auth([TOKEN])))
    for path in ("/livez", "/readyz", "/healthz", "/metrics"):
        assert c.get(path).status_code == 200, path
    r = c.get("/v1/state", params={"ref": "10/2012/QH13", "on": ON})
    assert r.status_code == 401 and r.headers["www-authenticate"].startswith("Bearer")
    assert c.get("/v1/pack", headers={"Authorization": "Bearer tok-wrong-wrong-wrong"}).status_code == 401
    body = c.get("/v1/state", params={"ref": "10/2012/QH13", "on": ON}, headers=BEARER).json()
    assert body["validity"]["state"] == "ended"
    assert "vn_legal_validity_auth_failures_total 2" in c.get("/metrics").text


def test_without_tokens_every_route_is_open() -> None:
    assert TestClient(create_app(FakeIndex())).get("/v1/pack").status_code == 200


def test_readyz_is_503_until_a_verified_pack_is_loaded() -> None:
    c = TestClient(create_app(IndexHolder(FakeIndex(), verified=False)))
    assert c.get("/livez").json() == {"status": "alive"}
    r = c.get("/readyz")
    assert r.status_code == 503 and r.json()["status"] == "not ready"
    assert c.get("/healthz").status_code == 503
    ready = TestClient(create_app(FakeIndex())).get("/readyz").json()
    assert ready["status"] == "ready" and ready["pack"] == "fake-0" and ready["data_as_of"] == "2026-11-08"


def test_request_id_is_echoed_or_made() -> None:
    c = TestClient(create_app(FakeIndex()))
    assert c.get("/livez", headers={"X-Request-ID": "abc-123.x"}).headers["x-request-id"] == "abc-123.x"
    made = c.get("/livez", headers={"X-Request-ID": "not a valid id"}).headers["x-request-id"]
    assert made != "not a valid id" and len(made) == 32
    assert len(c.get("/v1/pack").headers["x-request-id"]) == 32


def test_access_log_has_counts_but_no_payload_text(caplog: pytest.LogCaptureFixture) -> None:
    c = TestClient(create_app(FakeIndex()))
    answer = "Theo Điều 35 Bộ luật Lao động 10/2012/QH13, người lao động được nghỉ."
    with caplog.at_level(logging.INFO, logger="vn_legal_validity.access"):
        c.get("/v1/state", params={"ref": "10/2012/QH13", "on": ON}, headers={"X-Request-ID": "rid-1"})
        c.post("/v1/check", json={"answer": answer, "on": ON}, headers={"X-Request-ID": "rid-2"})
        c.post("/v1/annotate", json={"hits": ["10/2012/QH13", "45/2019/QH14"], "on": ON})
    fields = [r.fields for r in caplog.records if r.name == "vn_legal_validity.access"]
    assert [f["route"] for f in fields] == ["/v1/state", "/v1/check", "/v1/annotate"]
    assert [f["request_id"] for f in fields[:2]] == ["rid-1", "rid-2"]
    assert fields[0]["resolved"] is True and fields[1]["citations"] == 1 and fields[1]["stale"] == 1
    assert fields[2]["hits"] == 2 and all(f["status"] == 200 and f["latency_ms"] >= 0 for f in fields)
    dumped = json.dumps(fields, ensure_ascii=False)
    assert "QH13" not in dumped and "QH14" not in dumped and "Lao động" not in dumped and "?" not in dumped


def test_metrics_count_routes_and_flags() -> None:
    c = TestClient(create_app(FakeIndex()))
    c.get("/v1/state", params={"ref": "10/2012/QH13", "on": ON})
    c.post("/v1/check", json={"answer": "Theo Bộ luật Lao động 10/2012/QH13 và 45/2019/QH14.", "on": ON})
    c.get("/no-such-route")
    text = c.get("/metrics").text
    assert 'vn_legal_validity_requests_total{route="/v1/state",method="GET",status="200"} 1' in text
    assert 'vn_legal_validity_requests_total{route="other",method="GET",status="404"} 1' in text
    assert 'vn_legal_validity_citations_total{flag="ended"} 1' in text
    assert 'vn_legal_validity_citations_total{flag="ok"} 1' in text
    assert 'vn_legal_validity_pack_info{name="fake-0"' in text and "vn_legal_validity_ready 1" in text
    assert c.get("/metrics").headers["content-type"].startswith("text/plain")


def test_the_body_cap_refuses_large_and_chunked_bodies() -> None:
    c = TestClient(create_app(FakeIndex(), max_body_bytes=2000))
    assert c.post("/v1/check", json={"answer": "x" * 5000, "on": ON}).status_code == 413

    def chunks():
        yield b'{"answer": "'
        yield b"x" * 5000
        yield b'"}'

    assert c.post("/v1/check", content=chunks(), headers={"content-type": "application/json"}).status_code == 413
    assert c.post("/v1/check", json={"answer": "45/2019/QH14", "on": ON}).status_code == 200


def test_admin_reload_swaps_the_pack_and_keeps_it_on_failure() -> None:
    holder = IndexHolder(NamedFake("fake-0"), loader=lambda ref: NamedFake(f"fake-{ref or 'again'}"))
    assert TestClient(create_app(holder)).post("/admin/reload").status_code == 404     # no admin token: no endpoint
    c = TestClient(create_app(holder, auth=Auth([TOKEN], admin_token=ADMIN)))
    assert c.post("/admin/reload", headers=BEARER).status_code == 401                   # an API token is not enough
    r = c.post("/admin/reload", json={"pack": "1"}, headers={"Authorization": f"Bearer {ADMIN}"})
    assert r.status_code == 200 and r.json()["pack"] == "fake-1" and r.json()["previous"] == "fake-0"
    assert c.get("/healthz").json()["pack"] == "fake-1"
    assert c.post("/admin/reload", headers={"Authorization": f"Bearer {ADMIN}"}).json()["pack"] == "fake-1"

    def broken(ref: str | None) -> FakeIndex:
        raise RuntimeError("no manifest.json in /packs/next")

    c2 = TestClient(create_app(IndexHolder(NamedFake("fake-0"), loader=broken), auth=Auth(admin_token=ADMIN)))
    r = c2.post("/admin/reload", json={"pack": "/packs/next"}, headers={"Authorization": f"Bearer {ADMIN}"})
    assert r.status_code == 409 and "no manifest.json" in r.json()["error"] and r.json()["pack"] == "fake-0"
    assert c2.get("/healthz").json()["pack"] == "fake-0"
    assert 'vn_legal_validity_pack_reloads_total{result="error"} 1' in c2.get("/metrics").text


def test_docs_can_be_turned_off() -> None:
    c = TestClient(create_app(FakeIndex(), docs=False))
    assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404
    assert c.get("/v1/pack").status_code == 200


def _norm(doc: dict) -> dict:
    doc = json.loads(json.dumps(doc))
    doc["info"].pop("version", None)          # the package version changes per release, the interface does not
    return doc


def test_openapi_document_is_in_sync() -> None:
    saved = json.loads((ROOT / "docs" / "openapi.json").read_text(encoding="utf-8"))
    current = create_app(FakeIndex()).openapi()
    assert _norm(saved) == _norm(current), "regenerate: vn-legal-validity serve --print-openapi > docs/openapi.json"
    assert "/admin/reload" not in current["paths"] and "/metrics" not in current["paths"]
