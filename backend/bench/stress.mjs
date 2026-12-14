// Stress evaluation of every feasible plan with the browser's own robust.ts variants.
// stdin: {"input": {...}, "settings": {...}}  stdout: {"stress": {mask: {passed, tail, mean, cost}}}
import { readFileSync } from "node:fs";
import { simulate } from "../../src/engine.ts";
import { evaluate } from "../../src/robust.ts";
const { input, settings } = JSON.parse(readFileSync(0, "utf8"));
const out = {};
for (let m = 0; m < 64; m++) {
  const r = simulate(input, m, false).result;
  if (r.cost > settings.budget) continue;
  const s = evaluate(input, r, settings.target);
  out[m] = { passed: s.passed, tail: s.tail, mean: s.mean, cost: s.cost, mask: m };
}
process.stdout.write(JSON.stringify({ stress: out }));
