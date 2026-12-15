import test from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { once } from "node:events";

for (const order of ["example","early","late","outage"]) {
  test("OTLP delivery / " + order, { timeout: 30000 }, async t => {
    const packets = [];
    const server = createServer(async(req,res)=>{
      const chunks=[];
      for await (const chunk of req) chunks.push(chunk);
      packets.push(JSON.parse(Buffer.concat(chunks)));
      res.writeHead(200,{"Content-Type":"application/json"}).end("{}");
    });
    server.listen(0,"127.0.0.1");
    await once(server,"listening");
    const base = "http://127.0.0.1:"+server.address().port;
    t.after(()=>server.close());
    if(order==="outage") server.close();
    const child=spawn(process.execPath,[order==="example"?"dist/example.js":"tests/exercise.mjs",order],{
      env:{...process.env,OTEL_EXPORTER_OTLP_TRACES_ENDPOINT:base+"/v1/traces",
        OTEL_EXPORTER_OTLP_METRICS_ENDPOINT:base+"/v1/metrics"},stdio:"inherit",timeout:20000});
    const [code]=await once(child,"exit");
    assert.equal(code,0);
    if(order==="outage") return;
    assert.ok(!JSON.stringify(packets).includes("forbidden-fixture"));
    const spans=packets.flatMap(p=>p.resourceSpans??[]).flatMap(r=>r.scopeSpans).flatMap(s=>s.spans);
    const metrics=packets.flatMap(p=>p.resourceMetrics??[]).flatMap(r=>r.scopeMetrics).flatMap(s=>s.metrics);
    const instrument=name=>metrics.filter(m=>m.name===name).at(-1);
    const points=name=>instrument(name).sum.dataPoints;
    const value=p=>Number(p.asDouble??p.asInt);
    const demo=order==="example";
    assert.equal(spans.length,demo?1:102);
    assert.equal(value(points("aetheris.operations")[0]),demo?1:2);
    assert.equal(Number(instrument("aetheris.operation.duration").histogram.dataPoints[0].count),demo?1:2);
    if(!demo) {
      assert.equal(value(points("aetheris.operation.errors")[0]),1);
      assert.deepEqual(points("aetheris_requests").map(value).sort((a,b)=>a-b),[3,97]);
      const hist=instrument("aetheris_request_duration").histogram.dataPoints[0];
      assert.ok(hist.explicitBounds.includes(2000));
      assert.equal(Number(hist.count),100);
    }
  });
}
