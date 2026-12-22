"""One scheduled window. Never use model advice to control a rollout."""

import hashlib
import hmac
import json
import os
import re

import httpx

from . import db


def notify(event):
    url = os.getenv("AETHERIS_ALERT_URL")
    if not url:
        return
    secret = os.getenv("AETHERIS_ALERT_SECRET", "")
    target = httpx.URL(url)
    if target.scheme != "https" or not target.host or target.userinfo or len(secret) < 32:
        raise ValueError("Invalid alert destination or signing key")
    data = json.dumps(event, separators=(",", ":"), sort_keys=True).encode()
    signature = hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()
    with (
        httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as client,
        client.stream(
            "POST",
            target,
            content=data,
            headers={
                "Content-Type": "application/json",
                "X-Aetheris-Signature": "sha256=" + signature,
                "Idempotency-Key": db.digest(event),
            },
        ) as response,
    ):
        response.raise_for_status()


def inspect(api, key, require_drift=False, investigate=False):
    if not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("Invalid decision ID")
    path = "/v2/decisions/" + key
    record = api.get(path).raise_for_status().json()
    frozen = {
        k: v for k, v in record.items() if k not in ("windows", "drift", "exceptions", "sha256")
    }
    if record["id"] != key or db.digest(frozen) != record["sha256"]:
        raise ValueError("Decision mismatch")
    now = db.now()
    event = {
        "decision_id": key,
        "decision": record["decision"],
        "created": now,
        "canary": "unavailable",
        "drift": "unavailable",
        "status": "hold",
    }
    fresh = (
        all(
            0 <= now - record[side]["created"] <= record["policy"]["max_age_seconds"]
            for side in ("baseline", "candidate")
        )
        if record["decision"] == "pass"
        else False
    )
    event["replay_fresh"] = fresh
    if record["decision"] == "pass":
        window = api.post(path + "/canary", json={}, timeout=35).raise_for_status().json()
        if (
            window["release"] != record["candidate"]["version"]
            or not 0 <= db.now() - window["end"] <= 90
        ):
            raise ValueError("Invalid window")
        event.update(canary=window["status"], window=window["id"])
        observed = next((d for d in record["drift"] if d["origin"] == "observed"), None)
        if observed:
            event["drift"] = observed["status"] if 0 <= now - observed["end"] <= 600 else "stale"
        if (
            fresh
            and event["canary"] == "within_limits"
            and (event["drift"] == "within_limits" or (not require_drift and observed is None))
        ):
            event["status"] = "healthy"
    if event["status"] == "hold":
        notify(event)
        if investigate:
            report = api.post(path + "/investigate", json={}, timeout=120).raise_for_status().json()
            if report["decision_sha256"] != record["sha256"]:
                raise ValueError("Investigation mismatch")
            event["investigation"] = report
    return event
