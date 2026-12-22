// Compact the raw local candidate records for a reproducible, offline comparison.
import {readFileSync, writeFileSync} from "node:fs";
import assert from "node:assert/strict";
import {job} from "../contracts/wire.ts";
import {wave} from "../src/engine.ts";
const read=path=>JSON.parse(readFileSync(path,"utf8"));
const ids=process.argv.slice(2);
assert.equal(ids.length,3,"Supply three local run IDs, payment pools 10, 11 and 12");
const reports=ids.map((id,i)=>{
 assert.match(id,/^run-[0-9]+-[0-9]+-[a-z0-9]+$/);
 const root="artifacts/"+id;
 const report=job.parse(read(root+"/job.json"));
 const {input,tuning}=report.request;
 assert.equal(tuning.pay,10+i);
 assert.equal(report.status,"completed");
 const trial=report.trials[0];
 const quality=read(root+"/rounds/1/analysis.json").quality;
 assert.ok(quality.baseline.ok&&quality.candidate.ok);
 const arm=root+"/arms/r1-candidate/";
 assert.deepEqual(read(arm+"meta.json").tuning,tuning);
 const orders=readFileSync(arm+"orders.jsonl","utf8").trim().split(/\r?\n/).map(line=>JSON.parse(line)).sort((a,b)=>a.id-b.id);
 assert.equal(orders.length,input.arrivals.length);
 const elapsedUs=orders.map((o,id)=>{
   assert.equal(o.id,id);
   assert.equal(o.sched,input.arrivals[id]*1000);
   return o.ok && o.received<=o.sched+input.deadline*1000 ? o.received-o.sched : null;
 });
 assert.equal(elapsedUs.filter(t=>t!==null).length,trial.candidate.onTime);
 trial.candidate.waves.forEach((w,i)=>assert.equal(elapsedUs.filter((t,j)=>wave(input.arrivals[j])===i&&t!==null).length,w.onTime));
 return {report,elapsedUs};
});
for(const {report} of reports){
 const r=report.request;
 assert.deepEqual(r.input,reports[0].report.request.input);
 assert.deepEqual({...r.tuning,pay:10},reports[0].report.request.tuning);
 assert.equal(r.settings.target,95);
}
writeFileSync("docs/evidence/seed-271/receipts.json",JSON.stringify(reports)+"\n");
