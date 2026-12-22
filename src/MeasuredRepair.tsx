import { useState } from "react";
import { ArrowRight, Download, Check, X } from "lucide-react";
import records from "../docs/evidence/seed-271/receipts.json";
import { policyKey, policyCost, fmtCost, simulate, type Lab } from "./engine";
import { job } from "../contracts/wire";

const runs=records.map(({report,elapsedUs})=>{
 const checked=job.parse(report);
 const r=checked.request;
 if(!("tuning" in r)||!r.input.arrivals)throw Error("Missing testbed settings");
 return {input:r.input,settings:r.settings,policy:r.tuning,mask:0,elapsedUs,trial:checked.trials[0],decision:checked.decision!};
});
const changed=runs[0].elapsedUs.flatMap((v,i)=>runs.some(r=>(r.elapsedUs[i]===null)!==(v===null))?[i]:[]);

export default function MeasuredRepair({config,adopt,download}:{config:Lab;adopt:(c:Lab)=>void;download:(name:string,data:unknown)=>void}){
 const match=runs.findIndex(r=>JSON.stringify(r.input)===JSON.stringify(config.input)&&config.settings.target===r.settings.target&&!!config.policy&&policyKey(config.policy)===policyKey(r.policy));
 const [choice,choose]=useState(match<0?0:match);
 const [id,pick]=useState(changed[0]);
 const row=runs[choice];
 const {input,settings,policy,trial,decision}=row;
 const predicted=simulate(input,policy,false).result.waves[0];
 const current=trial.candidate.waves[0];
 const required=Math.ceil(current.offered*settings.target/100);
 const left=required-current.onTime;
 return <article className="receipts">
  <div className="row">
   <span className="sourceTag">Recorded HTTP trials · {match===choice?"Matches your plan":"Checkout retry storm · Draw 23"}</span>
   <button className="icon" aria-label="Download measured orders" title="Download all three reports and order times" onClick={()=>download("reflow-measured-orders.json",records)}><Download/></button>
  </div>
  <h2>Three orders short. How many workers would you add?</h2>
  <p>Same 657 orders, three payment pools. Surge 1 needs <b>{required} of {current.offered}</b> on time to clear {settings.target}%. Only payment capacity changes.</p>
  <div className="workerChoices" role="group" aria-label="Measured payment pool">
   {runs.map((r,i)=>{
    const n=r.trial.candidate.waves[0].onTime;
    return <button key={i} aria-pressed={choice===i} onClick={()=>choose(i)}>
       <span>{r.policy.pay} workers</span>
       <strong>{n}<small> / {current.offered}</small></strong>
       <span className={n>=required?"gain":"loss"}>{n>=required?<Check/>:<X/>}{n>=required?n-required+" above":required-n+" short"}</span>
    </button>
   })}
  </div>
  <div className="measuredLine" aria-live="polite">
    <b>Cost {fmtCost(policyCost(policy))}</b>
    <span>Simulated {predicted.onTime}/{predicted.offered}</span>
    <b className={left>0?"loss":"gain"}>Measured {(100*current.onTime/current.offered).toFixed(2)}%</b>
  </div>
  <h3>Four orders changed outcome</h3>
  <div className="changedOrders" role="group" aria-label="Changed orders">
   {changed.map(j=><button key={j} aria-pressed={id===j} onClick={()=>pick(j)}>#{j+1}</button>)}
   <span>Arrived at {(input.arrivals![id]/1000).toFixed(3)} s · {input.deadline} ms deadline</span>
  </div>
  <div className="actualTimes">
   {runs.map((r,i)=>{
    const t=r.elapsedUs[id];
    return <div key={i} className={i===choice?"selected":""}><b>{r.policy.pay} workers</b>
     <div><i style={{width:t===null?"100%":(t/(input.deadline*10))+"%"}} className={t===null?"late":"ok"}/></div>
     <strong>{t===null?"Missed":(t/1000).toFixed(1)+" ms"}</strong>
    </div>
   })}
  </div>
  <p className="verdictText" role="status">{left>0?left===1?"207/218 rounds to 95.0% at one decimal. It still misses by one order.":"The overall rate clears 95%, but the first surge misses by three orders.":decision.detail}</p>
  <button className="link" onClick={()=>adopt({input,settings,policy,mask:0})}>Open the {policy.pay}-worker replay in simulation <ArrowRight/></button>
 </article>
}
