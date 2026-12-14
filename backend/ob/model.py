"""Planner side: a topology simulator for the Online Boutique checkout path.

It never sees the injected fault. Its inputs are
  * calibration runs without faults: the measured PlaceOrder latency of the real
    stack by cart size and load (the base), and each method's own latency;
  * the incident telemetry: per call the method, duration and status code, as a
    mesh access log reports them (calls.jsonl, projected to those fields).
From the incident it fits, per method, the share of refused calls, the share of
slow calls and a Kaplan-Meier distribution of their extra delay (calls cancelled
by the order deadline are right-censored; mass never observed to end stays
"longer than any deadline"). An order's latency is its measured base plus the
extra delay of each call on its sequential path, after the mesh policies.

Planning draws: each draw refits on a bootstrap resample of the incident calls
and simulates a fresh seeded workload, so the pass share carries both workload
noise and fit uncertainty. The bootstrap resamples one observation; it does not
carry the variation between observations (see REMEDIATION.md 10.3).

Planner 2 (spec.PLANNER) also reads two counters the mesh writes on its own
dispatch path, never the injector's settings: whether a call ended because the
mesh refused it before forwarding (retryable), and whether a forwarded attempt
ended in an error (outcome unknown: no retry, a fatal call fails the order).
Planner 1 inferred refusals from the status code alone; it is kept for replay.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

import spec
from spec import COHORTS, DEADLINE_MS, FACTORS, MAX_ITEMS, PLANNER, ROUTE, SECONDS, TARGET, Action

FIELDS = ("t", "method", "ms", "code")
CENSORED = {"DeadlineExceeded", "Canceled"}


def load_orders(d: Path) -> list[dict]:
    return [json.loads(l) for l in (d / "orders.jsonl").read_text(encoding="utf-8").splitlines() if l]


def load_calls(d: Path, version: int = 1) -> list[dict]:
    """The planner's view of the mesh log: method, duration, status, and for planner 2 the
    mesh's own dispatch outcome. Nothing about the injected fault."""
    out = []
    for line in (d / "calls.jsonl").read_text(encoding="utf-8").splitlines():
        if line:
            r = json.loads(line)
            c = {k: r[k] for k in FIELDS}
            if version >= 2:
                c["refused"], c["unknown"] = dispatch(r)
            out.append(c)
    return out


def dispatch(r: dict) -> tuple[bool, bool]:
    """(ended by a refusal before forwarding, ended by an error after forwarding).
    Schema 2 logs carry the counters; schema 1 logs carry aborts and attempts, which the
    same dispatch path wrote, and their hedges always forwarded at least once."""
    if r["code"] == "OK" or r.get("async"):
        return False, False
    if "forwarded" in r:
        refused = r["forwarded"] == 0 and r["pre_dispatch_refusals"] > 0
    else:
        refused = r.get("aborts", 0) >= r["attempts"] and not r.get("hedged")
    return refused, not refused and r["code"] not in CENSORED


def outcome(orders: list[dict], deadline: float = DEADLINE_MS) -> dict:
    """Per-cohort success share of measured orders and the worst one."""
    ok = np.zeros(len(COHORTS))
    n = np.zeros(len(COHORTS))
    for o in orders:
        c = spec.cohort(len(o["items"]))
        n[c] += 1
        ok[c] += o["code"] == "OK" and o["ms"] <= deadline
    rates = ok / np.maximum(n, 1)
    return {"cohorts": rates.round(4).tolist(), "n": n.astype(int).tolist(), "worst": float(rates.min()),
            "pass": bool(rates.min() >= TARGET)}


# ---------------------------------------------------------------- calibration
@dataclass
class Calibration:
    loads: list[float]
    base: dict[float, dict[int, np.ndarray]]   # load -> items -> sorted PlaceOrder ms
    calls: dict[str, np.ndarray]               # method -> sorted fault-free call ms
    check: dict = field(default_factory=dict)  # topology check: calls per order, observed vs expected

    @classmethod
    def from_runs(cls, runs: list[tuple[float, Path]]) -> "Calibration":
        base: dict[float, dict[int, list]] = {}
        calls: dict[str, list] = {}
        counts: dict[str, float] = {}
        expect: dict[str, float] = {}
        failed = n_orders = 0
        for rate, d in runs:
            orders = load_orders(d)
            b = base.setdefault(rate, {})
            for o in orders:
                n_orders += 1
                if o["code"] != "OK":
                    failed += 1
                    continue
                b.setdefault(len(o["items"]), []).append(o["ms"])
                k = len(o["items"])
                for m, per_item, _ in spec.TOPOLOGY:
                    expect[m] = expect.get(m, 0) + (k if per_item else 1)
            for c in load_calls(d):
                calls.setdefault(c["method"], []).append(c["ms"])
                counts[c["method"]] = counts.get(c["method"], 0) + 1
        check = {m: {"observed": counts.get(m, 0), "expected": expect.get(m, 0)} for m in ROUTE}
        check["failed_orders"] = failed
        check["orders"] = n_orders
        return cls(sorted(base), {r: {k: np.sort(v) for k, v in b.items()} for r, b in base.items()},
                   {m: np.sort(v) for m, v in calls.items()}, check)

    def p99(self, method: str) -> float:
        return float(np.quantile(self.calls[method], 0.99))

    def nearest(self, rate: float) -> float:
        return min(self.loads, key=lambda r: abs(r - rate))


# ---------------------------------------------------------------- incident fit
@dataclass
class MethodFit:
    n: int
    abort: float
    p: float                 # share of non-refused calls that are slow
    values: np.ndarray       # extra delay support (ms), ascending
    cum: np.ndarray          # cumulative probability over values (ends below 1 if mass is open)
    slow: int                # slow calls seen
    unknown: float = 0.0     # planner 2: share of calls whose forwarded attempt ended in an error

    def sample(self, u: np.ndarray) -> np.ndarray:
        if not len(self.values):
            return np.full(u.shape, np.inf)
        i = np.searchsorted(self.cum, u, side="right")
        return np.where(i < len(self.values), self.values[np.minimum(i, len(self.values) - 1)], np.inf)


def kaplan_meier(t: np.ndarray, censored: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    order = np.argsort(t, kind="stable")
    t, censored = t[order], censored[order]
    at_risk = len(t)
    s = 1.0
    values, mass = [], []
    i = 0
    while i < len(t):
        j = i
        while j < len(t) and t[j] == t[i]:
            j += 1
        events = int((~censored[i:j]).sum())
        if events:
            drop = s * events / at_risk
            values.append(t[i])
            mass.append(drop)
            s -= drop
        at_risk -= j - i
        i = j
    return np.array(values), np.cumsum(mass) if mass else np.array([])


def fit(calls: list[dict], calib: Calibration, rng: np.random.Generator | None = None,
        version: int = 1) -> dict[str, MethodFit]:
    by: dict[str, list] = {}
    for c in calls:
        by.setdefault(c["method"], []).append(c)
    out = {}
    for m, rows in by.items():
        if rng is not None:
            rows = [rows[i] for i in rng.integers(0, len(rows), len(rows))]
        ms = np.array([r["ms"] for r in rows])
        code = np.array([r["code"] for r in rows])
        if version >= 2:
            refused = np.array([r["refused"] for r in rows], bool)
            unknown = np.array([r["unknown"] for r in rows], bool)
        else:
            refused = code == "Unavailable"
            unknown = np.zeros(len(rows), bool)
        rest = ~refused & ~unknown
        base = calib.calls[m]
        med = float(np.median(base))
        tau = float(np.quantile(base, 0.999)) + 10.0
        slow = rest & (ms > tau)
        n_rest = max(1, int(rest.sum()))
        p = max(0.0, (slow.sum() - 0.001 * n_rest) / n_rest)
        cens = np.isin(code[slow], list(CENSORED))
        v, cum = kaplan_meier(ms[slow] - med, cens)
        out[m] = MethodFit(len(rows), float(refused.mean()), p, v, cum, int(slow.sum()), float(unknown.mean()))
    return out


def degraded(f: dict[str, MethodFit]) -> dict[str, dict]:
    return {m: {"delay": g.slow >= 3 and g.p > 0.005, "abort": g.abort * g.n >= 2 and g.abort > 0.002}
            for m, g in f.items() if (g.slow >= 3 and g.p > 0.005) or (g.abort * g.n >= 2 and g.abort > 0.002)}


# ---------------------------------------------------------------- simulation
SLOTS = (["GetCart"] + ["GetProduct"] * MAX_ITEMS + ["Convert"] * MAX_ITEMS +
         ["GetQuote", "Convert", "Charge", "ShipOrder", "EmptyCart", "SendOrderConfirmation"])
FATAL = {m: fatal for m, _, fatal in spec.TOPOLOGY}
WARM_MS = 20.0  # a cached key serves later orders once its first call has had time to return


@dataclass
class Workload:
    t: np.ndarray      # arrival ms at the box's highest rate
    keep: np.ndarray   # thinning uniforms
    k: np.ndarray
    prods: np.ndarray  # n x MAX_ITEMS product indices (first k used)
    cur: np.ndarray
    ub: np.ndarray     # base latency uniforms
    u: np.ndarray      # n x slots x 2 attempts x 3


def workload(seed: int, rate_max: float, seconds: float = SECONDS) -> Workload:
    g = np.random.default_rng(seed)
    gaps = g.exponential(1000 / rate_max, int(rate_max * seconds * 1.5) + 50)
    t = np.cumsum(gaps)
    t = t[t < seconds * 1000]
    n = len(t)
    return Workload(t, g.random(n), g.integers(1, MAX_ITEMS + 1, n),
                    np.argsort(g.random((n, spec.PRODUCTS)), axis=1)[:, :MAX_ITEMS],
                    g.integers(0, spec.CURRENCIES, n), g.random(n), g.random((n, len(SLOTS), 2, 3)))


class Model:
    def __init__(self, calib: Calibration, fits: list[dict[str, MethodFit]], rate: float, seeds: list[int],
                 version: int = 1):
        self.calib, self.fits, self.rate, self.version = calib, fits, rate, version
        rmax = rate * (1 + FACTORS[0].span)
        self.loads = [workload(s, rmax) for s in seeds]
        self.rmax = rmax

    def params(self, f: dict[str, MethodFit], x: list[float]):
        zero = {r: {"delay_p": 0.0, "scale": 1.0, "abort_p": 0.0} for r in set(ROUTE.values())}
        rate, d = spec.shift(self.rate, zero, x)
        out = {}
        for m, r in ROUTE.items():
            g = f.get(m)
            if g is None or (not len(g.values) and d[r]["delay_p"] > 0):
                # No slow call seen: borrow the slowest observed shape on the same route, else anywhere.
                pool = [h for mm, h in f.items() if len(h.values) and ROUTE[mm] == r] or \
                       [h for h in f.values() if len(h.values)]
                shape = max(pool, key=lambda h: h.values[-1]) if pool else None
                g = MethodFit(0, g.abort if g else 0.0, g.p if g else 0.0,
                              shape.values if shape else np.array([]), shape.cum if shape else np.array([]), 0,
                              g.unknown if g else 0.0)
            out[m] = (min(1.0, g.abort + d[r]["abort_p"]), min(1.0, g.p + d[r]["delay_p"]),
                      d[r]["scale"], g)
        return rate, out

    def worst(self, acts: list[Action], mask: int, x: list[float], detail: bool = False):
        if self.version >= 2:
            return self._worst_v2(acts, mask, x, detail)
        chosen = spec.mask_actions(acts, mask)
        pol: dict[str, dict] = {}
        for a in chosen:
            pol.setdefault(a.method, {})[a.kind] = a.param or True
        out = []
        for f, w in zip(self.fits, self.loads):
            rate, par = self.params(f, x)
            keep = w.keep < rate / self.rmax
            t, k, prods, cur, ub, u = w.t[keep], w.k[keep], w.prods[keep], w.cur[keep], w.ub[keep], w.u[keep]
            n = len(t)
            load = self.calib.nearest(rate)
            base = np.empty(n)
            for kk in range(1, MAX_ITEMS + 1):
                sel = k == kk
                arr = self.calib.base[load].get(kk)
                if arr is None or not len(arr):
                    arr = np.concatenate([v for v in self.calib.base[load].values()])
                base[sel] = arr[np.minimum((ub[sel] * len(arr)).astype(int), len(arr) - 1)]
            total = base.copy()
            failed = np.zeros(n, bool)
            item = np.arange(MAX_ITEMS)[None, :] < k[:, None]
            # cache keys per slot
            keys = np.full((n, len(SLOTS)), -1)
            keys[:, 1:1 + MAX_ITEMS] = prods
            keys[:, 1 + MAX_ITEMS:1 + 2 * MAX_ITEMS] = 100 + prods * spec.CURRENCIES + cur[:, None]
            keys[:, 2 + 2 * MAX_ITEMS] = 200 + cur
            for s, m in enumerate(SLOTS):
                if 1 <= s < 1 + 2 * MAX_ITEMS:
                    live = item[:, (s - 1) % MAX_ITEMS]
                else:
                    live = np.ones(n, bool)
                a, p, scale, g = par[m]
                pm = pol.get(m, {})
                if "async" in pm:
                    continue
                ua, ud, uv = u[:, s, :, 0], u[:, s, :, 1], u[:, s, :, 2]
                ab = ua < a
                e = np.where(~ab & (ud < p), g.sample(uv) * scale, 0.0)
                if "retry" in pm:
                    lat = np.where(ab[:, 0], np.where(ab[:, 1], 0.0, e[:, 1]), e[:, 0])
                    fail = ab[:, 0] & ab[:, 1]
                elif "hedge" in pm:
                    h = float(pm["hedge"])
                    second = np.where(ab[:, 1], np.inf, e[:, 1])
                    lat = np.where(ab[:, 0], np.where(ab[:, 1], 0.0, e[:, 1]),
                                   np.where(e[:, 0] <= h, e[:, 0], np.minimum(e[:, 0], h + second)))
                    fail = ab[:, 0] & ab[:, 1]
                else:
                    lat, fail = np.where(ab[:, 0], 0.0, e[:, 0]), ab[:, 0]
                if "cache" in pm:
                    key = keys[:, s]
                    first = np.full(300, np.inf)
                    np.minimum.at(first, key[live], t[live])
                    hit = t >= first[np.clip(key, 0, 299)] + WARM_MS
                    lat = np.where(hit, 0.0, lat)
                    fail = fail & ~hit
                lat = np.where(live, lat, 0.0)
                fail = fail & live
                total += lat
                if FATAL[m]:
                    failed |= fail
            ok = ~failed & (total <= DEADLINE_MS)
            rates = []
            for _, lo, hi in COHORTS:
                sel = (k >= lo) & (k <= hi)
                rates.append(ok[sel].mean() if sel.any() else 1.0)
            out.append(rates if detail else min(rates))
        return np.array(out)

    def _base(self, load: float, k: np.ndarray, ub: np.ndarray) -> np.ndarray:
        base = np.empty(len(k))
        for kk in range(1, MAX_ITEMS + 1):
            sel = k == kk
            arr = self.calib.base[load].get(kk)
            if arr is None or not len(arr):
                arr = np.concatenate([v for v in self.calib.base[load].values()])
            base[sel] = arr[np.minimum((ub[sel] * len(arr)).astype(int), len(arr) - 1)]
        return base

    def _worst_v2(self, acts: list[Action], mask: int, x: list[float], detail=False):
        """Planner 2. Differences from planner 1: forwarded errors (unknown outcome) fail the
        call and no retry repairs them; a cache key is shared by every call of the method with
        the same request content (Convert: price and currency, so the 8.99 product and the
        shipping quote share one) and is filled only by a successful call. detail="hits"
        returns the predicted hit share per cached method instead of the cohort shares."""
        pol: dict[str, dict] = {}
        for a in spec.mask_actions(acts, mask):
            pol.setdefault(a.method, {})[a.kind] = a.param or True
        price = np.array(spec.PRICE_CENTS)
        out = []
        for f, w in zip(self.fits, self.loads):
            rate, par = self.params(f, x)
            keep = w.keep < rate / self.rmax
            t, k, prods, cur, ub, u = w.t[keep], w.k[keep], w.prods[keep], w.cur[keep], w.ub[keep], w.u[keep]
            n = len(t)
            total = self._base(self.calib.nearest(rate), k, ub)
            failed = np.zeros(n, bool)
            item = np.arange(MAX_ITEMS)[None, :] < k[:, None]
            keys = np.full((n, len(SLOTS)), -1)
            keys[:, 1:1 + MAX_ITEMS] = prods
            keys[:, 1 + MAX_ITEMS:1 + 2 * MAX_ITEMS] = price[prods] * spec.CURRENCIES + cur[:, None]
            keys[:, 2 + 2 * MAX_ITEMS] = spec.SHIPPING_CENTS * spec.CURRENCIES + cur
            live = np.ones((n, len(SLOTS)), bool)
            live[:, 1:1 + MAX_ITEMS] = item
            live[:, 1 + MAX_ITEMS:1 + 2 * MAX_ITEMS] = item

            def attempt(s, m):
                a, p, scale, g = par[m]
                pm = pol.get(m, {})
                ua, ud, uv = u[:, s, :, 0], u[:, s, :, 1], u[:, s, :, 2]
                ab = ua < a                                   # refused by the mesh before forwarding
                un = ~ab & (ua < a + g.unknown)               # forwarded, ended in an error
                ok = ~ab & ~un
                e = np.where(ok & (ud < p), g.sample(uv) * scale, 0.0)
                if "retry" in pm:                             # only a refusal is resent
                    lat = np.where(ab[:, 0], np.where(ok[:, 1], e[:, 1], 0.0), np.where(ok[:, 0], e[:, 0], 0.0))
                    fail = np.where(ab[:, 0], ~ok[:, 1], un[:, 0])
                elif "hedge" in pm:                           # idempotent: the other attempt may answer
                    h = float(pm["hedge"])
                    second = np.where(ok[:, 1], e[:, 1], np.inf)
                    lat = np.where(~ok[:, 0], np.where(ok[:, 1], e[:, 1], 0.0),
                                   np.where(e[:, 0] <= h, e[:, 0], np.minimum(e[:, 0], h + second)))
                    fail = ~ok[:, 0] & ~ok[:, 1]
                else:
                    lat, fail = np.where(ok[:, 0], e[:, 0], 0.0), ~ok[:, 0]
                return lat, fail

            # Cache fill: the first successful call of the method with that key, any slot.
            hits = {}
            first = {}
            for m in {m for m in SLOTS if "cache" in pol.get(m, {})}:
                slots = [s for s, mm in enumerate(SLOTS) if mm == m]
                kk = np.concatenate([keys[:, s] for s in slots])
                tt = np.concatenate([t] * len(slots))
                good = np.concatenate([live[:, s] & ~attempt(s, m)[1] for s in slots])
                uniq, inv = np.unique(kk, return_inverse=True)
                fill = np.full(len(uniq), np.inf)
                np.minimum.at(fill, inv[good], tt[good])
                first[m] = (uniq, fill)
            for s, m in enumerate(SLOTS):
                pm = pol.get(m, {})
                if "async" in pm:
                    continue
                lat, fail = attempt(s, m)
                if "cache" in pm:
                    uniq, fill = first[m]
                    hit = t >= fill[np.searchsorted(uniq, keys[:, s])] + WARM_MS
                    lat = np.where(hit, 0.0, lat)
                    fail = fail & ~hit
                    h = hits.setdefault(m, [0, 0])
                    h[0] += int((hit & live[:, s]).sum())
                    h[1] += int(live[:, s].sum())
                lat = np.where(live[:, s], lat, 0.0)
                fail = fail & live[:, s]
                total += lat
                if FATAL[m]:
                    failed |= fail
            if detail == "hits":
                out.append({m: v[0] / max(1, v[1]) for m, v in hits.items()})
                continue
            ok = ~failed & (total <= DEADLINE_MS)
            rates = []
            for _, lo, hi in COHORTS:
                sel = (k >= lo) & (k <= hi)
                rates.append(ok[sel].mean() if sel.any() else 1.0)
            out.append(rates if detail else min(rates))
        return out if detail == "hits" else np.array(out)

    def share(self, acts: list[Action], mask: int, x: list[float]) -> float:
        return float((self.worst(acts, mask, x) >= TARGET).mean())


def ensemble(calib: Calibration, calls: list[dict], rate: float, draws: int = 24, seed: int = 0,
             version: int = 1) -> Model:
    fits = [fit(calls, calib, np.random.default_rng(seed * 1000 + d), version) for d in range(draws)]
    return Model(calib, fits, rate, [seed * 1000 + 500 + d for d in range(draws)], version)
