// Fixed design, independent synthetic profiles, no train/test schedule reuse.
import { writeFileSync } from "node:fs";
import {
  draw,
  rank,
  defaults,
  simulate,
  selected,
  meets,
  initial,
  worst,
  difference,
} from "../src/engine.ts";
import { evaluate, prefer } from "../src/robust.ts";
const data = [];
const values = [...Array(36)].map((_, i) => {
  const d = (k, l, h) => l + Math.floor(draw(45537, i, k) * (h - l + 1));
  const input = {
    ...initial,
    seed: 50000 + 100 * i,
    rate: d(1, 12, 28),
    surge: d(2, 145, 230),
    deadline: d(3, 350, 700),
    payment: d(4, 55, 158),
    stock: d(5, 40, 130),
    failure: d(6, 0, 20),
  };
  const test = {
    ...input,
    seed: 80000 + i,
    rate: Math.round(input.rate * (0.9 + 0.2 * draw(23643, i, 1))),
    payment: Math.round(input.payment * (0.85 + 0.3 * draw(23643, i, 2))),
    stock: Math.round(input.stock * (0.85 + 0.3 * draw(23643, i, 3))),
  };
  return { input, test };
});
for (const { input, test } of values) {
  const plans = rank(
    Array.from({ length: 64 }, (_, m) => simulate(input, m, false).result),
    defaults,
  );
  const single = plans.find((r) => selected(r.mask).length <= 1);
  let greedy = plans.find((r) => !r.mask);
  while (!meets(greedy, defaults.target)) {
    const next = plans.find(
      (r) =>
        r.mask !== greedy.mask &&
        (r.mask & greedy.mask) === greedy.mask &&
        selected(r.mask).length === selected(greedy.mask).length + 1,
    );
    if (!next || plans.indexOf(next) > plans.indexOf(greedy)) break;
    greedy = next;
  }
  const stress = plans
    .map((r) => evaluate(input, r, defaults.target))
    .sort(prefer);
  let robustGreedy = stress.find((r) => !r.mask);
  while (robustGreedy.passed < 8) {
    const next = stress.find(
      (r) =>
        r.mask !== robustGreedy.mask &&
        (r.mask & robustGreedy.mask) === robustGreedy.mask &&
        selected(r.mask).length === selected(robustGreedy.mask).length + 1,
    );
    if (!next || prefer(next, robustGreedy) >= 0) break;
    robustGreedy = next;
  }
  const base = simulate(test, 0);
  for (const [policy, m] of Object.entries({
    unchanged: 0,
    single: single.mask,
    greedy: greedy.mask,
    full: plans[0].mask,
    stressGreedy: robustGreedy.mask,
    stress: stress[0].mask,
  })) {
    const s = simulate(test, m);
    data.push({
      input,
      test,
      policy,
      mask: m,
      cost: s.result.cost,
      offered: s.result.offered,
      onTime: s.result.onTime,
      worst: worst(s.result),
      met: meets(s.result, 95),
      ...difference(base, s),
    });
  }
}
writeFileSync(
  "docs/transfer.json",
  JSON.stringify(
    { source: "simulation", settings: defaults, rows: data },
    null,
    2,
  ) + "\n",
);
for (const policy of new Set(data.map((r) => r.policy))) {
  const a = data.filter((r) => r.policy === policy);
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
