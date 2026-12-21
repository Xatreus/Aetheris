# Aetheris ML lab

## Run a release review

From `apps/control-plane`, run the lab with [uv](https://docs.astral.sh/uv/). The first run downloads Python dependencies. The dataset ships with scikit-learn. Training and inference use the CPU.

```sh
uv run --locked --extra ml python -m sightline.lab --serve
```

Open [Release review](http://127.0.0.1:8000/dashboard). Use the release selector to compare the two candidates. **Model history** connects each decision to an MLflow version. **Try models** resizes a drawing to 64 integer intensities and posts them to the local service. A drawing is a quick demonstration and does not enter the benchmark.

Stop the server with Ctrl+C. Add `--reuse` to the same command to serve the last saved models. Omit `--serve` to train once and print JSON. Use `--workspace PATH` for a separate experiment and `--port 8765` to change the loopback port. Running the trainer again creates new versions. Keep the workspace private and in place because artifact paths are absolute.

## What the experiment measures

The [scikit-learn digits dataset](https://scikit-learn.org/stable/modules/generated/sklearn.datasets.load_digits.html) contains 1,797 labeled 8 × 8 images. A stratified split with seed 42 reserves 629 examples for evaluation. All three estimators train on the remaining 1,168 examples. The workload hash covers ordered test IDs, features, labels and seed. The runner compares the same ID and true-label cohort across models.

After a warm-up prediction, the runner times a single prediction per image with a monotonic clock and one numerical library thread. It counts an incorrect classification as a quality loss. A failed request is a separate reliability event. The table records one Windows run.

| Registry alias | Estimator | Correct | Macro F1 | p95 inference | Reduced contrast accuracy |
|---|---|---:|---:|---:|---:|
| champion | SVC, gamma scaled | 622/629 | 0.9888 | 0.377 ms | 90.46% |
| compact | SVC, C = 4, gamma = 0.001 | 622/629 | 0.9888 | 0.327 ms | 86.01% |
| challenger | Logistic regression | 603/629 | 0.9586 | 0.245 ms | 72.18% |

The compact model exchanged two correct predictions for two incorrect ones and passed this run. The challenger lost 20 and recovered one. Its accuracy fell 3.02 percentage points, exceeding the default 2 point allowance. The largest cohort loss was 6 of 61 images of digit 8, from 95.08% to 85.25%. The 5 point cohort allowance also blocked this release.

These are exploratory results on one split. Use a fresh evaluation set for a final model selection claim. Run multiple randomized timing trials on target hardware before setting operational latency thresholds. The [Linux CI reproduction](https://github.com/Xatreus/Aetheris/actions/runs/49508981551) had the same original accuracies and decisions. Logistic regression under reduced contrast scored 70.91% there. The two stress measurements ranged from 70.91% to 72.18%.

### Benchmark the running service

In a second terminal in `apps/control-plane`, run

```sh
uv run --locked --extra ml python -m sightline.benchmark --port 8000
```

This uses loopback only. Four worker threads share a connection pool. After eight warm-up requests, each of the next 200 images goes through HTTP, input validation and all three estimators. The script checks for three predictions and stable model versions, and fails on a request error. It reports throughput and nearest-rank p50, p95 and p99 latency. One local Windows run completed 200 requests at 350 requests/s, with p50 of 11.13 ms, p95 of 14.52 ms and p99 of 18.05 ms. A second run with the browser harness and concurrent test activity measured 178 requests/s and 36.89 ms p95. These short trials show sensitivity to host load. Network hops, authentication, concurrent deployments and sustained traffic need a separate staging test.

## Inspect MLflow

The workspace defaults to `.aetheris-lab`. It contains `decisions.db` for Aetheris, `mlflow.db` for tracking and the registry, and `artifacts/` for model files. To browse the default experiment, run this in a separate terminal in `apps/control-plane`.

```sh
uv run --locked --extra ml mlflow ui --backend-store-uri sqlite:///.aetheris-lab/mlflow.db --host 127.0.0.1 --port 5000
```

Open [MLflow](http://127.0.0.1:5000) and select **Aetheris digits**. Review parameters, evaluation metrics, `confusion.json` and the tags linking the run to an Aetheris decision. The registry is `aetheris-digits`. Aliases label roles in the experiment and never change live routing. The runner checks predictions after reloading each skops artifact, verifies the registered alias and seals the artifact SHA-256 with the experiment run and version. On reuse the local server checks the saved bytes against the run digests. Only reuse trusted local workspaces.

## Read the gate and the monitor separately

For binary outcomes Aetheris computes a 95% Wilson interval for each accuracy and an exact two-sided McNemar test on discordant cases. It multiplies cohort p-values by the number of groups, capped at 1. The challenger’s overall p-value was 0.000021. Digit 8 alone had an adjusted p-value of 0.703. The cohort limit is an operational rule. This sample gives weak statistical evidence for a digit-specific effect. Continuous scores use mean changes without binary tests. See the [policy contract](REPLAY.md).

A reference profile uses named counts for one feature and the predicted classes. The lab bins mean pixel intensity in half-unit steps with all values ≥ 9.5 in bin 19. It creates a deliberate contrast change by multiplying each pixel by 0.45 and rounding to the nearest integer. This is a stress experiment on the same images. The measured challenger divergence was 0.994 bits for the input histogram and 0.110 bits for predicted classes on Windows. A small output change can still mask a quality loss, as the compact model illustrates.

For your own model, include `reference` with `feature`, `bins` and `predictions` in the candidate manifest. The producer may then send a matching profile to `POST /v2/decisions/{id}/drift`. An example body for a separate two-bin service follows.

```json
{
  "source": "observed",
  "artifact_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
  "profile": {
    "feature": "length-v1",
    "bins": {"short": 150, "long": 50},
    "predictions": {"yes": 120, "no": 80}
  },
  "correct": 187
}
```

Replace the digest with the exact candidate SHA-256. Both histograms must count the same nonempty population. Use identical feature definitions and bin names. Omit `correct` if labels are unavailable. Use `controlled_shift` for synthetic stress. With sufficient volume, Jensen–Shannon divergence above 0.05 bits on either distribution or labeled accuracy below the frozen floor prompts review by default. Low volume yields `inconclusive`. A profile cannot change the original release decision. The API keeps drift and request windows separately visible.

## Investigate a decision

Choose **Investigation → Run investigation** or call `POST /v2/decisions/{id}/investigate` with a read identity. The report contains the decision digest, findings, tool results, recommended checks and a human review flag. Download JSON to retain the evidence. The lab disables live Prometheus access. For a connected service, follow the [operations guide](OPERATIONS.md) and configure the tenant’s metrics backend. A missing or stored request window cannot confirm current health.

Choose **Continue investigation** to compare fresh measurements with the last run. Both the optional model and the rules use the same prior aggregate signals. Failure of a model call leaves the rule-based comparison available. The previous hypothesis, raw records, service identifiers and user credentials never enter the model's context. **Clear context** forgets the comparison. Changing decisions or signing out drops the dashboard's reference.

API requests remain independent unless you send `{"remember": true}` or pass the returned `conversation_id` in the next request body. To forget it, POST the ID as `conversation_id` to `/v2/decisions/{id}/investigate/forget`. The server checks read access, tenant, actor, service, decision ID and digest. Each process retains at most 256 snapshots for 30 minutes of inactivity. Use a single worker or sticky sessions. If a snapshot expires or a worker restarts, clear context and start again. Neither the saved decision nor its evidence changes.

By default rules select the evidence and summarize findings. To use a local model, run [Ollama](https://docs.ollama.com/capabilities/structured-outputs) with cloud features disabled, choose an installed local model that supports structured output and set `AETHERIS_OLLAMA_MODEL` to its name before starting the API. No key or automatic model download is involved.

The investigator may make two tool selections and request one hypothesis from `127.0.0.1:11434/api/chat`. Only aggregate signals and approved tool names go to the model. The API validates the response, displays the hypothesis as unverified and falls back to rules on errors. It never accepts a model-generated query, endpoint, release verdict or deployment command. CI uses simulated model responses to check this contract. Validate the chosen local model on representative incidents before relying on its advice.

The [CI workflow](../.github/workflows/ci.yml) runs the lab and browser checks with no external model server. Download `model-lab-screens` from a run for desktop and mobile screenshots and the loopback benchmark.
