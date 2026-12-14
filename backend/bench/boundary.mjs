// Failure-boundary benchmark on the blind2 jobs. Simulation only: nothing is measured.
//   node --experimental-strip-types backend/bench/boundary.mjs [--workers 8]
// Input: data/bench2/boundary/jobs.json (backend/bench/boundary_jobs.py). Output: docs/boundary.json.
// For every plan a strategy locked: its margin, a one-minimal counterexample, and an equal-budget comparison
// of Reflow's boundary search with uniform random and Sobol sampling of the same stress box.
import { readFileSync, writeFileSync } from "node:fs";
import { Worker, isMainThread, parentPort, workerData } from "node:worker_threads";
import { fileURLToPath } from "node:url";
import * as B from "../../src/boundary.ts";
import { cost, initial } from "../../src/engine.ts";

const BUDGETS = [24, 48, 96];
const RANDOM_REPS = 5;
const MONO_PAIRS = 24;
const LOCAL_STEPS = 3;

function study(job, mask) {
  const c = job.request.input,
    target = job.request.settings.target;
  const o = new B.Oracle(c, target);
  const b = B.boundary(o, mask);
  const pick = (p) => (p ? { severity: B.severity(p.x), spread: B.spread(p.x), factors: p.x.filter((v) => v > 0).length, x: p.x } : null);
  const compare = {};
  for (const n of BUDGETS) {
    const fresh = () => new B.Oracle(c, target, undefined, n);
    const rnd = Array.from({ length: RANDOM_REPS }, (_, r) => pick(B.sample(fresh(), mask, B.uniform(n, 7919 * (r + 1)))));
    compare[n] = {
      reflow: pick(B.boundary(fresh(), mask).counterexample),
      sobol: pick(B.sample(fresh(), mask, B.sobol(n))),
      random: rnd,
    };
  }
  // Monotonicity: a componentwise worse shift should not raise the pass share.
  let violations = 0,
    checked = 0;
  for (let i = 0; i < MONO_PAIRS; i++) {
    const lo = B.factors.map((_, d) => 0.6 * B.uniform(1, 104729 + i)[0][d]);
    const hi = lo.map((v, d) => Math.min(1, v + 0.4 * B.uniform(1, 130363 + i)[0][d]));
    const a = o.share(mask, lo),
      z = o.share(mask, hi);
    checked++;
    if (z > a + 1e-9) violations++;
  }
  // Local check at input resolution: along each factor, one unit at a time around the counterexample.
  const local = { checked: 0, violations: 0, examples: [] };
  if (b.counterexample) {
    const x0 = b.counterexample.x;
    for (let i = 0; i < B.factors.length; i++) {
      const line = [x0.slice()];
      for (let k = 0; k < LOCAL_STEPS; k++) {
        const t = B.step(c, line[line.length - 1], i, 1);
        if (t === null) break;
        const y = line[line.length - 1].slice(); y[i] = t; line.push(y);
      }
      for (let k = 0; k < LOCAL_STEPS && line[0][i] > 0; k++) {
        const y = line[0].slice(); y[i] = B.lower(c, line[0], i); line.unshift(y);
      }
      for (let k = 1; k < line.length; k++) {
        const better = o.share(mask, line[k - 1]), worse = o.share(mask, line[k]);
        local.checked++;
        if (worse > better + 1e-9) {
          local.violations++;
          if (local.examples.length < 2) local.examples.push({ factor: B.factors[i].key, from: B.describe(c, line[k - 1]).map((d) => d.text), to: B.describe(c, line[k]).map((d) => d.text), shares: [better, worse] });
        }
      }
    }
  }
  const rows = B.holdings(o, Array.from({ length: 64 }, (_, m) => m));
  const front = B.frontier(rows);
  const fix = b.counterexample ? B.repair(o, rows, b.counterexample.x, 0) : null;
  const fixB = fix ? B.boundary(o, fix.mask) : null;
  return {
    id: job.id,
    family: job.family,
    mask,
    cost: cost(mask),
    base: b.base,
    margin: b.margin,
    axes: b.axes,
    counterexample: b.counterexample && { ...b.counterexample, changes: B.describe(c, b.counterexample.x).map((d) => d.text) },
    minimal: b.minimal,
    evals: b.evals,
    compare,
    monotone: { checked, violations, local },
    frontier: front.map((h) => ({ mask: h.mask, cost: h.cost, base: h.base, margin: h.margin })),
    repair: fix && { mask: fix.mask, cost: fix.cost, base: fix.base, margin: fix.margin, atCounterexample: o.share(fix.mask, b.counterexample.x), counterexample: fixB.counterexample },
    totalEvals: o.evals,
  };
}

if (!isMainThread) {
  for (const { job, mask } of workerData.tasks) parentPort.postMessage(study(job, mask));
} else if (process.argv.includes("--hero")) {
  // The lab's opening case (seed 271, the plan both live checks locked). Merged into docs/boundary.json.
  const root = fileURLToPath(new URL("../../", import.meta.url));
  const doc = JSON.parse(readFileSync(root + "docs/boundary.json", "utf8"));
  const job = { id: "seed271", family: "preset", request: { input: initial, settings: { target: 95, budget: 5 } } };
  // Plan 10 is the lab's opening recommendation; plan 11 is the plan both live checks locked.
  doc.heroes = [10, 11].map((m) => ({ ...study(job, m), strategies: m === 11 ? ["v2", "fast"] : ["lab"], labels: null }));
  writeFileSync(root + "docs/boundary.json", JSON.stringify(doc, null, 1));
  for (const h of doc.heroes) console.log(h.mask, JSON.stringify(h.counterexample), h.repair);
} else {
  const args = process.argv.slice(2);
  const nw = Number(args[args.indexOf("--workers") + 1]) || 8;
  const root = fileURLToPath(new URL("../../", import.meta.url));
  const { jobs } = JSON.parse(readFileSync(root + "data/bench2/boundary/jobs.json", "utf8"));
  const tasks = [];
  for (const job of jobs) {
    const masks = [...new Set([job.v2.locked, job.fast.locked])];
    for (const mask of masks) tasks.push({ job, mask });
  }
  const out = [];
  const t0 = performance.now();
  await Promise.all(
    Array.from({ length: nw }, (_, k) =>
      new Promise((done, fail) => {
        const w = new Worker(new URL(import.meta.url), {
          workerData: { tasks: tasks.filter((_, i) => i % nw === k) },
          execArgv: ["--experimental-strip-types", "--no-warnings"],
        });
        w.on("message", (r) => {
          out.push(r);
          process.stdout.write(`\r${out.length}/${tasks.length} plans`);
        });
        w.on("error", fail);
        w.on("exit", done);
      }),
    ),
  );
  const byJob = new Map(jobs.map((j) => [j.id, j]));
  out.sort((a, b) => a.id.localeCompare(b.id) || a.mask - b.mask);
  for (const r of out) {
    const j = byJob.get(r.id);
    r.strategies = ["v2", "fast"].filter((s) => j[s].locked === r.mask);
    r.labels = j.fast.locked === r.mask ? j.fast : j.v2;
  }
  writeFileSync(root + "docs/boundary.json", JSON.stringify({ split: "blind2", budgets: BUDGETS, randomReps: RANDOM_REPS, seconds: (performance.now() - t0) / 1000, plans: out }, null, 1));
  console.log(`\n${out.length} plans in ${((performance.now() - t0) / 1000).toFixed(0)} s -> docs/boundary.json`);
}
