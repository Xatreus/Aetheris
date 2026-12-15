import { NodeSDK } from "@opentelemetry/sdk-node";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-http";
import { OTLPMetricExporter } from "@opentelemetry/exporter-metrics-otlp-http";
import { AggregationType, PeriodicExportingMetricReader } from "@opentelemetry/sdk-metrics";

let sdk: NodeSDK | undefined;
let shutdown: Promise<void> | undefined;

export function startAetherisTelemetry(): void {
  if (shutdown) throw new Error("Telemetry has shut down for this process");
  if (sdk) return;
  const base = (process.env.OTEL_EXPORTER_OTLP_ENDPOINT ?? "http://127.0.0.1:4318").replace(/\/$/, "");
  const traces = process.env.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT ?? base + "/v1/traces";
  const metrics = process.env.OTEL_EXPORTER_OTLP_METRICS_ENDPOINT ?? base + "/v1/metrics";
  const instance = new NodeSDK({
    autoDetectResources: false,
    logRecordProcessors: [],
    traceExporter: new OTLPTraceExporter({ url: traces, timeoutMillis: 3000 }),
    metricReaders: [new PeriodicExportingMetricReader({
      exporter: new OTLPMetricExporter({ url: metrics, timeoutMillis: 3000 }),
      exportIntervalMillis: 5000,
      exportTimeoutMillis: 4000,
    })],
    views: [{
      instrumentName: "aetheris_request_duration",
      aggregation: { type: AggregationType.EXPLICIT_BUCKET_HISTOGRAM,
        options: { boundaries: [5, 10, 25, 50, 100, 250, 500, 750, 1000, 1500, 2000, 3000, 5000, 10000, 60000] } },
    }],
  });
  instance.start();
  sdk = instance;
}

export function stopAetherisTelemetry(): Promise<void> {
  if (!sdk) return Promise.resolve();
  return shutdown ??= sdk.shutdown().catch(() => {
    process.emitWarning("Aetheris could not flush telemetry during shutdown");
  });
}
