import type { Input } from "../contracts/wire.ts";
import { arrivals, simulate, worst, type Policy } from "./engine.ts";
import { shift, zero, roundSeed } from "./boundary.ts";
import { synthesize, DRAWS } from "./synthesis.ts";

// Only selection rounds enter synthesis. Freeze one candidate for the whole stress path.
export function repair(input:Input,target:number,x:number[],starts:Policy[]){
 return synthesize(input,target,[zero(),x],200,starts);
}

export function fixedLoad(input:Input,x:number[],step:number){
 const s=shift(input,x.map(v=>v*step/10));
 return {...s,arrivals:arrivals(s)};
}

// Round i pairs the exact same arrivals, per-order times, failures and jitter across both plans.
export function checkRepair(input:Input,x:number[],step:number,before:Policy,after:Policy){
 const fixed=fixedLoad(input,x,step);
 return Array.from({length:DRAWS},(_,i)=>{
   const seed=roundSeed(input.seed,501+i);
   const measure=(p:Policy)=>worst(simulate({...fixed,seed},p,false).result);
   return {seed,before:measure(before),after:measure(after)};
 });
}
export type Checks=ReturnType<typeof checkRepair>;
