// Independent finite-step checks and an ablation with the same starting bisection.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { Oracle, factors, shift, severity, spread } from "../src/boundary.ts";

const read = (name) =>
  JSON.parse(readFileSync(new URL("../docs/" + name, import.meta.url)));
const requests = read("evidence/boundary-inputs.json");
const { plans } = read("boundary.json");
const totals = {
  verified: 0,
  alreadyBroken: 0,
  neighbors: 0,
  comparisons: 0,
  maxSmaller: 0,
  maxTie: 0,
  maxLarger: 0,
  sumSmaller: 0,
};
const gains = [];
for (const p of plans) {
  const { input, settings } = requests[p.id];
  const o = new Oracle(input, settings.target);
  const point = p.counterexample;
  if (!point) continue;
  const x = point.x;
  assert.equal(o.share(p.mask, x), point.share);
  assert.ok(point.share < 0.1 && p.minimal);
  totals.verified++;
  const c = shift(input, x);
  for (const [i, f] of factors.entries()) {
    const k = f.key;
    if (input.arrivals && i < 2) {
      if (!x[i]) continue;
      const y = x.slice();
      let l = 0,
        h = x[i];
      for (let j = 0; j < 32; j++) {
        y[i] = (l + h) / 2;
        if (shift(input, y).arrivals.length < c.arrivals.length) l = y[i];
        else h = y[i];
      }
      y[i] = l;
      assert.ok(o.share(p.mask, y) >= 0.1, p.id + " / " + p.mask + " / " + k);
      totals.neighbors++;
      continue;
    }
    if (c[k] === input[k]) continue;
    const y = x.slice();
    y[i] =
      f.unit === "pp"
        ? (c[k] - 1 - input[k]) / f.span
        : ((c[k] - 1 - input[k]) * 100) / (input[k] * f.span);
    assert.deepEqual(shift(input, y), { ...c, [k]: c[k] - 1 });
    assert.ok(o.share(p.mask, y) >= 0.1, p.id + " / " + p.mask + " / " + k);
    totals.neighbors++;
  }
  if (!severity(x)) {
    totals.alreadyBroken++;
    continue;
  }
  // Only the diagonal. No knowledge of the solution used for choosing the probes.
  const diag = (i) => Array(5).fill(i / 64);
  let l = 0,
    h = 64;
  assert.ok(o.share(p.mask, diag(l)) >= 0.1 && o.share(p.mask, diag(h)) < 0.1);
  while (h - l > 1) {
    const m = (l + h) / 2;
    if (o.share(p.mask, diag(m)) < 0.1) h = m;
    else l = m;
  }
  const simple = diag(h);
  totals.comparisons++;
  totals[
    severity(x) < h / 64
      ? "maxSmaller"
      : severity(x) === h / 64
        ? "maxTie"
        : "maxLarger"
  ]++;
  if (spread(x) < spread(simple)) totals.sumSmaller++;
  gains.push(1 - spread(x) / spread(simple));
}
console.log(
  totals,
  "median relative L1 reduction",
  gains.sort((a, b) => a - b)[Math.floor(gains.length / 2)],
);
