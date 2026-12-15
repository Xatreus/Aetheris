"""Bounded local pilot against the loopback demo, with known positive and negative controls."""

import argparse
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
from replay import generate

from sightline.cli import evaluate, upload


def verify(api, workers):
    ids = {}
    for version, latency in (("base", 800), ("better", 750), ("regression", 1600)):
        run = generate(version, latency)
        ids[version] = upload(api, run["manifest"], run["results"])["run_id"]
    false_pass = false_block = 0
    reports = []
    for target, expected in (("better", "pass"), ("regression", "block")):
        result = evaluate(api, "support", ids["base"], ids[target])
        reports.append(
            {"id": result["id"], "expected": expected, "observed": result["decision"]}
        )
        false_pass += result["decision"] == "pass" and expected == "block"
        false_block += result["decision"] == "block" and expected == "pass"
    if any(r["expected"] != r["observed"] for r in reports):
        raise RuntimeError(reports)
    key = uuid4().hex

    def retry(_):
        started = time.perf_counter()
        response = api.post(
            "/v1/events",
            headers={"Idempotency-Key": key},
            json={
                "service": "support",
                "version": "better",
                "event_type": "request",
                "success": True,
            },
        )
        return response.raise_for_status().json()["event_id"], (
            time.perf_counter() - started
        ) * 1000

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(retry, range(workers * 5)))
    if len({row[0] for row in results}) != 1:
        raise RuntimeError("Duplicate event IDs")
    p95 = sorted(row[1] for row in results)[math.ceil(len(results) * 0.95) - 1]
    return {
        "fixture_decisions": reports,
        "false_passes": false_pass,
        "false_blocks": false_block,
        "concurrent_clients": workers,
        "retry_requests": len(results),
        "retry_p95_ms": round(p95, 2),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=8, choices=range(1, 33))
    args = parser.parse_args()
    with httpx.Client(
        base_url="http://127.0.0.1:8000", trust_env=False, timeout=20
    ) as client:
        print(json.dumps(verify(client, args.workers), indent=2))
