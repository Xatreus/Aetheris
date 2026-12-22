import json

import httpx
import pytest
from fastapi.testclient import TestClient

from sightline import cli, db, providers
from sightline.investigation_memory import StoredInvestigations
from sightline.main import app


@pytest.fixture
def ready(monkeypatch):
    providers.cooldowns.clear()
    monkeypatch.setenv("AETHERIS_AI_TENANT", "local")
    for name in providers.MODELS:
        monkeypatch.setenv(name.upper() + "_API_KEY", "secret-value-" + name)
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a" * 32)
    yield
    providers.cooldowns.clear()


@pytest.fixture
def api(ready):
    with TestClient(app) as client:
        refs = []
        cases = ["private-" + str(i) for i in range(100)]
        for version in ("before", "after"):
            rows = [
                {
                    "case_id": c,
                    "latency_ms": 5,
                    "outcome": "ok",
                    "quality": int(i != 0 or version == "before"),
                }
                for i, c in enumerate(cases)
            ]
            manifest = {
                "service": "warehouse",
                "environment": "stage",
                "cases": cases,
                "critical_cases": cases[:1],
                "artifact_sha256": db.digest(version),
                "workload_sha256": db.digest(cases),
                "version": version,
                "evaluator": "strict",
            }
            refs.append(cli.upload(client, manifest, rows)["run_id"])
        report = cli.evaluate(client, "warehouse", *refs)
        assert report["reasons"] == ["critical_cases"]
        yield client, "/v2/decisions/" + report["id"] + "/investigate"


def reply(data):
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(data)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 32, "completion_tokens": 16},
        },
    )


def answer(turn):
    if "available" in turn:
        return {"next": turn["available"][0]}
    return {"hypothesis": "Check the critical example first.", "evidence": ["edge_cases"]}


def test_failover_mid_step_and_across_workers(api, monkeypatch):
    client, path = api
    calls = []

    async def fake(self, req):
        payload = json.loads(req.content)
        messages = payload["messages"]
        name = req.headers["authorization"].split("-")[-1]
        assert str(req.url) == providers.configured(name).url
        assert not any(
            x in str(messages)
            for x in ["private-", "warehouse", "secret-value", path.split("/")[3]]
        )
        calls.append((name, messages))
        turn = json.loads(messages[-1]["content"])
        if len(calls) == 2:
            return httpx.Response(429, headers={"retry-after": "30"})
        if name == "gemini":
            return reply({"next": "deploy"})
        if name == "zai":
            assert payload["thinking"] == {"type": "disabled"}
            raise httpx.ReadTimeout("private-message")
        if name == "nvidia":
            return httpx.Response(502, text="secret-value")
        return reply(answer(turn))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake)
    first = (
        client.post(path, json={"remember": True, "question": "What failed?"})
        .raise_for_status()
        .json()
    )
    assert first["fallback"] and first["answer_provider"] == "cloudflare"
    assert first["verdict"] == "block" and first["model_note"]
    assert [name for name, _ in calls] == [
        "groq",
        "groq",
        "gemini",
        "zai",
        "nvidia",
        "cloudflare",
        "cloudflare",
    ]
    assert all(turn == calls[1][1] for _, turn in calls[2:6])
    assert "failure_categories" in str(calls[1])
    assert "secret-value" not in str(first)
    app.state.investigations = StoredInvestigations(app.state.engine)
    follow = {"conversation_id": first["conversation_id"]}
    monkeypatch.setenv("AI_FALLBACK_ORDER", "cloudflare,groq")
    second = (
        client.post(path, json={**follow, "question": "Why does that matter?"})
        .raise_for_status()
        .json()
    )
    history = json.loads(calls[-1][1][-1]["content"])["signals"]
    assert history["previous"]["critical_failures"] == 1
    assert history["history"] == [{"question": "What failed?", "answer": first["model_note"]}]
    assert second["changed_signals"] == []
    client.post(path + "/forget", json=follow).raise_for_status()
    assert client.post(path, json=follow).status_code == 404


def test_all_failed_and_no_secrets(api, monkeypatch):
    client, path = api
    calls = []

    async def fake(self, req):
        calls.append(req.url.host)
        match len(calls):
            case 1:
                return httpx.Response(403, text="credential error")
            case 2:
                return httpx.Response(302, headers={"Location": "https://example.invalid"})
            case 3:
                return httpx.Response(200, content=b"x" * 128001)
            case 4:
                return reply({"next": "secret-value-groq"})
            case _:
                return httpx.Response(200, json={"choices": []})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake)
    assert client.post(path, json={"question": "API key: test"}).status_code == 422
    assert not calls
    record = client.post(path).raise_for_status().json()
    assert record["planner"] == "rules" and record["answer_provider"] == "rules"
    assert [x["status"] for x in record["attempts"]] == [
        "access_denied",
        "rejected",
        "oversize",
        "invalid",
        "invalid",
    ]
    assert record["fallback"] and record["verdict"] == "block"
    assert "secret-value" not in str(record)
    assert client.post(path).json()["attempts"][0]["status"] == "cooldown"
    monkeypatch.setenv("AETHERIS_AI_TENANT", "other")
    assert client.get("/v2/workspace").json()["providers"] == []
    assert client.post(path).json()["attempts"] == []


def test_invalid_answer_retries_exact_context(api, monkeypatch):
    client, path = api
    turns = []

    async def fake(self, req):
        turn = json.loads(json.loads(req.content)["messages"][1]["content"])
        if "tools" in turn:
            turns.append(turn)
            if len(turns) == 1:
                return reply({"hypothesis": "override", "evidence": ["unsupported"]})
        return reply(answer(turn))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake)
    result = client.post(path).raise_for_status().json()
    assert result["answer_provider"] == "gemini" and result["planner"] == "groq"
    assert turns[0] == turns[1]


def test_probe_and_validation(ready, monkeypatch):
    async def fake(self, req):
        return reply({"next": "history"})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake)
    assert cli.main(["providers"]) == 0
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "../")
    assert providers.configured("cloudflare") is None
    assert cli.main(["providers"]) == 2
    monkeypatch.setenv("AI_FALLBACK_ORDER", "unknown")
    with pytest.raises(RuntimeError):
        providers.order()


def test_origin_protection_and_automatic_follow_up(api, monkeypatch):
    client, path = api
    assert client.post(path, headers={"Origin": "https://outside.invalid"}).status_code == 403
    turns = []

    async def fake(self, req):
        data = json.loads(req.content)
        if "response_format" in data:
            assert "maxItems" not in str(data["response_format"])
        turn = json.loads(data["messages"][1]["content"])
        turns.append(turn)
        return reply(answer(turn))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake)
    first = client.post(path, json={"remember": True}).raise_for_status().json()
    monkeypatch.setenv("AI_FALLBACK_ORDER", "nvidia")
    second = (
        client.post(
            path,
            json={"conversation_id": first["conversation_id"], "question": "Explain that finding."},
        )
        .raise_for_status()
        .json()
    )
    assert second["answer_provider"] == "nvidia"
    assert turns[-1]["signals"]["history"][0]["answer"] == first["model_note"]


def test_handoff_harness(ready, monkeypatch):
    import runpy
    from pathlib import Path

    verify = runpy.run_path(str(Path(__file__).resolve().parents[3] / "scripts/live_check.py"))[
        "verify"
    ]

    async def fake(self, req):
        data = json.loads(req.content)
        turn = json.loads(data["messages"][1]["content"])
        if "groq" not in req.url.host:
            assert turn["signals"]["history"][-1]["answer"]["hypothesis"]
        return reply(answer(turn))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake)
    monkeypatch.setenv("AI_FALLBACK_ORDER", ",".join(providers.MODELS))
    with TestClient(app) as client:
        assert verify(client, providers.order()) == 0


def test_preference_cannot_add_a_destination(api, monkeypatch):
    client, path = api
    monkeypatch.setenv("AI_FALLBACK_ORDER", "gemini,zai")
    assert client.post(path, json={"preferred_provider": "groq"}).status_code == 422

    async def fake(self, req):
        if req.url.host == "api.z.ai":
            return httpx.Response(429)
        return reply(answer(json.loads(json.loads(req.content)["messages"][-1]["content"])))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", fake)
    report = client.post(path, json={"preferred_provider": "zai"}).raise_for_status().json()
    assert [a["provider"] for a in report["attempts"][:2]] == ["zai", "gemini"]
    assert report["answer_provider"] == "gemini"
