// In-simulator policy comparison. Select on one schedule, evaluate fixed choice on another.
import {
  presets,
  simulate,
  rank,
  defaults,
  meets,
  difference,
  selected,
  worst,
} from "../src/engine.ts";
import { writeFileSync } from "node:fs";
const rows = [];
for (const [profile, { input }] of presets.entries()) {
  for (let i = 0; i < 12; i++) {
    const dev = { ...input, seed: 3701 + 2 * i + profile * 100 };
    const hold = { ...dev, seed: dev.seed + 1 };
    const plans = rank(
      Array.from({ length: 64 }, (_, m) => simulate(dev, m, false).result),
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
    const testBase = simulate(hold, 0);
    for (const [policy, m] of Object.entries({
      unchanged: 0,
      retryLimit: 4,
      single: single.mask,
      greedy: greedy.mask,
      full: plans[0].mask,
    })) {
      const test = simulate(hold, m),
        r = test.result;
      rows.push({
        profile,
        selectionSeed: dev.seed,
        seed: hold.seed,
        policy,
        mask: m,
        cost: r.cost,
        offered: r.offered,
        onTime: r.onTime,
        worst: worst(r),
        met: meets(r, defaults.target),
        ...difference(testBase, test),
      });
    }
  }
}
writeFileSync(
  "docs/simulation.json",
  JSON.stringify(
    { source: "simulation", settings: defaults, profiles: presets, rows },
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
    presets.map((_, i) => a.filter((r) => r.profile === i && r.met).length),
  );
}
