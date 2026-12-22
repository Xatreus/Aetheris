"""Explicit synthetic provider handoff test. Sends model requests and uses provider quota."""

import os
import tempfile
from pathlib import Path

from dotenv import load_dotenv
from fastapi.testclient import TestClient

from sightline import cli, db, providers
from sightline.main import app
from sightline.replay import Answer, Case, replay


def compare(api):
    cases = [
        Case(id=f"item-{i}", prompt="Return the expected value", exact="ok", critical=i == 0)
        for i in range(100)
    ]
    ids = []
    for name in ("baseline", "candidate"):

        def predict(case, version=name):
            return Answer(text="bad" if version == "candidate" and case.critical else "ok")

        run = replay(
            cases,
            predict,
            service="handoff",
            environment="test",
            version=name,
            artifact_sha256=db.digest(name),
        )
        for row in run["results"]:
            row["latency_ms"] = 5
        ids.append(cli.upload(api, run["manifest"], run["results"])["run_id"])
    record = cli.evaluate(api, "handoff", *ids)
    if record["decision"] != "block" or record["reasons"] != ["critical_cases"]:
        raise RuntimeError("Unexpected fixture result")
    return record


def verify(api, names):
    record = compare(api)
    path = "/v2/decisions/" + record["id"] + "/investigate"
    key = None
    passed = True
    for name in names:
        os.environ["AI_FALLBACK_ORDER"] = name
        question = (
            "Why did the gate block this release?"
            if key is None
            else "Which check in our prior discussion deserves a retest?"
        )
        response = (
            api.post(path, json={"remember": True, "conversation_id": key, "question": question})
            .raise_for_status()
            .json()
        )
        ok = (
            response["decision_sha256"] == record["sha256"]
            and response["verdict"] == "block"
            and response["answer_provider"] == name
            and response["model_note"] is not None
            and (
                key is None
                or (key == response["conversation_id"] and response["changed_signals"] == [])
            )
        )
        passed = passed and ok
        print(
            name,
            "verified" if ok else "failed",
            [a["status"] for a in response["attempts"]],
            flush=True,
        )
        key = response["conversation_id"]
    api.post(path + "/forget", json={"conversation_id": key}).raise_for_status()
    if api.post(path, json={"conversation_id": key}).status_code != 404:
        raise RuntimeError("Context was not forgotten")
    return 0 if passed else 1


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", interpolate=False)
    names = providers.order()
    if (
        os.getenv("AETHERIS_MODE", "local") != "local"
        or os.getenv("AETHERIS_IDENTITIES")
        or os.getenv("AETHERIS_AI_TENANT") != "local"
        or not names
        or not all(providers.configured(n) for n in names)
    ):
        raise SystemExit(
            "Use an isolated local configuration and check all selected providers first."
        )
    os.environ.pop("AETHERIS_PROMETHEUS_URL", None)
    os.environ.pop("AETHERIS_OLLAMA_MODEL", None)
    with tempfile.TemporaryDirectory() as directory:
        os.environ["DATABASE_URL"] = "sqlite:///" + (Path(directory) / "live.db").as_posix()
        with TestClient(app) as api:
            return verify(api, names)


if __name__ == "__main__":
    raise SystemExit(main())
