"""Recompute every arm summary from the raw JSONL the testbed wrote.

Nothing here trusts the Go counters: they are only compared as a cross-check.
"""

from __future__ import annotations

import gzip
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .config import MAX_LAG_P95_US

GROUPS = ("offpeak", "wave1", "wave2")


def wave(ms: float) -> int:
    if 4000 <= ms < 10000:
        return 0
    if 14000 <= ms < 20000:
        return 1
    return -1


def group_of(ms: float) -> str:
    return ("wave1", "wave2", "offpeak")[wave(ms)] if wave(ms) >= 0 else "offpeak"


def jsonl(path: Path) -> list[dict]:
    """Read JSON lines, falling back to a gzip copy (benchmark arms are compressed after summary)."""
    if not path.exists():
        gz = path.with_name(path.name + ".gz")
        if not gz.exists():
            return []
        with gzip.open(gz, "rt", encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def nearest_rank(values: list[float], p: float = 0.95) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return s[math.ceil(p * len(s)) - 1]


class InvalidArm(ValueError):
    pass


@dataclass
class Arm:
    counts: dict  # wire arm object
    success: np.ndarray  # per-order 0/1 in id order
    sched_ms: np.ndarray
    quality: dict
    groups: dict  # group -> (k, n)
    crosscheck: dict
    path: Path


def load_arm(path: Path, schedule: list[int], deadline: int) -> Arm:
    meta_path = path / "meta.json"
    if not meta_path.exists():
        raise InvalidArm("arm has no metadata: it did not finish")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    workers = json.loads((path / "workers.json").read_text(encoding="utf-8"))
    n = len(schedule)
    orders = jsonl(path / "orders.jsonl")
    offered = jsonl(path / "offered.jsonl")
    spans = jsonl(path / "spans.jsonl")
    ids = [o["id"] for o in orders]
    if sorted(ids) != list(range(n)) or sorted(o["id"] for o in offered) != list(range(n)):
        raise InvalidArm(f"order rows missing or duplicated ({len(set(ids))} of {n})")
    success = np.zeros(n, dtype=np.int8)
    latency = []
    for o in orders:
        i = o["id"]
        if o["sched"] != schedule[i] * 1000:
            raise InvalidArm("order schedule does not match the design")
        due = (schedule[i] + deadline) * 1000
        ok = bool(o["ok"]) and o["received"] <= due
        if ok:
            success[i] = 1
            latency.append((o["received"] - o["sched"]) / 1000)
        if o["received"] < o["dispatched"] or o["dispatched"] < 0:
            raise InvalidArm("time runs backwards in an order record")
    sched = np.asarray(schedule, dtype=np.int64)
    waves = []
    for w in (0, 1):
        m = np.array([wave(t) == w for t in schedule])
        waves.append({"offered": int(m.sum()), "onTime": int(success[m].sum())})
    calls = [s for s in spans if s["kind"] == "call"]
    work = [s for s in spans if s["kind"] == "work"]
    attempts = sum(1 for c in calls if c["from"] == 1 and c["to"] in (2, 3))
    orphan_us = sum(max(0, w["end"] - max(w["start"], w["until"])) for w in work if w["status"] in ("ok", "error"))
    for w in work:
        if not (w["queued"] <= w["start"] <= w["end"] <= w["responded"]) and w["status"] in ("ok", "error"):
            raise InvalidArm("time runs backwards in a span")
    counts = {
        "offered": n,
        "onTime": int(success.sum()),
        "attempts": attempts,
        "p95Ms": nearest_rank(latency),
        "orphanMs": orphan_us / 1000,
        "waves": waves,
    }
    groups = {}
    for g in GROUPS:
        m = np.array([group_of(t) == g for t in schedule])
        groups[g] = (int(success[m].sum()), int(m.sum()))
    lags = [o["lag"] for o in offered if o["sent"]]
    misses = [o for o in offered if not o["sent"]]
    lag = {"p50Us": _q(lags, 0.5), "p95Us": _q(lags, 0.95), "maxUs": max(lags) if lags else None}
    reasons = []
    if not meta.get("complete"):
        reasons.append("drain limit exceeded")
    terr = sum(1 for o in orders if o["status"] == "transport")
    if terr:
        reasons.append(f"{terr} client transport errors")
    if misses:
        reasons.append(f"{len(misses)} orders not dispatched")
    if lag["p95Us"] is not None and lag["p95Us"] > MAX_LAG_P95_US:
        reasons.append(f"dispatch lag p95 {lag['p95Us'] / 1000:.1f} ms above 10 ms")
    nodes = workers["nodes"]
    over = [x["name"] for x in nodes if x["peakBusy"] > x["slots"]]
    if over:
        raise InvalidArm("worker oversubscription at " + ", ".join(over))
    commits = sum(1 for w in work if w.get("commit") == "commit")
    by_key = {(w["id"], w["node"], w["attempt"]): w for w in work}
    send, back = [], []
    for c in calls:
        w = by_key.get((c["id"], c["to"], c["attempt"] if c["to"] >= 2 else 0))
        if w is not None and c["reply"] != "transport":
            send.append(w["arrival"] - c["issued"])
            back.append(c["observed"] - w["responded"])
    transport = {"sendP50Us": _q(send, 0.5), "sendP99Us": _q(send, 0.99), "sendMaxUs": max(send) if send else None,
                 "returnP50Us": _q(back, 0.5), "returnP99Us": _q(back, 0.99), "returnMaxUs": max(back) if back else None,
                 "dialed": workers.get("connDialed"), "reused": workers.get("connReused"),
                 "transportErrors": sum(1 for c in calls if c["reply"] == "transport") + sum(1 for o in orders if o["status"] == "transport")}
    quality = {
        "ok": not reasons,
        "complete": bool(meta.get("complete")),
        "reasons": reasons,
        "dispatchLag": lag,
        "misses": len(misses),
        "drainMs": max(0, meta["drainUs"]) / 1000,
        "timer": meta["timer"],
        "transport": transport,
    }
    crosscheck = {
        "attemptsGo": workers["attempts"],
        "attemptsJsonl": attempts,
        "orphanMsGo": sum(x["orphanUs"] for x in nodes) / 1000,
        "orphanMsJsonl": orphan_us / 1000,
        "ledgerCommitsGo": workers["ledgerCommits"],
        "ledgerCommitsJsonl": commits,
        "ledgerDuplicates": workers["ledgerDuplicates"],
        "ledgerKeys": workers["ledgerKeys"],
    }
    if meta.get("spans", True):
        if attempts != workers["attempts"] or commits != workers["ledgerCommits"]:
            raise InvalidArm("raw events disagree with service counters")
    if workers["ledgerCommits"] > n:
        raise InvalidArm("ledger committed more orders than offered")
    return Arm(counts, success, sched, quality, groups, crosscheck, path)


def _q(v: list[float], p: float):
    if not v:
        return None
    return float(nearest_rank(v, p))


def pair(base: Arm, cand: Arm) -> dict:
    if len(base.success) != len(cand.success):
        raise InvalidArm("arms have different denominators")
    b, c = base.success, cand.success
    rescued = int(((b == 0) & (c == 1)).sum())
    regressed = int(((b == 1) & (c == 0)).sum())
    assert rescued - regressed == cand.counts["onTime"] - base.counts["onTime"]
    table = {
        "both": int(((b == 1) & (c == 1)).sum()),
        "baselineOnly": regressed,
        "candidateOnly": rescued,
        "neither": int(((b == 0) & (c == 0)).sum()),
    }
    return {"rescued": rescued, "regressed": regressed, "table": table}


# ---------------------------------------------------------------- bootstrap

def _blocks(sched_ms: np.ndarray, width_ms: int):
    """Block index per order and the stratum of each block (blocks never straddle a cohort for width 500/1000/2000)."""
    idx = sched_ms // width_ms
    uniq = np.unique(idx)
    strata = {}
    for b in uniq:
        g = group_of(int(b) * width_ms)
        strata.setdefault(g, []).append(int(b))
    return idx, uniq, strata


def block_sums(sched_ms: np.ndarray, ys: list[np.ndarray], width_ms: int = 1000):
    idx, uniq, strata = _blocks(sched_ms, width_ms)
    pos = {int(b): i for i, b in enumerate(uniq)}
    k = np.array([pos[int(i)] for i in idx])
    n = np.bincount(k, minlength=len(uniq)).astype(float)
    sums = [np.bincount(k, weights=y.astype(float), minlength=len(uniq)) for y in ys]
    groups = {g: np.array([pos[b] for b in bs]) for g, bs in strata.items()}
    wave_mask = {g: np.array([group_of(int(b) * width_ms) == g for b in uniq]) for g in ("wave1", "wave2")}
    return n, sums, groups, wave_mask


def _resample(groups: dict, rng: np.random.Generator, reps: int) -> np.ndarray:
    """Stratified block resampling: returns a (reps, n_blocks) count matrix."""
    total = sum(len(v) for v in groups.values())
    out = np.zeros((reps, total))
    for g, members in groups.items():
        pick = rng.integers(0, len(members), size=(reps, len(members)))
        np.add.at(out, (np.arange(reps)[:, None], members[pick]), 1)
    return out


def gain_ci(base: Arm, cand: Arm, reps: int = 2000, width_ms: int = 1000, seed: int = 0) -> tuple[list[float] | None, dict]:
    """95% percentile interval of the paired on-time rate difference, or None when too few blocks."""
    n, (sb, sc), groups, _ = block_sums(base.sched_ms, [base.success, cand.success], width_ms)
    active = int((n > 0).sum())
    info = {"blocks": active, "widthMs": width_ms}
    if active < 8:
        return None, info
    w = _resample(groups, np.random.default_rng(seed), reps)
    tot = w @ n
    if (tot <= 0).any():
        return None, info
    g = (w @ sc - w @ sb) / tot
    lo, hi = np.percentile(g, [2.5, 97.5])
    return [float(max(-1.0, lo)), float(min(1.0, hi))], info


def z_var(arm: Arm, group: str, reps: int = 300, seed: int = 0) -> float:
    """Paired block bootstrap variance of the stabilised logit of one cohort."""
    m = np.array([group_of(int(t)) == group for t in arm.sched_ms])
    if m.sum() == 0:
        return float("nan")
    n, (s,), groups, _ = block_sums(arm.sched_ms[m], [arm.success[m]], 1000)
    w = _resample(groups, np.random.default_rng(seed), reps)
    nn, kk = w @ n, w @ s
    z = np.log((kk + 0.5) / (nn - kk + 0.5))
    return float(np.var(z))


def worst(groups: dict[str, tuple[int, int]]) -> float:
    k = sum(v[0] for v in groups.values())
    n = sum(v[1] for v in groups.values())
    vals = [k / n] + [groups[g][0] / groups[g][1] for g in ("wave1", "wave2") if groups[g][1]]
    return min(vals)


def confirm_bootstrap(pairs: list[tuple[Arm, Arm]], reps: int = 2000, seed: int = 0, width_ms: int = 1000) -> dict:
    """Resample confirmation pairs, then blocks inside each: W of the candidate and the overall gain."""
    rng = np.random.default_rng(seed)
    prepared = []
    for b, c in pairs:
        n, (sb, sc), groups, wm = block_sums(b.sched_ms, [b.success, c.success], width_ms)
        prepared.append((n, sb, sc, groups, wm))
    R = len(prepared)
    Ws, gains = np.empty(reps), np.empty(reps)
    for r in range(reps):
        pick = rng.integers(0, R, size=R)
        tot = np.zeros(3)  # all, wave1, wave2 offered
        kc = np.zeros(3)
        kb = 0.0
        for p in pick:
            n, sb, sc, groups, wm = prepared[p]
            w = _resample(groups, rng, 1)[0]
            tot[0] += w @ n
            kc[0] += w @ sc
            kb += w @ sb
            for j, g in enumerate(("wave1", "wave2"), start=1):
                tot[j] += (w * wm[g]) @ n
                kc[j] += (w * wm[g]) @ sc
        rates = [kc[0] / tot[0]] + [kc[j] / tot[j] for j in (1, 2) if tot[j] > 0]
        Ws[r] = min(rates)
        gains[r] = (kc[0] - kb) / tot[0]
    return {
        "wLower95": float(np.percentile(Ws, 5)),
        "wMedian": float(np.median(Ws)),
        "gainLower95": float(np.percentile(gains, 5)),
        "gainCI": [float(x) for x in np.percentile(gains, [2.5, 97.5])],
        "reps": reps,
    }


# ---------------------------------------------------------------- diagnostics

def _index(spans: list[dict]):
    work, calls = {}, {}
    for s in spans:
        if s["kind"] == "work":
            work.setdefault((s["id"], s["node"], s["attempt"]), []).append(s)
        else:
            calls.setdefault((s["id"], s["from"], s["to"]), []).append(s)
    for v in calls.values():
        v.sort(key=lambda c: c["attempt"])
    return work, calls


def _clip(lo: float, hi: float, a: float, b: float) -> float:
    """Length of [lo, hi] inside [a, b]."""
    return max(0.0, min(hi, b) - max(lo, a))


def diagnose(path: Path, ids: list[int] | None = None) -> dict[int, dict]:
    """Critical-path decomposition per order, in ms, that adds up to the order's total time.

    totalMs = lagMs + gatewayMs + branchMs + edgeMs, where gatewayMs is queue and local work at gateway and
    checkout, branchMs runs from the first call of the branch that settled last to its settlement, and edgeMs
    is the rest (hops and the response path). branchMs = priorAttemptsMs + retryBackoffMs + finalAttemptMs:
    earlier attempts up to their caller's wait boundary, the waits between attempts, and the last attempt.
    The last attempt splits into queue and local work at the branch service and its database, clipped to the
    caller's boundary, plus transport. Work after a caller's boundary is reported separately as detachedMs
    and is never charged to the order. queueMs, localMs and transportMs aggregate those pieces.
    """
    orders = {o["id"]: o for o in jsonl(path / "orders.jsonl")}
    work, calls = _index(jsonl(path / "spans.jsonl"))
    want = ids if ids is not None else list(orders)
    out = {}
    for i in want:
        o = orders[i]
        total = (o["received"] - o["sched"]) / 1000
        lag = (o["dispatched"] - o["sched"]) / 1000
        rec = {"id": i, "trace": o["trace"], "ok": o["ok"] and o["received"] <= o["deadline"], "totalMs": round(total, 3),
               "lagMs": round(lag, 3)}
        g_queue = g_local = 0.0
        for n in (0, 1):
            w = (work.get((i, n, 0)) or [None])[0]
            if w is None:
                continue
            g_queue += (w["start"] - w["queued"]) / 1000
            if w["status"] in ("ok", "error"):
                g_local += (w["end"] - w["start"]) / 1000
            else:
                rec["stoppedAt"] = f"{('gateway', 'checkout')[n]} {w['status']}"
        branches, detached = {}, 0.0
        for b in (2, 3):
            hist = []
            for c in calls.get((i, 1, b), []):
                settled = c["until"] if c["outcome"] == "timeout" else min(c["observed"], c["until"])
                hist.append({"attempt": c["attempt"], "outcome": c["outcome"], "issued": c["issued"], "settled": settled})
                for node in (b, b + 2):
                    for w in work.get((i, node, c["attempt"]), []):
                        if w["status"] in ("ok", "error"):
                            detached += max(0, w["end"] - max(w["start"], w["until"])) / 1000
            branches[b] = hist
        rec["branches"] = {("inventory", "payment")[b - 2]: [h["outcome"] for h in v] for b, v in branches.items()}
        rec["detachedMs"] = round(detached, 3)
        prior = backoff = final = b_queue = b_local = 0.0
        settled = {b: v[-1]["settled"] for b, v in branches.items() if v}
        if settled:
            crit = max(settled, key=settled.get)
            hist = branches[crit]
            rec["critical"] = ("inventory", "payment")[crit - 2]
            for k, h in enumerate(hist):
                if k:
                    backoff += max(0, h["issued"] - hist[k - 1]["settled"]) / 1000
                if k < len(hist) - 1:
                    prior += max(0, h["settled"] - h["issued"]) / 1000
            last = hist[-1]
            final = max(0, last["settled"] - last["issued"]) / 1000
            for node in (crit, crit + 2):
                for w in work.get((i, node, last["attempt"]), []):
                    end = w["end"] if w["status"] in ("ok", "error") else w["start"]
                    b_queue += _clip(w["queued"], w["start"], last["issued"], last["settled"]) / 1000
                    b_local += _clip(w["start"], end, last["issued"], last["settled"]) / 1000
        branch = prior + backoff + final
        transport_final = final - b_queue - b_local
        edge = total - lag - g_queue - g_local - branch
        rec.update({
            "gatewayMs": round(g_queue + g_local, 3), "branchMs": round(branch, 3), "edgeMs": round(edge, 3),
            "priorAttemptsMs": round(prior, 3), "retryBackoffMs": round(backoff, 3), "finalAttemptMs": round(final, 3),
            "queueMs": round(g_queue + b_queue, 3), "localMs": round(g_local + b_local, 3),
            "transportMs": round(transport_final + edge, 3),
        })
        parts = lag + g_queue + g_local + b_queue + b_local + prior + backoff + transport_final + edge
        rec["conserved"] = abs(parts - total) < 0.01
        out[i] = rec
    return out


def queue_wait_by_node(path: Path) -> list[float]:
    """Mean FIFO wait per node in ms over executed work (used by the queue-wait baseline)."""
    tot = [0.0] * 6
    cnt = [0] * 6
    for s in jsonl(path / "spans.jsonl"):
        if s["kind"] == "work" and s["status"] in ("ok", "error", "skipped"):
            tot[s["node"]] += (s["start"] - s["queued"]) / 1000
            cnt[s["node"]] += 1
    return [t / c if c else 0.0 for t, c in zip(tot, cnt)]


def exclusive_time_by_node(path: Path) -> list[float]:
    """CRISP-style exclusive time on the critical path, summed per node (ms)."""
    spans = jsonl(path / "spans.jsonl")
    work, calls = _index(spans)
    tot = [0.0] * 6
    orders = {o["id"]: o for o in jsonl(path / "orders.jsonl")}
    for i in orders:
        for n in (0, 1):
            for w in work.get((i, n, 0), []):
                tot[n] += (w["end"] - w["queued"]) / 1000
        last = None
        for b in (2, 3):
            atts = calls.get((i, 1, b), [])
            if atts:
                c = atts[-1]
                end = c["observed"] if c["outcome"] != "timeout" else c["until"]
                if last is None or end > last[0]:
                    last = (end, b, c["attempt"], c["until"])
        if last:
            _, b, a, until = last
            for node in (b, b + 2):
                for w in work.get((i, node, a), []):
                    tot[node] += max(0, min(w["end"], until) - w["queued"]) / 1000
    return tot
