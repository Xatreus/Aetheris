"""Per-workload identities, authenticated before any application request body is read."""

import hashlib
import json
import os
import re
from dataclasses import dataclass

from fastapi import HTTPException

from .db import admit

ROLES = frozenset({"ingest", "release", "policy", "read", "agent"})
LABEL = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$"


@dataclass(frozen=True)
class Principal:
    tenant: str
    actor: str
    service: str | None
    roles: frozenset[str]

    def require(self, role, service=None):
        if role not in self.roles or (service and self.service and service != self.service):
            raise HTTPException(403, "Outside authorized scope")
        return self


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate identity")
    return obj


class Access:
    def __init__(self, engine):
        mode = os.getenv("AETHERIS_MODE", "local")
        if mode not in {"local", "production"}:
            raise RuntimeError("Invalid AETHERIS_MODE")
        self.production = mode == "production"
        self.limit = int(os.getenv("AETHERIS_RPM", "600"))
        if not 1 <= self.limit <= 100000:
            raise RuntimeError("Invalid quota")
        raw = os.getenv("AETHERIS_IDENTITIES")
        self.users = {}
        try:
            config = json.loads(raw, object_pairs_hook=unique) if raw is not None else {}
            if not isinstance(config, dict) or (
                not config and (self.production or raw is not None)
            ):
                raise ValueError()
            for key, data in config.items():
                names = [data[k] for k in ("tenant", "actor", "service")]
                roles = data["roles"]
                if not (
                    re.fullmatch("[0-9a-f]{64}", key)
                    and all(re.fullmatch(LABEL, n) for n in names)
                    and isinstance(roles, list)
                    and roles
                    and set(roles) <= ROLES
                ):
                    raise ValueError()
                if self.production and any(
                    (u.tenant, u.actor, u.service) == tuple(names) and u.roles != frozenset(roles)
                    for u in self.users.values()
                ):
                    raise ValueError()
                if self.production and len(set(roles) - {"read"}) > 1:
                    raise ValueError()
                self.users[key] = Principal(*names, frozenset(roles))
        except (ValueError, KeyError, TypeError):
            raise RuntimeError("Invalid AETHERIS_IDENTITIES") from None
        if self.production and engine.dialect.name != "postgresql":
            raise RuntimeError("Production requires PostgreSQL")

    def authenticate(self, request):
        if self.production and request.url.scheme != "https":
            raise HTTPException(400, "HTTPS required")
        if not self.users:
            return Principal("local", "local", None, ROLES)
        header = request.headers.getlist("authorization")
        token = (
            header[0].removeprefix("Bearer ")
            if len(header) == 1 and header[0].startswith("Bearer ")
            else ""
        )
        user = self.users.get(hashlib.sha256(token.encode()).hexdigest())
        if not user or not 32 <= len(token) <= 256:
            raise HTTPException(
                401, "Bearer identity required", headers={"WWW-Authenticate": "Bearer"}
            )
        admit(request.app.state.engine, user.tenant, self.limit)
        return user
