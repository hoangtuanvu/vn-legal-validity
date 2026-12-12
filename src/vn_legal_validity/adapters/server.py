"""REST service over any ValidityIndexProtocol (extra: server): the structured interface for stacks that are not
Python, or that call the layer from a gateway (docs/recipes/rest.md, docs/openapi.json).

    vn-legal-validity serve --pack <pack> --host 0.0.0.0 --port 8080

Dates: ``on`` takes YYYY-MM-DD, D/M/YYYY or DD-MM-YYYY (default today); a bad date is 400. An unknown pack ``doc_id``
is 404. Every error answer has a ``detail``: a string saying why, or for a request outside the limits (422) FastAPI's
list of field errors (docs/openapi.json lists the answers per route). An
unresolved or ambiguous reference is not an error: the response carries the resolution and ``validity: null``. An act
stored as several pack documents resolves to its canonical document (``method`` ``..._act_group``, ``candidates`` all
its documents), and every one of its documents has the act's validity.
Articles (v0.4, the fused profiles): ``/v1/state`` with a reference that names a provision ("Điều 6 Nghị định
100/2019/NĐ-CP"), or with ``article`` (and ``clause``, ``point``), adds ``article``: the provision's state on the date;
``clause`` and ``point`` without an article (the parameter or the reference's own) are 400, so is any of the three
over 16 characters, and given with a reference that names an article they replace that reference's clause and point;
profile vileon ignores the three and resolves the reference whole, as v0.3 did. ``/v1/check`` gives each citation
its ``clause``, ``point`` and ``article_validity``, and the report its ``caution_count``; ``/v1/annotate`` gives a hit
naming a provision its ``article_validity``. An article change's ``attached`` says it changed the regulation issued
with the document.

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
    article_of,
    hit_ref,
    norm_date,
    resolve_provision,
    today,
)
from vn_legal_validity.service import MAX_BODY_BYTES, Auth, IndexHolder, Metrics, OpsMiddleware
from vn_legal_validity.types import (
    ArticleState,
    ArticleValidity,
    CitationCheck,
    Flag,
    Policy,
    State,
    Validity,
    ValidityIndexProtocol,
)

MAX_UNIT_CHARS = 16    # an article, clause or point parameter of /v1/state (the fused profiles; profile vileon ignores them)
# ... as the schema documents it (the bound is the handler's, so a value v0.3 ignored is never refused by validation)
_UNIT_SCHEMA: dict[str, Any] = {"anyOf": [{"type": "string", "maxLength": MAX_UNIT_CHARS}, {"type": "null"}]}
StateName = State      # the contract's literals (types.py), so the models never lag behind the core
FlagName = Flag
PolicyName = Policy
ArticleStateName = ArticleState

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


class ArticleChangeModel(BaseModel):
    change_id: str
    acting_doc_id: str
    acting_label: str
    acting_article_no: str | None
    affected_doc_id: str
    article_no: str
    clause: str | None
    point: str | None
    op: str
    effective_date: str | None
    attached: bool = False      # a unit of the regulation issued with the document (D1)


class ArticleValidityModel(BaseModel):
    doc_id: str
    article: str
    clause: str | None
    point: str | None
    on: str
    state: ArticleStateName
    changes: list[ArticleChangeModel]
    complete: bool
    unparsed: list[str]
    document: ValidityModel
    text: str


class LookupModel(BaseModel):
    resolution: ResolutionModel
    validity: ValidityModel | None
    article: ArticleValidityModel | None = None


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
    article_validity: ArticleValidityModel | None = None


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
    clause: str | None = None
    point: str | None = None
    article_validity: ArticleValidityModel | None = None


class CitationReportModel(BaseModel):
    on: str
    ok: bool
    stale_count: int
    citations: list[CitationCheckModel]
    repair_prompt: str | None
    caution_count: int = 0


class ReloadRequest(BaseModel):
    pack: str | None = Field(None, max_length=1024, description="a pack path or name; default: the pack being served")


class ErrorModel(BaseModel):
    detail: str


def _errors(*codes: int) -> dict[int | str, dict[str, Any]]:
    """The error answers of a route, for the OpenAPI document: each a JSON object with ``detail``."""
    what = {400: "A date or a parameter that cannot be read (the detail says which)",
            401: "Missing or invalid bearer token (when the service runs with tokens)",
            404: "Unknown doc_id", 413: "Request body over the service's limit",
            503: "No pack loaded yet"}
    return {code: {"model": ErrorModel, "description": what[code]} for code in codes}


def _validity(v: Validity | None) -> dict[str, Any] | None:
    return None if v is None else {**asdict(v), "in_force": v.in_force}


def _article(av: ArticleValidity | None) -> dict[str, Any] | None:
    return None if av is None else {**asdict(av), "document": _validity(av.document)}


def _check(c: CitationCheck) -> dict[str, Any]:
    return {**asdict(c), "validity": _validity(c.validity), "article_validity": _article(c.article_validity)}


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

    @app.get("/v1/pack", responses=_errors(401, 503))
    def pack() -> dict[str, Any]:
        return current().info()

    @app.get("/v1/resolve", response_model=ResolutionModel, responses=_errors(400, 401, 503))
    def resolve(request: Request, ref: str = Query(max_length=MAX_REFERENCE_CHARS),
                issuer: str | None = Query(None, max_length=MAX_REFERENCE_CHARS), on: str | None = None) -> Any:
        # the fused profiles read a reference that names a provision as /v1/state does (RC-9); profile vileon resolves
        # it whole, as v0.3 did
        r = resolve_provision(current(), ref, _on(on), issuer)[0]
        metrics.count_resolutions("/v1/resolve", [r])
        _log(request, resolved=r.doc_id is not None)
        return asdict(r)

    @app.get("/v1/state", response_model=LookupModel, responses=_errors(400, 401, 404, 503))
    def state(request: Request, doc_id: str | None = Query(None, max_length=MAX_REFERENCE_CHARS),
              ref: str | None = Query(None, max_length=MAX_REFERENCE_CHARS),
              issuer: str | None = Query(None, max_length=MAX_REFERENCE_CHARS), on: str | None = None,
              # (the 16-character bound is documented in the schema and checked by the handler in the fused
              # profiles only: profile vileon ignores the three parameters, as v0.3 did, whatever they hold, D4)
              article: str | None = Query(None, json_schema_extra=_UNIT_SCHEMA,
                                          description="an article number (6, 6a): adds its state"),
              clause: str | None = Query(None, json_schema_extra=_UNIT_SCHEMA, description=(
                  "a clause of the article given by article, or named by ref (a clause without an article is 400)")),
              point: str | None = Query(None, json_schema_extra=_UNIT_SCHEMA, description=(
                  "a point of that clause, or of the article (a point without an article is 400)"))) -> Any:
        idx = current()
        day = _on(on)
        fused = getattr(idx, "fused", True) is not False
        if not fused:
            article = clause = point = None         # v0.3 had no such parameters: never an answer it did not give
        elif any(x is not None and len(x) > MAX_UNIT_CHARS for x in (article, clause, point)):
            raise HTTPException(status_code=400, detail=f"article, clause and point are at most {MAX_UNIT_CHARS} "
                                                        "characters")

        def need_article(art: str | None, cl: str | None, pt: str | None) -> None:
            # never a silent article-less answer to a clause asked for (CONS-12); profile vileon has no article level
            # and answers every request v0.3 answered, as v0.3 did (D4)
            if (cl or pt) and not art and getattr(idx, "fused", True) is not False:
                raise HTTPException(status_code=400, detail="clause and point need an article: pass article, or a ref "
                                                            "that names one ('Điều 6 Nghị định 100/2019/NĐ-CP')")

        def provision(target: str, art: str | None, cl: str | None, pt: str | None) -> dict[str, Any] | None:
            try:
                return _article(article_of(idx, target, art, cl, pt, day))
            except ValueError as e:     # an article, clause or point that cannot be read
                raise HTTPException(status_code=400, detail=str(e)) from None

        if doc_id:
            need_article(article, clause, point)
            try:
                v = idx.state(doc_id, day)
            except LookupError:
                raise HTTPException(status_code=404, detail=f"unknown doc_id: {doc_id}") from None
            _log(request, resolved=True)
            return {"resolution": {"doc_id": doc_id, "method": "doc_id", "candidates": []}, "validity": _validity(v),
                    "article": provision(doc_id, article, clause, point)}
        if not ref:
            raise HTTPException(status_code=400, detail="pass doc_id or ref")
        r, art, cl, pt = resolve_provision(idx, ref, day, issuer)
        asked = bool(article or clause or point)    # the parameters replace the reference's own clause and point
        art, cl, pt = article or art, (clause if asked else cl), (point if asked else pt)
        need_article(art, cl, pt)
        metrics.count_resolutions("/v1/state", [r])
        _log(request, resolved=r.doc_id is not None)
        if not r.doc_id:
            return {"resolution": asdict(r), "validity": None, "article": None}
        return {"resolution": asdict(r), "validity": _validity(idx.state(r.doc_id, day)),
                "article": provision(r.doc_id, art, cl, pt)}

    @app.post("/v1/annotate", response_model=list[AnnotatedHitModel], responses=_errors(400, 401, 413, 503))
    def annotate(request: Request, body: AnnotateRequest) -> Any:
        day = _on(body.on)
        out = current().annotate(body.hits, day, ref_of=hit_ref, policy=body.policy)
        metrics.count_resolutions("/v1/annotate", [a.resolution for a in out])
        _log(request, hits=len(out), resolved=sum(a.resolution.doc_id is not None for a in out))
        return [{"hit": a.hit, "resolution": asdict(a.resolution), "validity": _validity(a.validity),
                 "badge": a.badge, "rank": a.rank, "article_validity": _article(getattr(a, "article_validity", None))}
                for a in out]

    @app.post("/v1/check", response_model=CitationReportModel, responses=_errors(400, 401, 413, 503))
    def check(request: Request, body: CheckRequest) -> Any:
        idx = current()
        report = idx.check_answer(body.answer, _on(body.on))
        metrics.count_flags(c.flag for c in report.citations)
        metrics.count_resolutions("/v1/check", [c.resolution for c in report.citations])
        cautions = len(getattr(report, "cautions", ()))
        _log(request, citations=len(report.citations), stale=len(report.stale), cautions=cautions)
        return {"on": report.on, "ok": report.ok, "stale_count": len(report.stale),
                "citations": [_check(c) for c in report.citations], "repair_prompt": idx.repair_prompt(report),
                "caution_count": cautions}

    @app.get("/v1/changes", response_model=list[EventModel], responses=_errors(400, 401, 503))
    def changes(request: Request, since: str, until: str | None = None) -> Any:
        if not since.strip():
            raise HTTPException(status_code=400, detail="since is required (YYYY-MM-DD or D/M/YYYY)")
        start = _on(since)
        end = _on(until) if until else None
        events = current().changes_since(start, until=end)
        _log(request, events=len(events))
        return [asdict(e) for e in events]

    return app
