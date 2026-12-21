"""Short-lived aggregate observations for a single authorized investigation."""

import time
from collections import OrderedDict
from threading import Lock
from typing import Annotated
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

ConversationId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    remember: bool = False
    conversation_id: ConversationId | None = None


class Forget(BaseModel):
    conversation_id: ConversationId


def scope(user, record):
    return user.tenant, user.actor, record["request"]["service"], record["id"], record["sha256"]


class Investigations:
    """Never retain raw observations, model prose, request bodies or credentials."""

    def __init__(self, capacity=256, ttl=1800):
        self.capacity = capacity
        self.ttl = ttl
        self.entries = OrderedDict()
        self.lock = Lock()

    def _purge(self):
        now = time.monotonic()
        while self.entries and next(iter(self.entries.values()))[0] <= now:
            self.entries.popitem(last=False)

    def read(self, owner, key):
        if not key:
            return None
        with self.lock:
            self._purge()
            item = self.entries.get((owner, key))
            if not item:
                raise HTTPException(404, "Investigation context unavailable. Start a new run.")
            return item[1]

    def save(self, owner, key, prior, signals):
        with self.lock:
            self._purge()
            if key:
                item = self.entries.get((owner, key))
                if not item or item[1] is not prior:
                    raise HTTPException(409, "Investigation context changed. Start a new run.")
                del self.entries[owner, key]
            else:
                key = uuid4().hex
            self.entries[owner, key] = (time.monotonic() + self.ttl, signals.copy())
            while len(self.entries) > self.capacity:
                self.entries.popitem(last=False)
            return key

    def forget(self, owner, key):
        with self.lock:
            self.entries.pop((owner, key), None)
