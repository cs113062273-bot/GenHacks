import type { Config, Input, Settings } from "../contracts/wire.ts";
export const services = [
  "Gateway",
  "Checkout",
  "Inventory",
  "Payment",
  "Stock DB",
  "Ledger",
];
export const actions = [
  { title: "Drop stale work", note: "Skip timed-out calls in queues", cost: 1 },
  {
    title: "Extend attempt timeout",
    note: "120 ms to 320 ms, within deadline",
    cost: 1,
  },
  { title: "Limit retries", note: "Two retries to one, with jitter", cost: 1 },
  { title: "Expand payment pool", note: "4 to 8 concurrent payments", cost: 2 },
  { title: "Expand stock pool", note: "3 to 6 inventory lookups", cost: 2 },
  { title: "Expand ledger pool", note: "2 to 4 concurrent writes", cost: 3 },
];
export const cost = (mask: number) =>
  actions.reduce((v, a, i) => v + ((mask >> i) & 1) * a.cost, 0);
// A tunable plan. The 64 preset combinations are the lattice policyOf(0..63); every other value is a
// custom setting supported by the paired measurement path.
export type Policy = {
  drop: boolean; // skip queued calls whose caller already timed out
  timeout: number; // per-attempt timeout, ms
  retries: number; // retries after the first attempt
  jitter: boolean; // 10-80 ms jittered backoff instead of a fixed 5 ms
  queue: number; // queued calls allowed per worker before new calls are refused
  pay: number; // worker pools
  stock: number;
  ledger: number;
};
export const knobs = {
  timeout: { min: 60, max: 440, step: 20 },
  retries: { min: 0, max: 3, step: 1 },
  queue: { min: 1, max: 12, step: 1 },
  pay: { min: 4, max: 12, step: 1 },
  stock: { min: 3, max: 9, step: 1 },
  ledger: { min: 2, max: 6, step: 1 },
} as const;
export type Knob = keyof typeof knobs;
export const policyOf = (m: number): Policy => ({
  drop: !!(m & 1),
  timeout: m & 2 ? 320 : 120,
  retries: m & 4 ? 1 : 2,
  jitter: !!(m & 4),
  queue: 6,
  pay: m & 8 ? 8 : 4,
  stock: m & 16 ? 6 : 3,
  ledger: m & 32 ? 4 : 2,
});
export const baseline = policyOf(0);
// What the lab holds: the wire config plus a tuned plan when it lies off the preset lattice.
export type Lab = Config & { policy?: Policy };
export const planOf = (c: Lab): number | Policy => c.policy ?? c.mask;
const samePolicy = (a: Policy, b: Policy) =>
  (Object.keys(a) as (keyof Policy)[]).every((k) => a[k] === b[k]);
// The preset mask a policy equals, or null when it lies off the lattice.
export function maskOf(p: Policy) {
  for (let m = 0; m < 64; m++) if (samePolicy(p, policyOf(m))) return m;
  return null;
}
// Change points, consistent with the presets: each changed setting costs 1, each added worker
// costs what the preset charged per worker (payment 0.5, stock 2/3, ledger 1.5).
export function policyCost(p: Policy) {
  return (
    +p.drop +
    +(p.timeout !== 120) +
    +(p.retries !== 2 || p.jitter) +
    +(p.queue !== 6) +
    (p.pay - 4) / 2 +
    ((p.stock - 3) * 2) / 3 +
    ((p.ledger - 2) * 3) / 2
  );
}
export const policyKey = (p: Policy) =>
  `${+p.drop}${+p.jitter}.${p.timeout}.${p.retries}.${p.queue}.${p.pay}.${p.stock}.${p.ledger}`;
export const selected = (mask: number) =>
  actions.filter((_, i) => (mask >> i) & 1);
export const capacities = (plan: number | Policy) => {
 const p=typeof plan==="number"?policyOf(plan):plan;
 return [6,8,5,p.pay,p.stock,p.ledger];
};
export const initial: Input = {
  seed: 271,
  rate: 16,
  surge: 220,
  deadline: 450,
  payment: 122,
  stock: 45,
  failure: 18,
  arrivals: null,
};
export const presets = [
  { title: "Checkout retry storm", input: initial },
  {
    title: "Inventory bottleneck",
    input: { ...initial, payment: 56, stock: 133, failure: 0, seed: 71 },
  },
  {
    title: "Flash sale overload",
    input: {
      ...initial,
      rate: 35,
      surge: 275,
      payment: 115,
      stock: 91,
      seed: 88,
    },
  },
  {
    title: "Intermittent failures",
    input: { ...initial, payment: 58, stock: 40, failure: 24, seed: 42 },
  },
  {
    title: "Healthy checkout",
    input: {
      ...initial,
      rate: 12,
      payment: 51,
      stock: 35,
      failure: 0,
      surge: 120,
    },
  },
];
export const defaults: Settings = { target: 95, budget: 5 };
export const duration = 24000,
  bin = 250;
export const wave = (t: number) =>
  t >= 4000 && t < 10000 ? 0 : t >= 14000 && t < 20000 ? 1 : -1;
// Counter-based random draws keep individual service demands paired across plans.
export function draw(s: number, o: number, k: number) {
  let v =
    (s ^ Math.imul(o + 1, 0x9e3779b1) ^ Math.imul(k + 1, 0x85ebca77)) >>> 0;
  v = Math.imul(v ^ (v >>> 16), 0x7feb352d);
  v = Math.imul(v ^ (v >>> 15), 0x846ca68b);
  return ((v ^ (v >>> 16)) >>> 0) / 4294967296;
}
export function arrivals(c: Input) {
  if (c.arrivals) return c.arrivals;
  const out: number[] = [];
  for (let t = 0, i = 0; t < duration; i++) {
    t +=
      (-Math.log(1 - draw(c.seed, i, 0)) * 1000) / ((c.rate * c.surge) / 100);
    if (t < duration && (wave(t) >= 0 || draw(c.seed, i, 1) < 100 / c.surge))
      out.push(Math.floor(t));
  }
  return out;
}
export type Span = {
  node: number;
  attempt: number;
  queued: number;
  start: number;
  end: number;
  expire: number;
  state: "rejected" | "skipped" | "error" | "ok" | "late";
};
export type Order = {
  id: number;
  at: number;
  done: number | null;
  spans: Span[];
};
export type Stat = { offered: number; onTime: number };
export type Result = Stat & {
  mask: number; // preset combination, or -1 for a tuned policy off the lattice
  policy: Policy;
  cost: number;
  waves: Stat[];
  attempts: number;
  retries: number;
  p95Ms: number | null;
  orphanMs: number;
};
export type Frame = {
  time: number;
  queues: number[];
  busy: number[];
  calls: number[];
  retry: number[];
  offered: number;
  onTime: number;
};
export type Run = { result: Result; orders: Order[]; frames: Frame[] };
export const rate = (stat: Stat) =>
  stat.offered ? stat.onTime / stat.offered : 0;
export const worst = (s: Result) =>
  Math.min(rate(s), ...s.waves.filter((v) => v.offered).map(rate));
export const meets = (s: Result, target: number) =>
  worst(s) * 100 + 1e-9 >= target;
export function simulate(
  c: Input,
  plan: number | Policy,
  detail = true,
): Run {
  const p = typeof plan === "number" ? policyOf(plan) : plan;
  const mask = typeof plan === "number" ? plan : (maskOf(p) ?? -1);
  const cap = capacities(p);
  type Task = () => void;
  // Integer-ms timing wheel. Append in insertion order, including zero-delay callbacks.
  const calendar: (Task[] | undefined)[] = [];
  let now = 0,
    last = 0;
  function at(t: number, fn: Task) {
    (calendar[t] ??= []).push(fn);
    if (t > last) last = t;
  }
  const frames: Frame[] = detail
    ? Array.from({ length: duration / bin }, (_, i) => ({
        time: i * bin,
        queues: cap.map(() => 0),
        busy: cap.map(() => 0),
        calls: cap.map(() => 0),
        retry: cap.map(() => 0),
        onTime: 0,
        offered: 0,
      }))
    : [];
  const waiting: Task[][] = cap.map(() => []),
    head = cap.map(() => 0),
    busy = cap.map(() => 0);
  const orders = arrivals(c).map<Order>((t, id) => ({
    id,
    at: t,
    done: null,
    spans: [],
  }));
  const r: Result = {
    mask,
    policy: p,
    cost: mask >= 0 ? cost(mask) : policyCost(p),
    offered: orders.length,
    onTime: 0,
    waves: [0, 1].map(() => ({ offered: 0, onTime: 0 })),
    attempts: 0,
    retries: 0,
    p95Ms: null,
    orphanMs: 0,
  };
  const window = (t: number) => frames[Math.floor(t / bin)];
  function dispatch(n: number) {
    while (busy[n] < cap[n] && head[n] < waiting[n].length)
      waiting[n][head[n]++]();
  }
  // A departed caller does not release an in-flight worker. Cancellation is checked at dequeue.
  function call(
    o: Order,
    n: number,
    a: number,
    expire: number,
    cb: (ok: boolean) => void,
  ) {
    const q = now,
      w = window(q);
    if (w) {
      w.calls[n]++;
      if (a > 0) w.retry[n]++;
    }
    if (n >= 2 && waiting[n].length - head[n] >= cap[n] * p.queue) {
      if (detail)
        o.spans.push({
          node: n,
          queued: q,
          start: q,
          end: q,
          expire,
          attempt: a,
          state: "rejected",
        });
      cb(false);
      return;
    }
    waiting[n].push(() => {
      const start = now;
      if (p.drop && now > expire) {
        if (detail)
          o.spans.push({
            node: n,
            queued: q,
            start,
            end: now,
            expire,
            attempt: a,
            state: "skipped",
          });
        return;
      }
      busy[n]++;
      const key = 10 + n * 20 + a * 3;
      const mean = [
        7,
        12,
        20,
        wave(q) >= 0 ? c.payment : 52,
        wave(q) >= 0 ? c.stock : 32,
        36,
      ][n];
      const len = Math.max(
        1,
        Math.round(mean * (0.68 + 0.64 * draw(c.seed, o.id, key))),
      );
      const error =
        (n === 2 || n === 3) && draw(c.seed, o.id, key + 1) < c.failure / 100;
      const end = now + len;
      r.orphanMs += Math.min(len, Math.max(0, end - expire));
      if (detail)
        o.spans.push({
          node: n,
          queued: q,
          start,
          end,
          expire,
          attempt: a,
          state: error ? "error" : end > expire ? "late" : "ok",
        });
      at(end, () => {
        busy[n]--;
        dispatch(n);
        cb(!error);
      });
    });
    dispatch(n);
  }
  for (const o of orders)
    at(o.at, () => {
      const deadline = o.at + c.deadline,
        cohort = wave(o.at),
        f = window(o.at);
      if (f) f.offered++;
      if (cohort >= 0) r.waves[cohort].offered++;
      let wins = 0;
      function attempt(n: number, a: number) {
        if (now >= deadline) return;
        r.attempts++;
        if (a > 0) r.retries++;
        const until = Math.min(deadline, now + p.timeout);
        let resolved = false;
        function finish(ok: boolean) {
          if (resolved) return;
          resolved = true;
          if (ok && now <= until) {
            if (++wins === 2) {
              o.done = now;
              r.onTime++;
              if (f) f.onTime++;
              if (cohort >= 0) r.waves[cohort].onTime++;
            }
          } else if (a < p.retries) {
            const delay = p.jitter
              ? 10 + Math.floor(draw(c.seed, o.id, 200 + n) * 70)
              : 5;
            if (now + delay < deadline)
              at(now + delay, () => attempt(n, a + 1));
          }
        }
        at(until + 1, () => finish(false));
        call(o, n, a, until, (ok) => {
          if (!ok) {
            finish(false);
            return;
          }
          // Without cancellation, the downstream write can run after the caller timed out.
          if (now <= until || !p.drop) call(o, n + 2, a, until, finish);
        });
      }
      call(o, 0, 0, deadline, () =>
        call(o, 1, 0, deadline, () => {
          attempt(2, 0);
          attempt(3, 0);
        }),
      );
    });
  for (now = 0; now <= Math.max(last, duration - 1); now++) {
    const batch = calendar[now];
    if (batch) {
      for (const task of batch) task();
      calendar[now] = undefined;
    }
    if (detail && now < duration && now % bin === bin - 1) {
      const w = window(now);
      w.queues = waiting.map((v, i) => v.length - head[i]);
      w.busy = busy.slice();
    }
  }
  const lat = orders
    .flatMap((o) => (o.done === null ? [] : [o.done - o.at]))
    .sort((a, b) => a - b);
  r.p95Ms = lat.length ? lat[Math.ceil(lat.length * 0.95) - 1] : null;
  return { result: r, orders, frames };
}
export function rank(results: Result[], s: Settings) {
  return results
    .filter((r) => r.cost <= s.budget)
    .sort((a, b) => {
      const good = meets(a, s.target),
        other = meets(b, s.target);
      if (good !== other) return good ? -1 : 1;
      return (
        (good ? a.cost - b.cost : 0) ||
        worst(b) - worst(a) ||
        b.onTime - a.onTime ||
        a.cost - b.cost ||
        a.orphanMs - b.orphanMs ||
        a.attempts - b.attempts ||
        a.mask - b.mask
      );
    });
}
export function difference(a: Run, b: Run) {
  let rescued = 0,
    regressed = 0;
  a.orders.forEach((o, i) => {
    if (o.done === null && b.orders[i].done !== null) rescued++;
    if (o.done !== null && b.orders[i].done === null) regressed++;
  });
  return { rescued, regressed };
}
export function parseCSV(raw: string) {
  const lines = raw.trim().split(/\r?\n/);
  if (lines.shift()?.trim() !== "at_ms")
    throw Error("Use one column named at_ms.");
  const data = lines.map((x) => x.trim());
  if (
    !data.length ||
    data.length > 4500 ||
    data.some(
      (t, i) =>
        !/^\d+$/.test(t) || +t >= duration || (i > 0 && +t < +data[i - 1]),
    )
  )
    throw Error("Use 1–4,500 sorted arrival times from 0 to 23,999 ms.");
  return data.map(Number);
}
export function validateConfig(c: Config) {
  if (cost(c.mask) > c.settings.budget)
    throw Error("The plan exceeds its budget.");
  if (c.input.arrivals?.some((x, i, a) => i > 0 && a[i - 1] > x))
    throw Error("Sort arrival times first.");
  return c;
}
// Display of tunable settings, in the panel's order.
export const settingRows = [
  { key: "drop", title: "Drop stale work" },
  { key: "timeout", title: "Attempt timeout" },
  { key: "retries", title: "Retries" },
  { key: "queue", title: "Queue limit" },
  { key: "pay", title: "Payment pool" },
  { key: "stock", title: "Stock pool" },
  { key: "ledger", title: "Ledger pool" },
] as const;
export type RowKey = (typeof settingRows)[number]["key"];
export function rowCost(p: Policy, k: RowKey) {
  switch (k) {
    case "drop":
      return +p.drop;
    case "timeout":
      return +(p.timeout !== 120);
    case "retries":
      return +(p.retries !== 2 || p.jitter);
    case "queue":
      return +(p.queue !== 6);
    case "pay":
      return (p.pay - 4) / 2;
    case "stock":
      return ((p.stock - 3) * 2) / 3;
    case "ledger":
      return ((p.ledger - 2) * 3) / 2;
  }
}
export function rowValue(p: Policy, k: RowKey) {
  switch (k) {
    case "drop":
      return p.drop ? "On" : "Off";
    case "timeout":
      return p.timeout + " ms";
    case "retries":
      return p.retries === 0 ? "None" : String(p.retries);
    case "queue":
      return p.queue + " per worker";
    default:
      return p[k] + " workers";
  }
}
export const fmtCost = (v: number) =>
  Math.abs(v - Math.round(v)) < 1e-9 ? String(Math.round(v)) : v.toFixed(1);
// A tuned plan named by what it changes from the incident.
export function policyName(p: Policy) {
  const parts = settingRows
    .filter((r) => rowCost(p, r.key) > 1e-9)
    .map((r) =>
      r.key === "drop"
        ? r.title
        : r.key === "retries"
          ? `Retries ${rowValue(p, r.key)}${p.jitter ? " jittered" : ""}`
          : `${r.title} ${rowValue(p, r.key)}`,
    );
  return parts.join(" + ") || "No changes";
}
// The same with the retry backoff spelled out, for lists outside the panel.
export const rowDetail = (p: Policy, k: RowKey) =>
  k === "retries" && p.retries > 0
    ? `${p.retries}, ${p.jitter ? "jittered 10–80 ms" : "fixed 5 ms"} backoff`
    : rowValue(p, k);
