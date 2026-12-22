"""Short-lived aggregate observations and opt-in investigation turns for a single authorized investigation."""

from typing import Annotated
from uuid import uuid4

import sqlalchemy as sa
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import db
from .migrations.versions.v002 import contexts

ConversationId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    remember: bool = False
    preferred_provider: str | None = Field(default=None, min_length=1, max_length=16)
    question: str | None = Field(default=None, min_length=1, max_length=500)
    conversation_id: ConversationId | None = None


class Forget(BaseModel):
    conversation_id: ConversationId


def scope(user, record):
    return user.tenant, user.actor, record["request"]["service"], record["id"], record["sha256"]


class StoredInvestigations:
    """Owner-scoped snapshots. Compare-and-swap prevents stale work reviving forgotten turns."""

    def __init__(self, engine, capacity=256, ttl=1800):
        self.engine, self.capacity, self.ttl = engine, capacity, ttl

    def match(self, owner, key):
        return (contexts.c.id == key) & (contexts.c.owner == db.digest(owner))

    def purge(self):
        with self.engine.begin() as conn:
            return conn.execute(contexts.delete().where(contexts.c.expires <= db.now())).rowcount

    def read(self, owner, key):
        if key is None:
            return None
        with self.engine.connect() as conn:
            row = conn.execute(
                contexts.select().where(self.match(owner, key), contexts.c.expires > db.now())
            ).first()
        if row is None:
            raise HTTPException(404, "Investigation context unavailable. Start a new run.")
        return {**row.snapshot, "revision": row.revision}

    def save(self, owner, key, prior, snapshot):
        with self.engine.begin() as conn:
            now = db.now()
            conn.execute(contexts.delete().where(contexts.c.expires <= now))
            if key:
                result = conn.execute(
                    contexts.update()
                    .where(
                        self.match(owner, key),
                        contexts.c.revision == prior["revision"],
                        contexts.c.expires > now,
                    )
                    .values(
                        snapshot=snapshot, revision=contexts.c.revision + 1, expires=now + self.ttl
                    )
                )
                if not result.rowcount:
                    raise HTTPException(409, "Investigation context changed. Start a new run.")
            else:
                key = uuid4().hex
                who = db.digest(owner)
                old = (
                    sa.select(contexts.c.id)
                    .where(contexts.c.owner == who)
                    .order_by(contexts.c.expires.desc(), contexts.c.id)
                    .offset(self.capacity - 1)
                )
                conn.execute(contexts.delete().where(contexts.c.id.in_(old)))
                conn.execute(
                    contexts.insert().values(
                        id=key, owner=who, revision=1, snapshot=snapshot, expires=now + self.ttl
                    )
                )
        return key

    def forget(self, owner, key):
        with self.engine.begin() as conn:
            conn.execute(contexts.delete().where(self.match(owner, key)))
