# Aetheris

[![CI](https://github.com/Xatreus/Aetheris/actions/workflows/ci.yml/badge.svg)](https://github.com/Xatreus/Aetheris/actions/workflows/ci.yml)

**Would you ship a model update if it doubled latency while staying under your 2 second limit?**

Aetheris helps an ML team make that decision. Replay a fixed workload against two builds, compare latency, failures and task quality, then check live request health during a canary. Every release verdict links to its policy and inputs. A separate advisory snapshot records what happened under traffic.

**Private pilot · control plane 0.2.0 · Node SDK 0.3.0**. No paid service or model API key is needed for the demo. All fixtures are synthetic. Run the [qualification checklist](docs/OPERATIONS.md) before enabling enforcement. Production deployment and automatic rollback are outside the demo.

[Architecture](docs/ARCHITECTURE.md) · [Replay contract](docs/REPLAY.md) · [SDK](docs/SDK_METRICS.md) · [Operations](docs/OPERATIONS.md) · [Security](docs/THREAT_MODEL.md)

## Try a release locally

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

From the root, `docker compose --profile observability down` stops the stack and preserves the volumes. Both quickstarts share a keyless local workspace by default. Keep them on loopback. Back up existing data before upgrading.

## How it works

```mermaid
flowchart LR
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
```

Use `POST /v2/releases/evaluate` for paired decisions. The v1 release and SLO endpoints remain standalone simulations. They accept caller measurements and cannot authorize a deployment. Legacy events remain quarantined until their ownership is separately established.

## Verification

```sh
cd apps/control-plane
uv run --frozen --extra dev pytest
uv run --frozen --extra dev ruff check src tests
```

CI repeats the Python suite on a disposable PostgreSQL database, installs the wheel, checks migrations, runs the SDK and Compose pipeline, compares restored decision digests and scans the runtime image. See the [workflow](.github/workflows/ci.yml) for the exact scope. The [license](LICENSE) applies.
