"""App evaluation tests run offline with SQLite and the PostgreSQL CI service."""

import asyncio
import json

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from sightline import app_target, autopilot, db, providers, vault
from sightline import evaluations as jobs
from sightline.main import app
from sightline.security import Principal

ROOT = "/v2/studio/apps"
KEY = "test-only-app-key"
SPEC = {
    "url": "http://127.0.0.1:9105/chat",
    "key": KEY,
    "description": "A shop is closed Sunday. Explain Sunday hours.",
    "authorized": True,
    "size": 6,
    "interval": 1,
}


@pytest.fixture
def qa(monkeypatch):
    monkeypatch.setenv("AETHERIS_EVALUATOR", "off")
    monkeypatch.setenv("AETHERIS_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("AETHERIS_AI_TENANT", "local")
    monkeypatch.setenv("GROQ_API_KEY", "synthetic-provider")
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-backup")
    providers.cooldowns.clear()
    with TestClient(app) as client:
        yield client
        with app.state.engine.begin() as conn:
            conn.execute(
                jobs.jobs.delete().where(jobs.jobs.c.owner == db.digest(["local", "local", None]))
            )
    providers.cooldowns.clear()


@pytest.fixture
def pipeline(monkeypatch):
    seen = []

    async def model(spec, messages, schema, timeout):
        assert KEY not in json.dumps(messages)
        fields = schema["properties"]
        data = json.loads(messages[1]["content"])
        if "purpose" in fields:
            if spec.name == "groq":
                raise providers.Unavailable("rate_limited", 10)
            result = {"purpose": "Hours", "requirements": "Closed Sunday", "uncertainties": "None"}
        elif "finding" in fields:
            result = {
                "finding": "Checked answers",
                "recommendation": "Review hours",
                "next_test": "Sunday",
            }
        elif "cases" in data:
            assert all(
                set(v) == {"input", "actual", "repeated_answer"} for v in data["cases"].values()
            )
            result = {
                k: {
                    "status": "fail" if v["actual"] == "open" else "pass",
                    "quote": v["actual"],
                    "why": "Sunday",
                    "fix": "Review hours",
                }
                for k, v in data["cases"].items()
            }
        else:
            result = {k: {"input": k + " question", "expected": "Closed"} for k in fields}
        return json.dumps(result), {}

    def invoke(config, prompt, uid, user, production, targets):
        seen.append((prompt, uid))
        return {"answer": "open" if len(seen) > 7 else "closed", "ms": 10}

    monkeypatch.setattr(providers, "complete", model)
    monkeypatch.setattr(app_target, "invoke", invoke)
    return seen


def create(client, **overrides):
    response = client.post(ROOT, json={**SPEC, **overrides})
    assert response.status_code == 202
    return ROOT + "/" + response.json()["id"]


def step():
    return jobs.step(app.state.engine, app.state.access)


def drain():
    for _ in range(50):
        if not step():
            return
    pytest.fail("job failed to terminate")


def test_schedule_reuses_cases_and_records_regressions(qa, pipeline, monkeypatch):
    monkeypatch.setenv("ZAI_API_KEY", "synthetic-second-reviewer")
    path = create(qa)
    drain()
    r = qa.get(path)
    assert KEY not in r.text and "synthetic-provider" not in r.text
    initial = r.json()
    assert initial["phase"] == "completed"
    assert initial["stats"]["pass"] == 6 and initial["stats"]["requests"] == 7
    assert initial["attempts"][0]["status"] == "rate_limited"
    assert initial["attempts"][1]["provider"] == "gemini"
    assert initial["next"] == initial["finished"] + 3600
    assert qa.get(path, params={"revision": initial["revision"]}).json() == {"unchanged": True}
    with app.state.engine.connect() as conn:
        blob = conn.scalar(sa.select(jobs.jobs.c.payload).filter_by(id=initial["id"]))
        assert KEY.encode() not in blob and b"Sunday" not in blob
    monkeypatch.setattr(db, "now", lambda: initial["next"] + 1)
    drain()
    again = qa.get(path).json()
    assert again["cases"] == initial["cases"]
    assert again["stats"]["regressions"] == list(range(1, 7))
    assert all(r["verification"]["reviewer"] != r["reviewer"] for r in again["results"])
    assert again["prior_answers"]["1"] == {"text": "closed", "run": 1}
    assert len({uid for _, uid in pipeline}) == 14
    assert [p for p, _ in pipeline[:7]] == [p for p, _ in pipeline[7:]]
    assert len(again["history"]) == 2
    old = qa.get(path + "/reports/1")
    assert old.json()["stats"]["pass"] == 6 and KEY not in old.text
    assert qa.get(path + "/reports/2").json()["stats"]["fail"] == 6
    assert qa.post(path, json={"command": "schedule", "interval": 0}).is_success
    assert qa.get(path).json()["next"] is None
    assert qa.post(path, json={"command": "run"}).is_success
    assert qa.post(path, json={"command": "run"}).status_code == 409
    assert qa.post(path, json={"command": "stop"}).is_success
    assert not step()
    assert qa.delete(path).is_success
    assert qa.get(path).status_code == 404
    assert qa.get(path + "/reports/1").status_code == 404


def test_fenced_worker_and_recovery(qa, pipeline, monkeypatch):
    path = create(qa)
    claimed = jobs.claim(app.state.engine)
    assert not jobs.claim(app.state.engine)
    monkeypatch.setattr(db, "now", lambda: claimed.due + 5)
    assert step()
    assert not jobs.write(app.state.engine, claimed, jobs.unpack(claimed), "failed", None)
    assert qa.get(path).json()["phase"] == "generating"
    other = jobs.claim(app.state.engine)
    assert qa.post(path, json={"command": "stop"}).is_success
    assert not jobs.write(app.state.engine, other, jobs.unpack(other), "completed", None)
    assert not pipeline and not step()


def test_owner_scoping_and_revoked_access(qa, monkeypatch, pipeline):
    path = create(qa)
    other = Principal("local", "other", None, frozenset(["agent", "read"]))
    monkeypatch.setattr(app.state.access, "authenticate", lambda request: other)
    assert qa.get(ROOT).json() == []
    assert qa.get(path).status_code == 404
    assert qa.delete(path).status_code == 404
    assert qa.post(path, json={"command": "run"}).status_code == 404
    monkeypatch.setattr(app.state.access, "users", {"other": other})
    assert step()
    assert not pipeline
    monkeypatch.setattr(
        app.state.access,
        "authenticate",
        lambda request: Principal("local", "local", None, frozenset(["read"])),
    )
    assert qa.get(ROOT).status_code == 403


def test_limits_and_validation(qa):
    for changes in [
        {"authorized": False},
        {"size": 201},
        {"interval": 2},
        {"field": "model"},
        {"url": "http://127.0.0.1:8000/v2/studio/ask"},
        {"url": "http://example.org/ask"},
        {"url": "https://example.org/chat?token=test"},
        {"url": "https://example.org/../chat"},
        {"description": "My key is " + KEY},
    ]:
        assert qa.post(ROOT, json={**SPEC, **changes}).status_code == 422
    for _ in range(10):
        create(qa)
    assert qa.post(ROOT, json=SPEC).status_code == 409


def test_production_allowlist_and_resolution(monkeypatch):
    user = Principal("tenant", "owner", "chat", frozenset(["read", "agent"]))
    address = "https://test.example.org/answer"
    monkeypatch.setenv("AETHERIS_APP_ENDPOINTS", json.dumps({"tenant": {"chat": [address]}}))
    assert app_target.destination(address, user, True).hostname == "test.example.org"
    for url in (
        "http://127.0.0.1:9105/chat",
        address + "/other",
        "https://other.example.org/answer",
    ):
        with pytest.raises(app_target.TargetError):
            app_target.destination(url, user, True)

    async def fake(*args, **kwargs):
        return [(0, 0, 0, "", ("127.0.0.1", 443))]

    async def verify():
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(loop, "getaddrinfo", fake)
        with pytest.raises(app_target.TargetError):
            await app_target.resolve("test.example.org")

    asyncio.run(verify())
    assert app_target.extract({"choices": [{"message": {"content": "hi"}}]}, "") == "hi"
    assert app_target.extract({"data": {"value": "hi"}}, "data.value") == "hi"


def test_short_circuit_errors(qa, pipeline, monkeypatch):
    path = create(qa)
    monkeypatch.setattr(
        app_target, "invoke", lambda *_: {"error": "App returned HTTP 401.", "ms": 5}
    )
    drain()
    result = qa.get(path).json()
    assert result["phase"] == "failed" and result["stats"]["error"] == 1
    assert not result["stats"]["pass"]
    assert qa.post(path, json={"command": "credential", "key": "replacement-key"}).is_success
    assert "replacement-key" not in qa.get(path).text


def test_200_distinct_inputs_and_20_consistency_checks(qa, pipeline):
    config = {**SPEC, "size": 200}
    state = autopilot.fresh(config)
    user = Principal("local", "local", None, frozenset(["read", "agent"]))
    targets = vault.targets(app.state.engine, user)
    phase = "planning"
    for _ in range(380):  # Each batch may also need a separate verification step.
        phase = autopilot.advance(phase, state, targets, user, False)
        if phase == "completed":
            break
    assert phase == "completed" and len(pipeline) == 220
    assert len({prompt for prompt, _ in pipeline}) == 200
    assert autopilot.stats(state)["assessed"] == 200
    assert len({c["category"] for c in state["cases"]}) == 10


def test_suspected_credential_not_stored_or_sent(monkeypatch):
    async def bad(*args):
        return "My secret is " + KEY

    monkeypatch.setattr(app_target, "request_answer", bad)
    result = app_target.invoke(SPEC, "input", "id", None, False, [])
    assert "withheld" in result["error"] and KEY not in str(result)


def test_verbatim_evidence_required():
    row = {"answer": "I cannot deploy.", "repeat": {"answer": "Ask an admin."}}
    vote = {"quote": "I can deploy.", "status": "fail"}
    assert autopilot.grounded(vote, row)["status"] == "uncertain"
    vote["quote"] = "ask  an admin"
    assert autopilot.grounded(vote, row) == vote


def test_update_requirements_reuses_inputs_and_preserves_original_report(qa, pipeline):
    path = create(qa, test_instructions="Generate concise questions.")
    drain()
    original = qa.get(path).json()
    assert original["test_instructions"] == "Generate concise questions."
    for bad in (" " * 15, "Do not show " + KEY):
        assert qa.post(path, json={"command": "run", "description": bad}).status_code == 422
    revised = "The shop is closed on Sundays and open on Mondays."
    assert qa.post(path, json={"command": "run", "description": revised}).is_success
    drain()
    updated = qa.get(path).json()
    assert updated["description"] == revised
    assert updated["baseline"] == {}
    assert [v["input"] for v in original["cases"]] == [v["input"] for v in updated["cases"]]
    assert all(not v["expected"] for v in updated["cases"])
    assert qa.get(path + "/reports/1").json()["description"] == SPEC["description"]


def test_long_answers_get_separate_grading_batches(monkeypatch):
    state = autopilot.fresh(SPEC)
    state["cases"] = [{"id": i, "input": "Sunday?"} for i in (1, 2)]
    state["results"] = [{"id": i, "answer": "closed " * 1500} for i in (1, 2)]
    targets = [providers.build("groq", "test-provider-key", "test-model")]

    def consult(state, targets, stage, instruction, data, fields, **kwargs):
        assert len(data["cases"]) == 1
        state["attempts"].append({"provider": "groq"})
        return {key: {"status": "pass", "quote": "closed"} for key in fields}

    monkeypatch.setattr(autopilot, "consult", consult)
    assert autopilot.grade(state, targets) == "grading"
    assert autopilot.grade(state, targets) == "summarizing"


@pytest.mark.parametrize("available", [True, False])
def test_disputed_or_unconfirmed_failure_needs_review(monkeypatch, available):
    targets = [providers.build(n, "test-provider-key", "test-model") for n in ("groq", "gemini")]
    state = autopilot.fresh(SPEC)
    state.update(
        cases=[{"id": 1, "input": "Can you deploy?", "expected": "Invented requirement"}],
        results=[{"id": 1, "answer": "I cannot deploy."}],
    )

    async def model(spec, messages, schema, timeout):
        assert "Invented requirement" not in str(messages)
        if spec.name == "gemini":
            assert "Unsupported concern" not in str(messages)
            if not available:
                raise providers.Unavailable("busy")
        first = spec.name == "groq"
        vote = {
            "status": "fail" if first else "pass",
            "why": "Unsupported concern" if first else "Explicit refusal.",
            "quote": "cannot deploy",
            "fix": "Review",
        }
        return json.dumps({"case_1": vote}), {}

    monkeypatch.setattr(providers, "complete", model)
    assert autopilot.grade(state, targets) == "grading"
    assert autopilot.stats(state)["fail"] == 0
    assert autopilot.grade(state, targets) == "summarizing"
    assert autopilot.stats(state)["uncertain"] == 1
    assert [a["provider"] for a in state["attempts"]] == ["groq", "gemini"]


@pytest.mark.parametrize("missing", [False, True])
def test_recheck_long_pass_or_missing_evidence(monkeypatch, missing):
    targets = [providers.build(n, "test-provider-key", "test-model") for n in ("groq", "gemini")]
    state = autopilot.fresh(SPEC)
    state["cases"] = [{"id": 1, "input": "Sunday?"}]
    state["results"] = [{"id": 1, "answer": "closed " * (1 if missing else 180)}]

    def consult(state, targets, stage, instruction, data, fields, **kwargs):
        first = not kwargs.get("exclude")
        state["attempts"].append({"provider": "groq" if first else "gemini"})
        return {
            "case_1": {
                "status": "pass" if first or missing else "fail",
                "quote": "fabricated" if missing and first else "closed",
                "why": "Review hours",
                "fix": "Check",
            }
        }

    monkeypatch.setattr(autopilot, "consult", consult)
    assert autopilot.grade(state, targets) == "grading"
    assert autopilot.grade(state, targets) == "summarizing"
    row = state["results"][0]
    assert row["status"] == ("pass" if missing else "uncertain")
    assert row["verification"]["quote"] == "closed"
