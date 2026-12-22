import os

import pytest


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    for key in (
        "AETHERIS_IDENTITIES",
        "AETHERIS_AI_TENANT",
        "AI_FALLBACK_ORDER",
        "CLOUDFLARE_ACCOUNT_ID",
        *(name + "_API_KEY" for name in ("GROQ", "ZAI", "GEMINI", "CLOUDFLARE", "NVIDIA")),
        "AETHERIS_MODE",
        "AETHERIS_RPM",
        "AETHERIS_OLLAMA_MODEL",
        "AETHERIS_PROMETHEUS_URL",
        "AETHERIS_METRICS_TENANT",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv(
        "DATABASE_URL",
        os.getenv("AETHERIS_TEST_DATABASE_URL")
        or "sqlite:///" + (tmp_path / "suite.db").as_posix(),
    )
