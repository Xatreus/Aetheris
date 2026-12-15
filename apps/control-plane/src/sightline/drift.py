"""Independent post-release profile observations. No raw inputs or predictions leave the runner."""

from math import log2

from fastapi import APIRouter, HTTPException, Request

from . import db, runs
from . import schema_v1 as t
from .comparison import lookup
from .schemas import DriftBatch, Label

router = APIRouter(prefix="/v2/decisions")


def divergence(a, b):
    """Jensen-Shannon divergence in bits on fixed, named bins."""
    if a.keys() != b.keys():
        raise HTTPException(409, "Profile bins changed")
    left, right = sum(a.values()), sum(b.values())
    js = 0.0
    for key in sorted(a):
        p, q = a[key] / left, b[key] / right
        mid = (p + q) / 2
        for value in (p, q):
            if value:
                js += value * log2(value / mid) / 2
    return min(1.0, max(0.0, js))


def compare(reference, batch, limits):
    current = batch.profile.model_dump()
    if reference["feature"] != current["feature"]:
        raise HTTPException(409, "Feature definition changed")
    n = sum(current["bins"].values())
    x = divergence(reference["bins"], current["bins"])
    y = divergence(reference["predictions"], current["predictions"])
    sufficient = min(n, sum(reference["bins"].values())) >= limits["min_samples"]
    accuracy = batch.correct / n if batch.correct is not None else None
    review = max(x, y) > limits["max_drift_js"] or (
        accuracy is not None and accuracy < limits["min_quality"]
    )
    return {
        "origin": batch.source,
        "samples": n,
        "input_js": x,
        "prediction_js": y,
        "quality": accuracy,
        "reference": reference,
        "current": current,
        "status": ("review" if review else "within_limits") if sufficient else "inconclusive",
    }


@router.post("/{key}/drift", status_code=201)
def observe(request: Request, key: Label, batch: DriftBatch):
    user = request.state.user.require("ingest")
    with request.app.state.engine.begin() as conn:
        record = lookup(conn, user, key)
        candidate = record.get("candidate")
        if (
            not candidate
            or record["decision"] == "inconclusive"
            or candidate["artifact_sha256"] != batch.artifact_sha256
        ):
            raise HTTPException(409, "No matching model")
        row = runs.read(conn, user, candidate["run_id"])
        if not row or row.producer != user.actor:
            raise HTTPException(403, "Only the registered producer can submit profiles")
        ref = row.manifest.get("reference")
        if not ref or "max_drift_js" not in record["policy"]:
            raise HTTPException(409, "Run needs a frozen reference profile")
        if db.digest([row.manifest, runs.observations(conn, user, row.id)]) != candidate["digest"]:
            raise HTTPException(409, "Run integrity check failed")
        result = compare(ref, batch, record["policy"])
        now = db.now()
        sample = {
            "source": "drift",
            "id": db.window_id(),
            "end": now,
            "advisory": True,
            "release": candidate["version"],
            **result,
        }
        conn.execute(
            t.windows.insert().values(
                id=sample["id"],
                tenant=user.tenant,
                service=row.service,
                created=now,
                decision_id=key,
                summary=sample,
            )
        )
        db.log(conn, user, row.service, "drift", key, window=sample["id"], digest=db.digest(sample))
        return sample
