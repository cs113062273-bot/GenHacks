import type { Input } from "../contracts/wire.ts";
import { simulate, worst, rate, meets, type Result } from "./engine.ts";
export type Stress = {
  mask: number;
  cost: number;
  passed: number;
  tail: number;
  mean: number;
  values: number[];
};
// Cross demand, processing time and noise. Independent seeds from the 12-seed fixed-plan sweep.
export function variants(c: Input) {
  return Array.from({ length: 8 }, (_, i) => ({
    ...c,
    seed: ((c.seed - 1 + 1001 + i) % 2147483647) + 1,
    rate: Math.max(5, Math.min(100, Math.round(c.rate * (i & 1 ? 1.1 : 0.9)))),
    payment: Math.max(
      20,
      Math.min(350, Math.round(c.payment * (i & 2 ? 1.15 : 0.85))),
    ),
    stock: Math.max(
      10,
      Math.min(250, Math.round(c.stock * (i & 4 ? 1.15 : 0.85))),
    ),
  }));
}
export function evaluate(c: Input, plan: Result, target: number): Stress {
  const sims = variants(c).map((v) => simulate(v, plan.mask, false).result);
  const values = sims.map(worst);
  const [x, y] = values.slice().sort((a, b) => a - b);
  return {
    mask: plan.mask,
    cost: plan.cost,
    passed: sims.filter((r) => meets(r, target)).length,
    tail: (x + y) / 2,
    mean: sims.reduce((s, r) => s + rate(r), 0) / sims.length,
    values,
  };
}
export function prefer(a: Stress, b: Stress) {
  return (
    b.passed - a.passed ||
    (a.passed >= 7 ? a.cost - b.cost : 0) ||
    b.tail - a.tail ||
    b.mean - a.mean ||
    a.cost - b.cost ||
    a.mask - b.mask
  );
}
