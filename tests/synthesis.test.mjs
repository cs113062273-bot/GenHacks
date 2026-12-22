import test from "node:test";
import assert from "node:assert/strict";
import { simulate, presets, policyOf, maskOf, policyCost, cost } from "../src/engine.ts";
import { Judge, conditions } from "../src/synthesis.ts";
import bench from "../docs/synthesis.json" with { type: "json" };

// Preset semantics must survive the extension to user-defined settings.
test("every preset is the same plan as its policy", () => {
  for (const { input } of presets.slice(0, 2))
    for (let m = 0; m < 64; m++) {
      const a = simulate(input, m), b = simulate(input, policyOf(m));
      assert.deepEqual(a.orders, b.orders);
      assert.equal(a.result.onTime, b.result.onTime);
      assert.equal(maskOf(policyOf(m)), m);
      assert.ok(Math.abs(policyCost(policyOf(m)) - cost(m)) < 1e-9);
    }
});

// Every tuned plan in the published benchmark qualifies at its level on both draw sets.
test("published tuned plans qualify where they are reported", () => {
  const w = bench.workloads[0];
  for (const r of w.rows.filter((r) => r.best))
    assert.ok(new Judge(w.input, w.target, conditions(r.k)).sure(r.best), "+" + r.k + "%");
});

import {checkRepair,fixedLoad,repair} from "../src/repair.ts";
import opening from "../docs/evidence/seed-271/opening.json" with {type:"json"};
import {zero,roundSeed,Oracle,boundary} from "../src/boundary.ts";
import {job,request} from "../contracts/wire.ts";
import solution from "../docs/evidence/seed-271/repair.json" with { type: "json" };
import records from "../docs/evidence/seed-271/receipts.json" with { type: "json" };
test("repair cache is reproducible and separate from all evaluation rounds",()=>{
 const {input,target,x,result}=solution;
 assert.deepEqual(boundary(new Oracle(input,target),10),opening.boundary);
 assert.deepEqual(opening.boundary.counterexample.x,x);
 const starts=bench.workloads[0].rows.flatMap(r=>r.best?[r.best]:[]);
 assert.deepEqual(repair(input,target,x,starts),result);
 assert.ok(result.evals<=200);
 assert.ok(new Judge(input,target,[zero(),x]).sure(result.best));
 const rows=checkRepair(input,x,10,policyOf(10),result.best);
 assert.deepEqual(rows.map(r=>r.seed),Array.from({length:24},(_,i)=>roundSeed(input.seed,501+i)));
 assert.deepEqual(["before","after"].map(k=>rows.filter(r=>r[k]*100>=target).length),[3,22]);
 const low=rows.reduce((a,b)=>a.before<=b.before?a:b);
 assert.deepEqual({...fixedLoad(input,x,10),seed:low.seed},records[0].report.request.input);
});
test("matched measurements, simulation and tuning agree on the three surge counts",()=>{
 const changed=[];
 for(const [i,{report,elapsedUs}] of records.entries()){
  const checked=job.parse(report),r=checked.request;
  assert.ok("tuning" in r);
  assert.equal(r.tuning.pay,i+10);
  assert.equal(checked.trials[0].candidate.waves[0].onTime,205+i*2);
  assert.equal(simulate(r.input,r.tuning,false).result.waves[0].onTime,205+i*2);
  assert.equal(elapsedUs.filter(v=>v!==null).length,checked.trials[0].candidate.onTime);
  assert.ok(elapsedUs.every(v=>v===null||v<=r.input.deadline*1000));
  for(const overrides of [{mask:0},{policy:"search"},{trials:2},{tuning:undefined}])
    assert.equal(request.safeParse({...r,...overrides}).success,false);
 }
 records[0].elapsedUs.forEach((v,i)=>{if(records.some(e=>(e.elapsedUs[i]===null)!==(v===null)))changed.push(i+1)});
 assert.deepEqual(changed,[216,225,226,229]);
});
