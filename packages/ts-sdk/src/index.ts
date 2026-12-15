import { randomUUID } from "node:crypto";
import { metrics, SpanStatusCode, trace, type Attributes } from "@opentelemetry/api";

const scope = "aetheris-sdk";
const version = "0.3.0";
const instance = randomUUID();
const label = (s: string) => /^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/.test(s) ? s : "unknown";

export interface ObserveOperationInput {
  service: string;
  version: string;
  environment?: string;
  operation: string;
  attributes?: Record<string, string | number | boolean>;
}

function createInstruments() {
  const meter = metrics.getMeter(scope, version);
  return {
    operations: meter.createCounter("aetheris.operations"),
    errors: meter.createCounter("aetheris.operation.errors"),
    duration: meter.createHistogram("aetheris.operation.duration", { unit: "ms" }),
    requests: meter.createCounter("aetheris_requests"),
    latency: meter.createHistogram("aetheris_request_duration", { unit: "ms" }),
  };
}

// Applications can install their own OpenTelemetry providers before the first call.
let instruments: ReturnType<typeof createInstruments> | undefined;
let provider: ReturnType<typeof metrics.getMeterProvider> | undefined;

function current() {
  const active = metrics.getMeterProvider();
  if (!instruments || active !== provider) {
    instruments = createInstruments();
    provider = active;
  }
  return instruments;
}

async function observe<T>(input: ObserveOperationInput, operation: () => Promise<T>,
    request: boolean, failedResult?: (result: T) => boolean): Promise<T> {
  const started = performance.now();
  const name = label(input.operation);
  const dimensions: Attributes = {
    aetheris_service: label(input.service),
    aetheris_release: label(input.version),
    aetheris_environment: label(input.environment ?? "development"),
    aetheris_instance: instance,
  };
  const attrs: Attributes = {
    "service.name": dimensions.aetheris_service,
    "service.version": dimensions.aetheris_release,
    "deployment.environment": dimensions.aetheris_environment,
    "aetheris.operation": name,
    "aetheris.kind": request ? "request" : "operation",
  };
  for (const key of ["provider", "region"]) {
    const value = input.attributes?.[key];
    if (typeof value === "string") attrs["aetheris." + key] = label(value);
  }
  return trace.getTracer(scope, version).startActiveSpan("aetheris." + name,
    { attributes: attrs }, async span => {
      let failed = true;
      try {
        const result = await operation();
        try { failed = failedResult?.(result) ?? false; } catch { failed = true; }
        return result;
      } finally {
        const elapsed = performance.now() - started;
        // Do not replace a business exception or retry the business operation.
        try {
          span.setAttribute("aetheris.success", !failed);
          span.setAttribute("aetheris.latency_ms", elapsed);
          span.setStatus({ code: failed ? SpanStatusCode.ERROR : SpanStatusCode.OK });
          const m = current();
          if (request) {
            // Initialize both time series so the first error has a baseline.
            m.requests.add(failed ? 1 : 0, { ...dimensions, result: "error" });
            m.requests.add(failed ? 0 : 1, { ...dimensions, result: "ok" });
            m.latency.record(elapsed, dimensions);
          } else {
            const labels = { ...dimensions, aetheris_operation: name };
            m.operations.add(1, labels);
            m.duration.record(elapsed, labels);
            if (failed) m.errors.add(1, labels);
          }
        } catch { /* telemetry must not affect the result */ }
        try { span.end(); } catch { /* isolate external processors */ }
      }
    });
}

export function observeOperation<T>(input: ObserveOperationInput, operation: () => Promise<T>) {
  return observe(input, operation, false);
}

/** Call once per completed user request. Mark unsuccessful resolved responses explicitly. */
export function observeRequest<T>(input: ObserveOperationInput, operation: () => Promise<T>,
    failedResult?: (result: T) => boolean) {
  return observe(input, operation, true, failedResult);
}
