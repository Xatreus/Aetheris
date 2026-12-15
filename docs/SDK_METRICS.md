# Request telemetry

Start the Node SDK before work begins, or use the provider your application has already registered. Instruments are acquired lazily. Use one owner per process. Starting twice is harmless. Shutdown is terminal and flushes once. An export outage produces a warning and preserves the operation result.

```ts
import { observeOperation, observeRequest } from "@aetheris/sdk";
import { startAetherisTelemetry, stopAetherisTelemetry } from "@aetheris/sdk/telemetry";

startAetherisTelemetry();
const deployment = {service: "support", version: "v2", environment: "test"};
try {
  await observeRequest({...deployment, operation: "answer"}, async () => {
    await observeOperation({...deployment, operation: "retrieve"}, async () => 3);
    return {status: 200};
  }, response => response.status >= 500);
} finally {
  await stopAetherisTelemetry();
}
```

The package is workspace-local. Build in `packages/ts-sdk` and use a local package dependency or import the compiled modules as in [the integration test](../packages/ts-sdk/tests/pipeline.mjs). In a server, shut down on process termination after draining requests.

- Wrap each incoming request once. Throw on timeouts or classify unsuccessful resolved responses with the predicate. Use `observeOperation` only for internal steps. Only top-level request counters and histograms enter canary queries.
- Keep service, release and environment equal to the replay manifest. Use immutable deployment labels and a bounded vocabulary. A per-process instance ID separates cumulative counters across replicas. Nested metrics also include operation. Avoid user IDs, prompts, URLs and arbitrary data. Only provider and region are accepted as optional span fields.
- OTLP/HTTP defaults to `http://127.0.0.1:4318`. Configure `OTEL_EXPORTER_OTLP_ENDPOINT` or the full `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` and `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT`. Use TLS and a private Collector for shared deployments. Automatic third-party instrumentation is disabled.
- Metrics flush every five seconds and at shutdown. The Collector uses a persistent sending queue with bounded retries. Monitor dropped points, disk usage and queue depth. Collector restarts can still lose unflushed work. Protect the receiver and restrict ingress to trusted producers.
- Start optional Phoenix with `docker compose -f docker-compose.yml -f compose.phoenix.yaml --profile observability up -d --build --wait`. View traces at http://127.0.0.1:6006. The base profile exports trace counts to debug only.

Call `POST /v2/decisions/{id}/canary` with a release identity. The API reads a fixed five-minute Prometheus window and records a separate snapshot. Counter increases account for resets and extrapolate at window edges, so totals can be fractional. The 95th percentile is estimated from summed histogram buckets. A missing backend returns 503. Missing or stale series, query failures and low volume yield inconclusive evidence. See [burn rates](SLO_AND_ERROR_BUDGETS.md).
