import os
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware

from . import __version__, agent, comparison, dashboard, db, drift, evaluations, live, runs, studio
from .investigation import investigate
from .investigation_memory import StoredInvestigations
from .policy import DEFAULT_POLICY, evaluate_release
from .providers import order
from .schemas import InvestigationRequest, ReleaseEvaluationRequest, ReliabilityEvent
from .security import Access
from .slo import SLOEvaluationRequest, evaluate_slo

duration = Histogram("aetheris_api_seconds", "Control plane response latency", ["route"])
responses = Counter("aetheris_api_responses", "Request outcomes", ["status"])
MAX_BODY = 2 * 1024 * 1024


@asynccontextmanager
async def lifespan(app):
    engine = db.database()
    app.state.engine = engine
    order()
    app.state.investigations = StoredInvestigations(engine)
    app.state.metrics_configured = bool(os.getenv("AETHERIS_PROMETHEUS_URL"))
    try:
        app.state.access = Access(engine)
        if not app.state.access.production:
            await run_in_threadpool(db.migrate, engine)
        async with evaluations.background(engine, app.state.access):
            yield
    finally:
        engine.dispose()


class Guard(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        try:
            if (
                request.url.path not in ("/health", "/ready")
                and request.url.path not in dashboard.PUBLIC
            ):
                request.state.user = await run_in_threadpool(
                    request.app.state.access.authenticate, request
                )
                if (
                    request.url.path.startswith("/v2/studio/")
                    and not request.app.state.access.users
                    and request.url.hostname not in {"127.0.0.1", "localhost", "::1", "testserver"}
                ):
                    raise HTTPException(403, "Local workspace requires loopback")
                if (
                    request.method in {"POST", "PUT", "PATCH", "DELETE"}
                    and not request.app.state.access.users
                ):
                    origin = request.headers.get("origin")
                    if origin and origin != str(request.base_url).rstrip("/"):
                        raise HTTPException(403, "Cross-origin writes denied")
                    if (
                        os.getenv("AETHERIS_AI_TENANT") or request.url.path.endswith("/investigate")
                    ) and request.url.hostname not in {
                        "127.0.0.1",
                        "localhost",
                        "::1",
                        "testserver",
                    }:
                        raise HTTPException(403, "Local hosted AI requires loopback")
                if request.method in {"POST", "PUT", "PATCH"}:
                    length = request.headers.get("content-length", "")
                    if not length.isdecimal() or len(length) > 10 or int(length) > MAX_BODY:
                        raise HTTPException(413, "Bounded Content-Length required")
                    if request.headers.get("content-encoding", "identity") != "identity":
                        raise HTTPException(415, "Unsupported encoding")
            response = await call_next(request)
        except HTTPException as exc:
            response = JSONResponse(
                {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
            )
        except SQLAlchemyError:
            response = JSONResponse({"detail": "Storage unavailable"}, status_code=503)
        responses.labels(str(response.status_code)).inc()
        response.headers["Cache-Control"] = "no-store"
        return response


def build():
    docs = os.getenv("AETHERIS_MODE", "local") == "local"
    app = FastAPI(
        title="Aetheris",
        version=__version__,
        lifespan=lifespan,
        openapi_url="/openapi.json" if docs else None,
    )
    app.add_middleware(Guard)
    for router in (
        runs.router,
        comparison.router,
        live.router,
        drift.router,
        agent.router,
        dashboard.router,
        studio.router,
        evaluations.router,
    ):
        app.include_router(router)
    return app


app = build()


@app.middleware("http")
async def timing(request, call_next):
    import time

    start = time.monotonic()
    response = await call_next(request)
    duration.labels(getattr(request.scope.get("route"), "path", "other")).observe(
        time.monotonic() - start
    )
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse(
        {"detail": "Invalid request. Check the schema and field bounds."}, status_code=422
    )


@app.get("/metrics", include_in_schema=False)
def metrics(request: Request):
    request.state.user.require("read")
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/health")
def health():
    return {"status": "ok", "service": "aetheris-control-plane"}


@app.get("/ready")
def ready(request: Request):
    try:
        db.ready(request.app.state.engine)
    except (RuntimeError, SQLAlchemyError) as exc:
        raise HTTPException(503, "Persistence or schema unavailable") from exc
    return {"status": "ready", "database": "reachable"}


@app.get("/v1/policies")
def policies(request: Request):
    request.state.user.require("read")
    return {
        "active_policy": DEFAULT_POLICY.model_dump(),
        "policy_version": "default-v1",
        "authoritative": False,
    }


@app.post("/v1/events", status_code=201)
def ingest_event(
    request: Request,
    event: ReliabilityEvent,
    idempotency_key: Annotated[str | None, Header(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")] = None,
):
    user = request.state.user.require("ingest", event.service)
    if request.app.state.access.production and not idempotency_key:
        raise HTTPException(422, "Idempotency-Key required")
    if (
        request.app.state.access.production
        and not -300 <= db.now() - event.occurred_at.timestamp() <= 86400
    ):
        raise HTTPException(422, "Event outside ingestion window")
    with request.app.state.engine.begin() as conn:
        return {
            "accepted": True,
            "event_id": db.save_event(conn, user, event, idempotency_key or db.uid()),
        }


@app.post("/v1/releases/evaluate")
def release_evaluation(request: Request, payload: ReleaseEvaluationRequest):
    request.state.user.require("release", payload.service)
    return evaluate_release(payload)


@app.post("/v1/incidents/investigate")
def incident_investigation(request: Request, payload: InvestigationRequest):
    request.state.user.require("read", payload.service)
    return {"source": "caller_report", **investigate(payload)}


@app.post("/v1/slo/evaluate")
def slo_evaluation(request: Request, payload: SLOEvaluationRequest):
    request.state.user.require("read", payload.service)
    return evaluate_slo(payload)
