"""CI client. Credentials are loaded only from the process environment."""

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

from . import db


def client():
    base = httpx.URL(os.getenv("AETHERIS_URL", "http://127.0.0.1:8000"))
    token = os.getenv("AETHERIS_TOKEN", "")
    if base.scheme != "https" and (base.host not in {"127.0.0.1", "localhost", "::1"} or token):
        raise ValueError("HTTPS required")
    return httpx.Client(
        base_url=base,
        headers={"Authorization": "Bearer " + token} if token else {},
        trust_env=False,
        timeout=15,
    )


def upload(api, manifest, values):
    key = api.post("/v2/runs", json=manifest).raise_for_status().json()["run_id"]
    for offset in range(0, len(values), 1000):
        api.post(
            f"/v2/runs/{key}/results", json={"results": values[offset : offset + 1000]}
        ).raise_for_status()
    return api.post(f"/v2/runs/{key}/seal").raise_for_status().json()


def evaluate(api, service, baseline, candidate):
    body = {"service": service, "baseline_run_id": baseline, "candidate_run_id": candidate}
    report = api.post("/v2/releases/evaluate", json=body).raise_for_status().json()
    content = {k: v for k, v in report.items() if k != "sha256"}
    if report.get("request") != body or report.get("sha256") != db.digest(content):
        raise ValueError("Mismatched response")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate")
    sub.add_parser("providers", help="Probe enabled models with a fixed synthetic request")
    sub.add_parser("purge-contexts")
    monitor = sub.add_parser("monitor", help="Capture a window, check drift and alert on hold")
    monitor.add_argument("decision")
    monitor.add_argument("--require-drift", action="store_true")
    monitor.add_argument("--investigate", action="store_true")
    from .providers import MODELS

    run = sub.add_parser("replay", help="Send a reviewed JSONL dataset to one pinned hosted model")
    run.add_argument("dataset", type=Path)
    run.add_argument("--provider", choices=MODELS, required=True)
    run.add_argument("--system", type=Path, required=True)
    run.add_argument("--service", required=True)
    run.add_argument("--version", required=True)
    run.add_argument("--environment", default="staging")
    run.add_argument("--input-price", type=float)
    run.add_argument("--output-price", type=float)
    run.add_argument("--output", type=Path, required=True)
    load = sub.add_parser("upload")
    load.add_argument("file", type=Path, help="JSON with manifest and results")
    gate = sub.add_parser("gate")
    gate.add_argument("service")
    gate.add_argument("baseline")
    gate.add_argument("candidate")
    gate.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.command == "replay":
        from .replay import run

        try:
            run(args)
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
            RecursionError,
            httpx.HTTPError,
        ):
            print(
                "Replay unavailable. Check the dataset, model configuration and output path.",
                file=sys.stderr,
            )
            return 2
        return 0
    if args.command == "providers":
        from .providers import probe

        result = probe()
        print(json.dumps(result, indent=2))
        return 0 if result and all(v == "ok" for v in result.values()) else 2
    if args.command == "purge-contexts":
        from .investigation_memory import StoredInvestigations

        engine = db.database()
        try:
            print(StoredInvestigations(engine).purge())
        finally:
            engine.dispose()
        return 0
    if args.command == "migrate":
        engine = db.database()
        try:
            db.migrate(engine)
            db.ready(engine)
        finally:
            engine.dispose()
        return 0
    try:
        with client() as api:
            if args.command == "monitor":
                from .monitor import inspect

                event = inspect(api, args.decision, args.require_drift, args.investigate)
                print(json.dumps(event, indent=2))
                return 0 if event["status"] == "healthy" else 1
            if args.command == "upload":
                data = json.loads(args.file.read_text(encoding="utf8"))
                result = upload(api, data["manifest"], data["results"])
                print(json.dumps(result))
                return 0 if result["complete"] else 2
            report = evaluate(api, args.service, args.baseline, args.candidate)
            output = json.dumps(report, indent=2)
            if args.output:
                args.output.write_text(output + "\n", encoding="utf8")
            print(output)
            return {"pass": 0, "block": 1}.get(report["decision"], 2)
    except (httpx.HTTPError, OSError, KeyError, TypeError, ValueError) as exc:
        print("Aetheris did not obtain a verified decision:", type(exc).__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
