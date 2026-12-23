"""Encrypted, scoped evaluations with a database-backed schedule and fenced workers."""

import asyncio
import json
import logging
import os
import threading
from contextlib import asynccontextmanager
from typing import Literal

import sqlalchemy as sa
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, HTTPException, Request
from prometheus_client import Counter
from pydantic import Field, SecretStr

from . import app_target, autopilot, db, studio, vault
from .migrations.versions.v004 import jobs, reports
from .schemas import Strict
from .security import ROLES, Principal

router = APIRouter(prefix="/v2/studio/apps")
log = logging.getLogger(__name__)
outcomes = Counter("aetheris_app_runs", "Finished app evaluations", ["outcome"])
for label in ("failed", "regression", "attention", "clear"):
    outcomes.labels(label)
LEASE = 100


class Application(Strict):
    url: str = Field(min_length=10, max_length=500)
    description: str = Field(min_length=10, max_length=4000)
    test_instructions: str = Field(default="", max_length=1000)
    field: str = Field(default="message", pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,49}$")
    path: str = Field(default="", pattern=r"^[a-zA-Z0-9_.-]{0,128}$")
    model: str = Field(default="", pattern=r"^[@a-zA-Z0-9_./:-]{0,160}$")
    key: SecretStr = SecretStr("")
    auth: Literal["bearer", "api_key"] = "bearer"
    size: Literal[6, 24, 60, 120, 200] = 24
    interval: Literal[0, 1, 24, 168] = 0
    authorized: Literal[True]


class Action(Strict):
    command: Literal["stop", "run", "schedule", "credential"]
    description: str | None = Field(default=None, min_length=10, max_length=4000)
    interval: Literal[0, 1, 24, 168] = 0
    key: SecretStr = SecretStr("")


def scope(request):
    engine, user = studio.scope(request, "agent")
    user.require("read")
    return engine, user, vault.owner(user)


def pack(uid, who, state):
    return vault.cipher(create=True).encrypt(
        json.dumps([uid, who, state], ensure_ascii=False).encode()
    )


def unpack(row, identity=None):
    try:
        uid, who, state = json.loads(vault.cipher().decrypt(row.payload))
        if uid != (identity or row.id) or who != row.owner:
            raise InvalidToken
        return state
    except (ValueError, InvalidToken):
        raise HTTPException(503, "Unable to unlock evaluation data. Check the vault key.") from None


def public(row, state, details=False):
    config = state["config"]
    interval = config["interval"]
    result = {
        "id": row.id,
        "revision": row.revision,
        "phase": row.phase,
        "updated": row.updated,
        "url": config["url"],
        "size": config["size"],
        "interval": interval,
        "next": row.due if row.phase in {"completed", "failed"} else None,
        "number": state["number"],
        "error": state["error"],
        "stats": autopilot.stats(state),
    }
    if details:
        result.update(
            {
                k: state[k]
                for k in (
                    "plan",
                    "cases",
                    "results",
                    "started",
                    "finished",
                    "summary",
                    "attempts",
                    "history",
                )
            }
        )
        result["description"] = config["description"]
        result["test_instructions"] = config.get("test_instructions", "")
        result["baseline"] = state["baseline"]
        result["prior_answers"] = state["prior_answers"]
        result["has_key"] = bool(config["key"])
        result["model"] = config["model"]
    return result


def get(engine, who, uid):
    with engine.connect() as conn:
        row = conn.execute(jobs.select().filter_by(owner=who, id=uid)).first()
    if not row:
        raise HTTPException(404, "App not found.")
    return row


def credential(secret):
    value = secret.get_secret_value().strip()
    if value and (
        not 8 <= len(value) <= 1024
        or not value.isascii()
        or not all(32 < ord(c) < 127 for c in value)
    ):
        raise HTTPException(422, "Check the app credential format.")
    return value


@router.post("", status_code=202)
def connect(request: Request, data: Application):
    engine, user, who = scope(request)
    app_target.validate(data.url, user, request.app.state.access.production)
    if data.field in {"model", "stream"} or len(data.description.strip()) < 10:
        raise HTTPException(422, "Describe the app's behavior and choose a valid input field.")
    targets = vault.targets(engine, user)
    if not targets:
        raise HTTPException(409, "Connect a provider first.")
    config = data.model_dump(exclude={"key", "authorized"})
    studio.safe(request, config, targets)
    key = credential(data.key)
    if key and key in json.dumps(config):
        raise HTTPException(422, "Only use the credential field for the app key.")
    if key and key == request.headers.get("authorization", "").removeprefix("Bearer "):
        raise HTTPException(422, "Use a separate test app credential.")
    config["key"] = key
    config["identity"] = [user.tenant, user.actor, user.service]
    config["local"] = not request.app.state.access.users
    state = autopilot.fresh(config)
    uid = db.uid()
    encrypted = pack(uid, who, state)
    with engine.begin() as conn:
        for slot in range(10):
            stmt = db.insert(conn, jobs).values(
                id=uid,
                owner=who,
                slot=slot,
                revision=1,
                due=db.now(),
                phase="planning",
                updated=db.now(),
                payload=encrypted,
            )
            if conn.scalar(stmt.on_conflict_do_nothing().returning(jobs.c.id)):
                return {"id": uid}
    raise HTTPException(409, "Remove an app to make space. This workspace holds ten apps.")


@router.get("")
def listing(request: Request):
    engine, _, who = scope(request)
    with engine.connect() as conn:
        rows = list(
            conn.execute(jobs.select().filter_by(owner=who).order_by(jobs.c.updated.desc()))
        )
    return [public(row, unpack(row)) for row in rows]


@router.get("/{uid}")
def detail(request: Request, uid: str, revision: int | None = None):
    engine, _, who = scope(request)
    row = get(engine, who, uid)
    if row.revision == revision:
        return {"unchanged": True}
    return public(row, unpack(row), True)


@router.get("/{uid}/reports/{number}")
def report(request: Request, uid: str, number: int):
    engine, _, who = scope(request)
    with engine.connect() as conn:
        record = conn.execute(reports.select().filter_by(app=uid, number=number, owner=who)).first()
    if record is None:
        raise HTTPException(404, "Report not found.")
    return unpack(record, f"{uid}/{number}")


def restart(state):
    if state["finished"] and state["summary"]:
        for row in state["results"]:
            if row.get("status") in ("pass", "fail"):
                state["baseline"][str(row["id"])] = row["status"]
                state["prior_answers"][str(row["id"])] = {
                    "text": row["answer"],
                    "run": state["number"],
                }
    state = autopilot.fresh(state["config"], state)
    phase = (
        "planning"
        if not state["plan"]
        else ("generating" if len(state["cases"]) < state["config"]["size"] else "testing")
    )
    return phase, state


def write(engine, row, state, phase, due):
    with engine.begin() as conn:
        stmt = jobs.update().where(
            jobs.c.id == row.id, jobs.c.owner == row.owner, jobs.c.revision == row.revision
        )
        result = conn.execute(
            stmt.values(
                payload=pack(row.id, row.owner, state),
                phase=phase,
                due=due,
                revision=row.revision + 1,
                updated=db.now(),
            )
        )
        if result.rowcount != 1:
            return False
        if phase == "completed" and row.phase in autopilot.STAGES:
            snapshot = public(row, state, True)
            snapshot.update(phase="completed", updated=state["finished"], next=None)
            number = state["number"]
            conn.execute(
                reports.insert().values(
                    app=row.id,
                    owner=row.owner,
                    number=number,
                    payload=pack(f"{row.id}/{number}", row.owner, snapshot),
                )
            )
            keep = [h["run"] for h in state["history"][:10]]
            conn.execute(
                reports.delete().where(reports.c.app == row.id, reports.c.number.not_in(keep))
            )
        return True


@router.post("/{uid}")
def action(request: Request, uid: str, options: Action):
    engine, user, who = scope(request)
    row = get(engine, who, uid)
    state = unpack(row)
    config = state["config"]
    phase, due = row.phase, row.due
    if options.command == "stop":
        config["interval"] = 0
        if phase in autopilot.STAGES:
            phase = "stopped"
            state["finished"] = db.now()
        due = None
    elif phase in autopilot.STAGES:
        raise HTTPException(409, "This run is active. Wait for completion or stop it first.")
    elif options.command == "run":
        targets = vault.targets(engine, user)
        if not targets:
            raise HTTPException(409, "Connect a provider first.")
        phase, state = restart(state)
        if options.description is not None and options.description != config["description"]:
            description = options.description.strip()
            studio.safe(request, description, targets)
            if len(description) < 10 or studio.contains_secret(description, targets, config["key"]):
                raise HTTPException(422, "Describe the app without including credentials.")
            config["description"] = description
            # Keep the exact inputs and archived reports. The old verdicts and generated
            # expectations used different requirements and cannot be compared directly.
            state.update(plan=None, baseline={}, prior_answers={})
            state["cases"] = [{**c, "expected": ""} for c in state["cases"]]
            phase = "planning"
        due = db.now()
    elif options.command == "credential":
        key = credential(options.key)
        if key and key == request.headers.get("authorization", "").removeprefix("Bearer "):
            raise HTTPException(422, "Use a separate test app credential.")
        config["key"] = key
    else:
        config["interval"] = options.interval
        due = db.now() + options.interval * 3600 if options.interval else None
    if not write(engine, row, state, phase, due):
        raise HTTPException(409, "The run just advanced. Refresh and try again.")
    return {"ok": True}


@router.delete("/{uid}")
def remove(request: Request, uid: str):
    engine, _, who = scope(request)
    with engine.begin() as conn:
        conn.execute(reports.delete().where(reports.c.app == uid, reports.c.owner == who))
        row = conn.execute(jobs.delete().where(jobs.c.owner == who, jobs.c.id == uid))
        if not row.rowcount:
            raise HTTPException(404, "App not found.")
    return {"removed": True}


def claim(engine):
    """Compare-and-swap a single due step. Never hold a connection during external I/O."""
    now = db.now()
    with engine.begin() as conn:
        ref = conn.execute(
            sa.select(jobs.c.id, jobs.c.revision)
            .where(jobs.c.due <= now)
            .order_by(jobs.c.due, jobs.c.updated, jobs.c.id)
            .limit(1)
        ).first()
        if not ref:
            return None
        return conn.execute(
            jobs.update()
            .where(jobs.c.id == ref.id, jobs.c.revision == ref.revision, jobs.c.due <= now)
            .values(revision=ref.revision + 1, due=now + LEASE)
            .returning(*jobs.c)
        ).first()


def identity(access, row, config):
    if not access.users and config["local"] and not access.production:
        users = [Principal("local", "local", None, ROLES)]
    elif not config["local"]:
        users = access.users.values()
    else:
        users = []
    for u in users:
        if (
            vault.owner(u) == row.owner
            and [u.tenant, u.actor, u.service] == config["identity"]
            and {"agent", "read"} <= u.roles
        ):
            return u
    raise autopilot.Unavailable("Workspace access changed. Restore the authorized identity.")


def step(engine, access):
    row = claim(engine)
    if not row:
        return False
    state = unpack(row)
    phase = row.phase
    if phase not in autopilot.STAGES:
        phase, state = restart(state)
    config = state["config"]
    due = db.now()
    try:
        user = identity(access, row, config)
        app_target.destination(config["url"], user, access.production)
        targets = vault.targets(engine, user)
        phase = autopilot.advance(phase, state, targets, user, access.production)
        state["error"] = ""
        state["retries"] = 0
        due = db.now()
    except (autopilot.Unavailable, app_target.TargetError, HTTPException) as exc:
        state["error"] = (
            str(exc) if not isinstance(exc, HTTPException) else "Workspace key unavailable."
        )
        if state["error"].startswith("No provider") and state["retries"] < 2:
            state["retries"] += 1
            due = db.now() + 65 * state["retries"]
            state["error"] += " Retrying automatically."
        else:
            phase = "failed"
    except Exception:  # noqa: BLE001 - keep the worker alive without logging user content
        log.error("Evaluation step failed during %s", phase)
        phase = "failed"
        state["error"] = "Internal evaluation error. Inspect server health before retrying."
    if phase in {"completed", "failed"}:
        state["finished"] = db.now()
        due = db.now() + config["interval"] * 3600 if config["interval"] else None
    if write(engine, row, state, phase, due) and phase in {"completed", "failed"}:
        counts = autopilot.stats(state)
        outcome = (
            "failed"
            if phase == "failed"
            else (
                "regression"
                if counts["regressions"]
                else "attention"
                if counts["fail"] + counts["uncertain"] + counts["error"]
                else "clear"
            )
        )
        outcomes.labels(outcome).inc()
    return True


def worker(engine, access, stop):
    while not stop.is_set():
        try:
            worked = step(engine, access)
            stop.wait(0.15 if worked else 1)
        except Exception:  # noqa: BLE001 - back off on storage or worker errors
            log.error("App evaluation worker unavailable. Check migrations, vault and database.")
            stop.wait(5)


@asynccontextmanager
async def background(engine, access):
    if os.getenv("AETHERIS_EVALUATOR", "on") == "off":
        yield
        return
    stop = threading.Event()
    thread = threading.Thread(
        target=worker, args=(engine, access, stop), name="aetheris-evaluator", daemon=True
    )
    thread.start()
    try:
        yield
    finally:
        stop.set()
        await asyncio.to_thread(thread.join, 85)
