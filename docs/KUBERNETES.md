# Kubernetes and PostgreSQL release procedure

The manifests are for a private environment with existing PostgreSQL, a trusted TLS ingress, a private metrics service, a secret manager and a registry. No step in the renderer contacts a cluster. Use independent environments per tenant. Do not deploy the development Compose database or the classifier lab.

For the [interactive workspace](WORKSPACE.md), provision a stable Fernet key as `AETHERIS_VAULT_KEY` in the existing `aetheris-providers` Secret. Supply it to all API replicas and back it up separately from PostgreSQL. Recover it together with any restored database. Without a key, production cannot save tests or personal provider credentials. Give each person a distinct actor and a short-lived `read` plus `agent` identity. Limit allowed providers using `AI_FALLBACK_ORDER` and enforce egress and quotas for each destination.

For [automated app evaluations](APP_EVALUATIONS.md), add `AETHERIS_APP_ENDPOINTS` to that Secret with exact HTTPS test endpoints per tenant and service. Allow only those destinations in the egress policy. A missing allowlist blocks production app connections. Test the background worker and alert routing in staging before enabling any recurring runs.

## Build and render

Build the runtime from `apps/control-plane` with BuildKit, run CI and scan the image, then publish through an approved private registry process. Record its immutable digest and the previous working image and schema. The checked-in image reference deliberately cannot resolve. Render with the actual registry reference.

```sh
python scripts/render_kubernetes.py "$APPROVED_IMAGE_WITH_DIGEST" reports/rollout
```

Review both outputs. Prepare the `sightline` namespace with [namespace.yaml](../infra/kubernetes/namespace.yaml). Supply these Secrets through your cluster secret manager. Never commit values.

| Secret | Fields and scope |
|---|---|
| `aetheris-migration` | `database-url` with database owner privileges. Mount only in the migration Job. |
| `sightline-database` | `database-url` with the restricted application role. Use `postgresql+psycopg` with TLS hostname verification and trusted CA material. |
| `aetheris-workloads` | `identities`, `prometheus-url`, `metrics-tenant` and `proxy-addresses` as described in [Operations](OPERATIONS.md). Only trust the ingress proxies. |
| `aetheris-providers` | Optional. Supply only the provider variables from [.env.example](../.env.example) with `AETHERIS_AI_TENANT` set to the precise tenant ID. Credentials stay on the API pods. Restart pods after rotation. |
| `aetheris-monitor` | Optional. Use `AETHERIS_URL` over trusted HTTPS, `AETHERIS_TOKEN` with read and release roles, `AETHERIS_DECISION`, `AETHERIS_ALERT_URL` and `AETHERIS_ALERT_SECRET`. The monitor starts suspended. |

Restrict ingress to the private TLS gateway and readiness probes. Sanitize forwarded headers. Enforce request limits, per-identity quotas and a proxy timeout suitable for the investigation budget. Restrict egress to DNS, PostgreSQL, the metrics service and the exact approved provider hosts via your egress gateway. Give only the monitor access to the alert receiver. Pods use a read-only filesystem without service account tokens. The sample assumes public trust roots. Mount your private CA and configure trust if needed.

## After staging approval

1. Test backup restoration and record the database recovery point. Verify Secrets, ingress, storage encryption and network rules. Use a maintenance window for migration to 004. The former image checks for its exact schema revision, so old replicas can fail readiness after the change.
2. Run server-side dry runs of the rendered manifests against staging. Apply the migration Job alone. Wait for `job/aetheris-migrate-004` to complete and verify the Alembic revision. Run [runtime grants](../infra/postgres/runtime.sql) as the owner. Remove the migration credential from the environment once the job has finished.
3. Apply `runtime.yaml` and watch `deployment/sightline-control-plane`. Confirm two ready replicas, TLS-only protected routes, isolated identities and no unauthenticated workspace access. Repeat an investigation against both replicas, then forget its context. Validate the ten-minute cleanup job.
4. Submit a known pass, a critical failure and insufficient evidence. Run the [live checks](AGENT.md) with approved synthetic data. Exercise an outage, quota exhaustion, invalid JSON, withdrawn credentials and a restore. Measure throughput and p95 at twice the expected peak, then finish the [launch checklist](OPERATIONS.md). The GitHub tests do not qualify a specific cluster.
5. For a reviewed canary only, configure a passing decision, a monitored release and ongoing observed profiles. Unsuspend `aetheris-monitor` for this decision. Renew the evidence before expiry. Monitor failed Jobs independently, including API and webhook outages. Keep expansion under explicit operator control.

## Monitoring and rollback

`aetheris monitor DECISION_ID --require-drift` captures a five-minute canary and compares the latest observed profile among the most recent 20 drift entries. A trusted producer must push the observed batches through the drift API. Controlled stress tests never satisfy this requirement. A stale replay, missing or stale required drift (over ten minutes), unavailable canary or review status holds expansion. Exit 0 indicates current checks passed, 1 indicates hold and 2 indicates a check or delivery failure. This command cannot authorize promotion. The optional `--investigate` appends an incident report after notification. Use the release identity for rules-only investigations.

A hold posts a minimal JSON event to the configured HTTPS webhook. Verify `X-Aetheris-Signature` against `sha256=` followed by the hex HMAC-SHA256 of the exact request bytes. Use a random signing secret of at least 32 bytes, reject old timestamps and deduplicate by `Idempotency-Key`. Use your receiver to route notifications to paging, email or Slack. Delivery failure exits nonzero. Configure cluster alerts for missed schedules.

If a workload regresses, stop expansion and route traffic to its recorded known-good build through the service owner’s rollout system. Preserve the decision and investigation. Recheck fresh health and record the incident. For the Aetheris control plane, render the known-good image digest and reapply its reviewed runtime if schema-compatible. To return to revision 001, quiesce writers and restore the verified pre-upgrade database into a separate instance before switching credentials and the old image. Preserve post-upgrade evidence separately. Never downgrade the live database in place.
