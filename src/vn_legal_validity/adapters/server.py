"""REST service over any ValidityIndexProtocol (extra: server): the structured interface for stacks that are not
Python, or that call the layer from a gateway (docs/recipes/rest.md, docs/openapi.json).

    vn-legal-validity serve --pack <pack> --host 0.0.0.0 --port 8080

Dates: ``on`` takes YYYY-MM-DD or D/M/YYYY (default today); a bad date is 400. An unknown pack ``doc_id`` is 404. An
unresolved or ambiguous reference is not an error: the response carries the resolution and ``validity: null``.

Operations (vn_legal_validity.service): optional bearer tokens (401 without one; probes and /metrics stay open),
``/livez``, ``/readyz`` (503 until a verified pack is loaded), ``/metrics`` (Prometheus text), one JSON access-log line
per request with counts and no payload text, a request-body cap (413), and ``POST /admin/reload`` with its own token: a
hot pack reload that keeps the pack being served when the new one fails (409).
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from vn_legal_validity import __version__
from vn_legal_validity.adapters._common import (
    MAX_ANSWER_CHARS,
    MAX_HITS,
    MAX_REFERENCE_CHARS,
    hit_ref,
    norm_date,
    today,
)
from vn_legal_validity.service import MAX_BODY_BYTES, Auth, IndexHolder, Metrics, OpsMiddleware
from vn_legal_validity.types import CitationCheck, Flag, Policy, State, Validity, ValidityIndexProtocol

StateName = State      # the contract's literals (types.py), so the models never lag behind the core
FlagName = Flag
PolicyName = Policy

ROUTES = ("/healthz", "/livez", "/readyz", "/metrics", "/v1/pack", "/v1/resolve", "/v1/state", "/v1/annotate",
          "/v1/check", "/v1/changes", "/admin/reload", "/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json")


class SourceModel(BaseModel):
    source: str
    field: str
    value: str | None
    as_of: str | None
    event_id: str | None = None
    evidence: str | None = None


class ResolutionModel(BaseModel):
    doc_id: str | None
    method: str
    candidates: list[str] = []


class SuccessorModel(BaseModel):
    doc_id: str
    kind: str
    hops: int
    effective_date: str | None
    label: str


class EventModel(BaseModel):
    event_id: str
    source: str
    kind: str
    acting_doc_id: str | None
    affected_doc_id: str
    effective_date: str | None
    evidence: str | None = None


class ValidityModel(BaseModel):
    doc_id: str
    label: str
    on: str
    state: StateName
    in_force: bool | None
    start: str | None
    end: str | None
    partial: bool
    successors: list[SuccessorModel]
    sources: list[SourceModel]
    pack: str
    data_as_of: str
    stale_data: bool
    text: str
    issued: str | None = None


class LookupModel(BaseModel):
    resolution: ResolutionModel
    validity: ValidityModel | None


class AnnotateRequest(BaseModel):
    hits: list[dict[str, Any] | str] = Field(max_length=MAX_HITS, description=(
        "Reference strings, or objects with vv_doc_id (a pack id) or ref/number/so_ky_hieu (+ issuer); other fields, "
        "including your own doc_id or id, title or score, are returned untouched."))
    on: str | None = None
    policy: PolicyName = "annotate_only"


class AnnotatedHitModel(BaseModel):
    hit: Any
    resolution: ResolutionModel
    validity: ValidityModel | None
    badge: str
    rank: int


class CheckRequest(BaseModel):
    answer: str = Field(max_length=MAX_ANSWER_CHARS)
    on: str | None = None


class CitationCheckModel(BaseModel):
    text: str
    start: int
    end: int
    article: str | None
    resolution: ResolutionModel
    validity: ValidityModel | None
    flag: FlagName
    suggestion: str | None


class CitationReportModel(BaseModel):
    on: str
    ok: bool
    stale_count: int
    citations: list[CitationCheckModel]
    repair_prompt: str | None


class ReloadRequest(BaseModel):
    pack: str | None = Field(None, max_length=1024, description="a pack path or name; default: the pack being served")


def _validity(v: Validity | None) -> dict[str, Any] | None:
    return None if v is None else {**asdict(v), "in_force": v.in_force}


def _check(c: CitationCheck) -> dict[str, Any]:
    return {**asdict(c), "validity": _validity(c.validity)}


def _on(value: str | None) -> str:
    try:
        return norm_date(value) or today()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


def _log(request: Request, **counts: Any) -> None:
    fields = getattr(request.state, "log_fields", None)
    if isinstance(fields, dict):
        fields.update(counts)


def create_app(index: ValidityIndexProtocol | IndexHolder, *, auth: Auth | None = None, metrics: Metrics | None = None,
               docs: bool = True, max_body_bytes: int = MAX_BODY_BYTES) -> FastAPI:
    """The REST app over an index, or over an IndexHolder (hot reload). ``auth`` defaults to none: the ``serve``
    command reads the tokens from the environment."""
    holder = index if isinstance(index, IndexHolder) else IndexHolder(index)
    auth = auth or Auth()
    metrics = metrics or Metrics("rest")
    app = FastAPI(title="vn-legal-validity", version=__version__, description=(
        "Validity of Vietnamese legal documents on a date: state, successors, validity badges for search hits and "
        "citation checks for answers. Deterministic; nothing here is legal advice."),
        docs_url="/docs" if docs else None, redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None)
    app.state.holder = holder
    app.state.metrics = metrics
    app.add_middleware(OpsMiddleware, service="rest", auth=auth, metrics=metrics, routes=ROUTES,
                       max_body_bytes=max_body_bytes)

    def current() -> Any:
        idx = holder.current            # read once: a reload never changes the index under this request
        if idx is None:
            raise HTTPException(status_code=503, detail="no pack loaded")
        return idx

    @app.get("/livez", include_in_schema=False)
    def livez() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/readyz", include_in_schema=False)
    def readyz() -> Any:
        idx = holder.current
        if not holder.ready:
            return JSONResponse(status_code=503, content={"status": "not ready", "pack": holder.name,
                                                          "error": holder.last_error})
        info = idx.info()
        return {"status": "ready", "pack": info.get("name", idx.name), "data_as_of": info.get("data_as_of"),
                "loaded_at": holder.loaded_at}

    @app.get("/healthz")
    def healthz() -> Any:
        idx = holder.current
        if not holder.ready:
            return JSONResponse(status_code=503, content={"status": "not ready", "pack": holder.name})
        info = idx.info()
        return {"status": "ok", "pack": info.get("name", idx.name), "data_as_of": info.get("data_as_of")}

    @app.get("/metrics", include_in_schema=False)
    def prometheus() -> PlainTextResponse:
        return PlainTextResponse(metrics.render(holder), media_type="text/plain; version=0.0.4; charset=utf-8")

    @app.post("/admin/reload", include_in_schema=False)
    def admin_reload(request: Request, body: ReloadRequest | None = None) -> Any:
        if not auth.admin_enabled:
            raise HTTPException(status_code=404, detail="Not Found")
        if not auth.allows_admin(request.headers.get("authorization")):
            metrics.count_auth_failure()
            raise HTTPException(status_code=401, detail="missing or invalid admin token",
                                headers={"WWW-Authenticate": 'Bearer realm="vn-legal-validity-admin"'})
        result = holder.reload(body.pack if body else None)
        _log(request, reload_ok=result["ok"])
        return result if result["ok"] else JSONResponse(status_code=409, content=result)

    @app.get("/v1/pack")
    def pack() -> dict[str, Any]:
        return current().info()

    @app.get("/v1/resolve", response_model=ResolutionModel)
    def resolve(request: Request, ref: str = Query(max_length=MAX_REFERENCE_CHARS),
                issuer: str | None = Query(None, max_length=MAX_REFERENCE_CHARS), on: str | None = None) -> Any:
        r = current().resolve(ref, on=_on(on), issuer=issuer)
        metrics.count_resolutions("/v1/resolve", [r])
        _log(request, resolved=r.doc_id is not None)
        return asdict(r)

    @app.get("/v1/state", response_model=LookupModel)
    def state(request: Request, doc_id: str | None = Query(None, max_length=MAX_REFERENCE_CHARS),
              ref: str | None = Query(None, max_length=MAX_REFERENCE_CHARS),
              issuer: str | None = Query(None, max_length=MAX_REFERENCE_CHARS), on: str | None = None) -> Any:
        idx = current()
        day = _on(on)
        if doc_id:
            try:
                v = idx.state(doc_id, day)
            except LookupError:
                raise HTTPException(status_code=404, detail=f"unknown doc_id: {doc_id}") from None
            _log(request, resolved=True)
            return {"resolution": {"doc_id": doc_id, "method": "doc_id", "candidates": []}, "validity": _validity(v)}
        if not ref:
            raise HTTPException(status_code=400, detail="pass doc_id or ref")
        r = idx.resolve(ref, on=day, issuer=issuer)
        metrics.count_resolutions("/v1/state", [r])
        _log(request, resolved=r.doc_id is not None)
        return {"resolution": asdict(r), "validity": _validity(idx.state(r.doc_id, day) if r.doc_id else None)}

    @app.post("/v1/annotate", response_model=list[AnnotatedHitModel])
    def annotate(request: Request, body: AnnotateRequest) -> Any:
        day = _on(body.on)
        out = current().annotate(body.hits, day, ref_of=hit_ref, policy=body.policy)
        metrics.count_resolutions("/v1/annotate", [a.resolution for a in out])
        _log(request, hits=len(out), resolved=sum(a.resolution.doc_id is not None for a in out))
        return [{"hit": a.hit, "resolution": asdict(a.resolution), "validity": _validity(a.validity),
                 "badge": a.badge, "rank": a.rank} for a in out]

    @app.post("/v1/check", response_model=CitationReportModel)
    def check(request: Request, body: CheckRequest) -> Any:
        idx = current()
        report = idx.check_answer(body.answer, _on(body.on))
        metrics.count_flags(c.flag for c in report.citations)
        metrics.count_resolutions("/v1/check", [c.resolution for c in report.citations])
        _log(request, citations=len(report.citations), stale=len(report.stale))
        return {"on": report.on, "ok": report.ok, "stale_count": len(report.stale),
                "citations": [_check(c) for c in report.citations], "repair_prompt": idx.repair_prompt(report)}

    @app.get("/v1/changes", response_model=list[EventModel])
    def changes(request: Request, since: str, until: str | None = None) -> Any:
        if not since.strip():
            raise HTTPException(status_code=400, detail="since is required (YYYY-MM-DD or D/M/YYYY)")
        start = _on(since)
        end = _on(until) if until else None
        events = current().changes_since(start, until=end)
        _log(request, events=len(events))
        return [asdict(e) for e in events]

    return app
