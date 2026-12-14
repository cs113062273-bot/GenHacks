import test from "node:test";
import assert from "node:assert/strict";
import { initial, simulate, arrivals, worst } from "../src/engine.ts";
import {
  Oracle,
  boundary,
  shift,
  sobol,
  sample,
  zero,
  severity,
  roundSeed,
  OutOfBudget,
  lower,
} from "../src/boundary.ts";

const seeds = [
  roundSeed(271, 201),
  roundSeed(271, 202),
  roundSeed(271, 203),
  roundSeed(271, 204),
];

test("same-sized imports with different surge timing are distinct evaluations", () => {
  const c = { ...initial, arrivals: arrivals(initial) };
  const o = new Oracle(c, 95, seeds);
  const a = [3 / 64, 0, 0, 0, 0],
    b = [0, 5 / 64, 0, 0, 0];
  assert.equal(shift(c, a).arrivals.length, shift(c, b).arrivals.length);
  assert.notDeepEqual(shift(c, a).arrivals, shift(c, b).arrivals);
  o.share(10, a);
  o.share(10, b);
  o.share(10, b);
  assert.equal(o.evals, 2);
});

test("round seeds match the backend and rounds keep the first-round schedule", () => {
  assert.equal(roundSeed(271, 1), 271);
  assert.equal(roundSeed(271, 2), 105000);
  // The measured counterexample of the live search: round 2, plan 11, first surge 194 of 206 on time.
  const r = simulate(
    { ...initial, seed: 105000, arrivals: arrivals(initial) },
    11,
    false,
  ).result;
  assert.deepEqual(r.waves[0], { offered: 206, onTime: 194 });
});

test("shift only worsens, stays inside the wire limits and leaves zero unchanged", () => {
  assert.deepEqual(shift(initial, zero()), initial);
  const s = shift(initial, [1, 1, 1, 1, 1]);
  assert.ok(
    s.rate >= initial.rate &&
      s.surge >= initial.surge &&
      s.payment > initial.payment,
  );
  assert.ok(
    s.rate <= 100 &&
      s.surge <= 350 &&
      s.payment <= 350 &&
      s.stock <= 250 &&
      s.failure <= 35,
  );
  const imported = { ...initial, arrivals: arrivals(initial) };
  const more = shift(imported, [0.5, 0, 0, 0, 0]).arrivals;
  assert.ok(more.length > imported.arrivals.length && more.length <= 4500);
  assert.ok(more.every((t, i) => i === 0 || more[i - 1] <= t));
  assert.deepEqual(
    shift(imported, [0.5, 0, 0, 0, 0]).arrivals,
    more,
    "deterministic",
  );
});

test("the counterexample is verified, one-minimal and cheaper than its diagonal", () => {
  const o = new Oracle(initial, 95, seeds);
  const b = boundary(o, 11, { tol: 1 / 16 });
  assert.ok(b.counterexample);
  const { x, share } = b.counterexample;
  assert.ok(share < 0.1);
  assert.equal(o.share(11, x), share);
  // Lowering any factor by one input unit (not just by the bisection tolerance) lets the plan
  // pass on at least 10% of draws, and the lowered input really differs.
  assert.equal(b.minimal, true);
  x.forEach((v, i) => {
    if (!v) return;
    const y = x.slice();
    y[i] = lower(initial, x, i);
    assert.ok(y[i] < v);
    assert.notDeepEqual(shift(initial, y), shift(initial, x));
    assert.ok(o.share(11, y) >= 0.1, `factor ${i}`);
  });
  assert.ok(
    b.margin !== null && b.margin > 0 && b.margin <= severity(x) + 1e-9,
  );
});

test("budgets are exact and the baselines report only failing points", () => {
  const o = new Oracle(initial, 95, seeds, 5);
  const p = sample(o, 11, sobol(50));
  assert.equal(o.evals, 5);
  if (p) assert.ok(p.share < 0.1);
  assert.throws(
    () => new Oracle(initial, 95, seeds, 0).share(11, zero()),
    OutOfBudget,
  );
  const pts = sobol(8);
  assert.deepEqual(pts[0], [0.5, 0.5, 0.5, 0.5, 0.5]);
  assert.deepEqual(pts[1], [0.75, 0.25, 0.25, 0.25, 0.75]);
});

test("a plan that already misses has a zero margin and needs no change", () => {
  const o = new Oracle(initial, 95, seeds);
  const b = boundary(o, 0);
  assert.equal(b.margin, 0);
  assert.deepEqual(b.counterexample.x, zero());
  assert.ok(worst(simulate(initial, 0, false).result) < 0.95);
});
