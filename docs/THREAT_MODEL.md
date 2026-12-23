# Threat model

Protect release integrity, workload identity, telemetry privacy and evidence retention. Local mode is a shared workspace for trusted users on loopback. All interfaces used by local Compose remain on a private Docker network or host loopback. Use production mode and a trusted TLS edge for shared use.

| Boundary | Controls | Remaining responsibility |
|---|---|---|
| Runner → API | Bearer token digests map to tenant, service, actor and role. A runner owns its cases. The release role supplies only run references. | Protect runner credentials, verify build provenance and ensure the runner measures the intended workloads. A trusted producer can still submit inaccurate data. |
| API → database | Scoped queries, unique keys, transaction locks, append-only audit writes and stored SHA-256 digests | Restrict migration credentials. A digest helps detect changes but cannot resist an administrator rewriting both inputs and digests. Keep separate immutable backups where required. |
| SDK → Collector | Bounded identifiers, optional attribute allowlist, separate request and operation instruments, no raw exception messages | Keep user data out of operation names, version labels, attributes and IDs. The receiver is private. Enforce ingress identity, TLS, per-source limits and allowed vocabulary externally. |
| Collector → storage | Attribute minimization and persistent metric queue in the example configuration | Restrict exporters and receivers. The transforms do not scrub arbitrary resource attributes, span names or event data. Review any additional instrumentation before enabling it. |
| Reviewer → decisions | Service-scoped history and incident endpoints, human approvals, no automated deployment writes | Preserve audit history and investigate stale or incomplete observations before acting. |

The dashboard shell and bundled assets are public. Data endpoints use the same service and role checks as the API. The browser holds the bearer token in memory until reload. Use a short-lived read identity on a trusted device and keep exported reports private. Do not expose the local classifier demo or its MLflow database. Only reuse a workspace you control. A matching digest cannot establish provenance when both local files and the database can be replaced.

The [app evaluator](APP_EVALUATIONS.md) sends real synthetic requests to configured inference endpoints. Use dedicated test credentials, disable side effects, apply the tenant and service endpoint allowlist in production and constrain egress. Treat the app's replies and model judgments as untrusted data. Store the vault key separately from the database, protect exported reports and set provider-side budgets.

The [hosted agent](AGENT.md) shares bounded evidence, questions and remembered turns with approved providers. Explicitly authorize all fallback destinations. Keep secrets and personal text out of questions. Secure database snapshots and provider-side retention. The separate Ollama option receives aggregate signals and a closed list of tools through a loopback endpoint. Only enable this on an isolated host with a local model, cloud features disabled and appropriate egress controls. Treat model text as an unverified hypothesis. A valid structured response does not establish truth. Limit access and request concurrency to protect local compute.

The API requires a bounded Content-Length on writes and enforces 2 MiB at the request boundary. Configure matching limits, read timeouts, connection limits and request-rate controls at the trusted proxy. Do not expose the development server, raw Prometheus receiver, debug exporters, metrics endpoint or Phoenix on the public Internet. Keep operator telemetry on a separate trusted network.

Administrative and replay tokens should be random, independently revocable and rotated through a secret manager. If a producer is compromised, remove its token, roll replicas, quarantine suspect run IDs, create fresh trusted runs and record the review. An exception annotation never turns failed evidence into a pass.
