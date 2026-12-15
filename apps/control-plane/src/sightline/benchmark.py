"""Measure the loopback lab's three-model prediction endpoint with a fixed, small workload."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

import httpx


def benchmark(port):
    import numpy as np

    from .lab import split_digits

    x, _, _, cases = split_digits()
    inputs = [{"pixels": x[i].astype(int).tolist()} for i in cases[:208]]
    url = f"http://127.0.0.1:{port}"
    with httpx.Client(base_url=url, trust_env=False, timeout=10) as client:
        workspace = (
            client.get("/v2/workspace", params={"service": "digits"}).raise_for_status().json()
        )
        if not workspace.get("can_predict"):
            raise RuntimeError("Start the local digits lab first")

        def predict(body):
            start = perf_counter()
            response = client.post("/v2/lab/predict", json=body)
            elapsed = (perf_counter() - start) * 1000
            results = response.raise_for_status().json()["predictions"]
            names = tuple(p["version"] for p in results)
            if (
                len(set(names)) != 3
                or len(results) != 3
                or any(p["digit"] not in range(10) for p in results)
            ):
                raise ValueError("Invalid three-model prediction")
            return elapsed, names

        with ThreadPoolExecutor(max_workers=4) as pool:
            warmup = list(pool.map(predict, inputs[:8]))
            names = warmup[0][1]
            start = perf_counter()
            results = list(pool.map(predict, inputs[8:]))
            duration = perf_counter() - start
        if any(ids != names for _, ids in results):
            raise ValueError("Model versions changed mid-run")
        timings = [ms for ms, _ in results]
        p50, p95, p99 = np.percentile(timings, [50, 95, 99], method="inverted_cdf")
    return {
        "scope": "loopback-http",
        "models": list(names),
        "concurrency": 4,
        "warmup_requests": 8,
        "successful_requests": len(results),
        "requests_per_second": round(len(results) / duration, 2),
        "p50_ms": round(float(p50), 3),
        "p95_ms": round(float(p95), 3),
        "p99_ms": round(float(p99), 3),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.port), indent=2))
