import test from "node:test";
import assert from "node:assert/strict";
import {
  simulate,
  initial,
  presets,
  rank,
  defaults,
  meets,
  parseCSV,
  wave,
  difference,
  capacities,
} from "../src/engine.ts";
import { job, request } from "../contracts/wire.ts";
import { readFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
test("single-order fork joins the last completed branch, boundaries are half open", () => {
  const a = simulate({ ...initial, failure: 0, arrivals: [0] }, 2);
  const o = a.orders[0];
  assert.equal(o.done, Math.max(...o.spans.map((s) => s.end)));
  assert.equal(o.spans.length, 6);
  assert.deepEqual(
    [3999, 4000, 9999, 10000, 14000, 20000].map(wave),
    [-1, 0, 0, -1, 1, -1],
  );
  assert.throws(() => parseCSV("at_ms\n3\n2"));
});
test("work after timeout stays visible, no double-counting or attempt inflation", () => {
  for (const c of [initial, { ...initial, arrivals: Array(400).fill(0) }]) {
    const a = simulate(c, 0),
      b = simulate(c, 10);
    for (const run of [a, b]) {
      const all = run.orders.flatMap((o) => o.spans),
        attempts = all.filter((s) => s.node === 2 || s.node === 3);
      const r = run.result,
        cap = capacities(r.mask);
      assert.equal(attempts.length, r.attempts);
      assert.equal(attempts.filter((s) => s.attempt > 0).length, r.retries);
      assert.equal(
        r.onTime,
        run.orders.filter((o) => o.done !== null && o.done <= o.at + c.deadline)
          .length,
      );
      assert.equal(
        r.orphanMs,
        all.reduce(
          (v, s) => v + Math.max(0, s.end - Math.max(s.start, s.expire)),
          0,
        ),
      );
      assert.ok(
        run.frames.every(
          (f) =>
            f.busy.every((x, i) => x <= cap[i]) &&
            f.queues.every((v, i) => i < 2 || v <= cap[i] * 6),
        ),
      );
    }
    const d = difference(a, b);
    assert.equal(d.rescued - d.regressed, b.result.onTime - a.result.onTime);
    assert.ok(a.result.orphanMs > 0);
  }
});
test("solver selects a minimum-cost feasible combination, including no-op and infeasible scenarios", () => {
  for (const [i, c] of presets.entries()) {
    const rs = Array.from(
      { length: 64 },
      (_, m) => simulate(c.input, m, false).result,
    );
    const chosen = rank(rs, defaults)[0];
    const feasible = rs.filter(
      (r) => r.cost <= defaults.budget && meets(r, defaults.target),
    );
    if (feasible.length)
      assert.equal(chosen.cost, Math.min(...feasible.map((r) => r.cost)));
    if (i === 4) assert.equal(chosen.mask, 0);
    if (i === 2) assert.equal(feasible.length, 0);
    assert.deepEqual(chosen, simulate(c.input, chosen.mask).result);
  }
});
test("node adapter and browser engine share exact request and projection", () => {
  const req = request.parse({
    version: "reflow.v1",
    policy: "search",
    input: initial,
    settings: defaults,
    trials: 5,
    mask: 10,
  });
  const response = spawnSync(process.execPath, ["contracts/project.mjs"], {
    input: JSON.stringify(req),
    maxBuffer: 32 * 1024 ** 2,
  });
  assert.equal(response.status, 0, response.stderr.toString());
  const projected = JSON.parse(response.stdout);
  const run = simulate(initial, 10);
  assert.deepEqual(
    projected.schedule,
    run.orders.map((o) => o.at),
  );
  assert.deepEqual(projected.results[10], run.result);
});

test("fast reports require a fixed five-round schedule and two confirmations for a decisive verdict", () => {
  const original = JSON.parse(
    readFileSync(
      new URL("../docs/evidence/seed-271/fast.json", import.meta.url),
      "utf8",
    ),
  );
  assert.equal(job.safeParse(original).success, true);
  const cases = [
    [
      true,
      (j) => {
        j.status = "running";
        j.decision = null;
        j.trials.pop();
      },
    ],
    [
      true,
      (j) => {
        j.status = "cancelled";
        j.decision = null;
        j.trials = [];
      },
    ],
    [
      true,
      (j) => {
        j.trials.pop();
        j.decision.verdict = "inconclusive";
      },
    ],
    [
      false,
      (j) => {
        j.trials.pop();
        j.decision.verdict = "supported";
      },
    ],
    [
      false,
      (j) => {
        j.trials.pop();
        j.decision.verdict = "missed";
      },
    ],
    [
      false,
      (j) => {
        j.trials[0].phase = "test";
      },
    ],
    [
      false,
      (j) => {
        j.status = "running";
      },
    ],
    [
      false,
      (j) => {
        j.trials.push({ ...j.trials[0], index: 3 });
      },
    ],
    [
      false,
      (j) => {
        j.request.trials = 2;
      },
    ],
  ];
  for (const [ok, change] of cases) {
    const item = structuredClone(original);
    change(item);
    assert.equal(job.safeParse(item).success, ok, String(change));
  }
});

test("the simulator adapter rejects fast requests with the wrong schedule", () => {
  const req = JSON.parse(
    readFileSync(
      new URL("../docs/evidence/seed-271/fast.json", import.meta.url),
      "utf8",
    ),
  ).request;
  const res = spawnSync(process.execPath, ["contracts/project.mjs"], {
    input: JSON.stringify({ ...req, trials: 3 }),
  });
  assert.notEqual(res.status, 0);
  assert.match(res.stderr.toString(), /invalid trial count/);
});
