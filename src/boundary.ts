// Failure boundary of a recovery plan: how much worse the incident can get before the plan stops meeting
// its target, the smallest combination of changes that breaks it, and the cheapest plan that holds further.
// Every number is a simulator estimate over reserved planning draws. A counterexample is a constructed
// condition, not an estimate of how often production reaches it.
import type { Input } from "../contracts/wire.ts";
import { simulate, worst, cost, draw, wave, duration, arrivals, policyKey, type Policy } from "./engine.ts";

export const roundSeed = (seed: number, t: number) =>
  1 + ((seed - 1 + 104729 * (t - 1)) % 2147483647);
// The backend's planning ensemble uses rounds 201-224 of the job seed; trials use 1-5, labels 101-103.
export const planningSeeds = (seed: number, k = 24) =>
  Array.from({ length: k }, (_, i) => roundSeed(seed, 201 + i));

export type FactorKey = "rate" | "surge" | "payment" | "stock" | "failure";
export type Factor = {
  key: FactorKey;
  title: string;
  span: number; // worsening at x = 1: percent of the incident value, or percentage points for errors
  unit: "%" | "pp";
};
export const factors: Factor[] = [
  { key: "rate", title: "Base traffic", span: 50, unit: "%" },
  { key: "surge", title: "Surge intensity", span: 50, unit: "%" },
  { key: "payment", title: "Payment latency in surges", span: 60, unit: "%" },
  { key: "stock", title: "Stock DB latency in surges", span: 60, unit: "%" },
  { key: "failure", title: "Downstream error rate", span: 12, unit: "pp" },
];
const N = factors.length;
const LIMIT = { rate: 100, surge: 350, payment: 350, stock: 250, failure: 35 };
export const zero = () => Array<number>(N).fill(0);

// Imported arrivals cannot be re-drawn, so extra traffic duplicates a deterministic share of them,
// a few milliseconds apart. Rate scales every order; surge scales orders inside the two surge windows.
function more(c: Input, x: number[]) {
  const a = c.arrivals!;
  const r = 1 + (factors[0].span / 100) * x[0],
    s = 1 + (factors[1].span / 100) * x[1];
  const extra: [number, number][] = [];
  a.forEach((t, i) => {
    const m = r * (wave(t) >= 0 ? s : 1) - 1;
    for (let k = 0; k < Math.ceil(m); k++) {
      const p = draw(c.seed, i, 300 + 2 * k);
      if (p < m - k)
        extra.push([
          p,
          Math.min(duration - 1, t + 1 + Math.floor(draw(c.seed, i, 301 + 2 * k) * 20)),
        ]);
    }
  });
  extra.sort((u, v) => u[0] - v[0]);
  return a
    .concat(extra.slice(0, Math.max(0, 4500 - a.length)).map((v) => v[1]))
    .sort((u, v) => u - v);
}
export function shift(c: Input, x: number[]): Input {
  const up = (k: FactorKey, i: number) =>
    Math.min(LIMIT[k], Math.round(c[k] * (1 + (factors[i].span / 100) * x[i])));
  const out = {
    ...c,
    payment: up("payment", 2),
    stock: up("stock", 3),
    failure: Math.min(LIMIT.failure, Math.round(c.failure + factors[4].span * x[4])),
  };
  if (c.arrivals) return { ...out, arrivals: x[0] || x[1] ? more(c, x) : c.arrivals };
  return { ...out, rate: up("rate", 0), surge: up("surge", 1) };
}
// What a shift means in the user's own units.
const SHORT: Record<FactorKey, string> = { rate: "traffic", surge: "surge peaks", payment: "payment latency", stock: "stock DB latency", failure: "errors" };
export function describe(c: Input, x: number[]) {
  const s = shift(c, x);
  return factors.flatMap((f, i) => {
    if (!x[i] || (c.arrivals && i === 1 && x[0])) return [];
    if (c.arrivals && i < 2) {
      const from = c.arrivals.length, to = s.arrivals!.length;
      const p = Math.round(((to - from) / from) * 100);
      return [{ key: f.key, title: "Imported traffic", from, to, text: `${from} → ${to} orders (+${p}%)`, short: `traffic +${p}%` }];
    }
    const from = c[f.key], to = s[f.key];
    if (f.unit === "pp")
      return [{ key: f.key, title: f.title, from, to, text: `${from}% → ${to}%`, short: `errors +${to - from} pt` }];
    const p = Math.round(((to - from) / Math.max(1, from)) * 100);
    const unit = f.key === "payment" || f.key === "stock" ? " ms" : f.key === "surge" ? "%" : "/s";
    return [{ key: f.key, title: f.title, from, to, text: `${from}${unit} → ${to}${unit} (+${p}%)`, short: `${SHORT[f.key]} +${p}%` }];
  });
}
export const sentence = (parts: string[]) =>
  parts.length < 2 ? parts.join("") : parts.slice(0, -1).join(", ") + " and " + parts[parts.length - 1];

// Inputs are integers (ms, %, orders), so many shifts are the same condition. The key names it.
// Distinct imported schedules can have the same count but place orders in different waves.
const inputKey = (s: Input) => `${s.rate}|${s.surge}|${s.payment}|${s.stock}|${s.failure}|${s.arrivals?.join(",") ?? "-"}`;
// The nearest value of x[i] below (dir -1) or above (dir 1) that changes the condition by one input
// unit. Going down, 0 if x[i] changes nothing; going up, null if the box ends first.
export function step(c: Input, x: number[], i: number, dir: -1 | 1 = -1) {
  const k = inputKey(shift(c, x));
  const y = x.slice();
  y[i] = dir < 0 ? 0 : 1;
  if (inputKey(shift(c, y)) === k) return dir < 0 ? 0 : null;
  let near = x[i], far = y[i];
  while (Math.abs(far - near) > 1e-7) {
    y[i] = (near + far) / 2;
    if (inputKey(shift(c, y)) === k) near = y[i];
    else far = y[i];
  }
  return far;
}
export const lower = (c: Input, x: number[], i: number) => step(c, x, i, -1) as number;

export class OutOfBudget extends Error {}
// Pass share of one plan at one shift over the planning draws. Evaluations are cached and counted;
// a limit makes search methods comparable at equal cost.
export class Oracle {
  evals = 0;
  private memo = new Map<string, number>();
  readonly c: Input;
  readonly target: number;
  readonly seeds: number[];
  readonly limit: number;
  constructor(c: Input, target: number, seeds?: number[], limit = Infinity) {
    this.c = c;
    this.target = target;
    this.seeds = seeds ?? planningSeeds(c.seed);
    this.limit = limit;
  }
  share(mask: number | Policy, x: number[]) {
    const s = shift(this.c, x);
    const key = `${typeof mask === "number" ? mask : policyKey(mask)}|${inputKey(s)}`;
    const hit = this.memo.get(key);
    if (hit !== undefined) return hit;
    if (this.evals >= this.limit) throw new OutOfBudget();
    this.evals++;
    // As in the backend, every round keeps the job's first-round schedule and redraws service times.
    const fixed = { ...s, arrivals: s.arrivals ?? arrivals(s) };
    let pass = 0;
    for (const seed of this.seeds)
      if (worst(simulate({ ...fixed, seed }, mask, false).result) * 100 + 1e-9 >= this.target) pass++;
    const v = pass / this.seeds.length;
    this.memo.set(key, v);
    return v;
  }
}

export const severity = (x: number[]) => Math.max(0, ...x);
export const spread = (x: number[]) => x.reduce((a, b) => a + b, 0);
export type Point = { x: number[]; share: number };
export type Boundary = {
  mask: number;
  base: number; // pass share with no change
  margin: number | null; // smallest uniform worsening at which most draws miss; null: holds across the box
  axes: (number | null)[]; // the same along each factor alone
  counterexample: Point | null; // shift at which at least 90% of draws miss
  minimal: boolean; // no single factor can be lowered by one input unit with the failure kept
  evals: number;
};

// Smallest t in (0, 1] with fails(t), assuming fails(1); exact to tol when fails is monotone in t. The
// pass share is estimated on fixed draws and is only roughly monotone: one unit more latency can pass one
// more draw. So bisection is used to get close, and minimality is then checked unit by unit, not assumed.
function bisect(fails: (t: number) => boolean, tol: number, lo = 0, hi = 1) {
  while (hi - lo > tol) {
    const mid = (lo + hi) / 2;
    if (fails(mid)) hi = mid;
    else lo = mid;
  }
  return hi;
}

// Reflow's search exploits that a worse condition usually does not help a plan: along the diagonal, the
// smallest uniform worsening is the smallest worst-factor shift; each factor is then lowered as far as
// the failure survives, which drops factors the failure does not need (as in ddmin). A final descent
// lowers single factors one input unit at a time until no such step keeps the failure (one-minimal at
// input resolution). Every evaluation counts against the budget.
export function boundary(
  o: Oracle,
  plan: number | Policy,
  opts: { margin?: number; breaks?: number; tol?: number } = {},
): Boundary {
  const qm = opts.margin ?? 0.5, // most draws miss
    qb = opts.breaks ?? 0.1, // counterexample: at least 90% of draws miss
    tol = opts.tol ?? 1 / 64;
  const mask = typeof plan === "number" ? plan : -1;
  const out: Boundary = { mask, base: NaN, margin: null, axes: Array(N).fill(null), counterexample: null, minimal: false, evals: 0 };
  const at = (x: number[]) => o.share(plan, x);
  const diag = (t: number) => zero().map(() => t);
  const axis = (i: number, t: number) => zero().map((_, j) => (j === i ? t : 0));
  const start = o.evals;
  try {
    out.base = at(zero());
    // Counterexample first: the smallest uniform shift that breaks the plan, then one factor at a time.
    let x: number[] | null = null;
    if (out.base < qb) x = zero();
    else if (at(diag(1)) < qb) x = diag(bisect((t) => at(diag(t)) < qb, tol));
    if (x) {
      out.counterexample = { x, share: at(x) };
      // Lower first the factors whose own share at the shift stays highest when the others are removed.
      const solo = factors.map((_, i) => (x![i] ? at(axis(i, x![i])) : 1));
      const order = factors.map((_, i) => i).sort((a, b) => solo[b] - solo[a] || a - b);
      for (const i of order) {
        if (!x[i]) continue;
        const y = x.slice();
        y[i] = 0;
        if (at(y) < qb) x = y;
        else {
          const top = x[i];
          const t = bisect((t) => { y[i] = t; return at(y) < qb; }, tol, 0, top);
          if (t < top) { y[i] = t; if (at(y) < qb) x = y; }
        }
        out.counterexample = { x, share: at(x) };
      }
      // Unit descent: repeat until no factor can drop one input unit and still fail.
      for (let moved = true; moved; ) {
        moved = false;
        for (const i of order) {
          if (!x[i]) continue;
          const t = lower(o.c, x, i);
          const y = x.slice();
          y[i] = t;
          if (at(y) < qb) { x = y; moved = true; out.counterexample = { x, share: at(x) }; }
        }
      }
      out.minimal = true;
    }
    if (out.base < qm) out.margin = 0;
    else if (at(diag(1)) < qm) out.margin = bisect((t) => at(diag(t)) < qm, tol);
    for (let i = 0; i < N; i++)
      if (out.base < qm) out.axes[i] = 0;
      else if (at(axis(i, 1)) < qm) out.axes[i] = bisect((t) => at(axis(i, t)) < qm, tol);
  } catch (e) {
    if (!(e instanceof OutOfBudget)) throw e;
  }
  out.evals = o.evals - start;
  return out;
}

// Baselines for equal-budget comparison: points drawn in the stress box, best failing one kept.
export function sobol(n: number) {
  // Joe and Kuo direction numbers for the first five dimensions.
  const dirs = [[], [1], [1, 3], [1, 3, 1], [1, 1, 1]],
    poly = [0, 0, 1, 1, 2];
  const V = dirs.map((m, d) => {
    const v = Array<number>(32).fill(0);
    if (d === 0) for (let k = 0; k < 32; k++) v[k] = 1 << (31 - k);
    else {
      const s = m.length;
      for (let k = 0; k < s; k++) v[k] = m[k] << (31 - k);
      for (let k = s; k < 32; k++) {
        let w = v[k - s] ^ (v[k - s] >>> s);
        for (let j = 1; j < s; j++) if ((poly[d] >> (s - 1 - j)) & 1) w ^= v[k - j];
        v[k] = w;
      }
    }
    return v.map((u) => u >>> 0);
  });
  const out: number[][] = [];
  const cur = Array<number>(N).fill(0);
  for (let i = 1; i <= n; i++) {
    let c = 0;
    while (((i - 1) >> c) & 1) c++;
    for (let d = 0; d < N; d++) cur[d] = (cur[d] ^ V[d][c]) >>> 0;
    out.push(cur.map((u) => u / 2 ** 32));
  }
  return out;
}
export function sample(o: Oracle, mask: number, points: number[][], q = 0.1) {
  let best: Point | null = null;
  try {
    for (const x of points) {
      const s = o.share(mask, x);
      if (s < q && (!best || severity(x) < severity(best.x))) best = { x, share: s };
    }
  } catch (e) {
    if (!(e instanceof OutOfBudget)) throw e;
  }
  return best;
}
export const uniform = (n: number, seed: number) =>
  Array.from({ length: n }, (_, i) => factors.map((_, d) => draw(seed, i, 900 + d)));

// For every plan: pass share with no change and its uniform margin. The frontier keeps, per cost,
// the plan that holds furthest; it answers "what does more headroom cost".
export type Holding = { mask: number; cost: number; base: number; margin: number | null };
export function holdings(o: Oracle, masks: number[], q = 0.5, tol = 1 / 64): Holding[] {
  return masks.map((mask) => {
    const b = boundaryMargin(o, mask, q, tol);
    return { mask, cost: cost(mask), ...b };
  });
}
function boundaryMargin(o: Oracle, mask: number, q: number, tol: number) {
  const diag = (t: number) => zero().map(() => t);
  const base = o.share(mask, zero());
  if (base < q) return { base, margin: 0 };
  if (o.share(mask, diag(1)) >= q) return { base, margin: null };
  return { base, margin: bisect((t) => o.share(mask, diag(t)) < q, tol) };
}
// Margin as a number for ranking: holding across the whole box counts as 1 + base share.
export const reach = (h: Holding) => (h.margin === null ? 1 + h.base : h.margin);
export function frontier(rows: Holding[], budget = 10) {
  const out: Holding[] = [];
  for (const h of rows
    .filter((r) => r.cost <= budget)
    .sort((a, b) => a.cost - b.cost || reach(b) - reach(a) || b.base - a.base || a.mask - b.mask))
    if (!out.length || reach(h) > reach(out[out.length - 1])) out.push(h);
  return out;
}
// Cheapest plan that still holds at the counterexample and at least as far as asked.
export function repair(o: Oracle, rows: Holding[], at: number[], need: number, q = 0.9) {
  const ok = rows
    .filter((h) => h.base >= q && reach(h) >= need)
    .sort((a, b) => a.cost - b.cost || reach(b) - reach(a) || a.mask - b.mask);
  for (const h of ok) if (o.share(h.mask, at) >= q) return h;
  return null;
}
