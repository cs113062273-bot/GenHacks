import { writeFileSync } from "node:fs";
import schedules from "../docs/azure-windows.json" with { type: "json" };
import {
  simulate,
  initial,
  rank,
  defaults,
  difference,
  meets,
  selected,
  worst,
} from "../src/engine.ts";
import { evaluate, prefer } from "../src/robust.ts";
const rows = [];
// Predict on each arrival trace, evaluate with a disjoint service & failure seed.
for (const [i, arrivals] of schedules.entries()) {
  const c = { ...initial, arrivals, seed: 160000 + i };
  const q = { ...c, seed: 180000 + i };
  const plans = rank(
    Array.from({ length: 64 }, (_, mask) => simulate(c, mask, false).result),
    defaults,
  );
  const s = plans.map((r) => evaluate(c, r, 95)).sort(prefer);
  const single = plans.find((r) => selected(r.mask).length <= 1);
  let g = s.find((r) => !r.mask);
  while (g.passed < 8) {
    const n = s.find(
      (r) =>
        r.mask !== g.mask &&
        (r.mask & g.mask) === g.mask &&
        selected(r.mask).length === selected(g.mask).length + 1,
    );
    if (!n || prefer(n, g) >= 0) break;
    g = n;
  }
  const base = simulate(q, 0);
  for (const [policy, mask] of Object.entries({
    unchanged: 0,
    single: single.mask,
    full: plans[0].mask,
    stressGreedy: g.mask,
    stress: s[0].mask,
  })) {
    const cur = simulate(q, mask);
    rows.push({
      window: i,
      seed: q.seed,
      policy,
      mask,
      cost: cur.result.cost,
      offered: arrivals.length,
      onTime: cur.result.onTime,
      met: meets(cur.result, 95),
      worst: worst(cur.result),
      ...difference(base, cur),
    });
  }
}
writeFileSync(
  "docs/azure-results.json",
  JSON.stringify(
    { source: "Azure arrival pattern, simulated checkout", rows },
    null,
    2,
  ) + "\n",
);
for (const policy of new Set(rows.map((r) => r.policy))) {
  const a = rows.filter((r) => r.policy === policy);
  const sum = (k) => a.reduce((v, r) => v + Number(r[k]), 0);
  console.log(
    policy,
    sum("met"),
    a.length,
    sum("onTime"),
    sum("offered"),
    sum("cost") / a.length,
    sum("rescued"),
    sum("regressed"),
  );
}
