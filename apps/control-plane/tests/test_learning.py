"""The two regressions from the review must block even with healthy service metrics."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from sightline import cli, db
from sightline.drift import divergence
from sightline.main import app
from sightline.schemas import Limits
from sightline.statistics import mcnemar, quality, wilson


@pytest.fixture
def api():
    with TestClient(app) as client:
        yield client


def profile():
    return {
        "feature": "density",
        "bins": {"low": 400, "high": 600},
        "predictions": {"a": 250, "b": 750},
    }


def evidence(client, version, wrong, swap=False):
    ids = [f"ticket-{i:04}" for i in range(1000)]
    manifest = {
        "cases": ids,
        "environment": "test",
        "version": version,
        "service": "tickets",
        "artifact_sha256": db.digest(version),
        "workload_sha256": db.digest(ids),
        "evaluator": "accuracy-v1",
        "reference": profile(),
    }
    rows = [
        {
            "case_id": case,
            "cohort": "priority" if i < 100 + int(swap) else "standard",
            "outcome": "ok",
            "quality": int(i not in wrong),
            "latency_ms": 5,
        }
        for i, case in enumerate(ids)
    ]
    return cli.upload(client, manifest, rows)["run_id"]


def compare(client, a, b, swap=False):
    return cli.evaluate(
        client, "tickets", evidence(client, "old", a), evidence(client, "new", b, swap)
    )


def test_accuracy_loss_above_floor(api):
    data = compare(api, range(100, 110), range(100, 190))
    assert data["decision"] == "block" and data["checks"]["quality"]
    assert {"relative_quality", "quality_drop"} <= set(data["reasons"])
    stats = data["quality_analysis"]["overall"]
    assert stats["baseline"] == 0.99 and stats["candidate"] == 0.91
    assert stats["lost"] == 80 and stats["gained"] == 0 and stats["mcnemar_p"] < 0.001


def test_hidden_regression(api):
    data = compare(api, range(100, 180), range(20, 100))
    assert data["baseline"]["quality"] == data["candidate"]["quality"] == 0.92
    assert data["decision"] == "block" and data["reasons"] == ["cohort_quality"]
    group = data["quality_analysis"]["cohorts"][0]
    assert group["delta"] == -0.8 and group["adjusted_p"] < 0.001


def test_incompatible_groups(api):
    assert compare(api, [], [], True)["reasons"] == ["cohort_mismatch"]


def test_small_groups_continuous_quality_and_required_coverage():
    before = [{"case_id": str(i), "cohort": "small", "quality": 0.97} for i in range(29)]
    limits = Limits().model_dump()
    result, reason = quality(before, before, limits)
    assert reason == "insufficient_cohort_samples" and "mcnemar_p" not in result["overall"]
    limits["required_cohorts"] = ["other"]
    assert quality(before, before, limits)[1] == "missing_required_cohort"


def test_intervals_and_exact_test():
    assert wilson(50, 100) == pytest.approx([0.40383, 0.59617], abs=1e-5)
    assert mcnemar(0, 0) == 1
    assert mcnemar(6, 0) == mcnemar(0, 6) == 0.03125
    assert mcnemar(3, 7) == pytest.approx(0.34375)
    assert divergence({"x": 0, "y": 55}, {"x": 30, "y": 0}) == 1
    assert divergence({"x": 100, "y": 100}, {"x": 1, "y": 1}) == 0


def test_drift_scope_and_labels(api):
    result = compare(api, [], [])
    url = "/v2/decisions/" + result["id"]
    payload = {"artifact_sha256": db.digest("new"), "source": "observed", "profile": profile()}
    good = api.post(url + "/drift", json=payload).json()
    assert good["quality"] is None and good["status"] == "within_limits"
    payload["profile"].update(bins={"low": 990, "high": 10}, predictions={"a": 999, "b": 1})
    changed = api.post(url + "/drift", json=payload).json()
    assert (
        changed["input_js"] > 0.05
        and changed["prediction_js"] > 0.05
        and changed["status"] == "review"
    )
    data = api.get(url).json()
    assert data["drift"][0]["id"] == changed["id"]
    assert len(data["drift"]) == 2 and data["windows"] == [] and data["sha256"] == result["sha256"]
    payload["profile"]["bins"] = {"wrong": 1000, "labels": 0}
    assert api.post(url + "/drift", json=payload).status_code == 409
    payload["profile"] = profile()
    payload["artifact_sha256"] = db.digest("other")
    assert api.post(url + "/drift", json=payload).status_code == 409
    payload["correct"] = 1100
    assert api.post(url + "/drift", json=payload).status_code == 422


def test_no_model_needed_for_investigation(api):
    result = compare(api, [], range(15))
    url = "/v2/decisions/" + result["id"]
    report = api.post(url + "/investigate").raise_for_status().json()
    assert report["decision_sha256"] == result["sha256"] == api.get(url).json()["sha256"]
    assert report["planner"] == "rules" and report["model_note"] is None
    assert report["verdict"] == "block" and report["human_review_required"]
    assert any("lost 15" in item for item in report["findings"])
    assert api.get(url).json()["windows"] == []
    assert not api.get("/v2/workspace").json()["can_predict"]
    assert api.post("/v2/lab/predict", json={"pixels": [1] * 64}).status_code == 404
    assert api.post("/v2/lab/predict", json={"pixels": [19] * 64}).status_code == 422


@pytest.mark.parametrize("invalid", [None, "tool", "note"])
def test_bounded_local_investigation(api, monkeypatch, invalid):
    result = compare(api, [], range(15))
    monkeypatch.setenv("AETHERIS_OLLAMA_MODEL", "test:local")
    calls = []

    def fake(self, request, *args, **kwargs):
        assert str(request.url) == "http://127.0.0.1:11434/api/chat"
        assert b"tickets" not in request.content and b"priority" not in request.content
        calls.append(json.loads(request.content))
        if len(calls) == 1:
            reply = {"next": "promote" if invalid == "tool" else "history"}
        elif len(calls) == 2:
            reply = {"next": "cohorts"}
        else:
            reply = {"hypothesis": "A cohort may explain the loss.", "evidence": ["cohorts"]}
            if invalid == "note":
                reply["verdict"] = "pass"
        return httpx.Response(
            200, json={"message": {"content": json.dumps(reply)}}, request=request
        )

    with monkeypatch.context() as patch:
        patch.setattr(httpx.HTTPTransport, "handle_request", fake)
        report = (
            api.post("/v2/decisions/" + result["id"] + "/investigate").raise_for_status().json()
        )
    assert report["verdict"] == "block"
    assert len(calls) == (1 if invalid == "tool" else 3)
    assert report["fallback"] == (invalid is not None)
    assert (report["model_note"] is None) == (invalid is not None)
    if not invalid:
        assert report["observations"][1]["tool"] == "history"
        assert report["model_note"]["evidence"] == ["cohorts"]
        assert "affected_groups" in calls[-1]["messages"][-1]["content"]


def test_fresh_canary_investigation_does_not_append_or_hide_drift(api, monkeypatch):
    from sightline import live

    result = compare(api, [], [])
    url = "/v2/decisions/" + result["id"]
    payload = {"artifact_sha256": db.digest("new"), "source": "observed", "profile": profile()}
    drift = api.post(url + "/drift", json=payload).raise_for_status().json()
    monkeypatch.setenv("AETHERIS_PROMETHEUS_URL", "http://unused")
    monkeypatch.setattr(live, "measure", lambda *_: {"status": "review", "p95_ms": 2800})
    for _ in range(20):
        api.post(url + "/canary").raise_for_status()
    before = api.get(url).json()
    assert len(before["windows"]) == 20 and before["drift"] == [drift]
    report = api.post(url + "/investigate").raise_for_status().json()
    current = next(o["data"] for o in report["observations"] if o["tool"] == "canary")
    assert current["source"] == "prometheus" and current["status"] == "review"
    assert api.get(url).json() == before


def test_investigation_context_across_rules_ollama_and_failure(api, monkeypatch):
    from sightline import agent

    result = compare(api, [], range(15))
    url = "/v2/decisions/" + result["id"]
    endpoint = url + "/investigate"
    baseline = api.get(url).json()
    assert "conversation_id" not in api.post(endpoint).json()
    first = api.post(endpoint, json={"remember": True}).raise_for_status().json()
    key = first["conversation_id"]
    follow = {"conversation_id": key}
    assert api.post(endpoint, json={**follow, "previous": {"verdict": "pass"}}).status_code == 422
    monkeypatch.setenv("AETHERIS_OLLAMA_MODEL", "first:local")
    monkeypatch.setattr(agent, "health", lambda *_: {"status": "review", "source": "prometheus"})
    calls = []

    def answer(model, schema, prompt, data, budget=48):
        calls.append((model, data["signals"]))
        if model == "second:local":
            raise httpx.ReadTimeout("unavailable")
        if "available" in data:
            return {"next": data["available"][0]}
        return {"hypothesis": "Unverified prose", "evidence": ["release"]}

    monkeypatch.setattr(agent, "ask", answer)
    second = api.post(endpoint, json=follow).raise_for_status().json()
    assert second["model_note"] and second["conversation_id"] == key
    assert "runtime_status" in second["changed_signals"]
    assert len(calls) == 3
    previous = calls[0][1]["previous"]
    assert previous["runtime_status"] == "unavailable"
    assert all(s["previous"] == previous for _, s in calls)
    assert "tickets" not in json.dumps(calls) and result["id"] not in json.dumps(calls)

    monkeypatch.setenv("AETHERIS_OLLAMA_MODEL", "second:local")
    monkeypatch.setattr(agent, "health", lambda *_: {"status": "unavailable"})
    third = api.post(endpoint, json=follow).raise_for_status().json()
    assert third["fallback"] and third["planner"] == "rules"
    assert "runtime_status" in third["changed_signals"]
    assert calls[-1][1]["previous"]["runtime_status"] == "review"
    assert "previous" not in calls[-1][1]["previous"]
    assert "Unverified prose" not in json.dumps(calls)
    assert api.get(url).json() == baseline
    assert api.post(endpoint + "/forget", json=follow).is_success
    assert api.post(endpoint, json=follow).status_code == 404


def test_investigation_scope_expiration_and_stale_completion(api):
    from fastapi import HTTPException

    from sightline.investigation_memory import StoredInvestigations, scope
    from sightline.security import Principal

    user = Principal("a", "analyst", None, frozenset({"read"}))
    record = {"request": {"service": "svc"}, "id": "case", "sha256": "digest"}
    owner = scope(user, record)
    memory = StoredInvestigations(app.state.engine, capacity=1)
    key = memory.save(owner, None, None, {"samples": 2})
    for index in range(len(owner)):
        other = (*owner[:index], "other", *owner[index + 1 :])
        with pytest.raises(HTTPException) as denied:
            memory.read(other, key)
        assert denied.value.status_code == 404
    prior = memory.read(owner, key)
    memory.save(owner, key, prior, {"samples": 3})
    with pytest.raises(HTTPException) as changed:
        memory.save(owner, key, prior, {"samples": 4})
    assert changed.value.status_code == 409
    memory.save(owner, None, None, {})
    with pytest.raises(HTTPException):
        memory.read(owner, key)
    expired = StoredInvestigations(app.state.engine, ttl=0)
    with pytest.raises(HTTPException):
        expired.read(owner, expired.save(owner, None, None, {}))
