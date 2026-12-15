import assert from "node:assert/strict";
import { startAetherisTelemetry, stopAetherisTelemetry } from "../dist/telemetry.js";

const early = process.argv[2] === "early" ? await import("../dist/index.js") : null;
startAetherisTelemetry();
startAetherisTelemetry();
const {observeOperation, observeRequest} = early ?? await import("../dist/index.js");
const input = {service:"support", version:"v2", environment:"test", operation:"fetch",
  attributes:{prompt:"forbidden-fixture",misc:"forbidden-fixture"}};
const original = new Error("forbidden-fixture");
assert.equal(await observeOperation(input, async()=>42),42);
await assert.rejects(observeOperation(input, async()=>{throw original}),e=>e===original);
for (let i=0;i<100;i++) {
  await observeRequest(input, async()=>i<3 ? 503 : 200, status=>status>=400);
}
await Promise.all([stopAetherisTelemetry(),stopAetherisTelemetry()]);
