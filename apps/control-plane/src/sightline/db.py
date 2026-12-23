import hashlib
import json
import os
import time
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from fastapi import HTTPException

from . import schema_v1 as t
from .migrations.versions.v002 import contexts
from .migrations.versions.v003 import items
from .migrations.versions.v004 import jobs, reports


def database():
    url = os.getenv("DATABASE_URL", "sqlite:///./sightline.db")
    options = {"check_same_thread": False, "timeout": 10} if url.startswith("sqlite") else {}
    return sa.create_engine(url, pool_pre_ping=True, connect_args=options)


def migrate(engine):
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).with_name("migrations")))
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(71358621)"))
        config.attributes["connection"] = conn
        command.upgrade(config, "head")


def ready(engine):
    with engine.connect() as conn:
        if MigrationContext.configure(conn).get_current_heads() != ("004",):
            raise RuntimeError("schema revision")
        for table in [*t.metadata.sorted_tables, contexts, items, jobs, reports]:
            conn.execute(table.select().limit(0))


def now():
    return int(time.time())


def uid():
    return uuid4().hex


def window_id():
    """Order snapshots captured in the same second without discarding UUID entropy."""
    return f"{time.time_ns():020d}{uid()}"


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def scoped(table, user, service=None):
    clause = table.c.tenant == user.tenant
    if user.service:
        clause &= table.c.service == user.service
    if service:
        clause &= table.c.service == service
    return clause


def log(conn, user, service, action, subject, **detail):
    conn.execute(
        t.audit.insert().values(
            id=uid(),
            tenant=user.tenant,
            service=service,
            actor=user.actor,
            created=now(),
            action=action,
            subject=subject,
            detail=detail,
        )
    )


def insert(conn, table):
    if conn.dialect.name == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        from sqlalchemy.dialects.postgresql import insert
    return insert(table)


def admit(engine, tenant, limit):
    q = t.quotas
    minute = now() // 60
    with engine.begin() as conn:
        stmt = insert(conn, q).values(tenant=tenant, minute=minute, used=1)
        stmt = stmt.on_conflict_do_update(
            index_elements=[q.c.tenant],
            set_={"minute": minute, "used": sa.case((q.c.minute != minute, 1), else_=q.c.used + 1)},
            where=sa.or_(q.c.minute != minute, q.c.used < limit),
        ).returning(q.c.used)
        if conn.scalar(stmt) is None:
            raise HTTPException(
                429, "Tenant quota exceeded", headers={"Retry-After": str(60 - now() % 60)}
            )


def save_event(conn, user, event, key):
    data = event.model_dump(mode="json", exclude_unset=True)
    checksum = digest(data)
    values = {"tenant": user.tenant, "producer": user.actor, "event_key": key}
    stmt = (
        insert(conn, t.events)
        .values(
            **values,
            id=uid(),
            service=event.service,
            created=now(),
            digest=checksum,
            payload=event.model_dump(mode="json"),
        )
        .on_conflict_do_nothing()
    )
    conn.execute(stmt)
    row = conn.execute(sa.select(t.events.c.id, t.events.c.digest).filter_by(**values)).one()
    if row.digest != checksum:
        raise HTTPException(409, "Idempotency key already used for different content")
    return row.id
