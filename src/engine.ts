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
export const selected = (mask: number) =>
  actions.filter((_, i) => (mask >> i) & 1);
export const capacities = (m: number) => [
  6,
  8,
  5,
  m & 8 ? 8 : 4,
  m & 16 ? 6 : 3,
  m & 32 ? 4 : 2,
];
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
  mask: number;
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
export function simulate(c: Input, mask: number, detail = true): Run {
  const cap = capacities(mask);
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
    cost: cost(mask),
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
    if (n >= 2 && waiting[n].length - head[n] >= cap[n] * 6) {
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
      if (mask & 1 && now > expire) {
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
        const until = Math.min(deadline, now + (mask & 2 ? 320 : 120));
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
          } else if (a < (mask & 4 ? 1 : 2)) {
            const delay =
              mask & 4 ? 10 + Math.floor(draw(c.seed, o.id, 200 + n) * 70) : 5;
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
          if (now <= until || !(mask & 1)) call(o, n + 2, a, until, finish);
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
