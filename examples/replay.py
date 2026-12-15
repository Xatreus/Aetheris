"""Generate two deterministic, synthetic CI fixtures for the release client."""

import argparse
import hashlib
import json
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def generate(version, latency):
    cases = [f"task-{i:04}" for i in range(1000)]
    manifest = {
        "service": "support",
        "environment": "test",
        "version": version,
        "cases": cases,
        "artifact_sha256": digest({"synthetic": version, "ms": latency}),
        "workload_sha256": digest(cases),
        "evaluator": "fixture-accuracy-v1",
    }
    return {
        "manifest": manifest,
        "results": [
            {
                "case_id": case,
                "outcome": "timeout" if i < 10 else "ok",
                "latency_ms": latency,
                "quality": int(i >= 60),
            }
            for i, case in enumerate(cases)
        ],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    for version, latency in (("baseline", 800), ("improved", 750), ("regression", 1600)):
        path = args.directory / (version + ".json")
        with path.open("x", encoding="utf8") as out:
            json.dump(generate(version, latency), out)
        print(path)
