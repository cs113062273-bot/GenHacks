import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowRight, LoaderCircle, Download } from "lucide-react";
import type { Input } from "../contracts/wire";
import { difference, rowValue, fmtCost, policyOf, rowDetail, settingRows, simulate, worst, type Lab, type Policy } from "./engine";
import { fixedLoad, type Checks } from "./repair";
import { NEED, type Synthesis } from "./synthesis";

type Props={config:Lab;x:number[];step:number;replay:(input:Input,plan?:Policy)=>void};
import {download} from "./Sandbox";
import {pct as percent} from "./common";

export function Repair({config,x,step,replay}:Props){
 const [result,setResult]=useState<Synthesis>();
 const [error,setError]=useState(false);
 const [cached,setCached]=useState(false);
 const [checks,setChecks]=useState<Record<number,Checks>>({});
 const [pick,setPick]=useState<number>();
 const worker=useRef<Worker|null>(null);
 const {input,settings:{target,budget}}=config;
 const current=config.policy??policyOf(config.mask);
 useEffect(()=>{
   const w=new Worker(new URL("./repair.worker.ts",import.meta.url),{type:"module"});
   worker.current=w;
   w.onerror=()=>setError(true);
   w.onmessage=({data})=>{
     if(data.result){setResult(data.result);setCached(data.cached)}
     else setChecks(old=>({...old,[data.step]:data.checks}));
   };
   return ()=>{w.terminate();worker.current=null};
 },[]);
 const rows=checks[step];
 useEffect(()=>{
   if(rows)return;
   const id=setTimeout(()=>worker.current?.postMessage({config,x,step}),350);
   return ()=>clearTimeout(id);
 },[step,rows]);
 const active=pick??(rows?rows.findIndex(r=>r.before===Math.min(...rows.map(r=>r.before))):0);
 const selected=rows?.[active];
 const plan=result?.best;
 const pair=useMemo(()=>{
   if(!selected||!plan)return;
   const s={...fixedLoad(input,x,step),seed:selected.seed};
   const a=simulate(s,config.policy??config.mask),b=simulate(s,plan);
   return {input:s,...difference(a,b),before:worst(a.result),after:worst(b.result)};
 },[input,selected,step,plan,config.mask,config.policy,x]);
 const pass=(value:number)=>value*100+1e-9>=target;
 const from=rows?.filter(r=>pass(r.before)).length,to=rows?.filter(r=>pass(r.after)).length;
 const cost=result?.cost??0;
 const changes=plan?settingRows.filter(({key})=>rowDetail(current,key)!==rowDetail(plan,key)):[];
 return <section className="repair">
   <div className="row"><h3>Repair the break</h3><span className="row"><small>{cached?"Saved search":"Local search"}</small><button className="saveCheck" disabled={!rows||!pair} aria-label="Export paired simulation" title="Export paired simulation" onClick={()=>rows&&pair&&download("reflow-repair.json",{version:"reflow.v1",source:"simulation",origin:config,breakingChange:x,step,search:result,rounds:[501,524],pairs:rows,selected:active+1,config:{input:pair.input,settings:{target,budget:Math.max(budget,Math.ceil(cost-1e-9))},mask:0,policy:plan}})}><Download/></button></span></div>
   {error?<p role="alert">Repair search stopped. Reopen this dialog to retry.</p>:!result?<p role="status"><LoaderCircle className="spin"/> Testing changes at the original and breaking loads…</p>:!plan?
     <p>No setting cleared both loads in this search. Try lowering the target or changing the workload.</p>:<>
     <p className="repairMeta">Tuned for step 10 · Cost <b>{fmtCost(cost)}</b> {cost>budget?" / "+budget+" budget": "points"}{!result.preset?" · No preset qualified":""}</p>
     <div className="diffs">{changes.map(({title,key})=><div key={key}><span>{title}</span><b>{key==="retries"&&current.jitter===plan.jitter?rowValue(current,key)+" → "+rowDetail(plan,key):rowDetail(current,key)+" → "+rowDetail(plan,key)}</b></div>)}{!changes.length&&<span>Already using this candidate</span>}</div>
     <div className="row holdout"><strong>24 new draws · Step {step}</strong>
      <b aria-live="polite">{rows?from+" → "+to+" pass":"Checking…"}</b>
     </div>
     <div className="pairDots" role="group" aria-label="Paired simulation draws">
      {Array.from({length:24},(_,i)=>{const r=rows?.[i];
        return <button key={i} disabled={!r} aria-pressed={i===active} onClick={()=>setPick(i)}
        aria-label={r?"Draw "+(i+1)+", worst group "+percent(r.before)+" to "+percent(r.after):"Checking draw "+(i+1)}>
         {[r?.before,r?.after].map((v,j)=><i key={j} className={v===undefined?"":pass(v)?"pass":"miss"}/>)}
        </button>})}
     </div>
     <small>Top · current　Bottom · repair　{rows&&to<NEED?"Below 22-pass goal":"Select a pair"}</small>
     <div className="pairedDetail">
       {pair?<><div className="row"><b>Draw {active+1} · Worst group</b><strong>{percent(pair.before)} → <span className={pass(pair.after)?"gain":"loss"}>{percent(pair.after)}</span></strong></div>
       <span>{pair.rescued} rescued · {pair.regressed} regressed vs current · {pass(pair.after)?"Pass":"Miss"} at {target}%</span></>:<><div className="row"><b>Worst group</b><strong>…</strong></div><span>Matching orders…</span></>}
     </div>
     <button className="primary" disabled={!pair||cost>10} onClick={()=>pair&&replay(pair.input,plan)}>
       {cost>10?"Above the 10-point limit":cost>budget?"Raise budget to "+Math.ceil(cost-1e-9)+" & replay":"Replay with repair"} <ArrowRight/>
     </button>
   </>}
 </section>
}
