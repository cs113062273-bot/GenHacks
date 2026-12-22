// Synthesis benchmark: per preset workload and headroom level, the cheapest qualifying preset
// combination, the tuned plan (same path as the browser: independent levels, then reconcile) and an
// equal-budget random search. Every plan is re-scored on 24 held-out draws (rounds 401-424) that
// neither the search nor its confirmation used.
// Usage: node --experimental-strip-types tests/synthesis.mjs [preset title] > out.json
// docs/synthesis.json concatenates the five presets; the browser reuses those levels for the same input.
import { hardenLevel, reconcile, randomSearch, levels, conditions, DRAWS, NEED, LIMIT } from "../src/synthesis.ts";
import { presets } from "../src/engine.ts";
import { Oracle, roundSeed } from "../src/boundary.ts";
const TARGET = 95;
const only = process.argv[2];
const out = [];
for (const p of presets.filter((p) => !only || p.title === only)) {
  const c = p.input;
  const held = new Oracle(c, TARGET, Array.from({ length: DRAWS }, (_, i) => roundSeed(c.seed, 401 + i)));
  const check = (plan, k) => plan && conditions(k).map((x) => Math.round(DRAWS * held.share(plan, x)));
  const t = performance.now();
  const tuned = reconcile(c, TARGET, levels.map((k) => hardenLevel(c, TARGET, k)));
  const rows = tuned.map((s) => {
    const r = randomSearch(c, TARGET, conditions(s.k), LIMIT);
    console.error(p.title, s.k, s.cost, r.cost);
    return {
      ...s,
      heldOut: check(s.best, s.k),
      random: r.best && { policy: r.best, cost: r.cost, heldOut: check(r.best, s.k), sims: r.sims },
    };
  });
  out.push({ title: p.title, input: c, target: TARGET, need: NEED, draws: DRAWS, limit: LIMIT, seconds: Math.round((performance.now() - t) / 1000), rows });
}
console.log(JSON.stringify(out, null, 1));
