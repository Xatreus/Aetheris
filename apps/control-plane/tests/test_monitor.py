import hashlib
import hmac
import json

import httpx
import pytest

from sightline import db, monitor


@pytest.mark.parametrize(
    "status,drift,require,healthy",
    [
        ("within_limits", None, False, True),
        ("within_limits", None, True, False),
        ("within_limits", "review", False, False),
        ("within_limits", "within_limits", True, True),
        ("review", "within_limits", True, False),
        ("inconclusive", "within_limits", True, False),
        ("within_limits", "stale", True, False),
        ("within_limits", "expired", False, False),
    ],
)
def test_monitor(monkeypatch, status, drift, require, healthy):
    key = "a" * 32
    frozen = {
        "id": key,
        "decision": "pass",
        "baseline": {"created": db.now()},
        "policy": {"max_age_seconds": 86400},
        "candidate": {"version": "v1", "created": db.now()},
    }
    if drift == "expired":
        frozen["baseline"]["created"] -= 90000
        drift = None
    observed = (
        [
            {
                "origin": "observed",
                "status": "within_limits" if drift == "stale" else drift,
                "end": db.now() - (800 if drift == "stale" else 0),
            }
        ]
        if drift
        else []
    )
    record = {
        **frozen,
        "sha256": db.digest(frozen),
        "drift": [{"origin": "controlled_shift", "status": "review"}, *observed],
    }

    def fake(req):
        if req.method == "GET":
            return httpx.Response(200, json=record)
        if req.url.path.endswith("investigate"):
            return httpx.Response(200, json={"decision_sha256": record["sha256"]})
        return httpx.Response(
            200, json={"release": "v1", "id": "w1", "end": db.now(), "status": status}
        )

    events = []
    monkeypatch.setattr(monitor, "notify", lambda event: events.append(event.copy()))
    with httpx.Client(base_url="https://test", transport=httpx.MockTransport(fake)) as api:
        result = monitor.inspect(api, key, require, True)
        assert (result["status"] == "healthy") == healthy
        assert bool(events) != healthy
        assert ("investigation" in result) != healthy
        record["decision"] = "block"
        with pytest.raises(ValueError):
            monitor.inspect(api, key)


def test_signed_alert(monkeypatch):
    monkeypatch.setenv("AETHERIS_ALERT_URL", "https://alerts.invalid/hold")
    monkeypatch.setenv("AETHERIS_ALERT_SECRET", "x" * 32)
    event = {"decision": "hold"}
    sent = []

    def fake(self, req):
        assert "authorization" not in req.headers
        signature = hmac.new(b"x" * 32, req.content, hashlib.sha256).hexdigest()
        assert req.headers["X-Aetheris-Signature"] == "sha256=" + signature
        sent.append(json.loads(req.content))
        return httpx.Response(200)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fake)
    monitor.notify(event)
    assert sent == [event]
    monkeypatch.setenv("AETHERIS_ALERT_URL", "http://alerts.invalid")
    with pytest.raises(ValueError):
        monitor.notify(event)
