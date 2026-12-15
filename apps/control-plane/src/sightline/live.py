"""Read only server-owned PromQL and store separate, advisory canary evidence."""

import math
import os

import httpx
from fastapi import APIRouter, HTTPException, Request
from prometheus_client import Counter

from . import db
from . import schema_v1 as t
from .comparison import lookup
from .schemas import Label

router = APIRouter(prefix="/v2/decisions")
outcomes = Counter("aetheris_canary_windows", "Canary observations", ["status"])


def query(client, expr, end):
    response = client.get("api/v1/query", params={"query": expr, "time": end})
    response.raise_for_status()
    data = response.json()
    if data.get("status") != "success" or data.get("warnings"):
        raise ValueError("partial result")
    result = data["data"]["result"]
    if len(result) != 1:
        raise ValueError("missing or ambiguous data")
    number = float(result[0]["value"][1])
    if not math.isfinite(number) or number < 0:
        raise ValueError("invalid sample")
    return number


def measure(client, record, end):
    limits = record["policy"]
    release = record["candidate"]["version"]
    service = record["request"]["service"]
    environment = record["workload"]["environment"]
    labels = f'aetheris_service="{service}",aetheris_environment="{environment}",aetheris_release="{release}"'
    requests = "aetheris_requests_total{" + labels + "}"
    errors = "aetheris_requests_total{" + labels + ',result="error"}'
    bucket = "aetheris_request_duration_milliseconds_bucket{" + labels + "}"

    def read(expr):
        return query(client, expr, end)

    def increase(series, window):
        return read(f"sum(increase({series}[{window}]))")

    if (
        end - read(f"min(timestamp({requests}))") > 45
        or end - read(f"min(timestamp({bucket}))") > 45
    ):
        return {"status": "inconclusive", "reason": "stale"}
    n = increase(requests, "5m")
    if n < limits["min_samples"]:
        return {"status": "inconclusive", "reason": "low_volume", "estimated_requests": n}
    failures = increase(errors, "5m")
    if failures > n:
        raise ValueError("inconsistent counters")
    p95 = read(f"histogram_quantile(0.95,sum by (le) (increase({bucket}[5m])))")
    rate = failures / n
    burn = rate / (1 - limits["availability_target"])
    sample = {
        "estimated_requests": n,
        "error_rate": rate,
        "p95_ms": p95,
        "burn_5m": burn,
        "status": "review"
        if rate > limits["max_error_rate"] or p95 > limits["max_p95_ms"]
        else "within_limits",
    }
    # Do not substitute a short canary for a full hour of observations.
    if read(f"min(count_over_time({requests}[1h]))") >= 660:
        total = increase(requests, "1h")
        if total >= n:
            long = increase(errors, "1h") / total / (1 - limits["availability_target"])
            sample.update(burn_1h=long, fast_burn=long >= 14.4 and burn >= 14.4)
            if sample["fast_burn"]:
                sample["status"] = "review"
    return sample


def metrics_backend(user, production):
    backend = os.getenv("AETHERIS_PROMETHEUS_URL", "")
    tenant = os.getenv("AETHERIS_METRICS_TENANT", "local")
    if production and not os.getenv("AETHERIS_METRICS_TENANT"):
        raise HTTPException(503, "A tenant-specific backend is required")
    if tenant != user.tenant or not backend:
        raise HTTPException(503, "No private metrics backend configured for this tenant")
    if production and not backend.startswith("https://"):
        raise HTTPException(503, "Private TLS backend required")
    return backend


@router.post("/{key}/canary")
def capture(request: Request, key: Label):
    user = request.state.user.require("release")
    engine = request.app.state.engine
    with engine.connect() as conn:
        record = lookup(conn, user, key)
    if record["decision"] == "inconclusive" or "candidate" not in record:
        raise HTTPException(409, "No comparable replay")
    backend = metrics_backend(user, request.app.state.access.production)
    end = db.now()
    try:
        with httpx.Client(base_url=backend, timeout=3, trust_env=False) as client:
            result = measure(client, record, end)
    except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError):
        result = {"status": "inconclusive", "reason": "telemetry_unavailable"}
    service = record["request"]["service"]
    snapshot = {
        "id": db.window_id(),
        "source": "prometheus",
        "start": end - 300,
        "end": end,
        "advisory": True,
        "release": record["candidate"]["version"],
        **result,
    }
    with engine.begin() as conn:
        conn.execute(
            t.windows.insert().values(
                id=snapshot["id"],
                tenant=user.tenant,
                service=service,
                created=end,
                decision_id=key,
                summary=snapshot,
            )
        )
        db.log(
            conn, user, service, "canary", key, window=snapshot["id"], digest=db.digest(snapshot)
        )
    outcomes.labels(snapshot["status"]).inc()
    return snapshot
