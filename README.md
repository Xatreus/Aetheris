# Aetheris

[![CI](https://github.com/Xatreus/Aetheris/actions/workflows/ci.yml/badge.svg)](https://github.com/Xatreus/Aetheris/actions/workflows/ci.yml)

**Connect an AI app, describe how it should behave and get a report on what breaks.**

## What you can test

Connect a staging API and describe a good answer. For example, tell Aetheris that shipping is free from 5,000 cents and express always adds 800. It generates requests, tests boundary cases, repeats a sample and saves the actual replies alongside the judgments. You can inspect a failure, fix the app and rerun the same questions.

- **App evaluations** track failures, uncertain judgments, regressions, errors and p95 latency. Run once or schedule checks. Changing requirements preserves past reports and resets comparisons.
- **Prompt tester** compares models and instructions. Paste existing answers to check them locally or configure live providers in Settings.
- **Release reviews** compare builds on matched inputs and highlight regressions that overall accuracy can hide.

Use an authorized JSON endpoint with side effects disabled. The generator and reviewers use configured AI providers. Keep private data out of test traffic. For multi-field APIs, use a test adapter. Check the cited evidence before making a release decision.

## Quick start

Start Aetheris on a fresh install with Python 3.11+ and uv from the repository root.

```sh
uv run --project apps/control-plane --locked python scripts/local.py serve
```

On Windows with the project environment already installed, run `.\apps\control-plane\.venv\Scripts\python.exe scripts/local.py serve`. Open [Apps](http://127.0.0.1:8000/dashboard). Connect an authorized test API with side effects disabled, describe its rules, and choose how often to repeat the evaluation. Aetheris generates up to 200 synthetic cases, checks replies, highlights regressions and suggests fixes. See [app evaluations](docs/APP_EVALUATIONS.md) for API formats, request limits, scheduling and privacy.

For an individual prompt, open [Prompt tester](http://127.0.0.1:8000/dashboard#tester) and choose **Paste answers** for local checks, or **Add API keys** for live tests. Try **Compare models** to run a second model or change instructions on the same model. Ask Aetheris can suggest a hard case, explain a failure or draft revised instructions. See [the workspace guide](docs/WORKSPACE.md) for data handling and imports.

## Release evidence

Aetheris compares two builds on the same cases, checks which groups got worse and records the release decision. In the example below, the faster classifier cleared a 90% accuracy floor. It also missed 20 images the baseline got right and recovered just one. Aetheris blocked the release.

[Run the ML lab](docs/ML_LAB.md) · [Replay your own service](docs/REPLAY.md) · [Architecture](docs/ARCHITECTURE.md) · [SDK](docs/SDK_METRICS.md) · [Operations](docs/OPERATIONS.md) · [Security](docs/THREAT_MODEL.md)

![Aetheris release review showing a blocked classifier and accuracy for each digit](docs/dashboard.png)

## Investigate a real service

[Configure the five providers and run a live handoff check](docs/AGENT.md) · [Try the edge-case dataset](examples/edge-cases.jsonl) · [Prepare Kubernetes and PostgreSQL](docs/KUBERNETES.md)

The v2 agent supports Groq, Gemini, Z.ai, NVIDIA and Cloudflare in order. It retries failed steps with the same context and keeps scoped conversation history in SQL. A deterministic release gate checks critical cases, regression counts, latency, quality, cost and token budgets. The Python runner accepts JSONL assertions and custom scorers. Hosted access is opt-in. Run locally without credentials to keep investigations rule-based.

## Train and compare three classifiers

From the repository root with Python 3.11+ and [uv](https://docs.astral.sh/uv/) installed, run

```sh
cd apps/control-plane
uv run --locked --extra ml python -m sightline.lab --serve
```

Open [Releases](http://127.0.0.1:8000/releases). The first run installs dependencies, trains on 1,168 handwritten digits and compares predictions on 629 held-out images. Everything runs locally on CPU. No API key is required. Use `--serve --reuse` to reopen saved results.

| Build | Test accuracy | Local p95 per prediction | Decision |
|---|---:|---:|---|
| Champion · support vector classifier | 98.89% | 0.377 ms | Baseline |
| Compact · second support vector classifier | 98.89% | 0.327 ms | Pass |
| Challenger · logistic regression | 95.87% | 0.245 ms | Block |

These are measurements from one Windows run. Timings and decisions can vary with hardware and load. The [experiment notes](docs/ML_LAB.md) cover the dataset, MLflow registry, uncertainty, controlled contrast change and how to interpret the results.

1. In **Release review**, select the challenger. Compare the error rate with accuracy and see what happened to digit 8.
2. Open **Drift monitor** to see how lowering contrast affected the model. The stress test is labeled separately from live traffic.
3. Run **Investigation** to inspect the evidence and download a report. Rules work offline. An optional local Ollama model can prioritize checks and suggest an explanation for human review.
4. Use **Try models** to draw a digit and compare the three saved classifiers.

**Release candidate · control plane 0.4.0 · Node SDK 0.3.0.** Keep the lab on loopback. Follow the [qualification checklist](docs/OPERATIONS.md) before enabling enforcement. Aetheris leaves deployment and rollback to a human operator.

## Test a service with synthetic fixtures

Stop the lab first if it is using port 8000.

From the repository root with Python 3.11+ and uv installed, run the following in a terminal.

```sh
cd apps/control-plane
uv sync --locked --extra dev
uv run --frozen uvicorn sightline.main:app --host 127.0.0.1 --port 8000
```

In a second terminal at the repository root, run

```sh
uv run --frozen --project apps/control-plane python examples/verify_pilot.py
```

The script submits 1,000 matched cases per build and checks two known outcomes. It also retries one synthetic event concurrently, verifies a single event ID and reports p95 retry time. Open [interactive API docs](http://127.0.0.1:8000/docs) or [decision history](http://127.0.0.1:8000/v2/decisions?service=support). Each run adds new records to the local SQLite file.

| Fixture | p95 latency | Error rate | Task quality | Expected outcome |
|---|---:|---:|---:|---|
| Baseline | 800 ms | 1% | 0.94 | Reference |
| Improved | 750 ms | 1% | 0.94 | Pass |
| Regression | 1,600 ms | 1% | 0.94 | Block on 100% latency increase |

The default policy allows a 20% relative increase. Missing, stale, incompatible or incomplete evidence yields `inconclusive`. Only a pass returns exit code 0. The [CLI walkthrough](docs/REPLAY.md) shows how to supply your own evidence.

## Run the telemetry stack

Stop the standalone API first. With Docker Compose, Node 24 and pnpm 11.25.0, run

```sh
docker compose --profile observability up -d --build --wait
cd packages/ts-sdk
pnpm install --frozen-lockfile --ignore-scripts
pnpm run build
pnpm test
node tests/pipeline.mjs
```

The pipeline test warms up two releases, sends 100 requests per release with nested operations and three errors in the candidate, then reads the candidate window through FastAPI. Expect approximately 3% errors and `review`. Live rates are estimates. The paired replay verdict remains unchanged.

From the root, `docker compose --profile observability down` stops the stack and preserves the volumes. The standalone API and Compose each default to a keyless local workspace. Keep them on loopback. Back up existing data before upgrading.

## How it works

```mermaid
flowchart LR
  ML[Local training] --> M[(MLflow registry)]
  ML --> R
  CI[Trusted replay runner] --> R[Runs and sealed cases]
  R --> DB[(PostgreSQL or local SQLite)]
  DB --> G[Paired release gate]
  G --> D[Decision and audit history]
  App[AI service] --> SDK[TypeScript SDK]
  SDK --> O[OpenTelemetry Collector]
  O --> P[(Prometheus)]
  O -. optional traces .-> X[Phoenix]
  P --> W[Canary snapshots]
  D --> I[Human incident review]
  W --> I
  R --> F[Profile comparison]
  F --> I
  I --> V[Dashboard and investigation report]
```

Use `POST /v2/releases/evaluate` for paired decisions. The v1 release and SLO endpoints remain standalone simulations. They accept caller measurements and cannot authorize a deployment. Legacy events remain quarantined until their ownership is separately established.

## Verification

```sh
cd apps/control-plane
uv run --frozen --extra dev pytest
uv run --frozen --extra dev ruff check src tests
```

The model lab job retrains the classifiers, reloads the saved artifacts and exercises desktop and mobile layouts in Chrome. CI also repeats the Python suite on a disposable PostgreSQL database, installs the wheel, checks migrations, runs the SDK and Compose pipeline, compares restored decision digests and scans the runtime image. See the [workflow](.github/workflows/ci.yml) for the exact scope. The [license](LICENSE) applies.
