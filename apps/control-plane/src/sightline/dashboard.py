"""Static workspace shell. Every data endpoint enforces the authenticated scope."""

from pathlib import Path
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import Field

from . import db, vault
from . import schema_v1 as t
from .schemas import Label, Strict

router = APIRouter()
STATIC = Path(__file__).with_name("static")
PUBLIC = {
    "/apps.css",
    "/apps.js",
    "/studio.css",
    "/studio.js",
    "/releases",
    "/",
    "/dashboard",
    "/dashboard.css",
    "/dashboard.js",
}


@router.get("/apps.css", include_in_schema=False)
@router.get("/apps.js", include_in_schema=False)
@router.get("/studio.css", include_in_schema=False)
@router.get("/studio.js", include_in_schema=False)
@router.get("/releases", include_in_schema=False)
@router.get("/", include_in_schema=False)
@router.get("/dashboard", include_in_schema=False)
@router.get("/dashboard.css", include_in_schema=False)
@router.get("/dashboard.js", include_in_schema=False)
def shell(request: Request):
    name = request.url.path[1:]
    path = {"": "studio.html", "dashboard": "studio.html", "releases": "index.html"}.get(name, name)
    return FileResponse(
        STATIC / path,
        headers={
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/v2/workspace")
def workspace(request: Request, service: Label | None = None):
    user = request.state.user.require("read", service)
    d = t.decisions.c
    with request.app.state.engine.connect() as conn:
        services = list(
            conn.scalars(
                sa.select(d.service)
                .where(db.scoped(t.decisions, user))
                .distinct()
                .order_by(d.service)
                .limit(100)
            )
        )
        selected = service or (services[0] if services else None)
        query = (
            sa.select(d.id, d.created, d.evidence, d.digest)
            .where(db.scoped(t.decisions, user, selected))
            .order_by(d.created.desc(), d.id)
            .limit(40)
        )
        history = []
        for row in conn.execute(query):
            record = row.evidence
            if db.digest(record) != row.digest:
                raise HTTPException(503, "Decision integrity check failed")
            history.append(
                {
                    k: record.get(k)
                    for k in ("id", "created", "decision", "baseline", "candidate", "reasons")
                }
            )
    return {
        "services": services,
        "providers": [spec.name for spec in vault.targets(request.app.state.engine, user)],
        "service": selected,
        "decisions": history,
        "can_predict": bool(getattr(request.app.state, "classifiers", None))
        and selected == "digits"
        and not request.app.state.access.production,
        "can_sample": "release" in user.roles and bool(request.app.state.metrics_configured),
    }


class Image(Strict):
    pixels: list[Annotated[int, Field(ge=0, le=16)]] = Field(min_length=64, max_length=64)


@router.post("/v2/lab/predict")
def predict(request: Request, image: Image):
    request.state.user.require("read", "digits")
    classifiers = getattr(request.app.state, "classifiers", None)
    if request.app.state.access.production or not classifiers:
        raise HTTPException(404, "Launch the local lab to enable predictions")
    if not any(image.pixels):
        raise HTTPException(422, "Draw a digit first")
    return {
        "predictions": [
            {"version": name, "digit": int(model.predict([image.pixels])[0])}
            for name, model in classifiers.items()
        ]
    }
