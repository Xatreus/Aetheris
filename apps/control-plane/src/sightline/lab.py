"""Self-contained CPU training, model registry and release rehearsal for the local lab."""

import argparse
import json
import os
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

from . import cli, db


def split_digits():
    import numpy as np
    from sklearn.datasets import load_digits
    from sklearn.model_selection import train_test_split

    features, labels = load_digits(return_X_y=True)
    train_ids, test_ids = train_test_split(
        np.arange(len(labels)), test_size=0.35, random_state=42, stratify=labels
    )
    return features, labels, train_ids, test_ids


def profile(x, predictions):
    import numpy as np

    hist = np.bincount((x.mean(axis=1) * 2).astype(int).clip(0, 19), minlength=20)
    return {
        "feature": "mean-pixel-half-units-v1",
        "bins": {f"bin-{i:02}": int(n) for i, n in enumerate(hist)},
        "predictions": {
            str(i): int(n) for i, n in enumerate(np.bincount(predictions, minlength=10))
        },
    }


def observe(model, x, y, ids):
    """Warm the estimator, then time each individual prediction in milliseconds."""
    model.predict(x[:1])
    values = []
    predictions = []
    for i, (case, expected) in enumerate(zip(ids, y, strict=True)):
        start = perf_counter_ns()
        actual = int(model.predict(x[i : i + 1])[0])
        elapsed = (perf_counter_ns() - start) / 1_000_000
        predictions.append(actual)
        values.append(
            {
                "case_id": case,
                "cohort": f"digit-{expected}",
                "quality": int(expected == actual),
                "latency_ms": elapsed,
                "outcome": "ok",
            }
        )
    return values, predictions


def train(root, api):
    os.environ["MLFLOW_ENABLE_TELEMETRY"] = "false"
    os.environ["MLFLOW_DISABLE_AGENT_HINT"] = "1"
    import mlflow
    import numpy as np
    import sklearn
    import skops.io
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import accuracy_score, confusion_matrix, f1_score
    from sklearn.svm import SVC
    from threadpoolctl import threadpool_limits

    uri = "sqlite:///" + (root / "mlflow.db").as_posix()
    mlflow.set_tracking_uri(uri)
    mlflow.set_registry_uri(uri)
    exp = "Aetheris digits"
    if mlflow.get_experiment_by_name(exp) is None:
        mlflow.create_experiment(exp, artifact_location=(root / "artifacts").as_uri())
    mlflow.set_experiment(exp)
    registry = "aetheris-digits"
    client = mlflow.MlflowClient()
    features, labels, train_ids, test_ids = split_digits()
    x, y = features[test_ids], labels[test_ids]
    ids = [f"image-{i}" for i in test_ids]
    workload = db.digest({"ids": ids, "features": x.tolist(), "labels": y.tolist(), "seed": 42})
    models = [
        ("champion", SVC(gamma="scale")),
        ("compact", SVC(C=4, gamma=0.001)),
        (
            "challenger",
            LogisticRegression(
                max_iter=2000,
                **({"alpha": 10.0} if "alpha" in LogisticRegression().get_params() else {"C": 0.1}),
            ),
        ),
    ]
    summaries = []
    with threadpool_limits(limits=1):
        for name, model in models:
            with mlflow.start_run(run_name=name) as run:
                model.fit(features[train_ids], labels[train_ids])
                rows, pred = observe(model, x, y, ids)
                # The same held-out images at reduced contrast form a controlled stress test.
                shifted = np.rint(x * 0.45)
                stressed = model.predict(shifted)
                metrics = {
                    "accuracy": accuracy_score(y, pred),
                    "macro_f1": f1_score(y, pred, average="macro"),
                    "p95_ms": float(
                        np.percentile([r["latency_ms"] for r in rows], 95, method="inverted_cdf")
                    ),
                    "shift_accuracy": accuracy_score(y, stressed),
                }
                mlflow.log_params(
                    {
                        "split_seed": 42,
                        "train_cases": len(train_ids),
                        "test_cases": len(test_ids),
                        "estimator": type(model).__name__,
                        **model.get_params(deep=False),
                    }
                )
                mlflow.set_tag("workload_sha256", workload)
                mlflow.log_metrics(metrics)
                mlflow.log_dict(
                    {"classes": list(range(10)), "counts": confusion_matrix(y, pred).tolist()},
                    "confusion.json",
                )
                logged = mlflow.sklearn.log_model(
                    model,
                    name="classifier",
                    serialization_format="skops",
                    signature=mlflow.models.infer_signature(x, np.asarray(pred)),
                    pip_requirements=[
                        f"scikit-learn=={sklearn.__version__}",
                        f"numpy=={np.__version__}",
                        "skops",
                    ],
                )
                folder = Path(mlflow.artifacts.download_artifacts(artifact_uri=logged.model_uri))
                artifact = next(folder.glob("*.skops"))
                restored = skops.io.load(artifact)
                if not np.array_equal(restored.predict(x), pred):
                    raise RuntimeError("Saved classifier changed the predictions")
                digest = sha256(artifact.read_bytes()).hexdigest()
                version = mlflow.register_model(logged.model_uri, registry)
                client.set_registered_model_alias(registry, name, str(version.version))
                if int(client.get_model_version_by_alias(registry, name).version) != int(
                    version.version
                ):
                    raise RuntimeError("Registry alias mismatch")
                ref = {
                    "registry": registry,
                    "version": int(version.version),
                    "run_id": run.info.run_id,
                    "algorithm": type(model).__name__,
                }
                manifest = {
                    "service": "digits",
                    "environment": "lab",
                    "version": f"{name}-v{version.version}",
                    "model": ref,
                    "workload_sha256": workload,
                    "artifact_sha256": digest,
                    "evaluator": "digits-accuracy-v1",
                    "reference": profile(x, pred),
                    "cases": ids,
                }
                sealed = cli.upload(api, manifest, rows)
                mlflow.set_tags({"artifact_sha256": digest, "aetheris_run_id": sealed["run_id"]})
                entry = {"name": name, "run": sealed["run_id"], "model": ref, **metrics}
                if summaries:
                    result = cli.evaluate(api, "digits", summaries[0]["run"], sealed["run_id"])
                    drift = (
                        api.post(
                            f"/v2/decisions/{result['id']}/drift",
                            json={
                                "source": "controlled_shift",
                                "artifact_sha256": digest,
                                "profile": profile(shifted, stressed),
                                "correct": int((stressed == y).sum()),
                            },
                        )
                        .raise_for_status()
                        .json()
                    )
                    entry.update(
                        decision=result["decision"],
                        decision_id=result["id"],
                        reasons=result["reasons"],
                        input_js=drift["input_js"],
                        prediction_js=drift["prediction_js"],
                    )
                    mlflow.set_tags(
                        {"release_verdict": result["decision"], "aetheris_decision": result["id"]}
                    )
                    mlflow.log_metrics(
                        {"input_js": drift["input_js"], "prediction_js": drift["prediction_js"]}
                    )
                summaries.append(entry)
    return {
        "dataset": "sklearn-digits",
        "held_out": len(ids),
        "training": len(train_ids),
        "models": summaries,
    }


def load_classifiers(root):
    """Load only local, non-pickle model bytes matching the saved run digests."""
    import sqlite3
    from contextlib import closing

    import skops.io

    items = {}
    with closing(sqlite3.connect(root / "decisions.db")) as connection:
        query = "SELECT manifest FROM runs WHERE sealed=1 AND service='digits' AND tenant='local'"
        for (raw,) in connection.execute(query):
            meta = json.loads(raw)
            if (meta.get("model") or {}).get("registry") == "aetheris-digits":
                items[meta["artifact_sha256"]] = meta
    recent = sorted(items.values(), key=lambda m: m["model"]["version"])[-3:]
    if [m["version"].rsplit("-v", 1)[0] for m in recent] != ["champion", "compact", "challenger"]:
        raise RuntimeError("Incomplete training run. Run the lab without --reuse.")
    selected = {meta["artifact_sha256"]: meta["version"] for meta in recent}
    found = {}
    for path in (root / "artifacts").rglob("*.skops"):
        if not path.resolve().is_relative_to(root) or path.stat().st_size > 16 * 1024 * 1024:
            continue
        data = path.read_bytes()
        checksum = sha256(data).hexdigest()
        if checksum in selected:
            found[selected[checksum]] = skops.io.loads(data)
    if len(found) != 3:
        raise RuntimeError("Missing local artifacts. Run the lab without --reuse.")
    return {name: found[name] for name in selected.values()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path(".aetheris-lab"))
    parser.add_argument(
        "--serve", action="store_true", help="Serve the dashboard locally after training"
    )
    parser.add_argument(
        "--reuse", action="store_true", help="Serve a previous workspace without retraining"
    )
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    if os.getenv("AETHERIS_MODE", "local") != "local" or "AETHERIS_IDENTITIES" in os.environ:
        parser.error(
            "Run the training demo in a separate local process without production identities"
        )
    if args.reuse and not args.serve:
        parser.error("--reuse requires --serve")
    os.environ.pop("AETHERIS_PROMETHEUS_URL", None)
    root = args.workspace.resolve()
    root.mkdir(parents=True, exist_ok=True)
    os.environ["DATABASE_URL"] = "sqlite:///" + (root / "decisions.db").as_posix()
    from .main import app

    if not args.reuse:
        from fastapi.testclient import TestClient

        with TestClient(app) as api:
            data = train(root, api)
            print(json.dumps(data, indent=2), flush=True)
    if args.serve:
        import uvicorn

        app.state.classifiers = load_classifiers(root)
        uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
