"""Freeze replay evidence independently of subsequent policy changes."""

from collections import Counter
from decimal import Decimal

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query, Request

from . import __version__, db, runs
from . import schema_v1 as t
from .schemas import ExceptionNote, Label, Limits, Pair
from .statistics import quality

router = APIRouter(prefix="/v2")


def active(conn, user, service):
    row = (
        conn.execute(
            t.policies.select()
            .where(db.scoped(t.policies, user, service))
            .order_by(t.policies.c.id.desc())
            .limit(1)
        )
        .mappings()
        .first()
    )
    if not row:
        return Limits().model_dump()
    if row.digest != db.digest(row.config):
        raise HTTPException(503, "Policy verification failed")
    return Limits.model_validate(row.config).model_dump()


@router.post("/policies/{service}", status_code=201)
def publish(request: Request, service: Label, limits: Limits):
    user = request.state.user.require("policy", service)
    data = limits.model_dump()
    checksum = db.digest(data)
    with request.app.state.engine.begin() as conn:
        conn.execute(
            t.policies.insert().values(
                tenant=user.tenant, service=service, created=db.now(), config=data, digest=checksum
            )
        )
        db.log(conn, user, service, "publish", checksum)
    return {"policy_sha256": checksum, "limits": data}


def summarize(row, values):
    n = len(values)
    times = sorted(r["latency_ms"] for r in values)
    failures = sum(r["outcome"] != "ok" for r in values)
    quality = sum(Decimal(str(r["quality"])) for r in values)
    usage = {}
    for field, key in [("tokens", "total_tokens"), ("cost_usd", "cost_usd")]:
        if all(field in r for r in values):
            total = sum(Decimal(str(r[field])) for r in values)
            usage[key] = int(total) if field == "tokens" else float(total)
    return {
        **usage,
        "max_ms": times[-1],
        "p99_ms": times[(99 * n - 1) // 100],
        "timeouts": sum(r["outcome"] == "timeout" for r in values),
        "run_id": row.id,
        "digest": row.digest,
        "created": row.created,
        "producer": row.producer,
        "model": row.manifest.get("model"),
        "artifact_sha256": row.manifest["artifact_sha256"],
        "version": row.manifest["version"],
        "samples": n,
        "p95_ms": times[(95 * n - 1) // 100],
        "failures": failures,
        "error_rate": failures / n,
        "quality": float(quality / n),
    }


def compare(conn, user, pair, now, limits):
    summaries = []
    batches = []
    manifests = []
    for run_id in (pair.baseline_run_id, pair.candidate_run_id):
        row = runs.read(conn, user, run_id)
        if not row or row.service != pair.service:
            return {"decision": "inconclusive", "reasons": ["unknown_run"]}
        manifest = row.manifest
        observations = runs.observations(conn, user, run_id)
        if not row.sealed or [r["case_id"] for r in observations] != manifest["cases"]:
            return {"decision": "inconclusive", "reasons": ["incomplete_run"]}
        if not 0 <= now - row.created <= limits["max_age_seconds"]:
            return {"decision": "inconclusive", "reasons": ["stale_run"]}
        if db.digest([manifest, observations]) != row.digest:
            return {"decision": "inconclusive", "reasons": ["invalid_digest"]}
        batches.append(observations)
        summaries.append(summarize(row, observations))
        manifests.append(
            {
                k: v
                for k, v in manifest.items()
                if k not in ("version", "artifact_sha256", "reference", "model")
            }
        )

    baseline, candidate = summaries
    if (
        manifests[0] != manifests[1]
        or baseline["version"] == candidate["version"]
        or (baseline["artifact_sha256"] == candidate["artifact_sha256"])
    ):
        return {"decision": "inconclusive", "reasons": ["incompatible_runs"]}
    details = {
        "baseline": baseline,
        "candidate": candidate,
        "workload": {k: v for k, v in manifests[0].items() if k not in ("cases", "critical_cases")},
        "cases_sha256": db.digest(manifests[0]["cases"]),
    }
    if candidate["samples"] < limits["min_samples"] or baseline["p95_ms"] <= 0:
        return {**details, "decision": "inconclusive", "reasons": ["insufficient_evidence"]}

    required = set(limits["required_cases"])
    if required - set(manifests[0]["cases"]):
        return {**details, "decision": "inconclusive", "reasons": ["missing_required_case"]}
    critical = required.union(manifests[0].get("critical_cases", []))
    issues = []
    categories = Counter()
    failed = regressions = 0
    for a, b in zip(*batches, strict=True):
        regression = b["quality"] < a["quality"]
        regressions += regression
        hard = b["case_id"] in critical and (b["quality"] < 1 or b["outcome"] != "ok")
        failed += hard
        if b["quality"] < 1:
            category = b.get("failure") or (b["outcome"] if b["outcome"] != "ok" else "mismatch")
            categories[category] += 1
            issues.append(
                {
                    "case_id": b["case_id"],
                    "critical": hard,
                    "category": category,
                    "baseline": a["quality"],
                    "candidate": b["quality"],
                }
            )
    issues.sort(key=lambda r: (not r["critical"], r["candidate"] - r["baseline"]))
    details["edge_cases"] = {
        "critical": len(critical),
        "failed": failed,
        "regressions": regressions,
        "categories": dict(categories),
        "examples": issues[:20],
    }
    report, reason = quality(*batches, limits)
    details["quality_analysis"] = report
    if reason:
        return {**details, "decision": "inconclusive", "reasons": [reason]}
    overall = report["overall"]
    ceiling = Decimal(str(baseline["p95_ms"])) * (1 + Decimal(str(limits["max_p95_increase"])))
    checks = {
        "p95_absolute": candidate["p95_ms"] <= limits["max_p95_ms"],
        "p95_regression": Decimal(str(candidate["p95_ms"])) <= ceiling,
        "error_rate": candidate["error_rate"] <= limits["max_error_rate"],
        "quality": candidate["quality"] >= limits["min_quality"],
        "quality_drop": overall["delta"] >= -limits["max_quality_drop"],
        "relative_quality": overall["relative_loss"] is None
        or overall["relative_loss"] <= limits["max_relative_quality_loss"],
        "cohort_quality": not any(group["regressed"] for group in report["cohorts"]),
    }
    if critical:
        checks["critical_cases"] = failed == 0
    for name, key, metric in [
        ("tokens", "max_total_tokens", "total_tokens"),
        ("cost", "max_cost_usd", "cost_usd"),
        ("max_latency", "max_latency_ms", "max_ms"),
    ]:
        if limits[key] is not None:
            if metric not in candidate:
                return {**details, "decision": "inconclusive", "reasons": ["missing_" + name]}
            checks[name] = candidate[metric] <= limits[key]
    if limits["max_regressions"] is not None:
        checks["regression_count"] = regressions <= limits["max_regressions"]
    reasons = [name for name, passed in checks.items() if not passed]
    return {
        **details,
        "checks": checks,
        "reasons": reasons,
        "delta": {k: candidate[k] - baseline[k] for k in ("p95_ms", "quality", "error_rate")},
        "p95_increase": candidate["p95_ms"] / baseline["p95_ms"] - 1,
        "decision": "block" if reasons else "pass",
    }


@router.post("/releases/evaluate")
def evaluate(request: Request, pair: Pair):
    user = request.state.user.require("release", pair.service)
    with request.app.state.engine.begin() as conn:
        limits = active(conn, user, pair.service)
        now = db.now()
        key = db.uid()
        evidence = {
            "id": key,
            "actor": user.actor,
            "created": now,
            "engine": __version__,
            "request": pair.model_dump(),
            "policy": limits,
            "policy_sha256": db.digest(limits),
            **compare(conn, user, pair, now, limits),
        }
        checksum = db.digest(evidence)
        conn.execute(
            t.decisions.insert().values(
                tenant=user.tenant,
                service=pair.service,
                id=key,
                created=now,
                verdict=evidence["decision"],
                evidence=evidence,
                digest=checksum,
            )
        )
        db.log(conn, user, pair.service, "evaluate", key, digest=checksum)
        return {**evidence, "sha256": checksum}


def lookup(conn, user, key):
    row = (
        conn.execute(
            t.decisions.select().where(db.scoped(t.decisions, user), t.decisions.c.id == key)
        )
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(404, "Unknown decision")
    if db.digest(row.evidence) != row.digest:
        raise HTTPException(503, "Evidence verification failed")
    return {**row.evidence, "sha256": row.digest}


@router.get("/decisions/{key}")
def detail(request: Request, key: Label):
    user = request.state.user.require("read")
    with request.app.state.engine.connect() as conn:
        result = lookup(conn, user, key)

        def snapshots(source):
            return list(
                conn.scalars(
                    sa.select(t.windows.c.summary)
                    .where(
                        db.scoped(t.windows, user),
                        t.windows.c.decision_id == key,
                        t.windows.c.summary["source"].as_string() == source,
                    )
                    .order_by(t.windows.c.created.desc(), t.windows.c.id.desc())
                    .limit(20)
                )
            )

        canary = snapshots("prometheus")
        drift = snapshots("drift")
        notes = list(
            conn.scalars(
                sa.select(t.audit.c.detail)
                .where(
                    db.scoped(t.audit, user),
                    t.audit.c.action == "exception",
                    t.audit.c.subject == key,
                )
                .order_by(t.audit.c.created.desc())
                .limit(20)
            )
        )
    return {
        **result,
        "windows": canary,
        "drift": drift,
        "exceptions": notes,
    }


@router.get("/decisions")
def history(request: Request, service: Label, limit: int = Query(25, ge=1, le=100)):
    user = request.state.user.require("read", service)
    d = t.decisions.c
    with request.app.state.engine.connect() as conn:
        rows = conn.execute(
            sa.select(d.id, d.created, d.verdict, d.digest)
            .where(db.scoped(t.decisions, user, service))
            .order_by(d.created.desc(), d.id)
            .limit(limit)
        )
        return [dict(row) for row in rows.mappings()]


@router.post("/decisions/{key}/exceptions", status_code=201)
def exception_note(request: Request, key: Label, note: ExceptionNote):
    user = request.state.user.require("policy")
    with request.app.state.engine.begin() as conn:
        decision = lookup(conn, user, key)
        info = {
            "reason": note.reason,
            "approver": user.actor,
            "expires": db.now() + note.valid_for_seconds,
        }
        db.log(conn, user, decision["request"]["service"], "exception", key, **info)
        return info


@router.get("/decisions/{key}/incident")
def incident(request: Request, key: Label):
    record = detail(request, key)
    return {
        "decision_id": key,
        "evidence_sha256": record["sha256"],
        "observed": {
            "replay": record["decision"],
            "checks": record.get("checks", {}),
            "live_windows": record["windows"],
        },
        "missing": ([] if record["windows"] else ["live_window"])
        + (record["reasons"] if record["decision"] == "inconclusive" else []),
        "hypotheses": [],
        "human_review_required": True,
        "recommended_checks": [
            "Verify the deployment and workload hashes.",
            "Compare request metrics and sanitized traces over the recorded window.",
        ],
    }
