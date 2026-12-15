"""Tenant-scoped immutable replay observations. Never execute user code."""

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Request

from . import db
from . import schema_v1 as t
from .schemas import Batch, Label, Manifest

router = APIRouter(prefix="/v2/runs")


def read(conn, user, run_id, lock=False):
    q = t.runs.select().where(db.scoped(t.runs, user), t.runs.c.id == run_id)
    if lock:
        q = q.with_for_update()
    return conn.execute(q).mappings().first()


def owned(conn, user, run_id):
    # Serialize both append and seal, including local SQLite writers.
    if conn.dialect.name == "sqlite":
        conn.exec_driver_sql("BEGIN IMMEDIATE")
    run = read(conn, user, run_id, True)
    if not run or run.producer != user.actor:
        raise HTTPException(404, "Unknown run")
    return run


def observations(conn, user, run_id):
    # Match Python's manifest ordering regardless of database locale.
    values = conn.scalars(
        sa.select(t.results.c.value).where(db.scoped(t.results, user), t.results.c.run_id == run_id)
    )
    return sorted(values, key=lambda item: item["case_id"])


@router.post("", status_code=201)
def create(request: Request, manifest: Manifest):
    user = request.state.user.require("ingest", manifest.service)
    run_id = db.uid()
    with request.app.state.engine.begin() as conn:
        conn.execute(
            t.runs.insert().values(
                id=run_id,
                tenant=user.tenant,
                service=manifest.service,
                producer=user.actor,
                manifest=manifest.model_dump(exclude_none=True),
                created=db.now(),
                sealed=False,
                digest="",
            )
        )
        db.log(conn, user, manifest.service, "create", run_id)
    return {"run_id": run_id}


@router.post("/{run_id}/results")
def append(request: Request, run_id: Label, batch: Batch):
    user = request.state.user.require("ingest")
    with request.app.state.engine.begin() as conn:
        run = owned(conn, user, run_id)
        if run.sealed:
            raise HTTPException(409, "Run is sealed")
        allowed = set(run.manifest["cases"])
        saved = {x["case_id"]: x for x in observations(conn, user, run_id)}
        rows = []
        for item in batch.results:
            if item.case_id not in allowed:
                raise HTTPException(422, "Case outside manifest")
            data = item.model_dump(exclude_none=True)
            if item.case_id in saved:
                if saved[item.case_id] != data:
                    raise HTTPException(409, "Conflicting case result")
                continue
            saved[item.case_id] = data
            rows.append(
                {
                    "tenant": user.tenant,
                    "service": run.service,
                    "run_id": run_id,
                    "case_id": item.case_id,
                    "value": data,
                }
            )
        if rows:
            conn.execute(t.results.insert(), rows)
            db.log(conn, user, run.service, "append", run_id, added=len(rows))
        return {"recorded": len(saved), "expected": len(allowed)}


@router.post("/{run_id}/seal")
def seal(request: Request, run_id: Label):
    user = request.state.user.require("ingest")
    with request.app.state.engine.begin() as conn:
        run = owned(conn, user, run_id)
        values = observations(conn, user, run_id)
        checksum = db.digest([run.manifest, values])
        if not run.sealed:
            conn.execute(
                t.runs.update()
                .where(t.runs.c.id == run_id, db.scoped(t.runs, user))
                .values(sealed=True, digest=checksum)
            )
            db.log(conn, user, run.service, "seal", run_id, digest=checksum)
        return {
            "run_id": run_id,
            "digest": run.digest or checksum,
            "complete": len(values) == len(run.manifest["cases"]),
        }
