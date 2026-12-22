# Operating a private pilot

## Deployment boundary

Use one service, one internal team and one private metrics backend initially. The included Compose stack uses local credentials and a database owner for developer convenience. Keep it on loopback. Use the [Kubernetes release procedure](KUBERNETES.md) to render the migration and application manifests. The Terraform directories provision no clusters. This repository does not publish an image or modify an external deployment.

**Roles.** The service owner defines SLOs, acceptable workload changes and rollback targets. The ML release owner maintains the dataset, scorer and build provenance. The platform operator controls identities, backups, networking and paging. Record named contacts and a spending limit in the deployment record.

## Credentials and startup

No model API key is required. The [agent](AGENT.md) can use an optional local model or five explicitly enabled hosted providers. A production service needs its own database, identity and transport configuration.

| Setting | Purpose |
|---|---|
| `AETHERIS_MODE=production` | Reject missing identity configuration and SQLite. Require HTTPS on protected routes. Disable interactive API docs. |
| `DATABASE_URL` | SQLAlchemy `postgresql+psycopg` URL with a scoped runtime login, certificate verification and managed credentials. Inject it at runtime. |
| `AETHERIS_IDENTITIES` | JSON mapping each lowercase SHA-256 digest of a bearer token to its tenant, actor, service and roles. |
| `AETHERIS_RPM` | Shared fixed-window requests per minute per tenant. Default 600. Limit unauthenticated traffic separately at ingress. |
| `AETHERIS_PROMETHEUS_URL` | Trusted private HTTPS Prometheus base URL. Supply the certificate chain through the runtime trust store. |
| `AETHERIS_METRICS_TENANT` | The only tenant authorized to use this backend. Configure it explicitly. |
| `FORWARDED_ALLOW_IPS` | Only the addresses of the TLS proxies that sanitize forwarded headers. Restrict pod ingress to those proxies and the readiness checker. |
| `AETHERIS_URL` and `AETHERIS_TOKEN` | CLI settings injected into approved runners. Use a separate identity per responsibility. |

Generate at least 32 random bytes for each token inside a secret manager. Deliver the opaque token to the client and only its hex SHA-256 digest to the API. Do not place either in source or CI logs. The JSON shape below uses a descriptive key that must be substituted before startup.

```json
{
  "<64 lower-case hex characters>": {
    "tenant": "team1",
    "service": "support",
    "actor": "replay-runner",
    "roles": ["ingest"]
  }
}
```

Issue a separate identity for `release`, one for `policy` and one for `read`. Use a dedicated reader with the additional `agent` role for hosted access. Production permits at most one non-read role per token. Keep the actor ID stable through rotation. Deploy the replacement digest alongside the original, update clients, confirm access and remove the retired digest from every replica. Test an old token after removal.

## Database and release procedure

1. Back up the database and record the previous application image digest, policy hash and schema version. Create a dedicated PostgreSQL database with separate migration and runtime roles. Revoke public schema creation for untrusted users.
2. With the migration owner's URL, run `python -m sightline.cli migrate` in the built image as a single pre-deploy job. The migration takes a PostgreSQL advisory lock. Existing unmanaged `reliability_events` rows remain untouched. The app reads only new, scoped tables. Never infer ownership from an old service label.
3. Provision `aetheris_app` outside the repository. Run [runtime grants](../infra/postgres/runtime.sql) as the owner. Keep schema ownership and legacy tables out of the runtime role. Use the restricted URL for API replicas.
4. Build `apps/control-plane/Dockerfile` with BuildKit. Scan and publish to your approved private registry, then render [the deployment](../infra/kubernetes/control-plane.yaml) with the resulting immutable image digest. Supply the referenced secrets through the cluster secret manager. The sample image name alone is insufficient. Configure private ingress, TLS termination and network policies. Verify the proxy strips client-supplied forwarding headers.
5. Check `GET /health` for process liveness and `GET /ready` for expected schema and readable tables. Use a disposable scoped run to verify write permissions and complete an authenticated decision on the actual deployment. Readiness does not assert that a metrics backend or runner is healthy.

### Recovery drill

Take an encrypted custom-format `pg_dump` and retain point-in-time recovery according to the service objective. Restore into a new isolated database using `pg_restore --exit-on-error`. Verify Alembic revision, row counts, the decision IDs and digests, API readiness, tenant boundaries and a known replay. Record data loss and elapsed recovery time against the agreed maximums. The hosted disposable test compares decision digests after restore. It cannot establish a production recovery time.

For application rollback, pause promotions, preserve the current evidence, restore the last compatible image and verify readiness. Reapply the prior policy as a new version if needed. For incompatible database changes restore into a separate database and validate it before redirecting traffic. Avoid destructive in-place downgrades.

## Monitoring and escalation

Collect `/metrics` using a read identity over HTTPS in production. The Compose configuration uses internal access for the local demo. Alert rules are in [alerts.yml](../infra/otel/alerts.yml). Connect the staging alert receiver to an operator before enabling enforcement. Monitor latency by route, 429 and 503 counts, collector queue saturation, failed exports, inconclusive windows, active series, disk growth and PostgreSQL connection saturation. Configure database-level alerts on the managed service.

| Symptom | Response |
|---|---|
| Missing data, stale samples or full queue | Hold promotion. Check Collector and backend health, service labels, time synchronization, disk capacity and dropped points. Re-evaluate after a fresh window. |
| Replay blocked | Inspect decision ID and policy, confirm matched manifests and reproduce the change. Fix the candidate and upload a new run. |
| Canary requires review | Compare release traffic and sanitized traces. Pause expansion. The human on call decides whether to route traffic back to the previous release. |
| Missing schema or credentials | Keep the replica out of rotation. Confirm migration, secret versions and role grants. Do not switch production into local mode. |

The example Prometheus retention is 15 days. Set explicit storage and queue budgets, approved telemetry and evidence lifetimes, and backup expiry before shared use. SQL evidence has no automated expiry. Archive or remove data through a reviewed tenant-scoped process that preserves required decision provenance. The runtime can delete expiring investigation contexts only.

## Launch checklist

- [ ] Verify two known releases, intentional data loss, conflicting retries, restart recovery and signed-off policy boundaries on representative data. Compare false passes and false blocks against known outcomes.
- [ ] Run at twice the agreed service peak in staging. Record ingestion throughput, database connections, error rate and p95 decision latency. The bundled eight-client retry check is a smoke test only.
- [ ] Rehearse backup restore, rollback, token rotation and an unavailable Collector. Demonstrate that no stale, absent or incomplete replay automatically passes.
- [ ] Run advisory comparisons through a proposed two-week observation period, longer for sparse traffic. Resolve disagreements and confirm on-call response, retention and cost limits.
- [ ] Authorize one small canary manually. Pause on a regression, unavailable evidence or a failed drill. Expand only after the service owner reviews both independent evidence paths.
