# Architecture and trust boundaries

Aetheris has two evidence paths. Both terminate at the same FastAPI control plane. The v2 replay path can participate in a CI gate. Request windows and distribution profiles produce advisory snapshots for human review.

| Stage | Input | Durable output |
|---|---|---|
| Register | Trusted producer and manifest | Scoped run with expected cases, workload, evaluator and build digest |
| Append | Up to 1,000 observations at a time | One result per run and case, in a single transaction |
| Seal | Run owner | Digest of manifest and ordered observations, even for incomplete runs |
| Compare | Release principal and two references | Immutable decision, policy snapshot, actor, timestamps, thresholds, measurements and reasons |
| Observe | OpenTelemetry request metrics | Private Prometheus series, queried by service, environment and version |
| Monitor drift | Producer, candidate artifact digest and new aggregate counts | Input and predicted class divergence against the sealed reference, plus optional labeled accuracy |
| Review | Decision ID | Linked windows, incident summary and optional time-limited exception records |

The [local lab](ML_LAB.md) trains and registers three classifiers in its own MLflow store. Each sealed run binds the estimator bytes, registry version, experiment run ID and evaluator to a held-out workload. Only the optional lab process loads classifiers. The standard API image runs without the ML dependencies.

The dashboard reads scoped service and decision summaries from `GET /v2/workspace`. Investigation combines the verified release, cohort changes, recent history, drift and available request telemetry. Only the dedicated canary and profile endpoints append measurements. Investigation returns a report for download without modifying release evidence.

An event submitted to `/v1/events` is an independent application record. V1 release and SLO calculators provide simulations. Generic traces supply investigative context. None of these can supply a v2 release verdict. No model or agent can override the deterministic checks.

PostgreSQL is the shared store. Local SQLite serializes writers. PostgreSQL locks the parent run during append and seal. A unique database constraint and idempotency key reconcile event retries. Quotas use one database row per tenant and a fixed one-minute window. All decision, audit and policy changes are transactional.

The production pilot assumes one isolated metrics backend and trusted Collector per tenant. Tenant identity is derived from the bearer mapping. Service names and release labels alone cannot enforce tenant separation. Allow only one trusted workload boundary per collector. For multiple tenants use independent private deployments until router-level isolation and separate stores are tested.

The TypeScript SDK records top-level requests and nested operations separately. Prometheus consumes OTLP metrics and scrapes control plane and Collector health. The optional Phoenix overlay adds trace inspection. No persistent prompt, response, model-account or billing integration is required.

See [replay](REPLAY.md), [operations](OPERATIONS.md) and [threat model](THREAT_MODEL.md).
