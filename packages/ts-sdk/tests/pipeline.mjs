// Local Compose acceptance test. Two versions share a service and a workload.
import assert from "node:assert/strict";
import { randomUUID, createHash } from "node:crypto";
import { setTimeout as delay } from "node:timers/promises";
import { startAetherisTelemetry,stopAetherisTelemetry } from "../dist/telemetry.js";
import { observeRequest,observeOperation } from "../dist/index.js";

const service = "support";
const environment = "test";
const hash = x => createHash("sha256").update(x).digest("hex");
const cases = Array.from({length:100}, (_,i)=>"c"+i);
const suffix = randomUUID().slice(0,8);
const versions = ["v1-"+suffix,"v2-"+suffix];

async function post(path, body) {
  const response = await fetch("http://127.0.0.1:8000/v2/"+path,{
    method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)
  });
  assert.ok(response.ok, path + " returned " + response.status);
  return response.json();
}
async function replay(version) {
  const {run_id:id}=await post("runs",{service,environment,version,cases,evaluator:"accuracy-v1",
    artifact_sha256:hash(version),workload_sha256:hash(JSON.stringify(cases))});
  await post("runs/"+id+"/results",{results:cases.map(case_id=>({case_id,latency_ms:100,outcome:"ok",quality:1}))});
  assert.equal((await post("runs/"+id+"/seal",{})).complete,true);
  return id;
}
const [baseline_run_id,candidate_run_id]=await Promise.all(versions.map(replay));
const decision=await post("releases/evaluate",{service,baseline_run_id,candidate_run_id});
assert.equal(decision.decision,"pass");
const submit = (version,fail) => {
  const input={service,environment,version,operation:"support"};
  return observeRequest(input,()=>observeOperation({...input,operation:"nested"},async()=>fail?503:200),s=>s>=400);
};
startAetherisTelemetry();
try {
  // Initialize cumulative counters before capturing their increase.
  for (const version of versions) await submit(version,false);
  await delay(11000);
  for (let i=0;i<100;i++) {
    await submit(versions[0],false);
    await submit(versions[1],i<3);
  }
  await delay(6000);
  let result;
  for (let attempt=0;attempt<8;attempt++) {
    result=await post("decisions/"+decision.id+"/canary",{});
    console.log(result);
    if (result.status==="review") break;
    await delay(2500);
  }
  assert.equal(result.status,"review");
  assert.equal(result.release,versions[1]);
  // PromQL increase extrapolates to the window boundaries.
  assert.ok(Math.abs(result.error_rate-0.03)<0.003);
  assert.ok(result.estimated_requests>=99 && result.estimated_requests<145);
} finally { await stopAetherisTelemetry(); }
