"""Encrypted storage, bound to the authenticated principal and item identity."""

import json
import os
import threading
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from . import db, providers
from .migrations.versions.v003 import items

_key_lock = threading.Lock()


def owner(user):
    return db.digest([user.tenant, user.actor, user.service])


def cipher(create=False):
    try:
        key = os.getenv("AETHERIS_VAULT_KEY")
        if key:
            return Fernet(key.encode("ascii"))
        if os.getenv("AETHERIS_MODE", "local") != "local":
            raise ValueError
        path = Path(".aetheris-private/key")
        with _key_lock:
            if create and not path.exists():
                path.parent.mkdir(mode=0o700, exist_ok=True)
                try:
                    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                except FileExistsError:
                    pass
                else:
                    with os.fdopen(fd, "wb") as file:
                        file.write(Fernet.generate_key())
            return Fernet(path.read_bytes())
    except (OSError, ValueError):
        raise HTTPException(
            503, "Workspace storage is locked. Check the server vault key."
        ) from None


def save(engine, user, kind, uid, value):
    who = owner(user)
    payload = json.dumps([who, kind, uid, value], ensure_ascii=False).encode()
    if len(payload) > 512000:
        raise HTTPException(413, "Save fewer cases or shorter responses.")
    encrypted = cipher(create=True).encrypt(payload)
    fields = {"created": db.now(), "ciphertext": encrypted}
    with engine.begin() as conn:
        stmt = db.insert(conn, items).values(owner=who, kind=kind, id=uid, **fields)
        conn.execute(
            stmt.on_conflict_do_update(index_elements=["owner", "kind", "id"], set_=fields)
        )


def read(engine, user, kind, uid=None, limit=100):
    who = owner(user)
    query = items.select().filter_by(owner=who, kind=kind)
    if uid:
        query = query.where(items.c.id == uid)
    with engine.connect() as conn:
        rows = list(conn.execute(query.order_by(items.c.created.desc(), items.c.id).limit(limit)))
    if not rows:
        return {}
    box = cipher()
    data = {}
    for row in rows:
        try:
            principal, category, key, value = json.loads(box.decrypt(row.ciphertext))
            if (principal, category, key) != (who, kind, row.id):
                raise InvalidToken
            data[key] = (row.created, value)
        except (InvalidToken, ValueError):
            raise HTTPException(
                503, "Cannot unlock saved data. Restore the original vault key."
            ) from None
    return data


def remove(engine, user, kind, uid):
    with engine.begin() as conn:
        result = conn.execute(
            items.delete().where(
                items.c.owner == owner(user), items.c.kind == kind, items.c.id == uid
            )
        )
        if not result.rowcount:
            raise HTTPException(404, "No matching item in this workspace.")


def resolve(engine, user):
    if "agent" not in user.roles:
        return {}, []
    personal = read(engine, user, "provider")
    shared = {spec.name: spec for spec in providers.available(user)}
    targets = []
    for name in providers.order():
        if name in personal:
            spec = providers.build(name, **personal[name][1])
        else:
            spec = shared.get(name)
        if spec:
            targets.append(spec)
    return personal, targets


def targets(engine, user):
    return resolve(engine, user)[1]
