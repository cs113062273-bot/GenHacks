// Robust plan synthesis over the tunable policy space (about 5 x 10^5 settings), guided by counterexamples.
// A plan qualifies for a set of conditions when, at every condition, it meets the target on at least
// NEED of 24 search draws (the boundary's planning rounds 201-224) and again on NEED of 24 confirmation
// draws (rounds 225-248). Both sets influence selection. Only unseen rounds can evaluate the final policy. For each headroom level the defender searches for
// the cheapest qualifying plan at the original load and the uniform corner; an attacker then tries other
// conditions in the box, and any it breaks join the defender's set for another search. The search starts
// from the qualifying preset combinations and moves one setting at a time, never above the cheapest
// qualifying cost found so far. It reports the cheapest plan it found within its evaluation budget, not a
// proven minimum.
import type { Input } from "../contracts/wire.ts";
import {
  simulate,
  worst,
  arrivals,
  policyOf,
  policyCost,
  policyKey,
  knobs,
  baseline,
  draw,
  type Policy,
  type Knob,
} from "./engine.ts";
import { shift, planningSeeds, roundSeed, sobol } from "./boundary.ts";

export const DRAWS = 24;
export const NEED = 22;
const EPS = 1e-9;

// Feasibility with early exit: a plan is rejected at a condition as soon as more than DRAWS - NEED
// draws miss. Conditions are checked hardest first, so most rejections cost three simulations.
class Gate {
  evals = 0;
  sims = 0;
  private memo = new Map<string, boolean>();
  private scenarios: Input[][];
  readonly target: number;
  constructor(c: Input, target: number, xs: number[][], seeds: number[]) {
    this.target = target;
    this.scenarios = xs
      .slice()
      .reverse()
      .map((x) => {
        const s = shift(c, x);
        // As in the backend, every draw keeps the job's first-round schedule and redraws service times.
        const fixed = { ...s, arrivals: s.arrivals ?? arrivals(s) };
        return seeds.map((seed) => ({ ...fixed, seed }));
      });
  }
  ok(p: Policy) {
    const key = policyKey(p);
    const hit = this.memo.get(key);
    if (hit !== undefined) return hit;
    this.evals++;
    let ok = true;
    for (const draws of this.scenarios) {
      let miss = 0;
      for (const input of draws) {
        this.sims++;
        if (worst(simulate(input, p, false).result) * 100 + EPS < this.target && ++miss > DRAWS - NEED) break;
      }
      if (miss > DRAWS - NEED) {
        ok = false;
        break;
      }
    }
    this.memo.set(key, ok);
    return ok;
  }
}
export const confirmSeeds = (seed: number) =>
  Array.from({ length: DRAWS }, (_, i) => roundSeed(seed, 225 + i));
export class Judge {
  private search: Gate;
  private check: Gate;
  constructor(c: Input, target: number, xs: number[][]) {
    this.search = new Gate(c, target, xs, planningSeeds(c.seed, DRAWS));
    this.check = new Gate(c, target, xs, confirmSeeds(c.seed));
  }
  get evals() {
    return this.search.evals;
  }
  get sims() {
    return this.search.sims + this.check.sims;
  }
  // Passes the search draws: good enough to explore from.
  ok(p: Policy) {
    return this.search.ok(p);
  }
  // Passes both draw sets: good enough to report.
  sure(p: Policy) {
    return this.search.ok(p) && this.check.ok(p);
  }
}

const numeric = Object.keys(knobs) as Knob[];
// One-setting moves: each number one step either way (timeout also three steps), each switch flipped,
// and each setting returned to its incident value.
export function* neighbors(p: Policy): Generator<Policy> {
  for (const k of numeric) {
    const { min, max, step } = knobs[k];
    for (const d of k === "timeout" ? [-3, -1, 1, 3] : [-1, 1]) {
      const v = p[k] + d * step;
      if (v >= min && v <= max) yield { ...p, [k]: v };
    }
    if (p[k] !== baseline[k]) yield { ...p, [k]: baseline[k] };
  }
  yield { ...p, drop: !p.drop };
  if (p.retries > 0) yield { ...p, jitter: !p.jitter };
  // Move capacity between pools: one worker out of one pool, one or two into another.
  const pools = ["pay", "stock", "ledger"] as const;
  for (const a of pools)
    for (const b of pools)
      if (a !== b && p[a] > knobs[a].min)
        for (const d of [1, 2])
          if (p[b] + d <= knobs[b].max) yield { ...p, [a]: p[a] - 1, [b]: p[b] + d };
}
const tidy = (p: Policy): Policy => (p.retries === 0 ? { ...p, jitter: false } : p);

// Strong starting points for conditions where no preset qualifies: every pool at its maximum.
export function strong(): Policy[] {
  const out: Policy[] = [];
  for (const timeout of [200, 320, 440])
    for (const retries of [1, 2, 3])
      for (const jitter of [false, true])
        out.push({ drop: true, timeout, retries, jitter, queue: 6, pay: knobs.pay.max, stock: knobs.stock.max, ledger: knobs.ledger.max });
  return out;
}

export type Synthesis = {
  best: Policy | null;
  cost: number | null;
  preset: { mask: number; cost: number } | null; // cheapest qualifying preset combination
  evals: number;
  sims: number;
};

// Deterministic draws for restarts and the random baseline.
function rng(seed: number) {
  let i = 0;
  return () => draw(seed, i++, 777);
}
const pick = (r: () => number, k: Knob) => {
  const { min, max, step } = knobs[k];
  return min + step * Math.floor(r() * ((max - min) / step + 1));
};
export const randomPolicy = (r: () => number): Policy =>
  tidy({
    drop: r() < 0.5,
    jitter: r() < 0.5,
    timeout: pick(r, "timeout"),
    retries: pick(r, "retries"),
    queue: pick(r, "queue"),
    pay: pick(r, "pay"),
    stock: pick(r, "stock"),
    ledger: pick(r, "ledger"),
  });

export function synthesize(c: Input, target: number, xs: number[][], limit = 600, extra: Policy[] = []): Synthesis {
  const J = new Judge(c, target, xs);
  const r = rng(c.seed);
  let best: Policy | null = null;
  let preset: Synthesis["preset"] = null;
  const masks = Array.from({ length: 64 }, (_, m) => m).sort((a, b) => policyCost(policyOf(a)) - policyCost(policyOf(b)) || a - b);
  for (const m of masks) {
    if (J.evals >= limit) break;
    const p = policyOf(m);
    if (J.sure(p)) {
      preset = { mask: m, cost: policyCost(p) };
      best = p;
      break;
    }
  }
  for (const p of [...extra, ...strong()])
    if (J.evals < limit && (!best || policyCost(p) < policyCost(best) - EPS) && J.sure(p)) best = p;
  if (!best) return { best, cost: null, preset, evals: J.evals, sims: J.sims };
  const seen = new Set<string>();
  // Best-first over settings no more expensive than the incumbent: equal-cost moves explore the free
  // choices (timeout, retries, queue) that can let a pool shrink; any cheaper success restarts there.
  const descend = (from: Policy) => {
    let queue: Policy[] = [from];
    seen.add(policyKey(from));
    while (queue.length && J.evals < limit) {
      const p = queue.shift()!;
      for (const raw of neighbors(p)) {
        if (J.evals >= limit) break;
        const q = tidy(raw);
        const k = policyKey(q);
        if (seen.has(k)) continue;
        seen.add(k);
        const cq = policyCost(q);
        if (cq > policyCost(best!) + EPS || !J.ok(q)) continue;
        if (cq < policyCost(best!) - EPS && J.sure(q)) {
          best = q;
          queue = [q];
          break;
        }
        queue.push(q);
        if (J.evals >= limit) break;
      }
    }
  };
  descend(best);
  // Restarts once the moves run out: a cheaper setting drawn at random, or the incumbent after a few
  // random moves that keep its cost. Either one that qualifies is descended from again.
  for (let tries = 0; J.evals < limit && tries < 50 * limit; tries++) {
    let q: Policy;
    if (tries % 2) {
      q = randomPolicy(r);
      if (policyCost(q) >= policyCost(best) - EPS) continue;
    } else {
      q = best;
      for (let m = 0; m < 3; m++) {
        const options = [...neighbors(q)].map(tidy).filter((v) => policyCost(v) <= policyCost(best!) + EPS);
        if (options.length) q = options[Math.floor(r() * options.length)];
      }
    }
    if (seen.has(policyKey(q)) || !J.ok(q)) continue;
    if (policyCost(q) < policyCost(best) - EPS && J.sure(q)) best = q;
    descend(q);
  }
  return { best, cost: policyCost(best), preset, evals: J.evals, sims: J.sims };
}

// Equal-budget baseline: uniform random settings, cheapest qualifying one kept.
export function randomSearch(c: Input, target: number, xs: number[][], limit = 600) {
  const J = new Judge(c, target, xs);
  const r = rng(c.seed + 1);
  let best: Policy | null = null;
  for (let tries = 0; J.evals < limit && tries < 50 * limit; tries++) {
    const q = randomPolicy(r);
    if (best && policyCost(q) >= policyCost(best) - EPS) continue;
    if (J.sure(q)) best = q;
  }
  return { best, cost: best && policyCost(best), evals: J.evals, sims: J.sims };
}

// Headroom k (percent): traffic, surge peaks, payment and stock DB latency each k% worse, errors k/5
// points higher. Expressed in the failure boundary's stress-box coordinates.
export const headroom = (k: number) => [k / 50, k / 50, k / 60, k / 60, k / 60];
export const levels = [0, 2, 4, 6, 8, 10, 12, 14];
export const conditions = (k: number) => (k ? [headroom(0), headroom(k)] : [headroom(0)]);

// Attacker: conditions inside the headroom box other than its uniform corner. Failures are usually
// monotone, so the corner is the hardest point; the probes look for the exceptions: each factor alone at
// its limit, all but one at their limits, and interior points.
export function probes(k: number): number[][] {
  if (!k) return [];
  const h = headroom(k);
  const out: number[][] = [];
  for (let i = 0; i < h.length; i++) {
    out.push(h.map((v, j) => (j === i ? 0 : v)));
    out.push(h.map((v, j) => (j === i ? v : 0)));
  }
  for (const u of sobol(8)) out.push(h.map((v, j) => v * u[j]));
  return out;
}
// The first probe at which the plan does not qualify, or null.
export function attack(c: Input, target: number, plan: Policy, k: number) {
  let n = 0;
  for (const x of probes(k)) {
    n++;
    if (!new Judge(c, target, [x]).sure(plan)) return { x, tried: n };
  }
  return { x: null, tried: n };
}

export type Level = Synthesis & {
  k: number;
  rounds: number; // defender searches, one more for each condition the attacker added
  holes: number[][]; // conditions the attacker found and the final plan was re-synthesized against
  probed: number; // attacker conditions checked against the final plan
};
// Counterexample-guided synthesis for one headroom level: search for the cheapest plan at the original
// load and the corner, attack it, add any failing condition and search again (at most three rounds).
export function hardenLevel(c: Input, target: number, k: number): Level {
  const holes: number[][] = [];
  let s: Synthesis = synthesize(c, target, conditions(k), LIMIT),
    rounds = 1,
    probed = 0,
    evals = s.evals,
    sims = s.sims;
  while (s.best) {
    const hit = attack(c, target, s.best, k);
    probed = hit.tried;
    if (!hit.x) break;
    holes.push(hit.x);
    if (rounds === 3) {
      s = { ...s, best: null, cost: null };
      break;
    }
    s = synthesize(c, target, [...conditions(k), ...holes], LIMIT);
    rounds++;
    evals += s.evals;
    sims += s.sims;
  }
  return { k, ...s, evals, sims, rounds, holes, probed };
}
// Levels are searched independently (in parallel in the browser). A plan found for more headroom often
// qualifies for less at a lower cost than that level's own search reached; adopt it when it also survives
// this level's conditions and attacker.
export function reconcile(c: Input, target: number, rows: Level[]): Level[] {
  const out = rows.map((r) => ({ ...r }));
  for (const r of out) {
    const J = new Judge(c, target, [...conditions(r.k), ...r.holes]);
    for (const s of out)
      if (s.k > r.k && s.best && (r.cost === null || s.cost! < r.cost - EPS) && J.sure(s.best) && !attack(c, target, s.best, r.k).x) {
        r.best = s.best;
        r.cost = s.cost;
        r.probed = probes(r.k).length;
      }
  }
  return out;
}
export const LIMIT = 300;
