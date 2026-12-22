import {policyOf,type Lab} from "./engine";
import {checkRepair,repair} from "./repair";
import bench from "../docs/synthesis.json";
import opening from "../docs/evidence/seed-271/repair.json";
import type { Synthesis } from "./synthesis";

let result:Synthesis|undefined;
self.onmessage=({data}:{data:{config:Lab;x:number[];step:number}})=>{
 const {config:{input,settings:{target},mask,policy},x,step}=data;
 if(!result){
   const same=(v:{input:unknown;target:number})=>target===v.target && JSON.stringify(input)===JSON.stringify(v.input);
   const cached=same(opening)&&x.length===opening.x.length&&x.every((v,i)=>v===opening.x[i]);
   const starts=bench.workloads.find(same)?.rows.flatMap(r=>r.best?[r.best]:[])??[];
   result=cached?opening.result:repair(input,target,x,starts);
   self.postMessage({result,cached});
 }
 if(result.best) self.postMessage({step,checks:checkRepair(input,x,step,policy??policyOf(mask),result.best)});
};
