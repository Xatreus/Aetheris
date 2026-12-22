import hashlib
import json

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select

from sightline import db, providers
from sightline.main import app
from sightline.vault import items

ROOT = "/v2/studio"
KEY = "synthetic-private-key-value"
TOKEN = "a" * 36
OTHER = "b" * 36
READ = "c" * 36


def identity(token):
    return {"Authorization": "Bearer " + token}


@pytest.fixture
def client(monkeypatch):
    users = {
        hashlib.sha256(t.encode()).hexdigest(): {
            "actor": actor,
            "tenant": "team",
            "service": "qa",
            "roles": ["read"] if t == READ else ["read", "agent"],
        }
        for t, actor in ((TOKEN, "alice"), (OTHER, "bob"), (READ, "auditor"))
    }
    monkeypatch.setenv("AETHERIS_IDENTITIES", json.dumps(users))
    monkeypatch.setenv("AETHERIS_VAULT_KEY", Fernet.generate_key().decode())
    providers.cooldowns.clear()
    with TestClient(app, headers=identity(TOKEN)) as c:
        yield c
        with app.state.engine.begin() as conn:
            conn.execute(
                items.delete().where(
                    items.c.owner.in_(
                        [db.digest(["team", name, "qa"]) for name in ("alice", "bob")]
                    )
                )
            )
    providers.cooldowns.clear()


def test_credentials_and_storage(client, monkeypatch):
    async def verify(spec, *_):
        if spec.key != KEY:
            raise providers.Unavailable("access_denied", 120)
        return "OK", {}

    monkeypatch.setattr(providers, "complete", verify)
    path = ROOT + "/providers/groq"
    assert client.put(path, json={"key": KEY}, headers=identity(READ)).status_code == 403
    assert client.put(ROOT + "/providers/cloudflare", json={"key": KEY}).status_code == 422
    for data in (
        {"key": KEY, "url": "https://example.invalid"},
        {"key": KEY, "model": KEY},
        {"key": "x"},
    ):
        r = client.put(path, json=data)
        assert r.status_code == 422 and KEY not in r.text
    assert client.put(path, json={"key": KEY}).status_code == 200
    assert client.put(path, json={"key": "other-credential"}).status_code == 502
    settings = client.get(ROOT + "/settings")
    assert KEY not in settings.text and settings.json()["providers"][0]["personal"]
    assert not client.get(ROOT + "/settings", headers=identity(OTHER)).json()["providers"][0][
        "connected"
    ]
    assert client.delete(path, headers=identity(OTHER)).status_code == 404
    assert (
        client.post(ROOT + "/ask", json={"question": "What is a good case?"}).json()["text"] == "OK"
    )
    assert client.post(ROOT + "/ask", json={"question": KEY}).status_code == 422
    assert client.post(ROOT + "/ask", json={"question": TOKEN}).status_code == 422
    with app.state.engine.connect() as conn:
        value = conn.scalar(
            select(items.c.ciphertext).where(items.c.owner == db.digest(["team", "alice", "qa"]))
        )
        assert value and KEY.encode() not in value
    r = client.post(
        ROOT + "/review",
        json={
            "prompt": "test",
            "instructions": "",
            "answer": "example",
            "criteria": "clear?",
            "provider": "groq",
            "model": settings.json()["providers"][0]["model"],
        },
    )
    assert r.status_code == 200 and r.json()["text"] == "OK"
    assert client.delete(path).status_code == 200
    assert client.post(ROOT + "/ask", json={"question": "Hello"}).status_code == 409


def test_same_history_and_pinned_tests(client, monkeypatch):
    monkeypatch.setenv("AETHERIS_AI_TENANT", "team")
    calls = []
    for name in providers.MODELS:
        monkeypatch.setenv(name.upper() + "_API_KEY", KEY + name)
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "a" * 32)

    async def complete(spec, messages, *_):
        calls.append((spec.name, json.dumps(messages)))
        if spec.name != "cloudflare":
            raise providers.Unavailable("rate_limited", 30)
        return "Answer", {"prompt_tokens": 8}

    monkeypatch.setattr(providers, "complete", complete)
    data = {
        "question": "Which case failed?",
        "preferred": "nvidia",
        "history": [{"question": "Remember blue", "answer": "OK"}],
        "context": "Case 2 failed",
    }
    assert client.post(ROOT + "/ask", json={**data, "fallback": False}).status_code == 502
    assert len(calls) == 1
    calls.clear()
    response = client.post(ROOT + "/ask", json=data).json()
    assert [a["provider"] for a in response["attempts"]] == [
        "nvidia",
        "groq",
        "gemini",
        "zai",
        "cloudflare",
    ]
    assert response["attempts"][0]["status"] == "cooldown"
    assert response["provider"] == "cloudflare" and len(calls) == 4
    assert len({m for _, m in calls}) == 1
    assert "Remember blue" in calls[0][1] and "Case 2 failed" in calls[0][1]
    calls.clear()
    providers.cooldowns.clear()
    payload = {
        "prompt": "Hi",
        "instructions": "Reply in Spanish",
        "provider": "gemini",
        "model": providers.configured("gemini").model,
    }
    assert client.post(ROOT + "/test", json=payload).status_code == 502
    assert len(calls) == 1 and calls[0][0] == "gemini"
    assert client.post(ROOT + "/test", json={**payload, "model": "changed"}).status_code == 409
    assert client.post(ROOT + "/test", json=payload, headers=identity(READ)).status_code == 403


def test_saved_tests_private(client, monkeypatch):
    path = ROOT + "/saved"
    example = {
        "title": "Private one",
        "mode": "paste",
        "variants": [{"provider": None, "model": "", "instructions": ""}],
        "cases": [
            {
                "prompt": "Example",
                "check": "exact",
                "expected": "x",
                "answers": [{"text": "y", "elapsed": None, "tokens": None, "error": ""}],
            }
        ],
    }
    uid = client.post(path, json=example).json()["id"]
    assert client.get(path).json()[0]["title"] == example["title"]
    assert client.get(path, headers=identity(OTHER)).json() == []
    key = path + "/" + uid
    assert client.get(key).json()["cases"][0]["prompt"] == "Example"
    assert client.get(key, headers=identity(OTHER)).status_code == 404
    assert client.delete(key, headers=identity(OTHER)).status_code == 404
    monkeypatch.setenv("AETHERIS_VAULT_KEY", Fernet.generate_key().decode())
    assert client.get(key).status_code == 503
    assert client.delete(key).status_code == 200
    assert client.get(key).status_code == 404


def test_cross_origin_and_local_shell():
    with TestClient(app) as c:
        assert "Test your prompts" in c.get("/dashboard").text
        assert "Release review" in c.get("/releases").text
        assert c.get(ROOT + "/settings", headers={"Host": "elsewhere.invalid"}).status_code == 403
        assert (
            c.delete(
                ROOT + "/providers/groq", headers={"Origin": "https://elsewhere.invalid"}
            ).status_code
            == 403
        )
        assert c.post(ROOT + "/ask", json={"question": " "}).status_code == 422
