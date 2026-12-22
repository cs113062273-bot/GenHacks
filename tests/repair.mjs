import { writeFileSync } from "node:fs";
import bench from "../docs/synthesis.json" with {type:"json"};
import boundary from "../docs/evidence/seed-271/boundary.json" with {type:"json"};
import { repair } from "../src/repair.ts";
const {input,target,rows} = bench.workloads[0];
const x=boundary.x;
const result=repair(input,target,x,rows.flatMap(r=>r.best?[r.best]:[]));
writeFileSync("docs/evidence/seed-271/repair.json", JSON.stringify({input,target,x,result},null,2)+"\n");
console.log(result);
