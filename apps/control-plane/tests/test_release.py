import json
from hashlib import sha256
from uuid import uuid4

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from sightline import cli, db, live
from sightline import schema_v1 as t
from sightline.main import app
from sightline.security import Access
from sightline.slo import SLOEvaluationRequest, evaluate_slo


@pytest.fixture
def api():
    with TestClient(app) as client:
        yield client


def make(version, n=100, latency=800, **extra):
    cases = [f"c{i}" for i in range(n)]
    manifest = {
        "service": "support",
        "environment": "test",
        "version": version,
        "artifact_sha256": db.digest(version),
        "workload_sha256": db.digest(cases),
        "evaluator": "accuracy-v1",
        "cases": cases,
    } | extra
    values = [{"case_id": c, "latency_ms": latency, "outcome": "ok", "quality": 1} for c in cases]
    return manifest, values


def pair(api, **kwargs):
    base = cli.upload(api, *make("v1"))["run_id"]
    other = cli.upload(api, *make("v2", **kwargs))["run_id"]
    return cli.evaluate(api, "support", base, other)


def test_block_and_replay(api):
    base, values = make("v1", 1000)
    new, other = make("v2", 1000, 1600)
    for batch in (values, other):
        for i in range(60):
            batch[i]["quality"] = 0
            if i < 10:
                batch[i]["outcome"] = "timeout"
    a, b = [cli.upload(api, *args)["run_id"] for args in ((base, values), (new, other))]
    result = cli.evaluate(api, "support", a, b)
    assert result["decision"] == "block" and result["reasons"] == ["p95_regression"]
    assert result["candidate"]["quality"] == 0.94
    assert result["candidate"]["error_rate"] == 0.01
    assert result["checks"] == cli.evaluate(api, "support", a, b)["checks"]
    url = "/v2/decisions/" + result["id"]
    assert (
        api.post(
            url + "/exceptions", json={"reason": "ticket-1", "valid_for_seconds": 3600}
        ).status_code
        == 201
    )
    assert api.get(url).json()["decision"] == "block"
    assert api.get(url + "/incident").json()["human_review_required"]
    assert api.post(f"/v2/runs/{a}/results", json={"results": values[:1]}).status_code == 409
    assert api.get("/v2/decisions?service=support").json()


def test_missing_stale_incompatible_and_tampered(api, monkeypatch):
    assert cli.evaluate(api, "support", "absent", "unknown")["decision"] == "inconclusive"
    assert pair(api, evaluator="accuracy-v2")["reasons"] == ["incompatible_runs"]
    a = cli.upload(api, *make("v1"))["run_id"]
    manifest, values = make("v2")
    b = cli.upload(api, manifest, values[:-1])["run_id"]
    assert cli.evaluate(api, "support", a, b)["reasons"] == ["incomplete_run"]
    c = cli.upload(api, manifest, values)["run_id"]
    assert cli.evaluate(api, "support", a, c)["decision"] == "pass"
    with monkeypatch.context() as patch:
        later = db.now() + 100000
        patch.setattr(db, "now", lambda: later)
        assert cli.evaluate(api, "support", a, c)["reasons"] == ["stale_run"]
    with app.state.engine.begin() as conn:
        conn.execute(t.runs.update().where(t.runs.c.id == c).values(digest="broken"))
    assert cli.evaluate(api, "support", a, c)["reasons"] == ["invalid_digest"]


def test_exact_threshold_and_policy_snapshot(api):
    result = pair(api, latency=960)
    assert result["decision"] == "pass"
    assert api.post("/v2/policies/support", json={"max_p95_increase": 0.1}).status_code == 201
    try:
        assert pair(api, latency=960)["decision"] == "block"
        assert api.get("/v2/decisions/" + result["id"]).json()["policy"]["max_p95_increase"] == 0.2
    finally:
        api.post("/v2/policies/support", json={}).raise_for_status()


def test_atomic_batch(api):
    manifest, values = make("v1")
    key = api.post("/v2/runs", json=manifest).json()["run_id"]
    path = f"/v2/runs/{key}/results"
    for _ in range(2):
        assert api.post(path, json={"results": values[:1]}).json()["recorded"] == 1
    assert (
        api.post(path, json={"results": [values[1], dict(values[0], quality=0)]}).status_code == 409
    )
    assert api.post(path, json={"results": values[:1]}).json()["recorded"] == 1


@pytest.mark.parametrize("failures,status", [(0, "healthy"), (1, "at_risk"), (2, "breached")])
def test_budget_boundary(failures, status):
    req = SLOEvaluationRequest(
        service="t",
        window_hours=1,
        total_requests=10000,
        target_availability=0.9999,
        failed_requests=failures,
    )
    assert evaluate_slo(req).status == status


def test_simulation(api):
    data = {
        "service": "t",
        "candidate_version": "v2",
        "baseline_version": "v1",
        "metrics": {"p95_latency_ms": 2000, "error_rate": 0.02, "evaluation_score": 0.9},
    }
    assert api.post("/v1/releases/evaluate", json=data).status_code == 422
    for size, outcome in [(29, "warn"), (30, "pass")]:
        data["metrics"]["sample_size"] = size
        result = api.post("/v1/releases/evaluate", json=data).json()
        assert result["decision"] == outcome and not result["authoritative"]
    assert (
        api.post(
            "/v1/slo/evaluate",
            json={
                "service": "a",
                "target_availability": 0.9,
                "total_requests": 0,
                "failed_requests": 0,
                "window_hours": 1,
            },
        ).status_code
        == 422
    )


def test_retries_and_redaction(api):
    headers = {"Idempotency-Key": uuid4().hex}
    data = {"service": "demo", "version": "v1", "event_type": "request", "success": True}

    def send(payload):
        return api.post("/v1/events", json=payload, headers=headers)

    assert send(data).json()["event_id"] == send(data).json()["event_id"]
    assert send(dict(data, success=False)).status_code == 409
    bad = send(dict(data, attributes={"prompt": "forbidden-fixture"}))
    assert bad.status_code == 422 and "forbidden-fixture" not in bad.text
    assert api.post("/v1/events", content=b"x" * 2100000).status_code == 413


def identity(tenant, roles):
    return {"tenant": tenant, "actor": "worker", "service": "support", "roles": roles}


def test_isolation_and_permissions(monkeypatch):
    keys = [uuid4().hex for _ in range(3)]
    users = [
        identity("a", ["ingest", "release", "read"]),
        identity("b", ["read", "release"]),
        identity("a", ["read"]),
    ]
    monkeypatch.setenv(
        "AETHERIS_IDENTITIES",
        json.dumps({sha256(k.encode()).hexdigest(): v for k, v in zip(keys, users)}),
    )
    with TestClient(app) as api:
        assert api.get("/v2/decisions").status_code == 401
        assert api.get("/dashboard").status_code == 200
        assert api.get("/v2/workspace").status_code == 401
        api.headers["Authorization"] = "Bearer " + keys[0]
        result = pair(api)
        assert api.post("/v2/policies/support", json={}).status_code == 403
        api.headers["Authorization"] = "Bearer " + keys[1]
        assert api.get("/v2/decisions/" + result["id"]).status_code == 404
        assert api.get("/v2/decisions?service=other").status_code == 403
        assert api.get("/v2/workspace").json()["services"] == []
        assert api.get("/v2/workspace?service=other").status_code == 403
        assert api.post("/v2/decisions/" + result["id"] + "/investigate").status_code == 404
        assert (
            api.post("/v2/releases/evaluate", json=result["request"]).json()["decision"]
            == "inconclusive"
        )
        api.headers["Authorization"] = "Bearer " + keys[2]
        assert api.get("/v2/workspace").json()["services"] == ["support"]
        assert api.post("/v2/decisions/" + result["id"] + "/investigate").status_code == 200
        assert api.post("/v2/runs", json=make("v1")[0]).status_code == 403


def test_production_config(monkeypatch):
    engine = db.database()
    monkeypatch.setenv("AETHERIS_MODE", "production")
    with pytest.raises(RuntimeError):
        Access(engine)
    engine.dispose()


def test_shared_admission(api, monkeypatch):
    from fastapi import HTTPException

    other = db.database()
    name = uuid4().hex
    monkeypatch.setattr(db, "now", lambda: 120)
    db.admit(app.state.engine, name, 1)
    with pytest.raises(HTTPException) as err:
        db.admit(other, name, 1)
    assert err.value.status_code == 429
    other.dispose()


def test_legacy_and_schema_readiness(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + (tmp_path / "legacy.db").as_posix())
    engine = db.database()
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE reliability_events(id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO reliability_events VALUES(1)")
    db.migrate(engine)
    with TestClient(app) as api:
        assert api.get("/ready").status_code == 200
        with engine.begin() as conn:
            assert conn.scalar(sa.text("SELECT count(*) FROM reliability_events")) == 1
            assert conn.scalar(sa.text("SELECT count(*) FROM ingested_events")) == 0
            conn.exec_driver_sql("DROP TABLE audit_events")
        assert api.get("/ready").status_code == 503
    engine.dispose()


@pytest.mark.parametrize(
    "age,volume,status", [(2, 100, "review"), (100, 100, "inconclusive"), (2, 2, "inconclusive")]
)
def test_canary(api, monkeypatch, age, volume, status):
    record = pair(api)
    monkeypatch.setenv("AETHERIS_PROMETHEUS_URL", "http://unused")

    def fake(client, expr, end):
        assert 'aetheris_release="v2"' in expr
        if "timestamp" in expr:
            return end - age
        if "count_over_time" in expr:
            return 700
        if "quantile" in expr:
            return 800
        return 3 if "error" in expr else volume

    monkeypatch.setattr(live, "query", fake)
    url = "/v2/decisions/" + record["id"]
    result = api.post(url + "/canary").json()
    assert result["status"] == status
    assert api.get(url).json()["windows"][0] == result
    assert api.get(url).json()["decision"] == "pass"


def test_telemetry_outage_is_inconclusive(api, monkeypatch):
    import httpx

    record = pair(api)
    monkeypatch.setenv("AETHERIS_PROMETHEUS_URL", "http://unused")

    def outage(*_):
        raise httpx.ReadTimeout("fixture")

    monkeypatch.setattr(live, "query", outage)
    result = api.post("/v2/decisions/" + record["id"] + "/canary").json()
    assert result["status"] == "inconclusive"
    assert result["reason"] == "telemetry_unavailable"


def test_exit_codes(api, monkeypatch, tmp_path):
    from contextlib import nullcontext

    monkeypatch.setattr(cli, "client", lambda: nullcontext(api))
    for time, expected in [(800, 0), (1600, 1)]:
        args = pair(api, latency=time)["request"]
        assert (
            cli.main(
                [
                    "gate",
                    "support",
                    args["baseline_run_id"],
                    args["candidate_run_id"],
                    "--output",
                    str(tmp_path / "decision.json"),
                ]
            )
            == expected
        )
    assert cli.main(["gate", "support", "unknown", "missing"]) == 2


def test_release_cannot_choose_limits(api):
    assert (
        api.post(
            "/v2/releases/evaluate",
            json={
                "service": "support",
                "baseline_run_id": "a",
                "candidate_run_id": "b",
                "min_samples": 1,
            },
        ).status_code
        == 422
    )


def test_tls_and_scope_in_production(monkeypatch, api):
    if app.state.engine.dialect.name != "postgresql":
        # Storage selection is independently verified by this local-mode test.
        monkeypatch.setenv("AETHERIS_MODE", "production")
        monkeypatch.setenv("AETHERIS_IDENTITIES", json.dumps({"a" * 64: identity("a", ["read"])}))
        with pytest.raises(RuntimeError, match="PostgreSQL"):
            Access(app.state.engine)
        return
    token = uuid4().hex
    definition = {sha256(token.encode()).hexdigest(): identity("pilot", ["read"])}
    monkeypatch.setenv("AETHERIS_MODE", "production")
    monkeypatch.setenv("AETHERIS_IDENTITIES", json.dumps(definition))
    monkeypatch.setattr(app.state, "access", Access(app.state.engine))
    headers = {"Authorization": "Bearer " + token}
    assert api.get("/v1/policies", headers=headers).status_code == 400
    assert api.get("https://testserver/v1/policies", headers=headers).status_code == 200
    assert (
        api.post("https://testserver/v2/runs", json=make("v1")[0], headers=headers).status_code
        == 403
    )
    definition[sha256(token.encode()).hexdigest()]["roles"] = ["policy", "release"]
    monkeypatch.setenv("AETHERIS_IDENTITIES", json.dumps(definition))
    with pytest.raises(RuntimeError):
        Access(app.state.engine)


def test_mixed_case_replay_and_low_volume(api):
    refs = []
    for version in ["base", "new"]:
        manifest, values = make(version)
        for i, name in enumerate(["A.a", "a.a", "Z-1", "z_2"]):
            manifest["cases"][i] = name
            values[i]["case_id"] = name
        refs.append(cli.upload(api, manifest, values[::-1])["run_id"])
    assert cli.evaluate(api, "support", *refs)["decision"] == "pass"
    refs = [cli.upload(api, *make(v, 29))["run_id"] for v in ["base", "new"]]
    result = cli.evaluate(api, "support", *refs)
    assert result["decision"] == "inconclusive"
    assert api.post("/v2/decisions/" + result["id"] + "/canary").status_code == 409
