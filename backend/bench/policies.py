"""Planning policies under one evaluation protocol.

Every policy sees the same request (its mask set to the simulator's top plan,
as the lab sends it), the same projections and the same measurement
opportunities: tests on rounds 1..T-C, confirmations of one locked plan on
rounds T-C+1..T. Labels (round 11) are measured after all policies have locked
and are never shown to a planner.
"""

from __future__ import annotations

import copy
import json
import random
import subprocess
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import torch

from cache import ArmStore, ProjStore, order_of
from manifest import DATA, ROOT, Workload
from reflow import aggregate, design, posterior
from reflow.config import NODE, cost
from reflow.jobs import Experiment, Measured, Settings, add_residuals, confirm_rounds

LABEL_ROUND = 11


@dataclass
class Ctx:
    w: Workload
    request: dict
    store: ArmStore
    projs: ProjStore
    log: list = field(default_factory=list)

    @property
    def T(self) -> int:
        return self.request["trials"]

    @property
    def C(self) -> int:
        return confirm_rounds(self.T)

    @property
    def budget(self) -> int:
        return self.request["settings"]["budget"]

    @property
    def tau(self) -> float:
        return self.request["settings"]["target"] / 100

    def proj(self, t: int):
        return self.projs.get(self.w, t)

    def feasible(self) -> list[int]:
        return [m for m in range(64) if cost(m) <= self.budget]

    def query(self, t: int, mask: int) -> Measured:
        fresh = not (self.store.has(self.w, t, "b", 0) and self.store.has(self.w, t, "c", mask))
        self.log.append({"round": t, "mask": mask, "fresh": fresh})
        return self.store.pair(self.w, t, mask, order_of(self.w, t), self.proj(t))


def W(arm: aggregate.Arm) -> float:
    return aggregate.worst(arm.groups)


def trial_row(t: int, mask: int, phase: str, m: Measured, predicted=None) -> dict:
    pr = aggregate.pair(m.base, m.cand)
    return {"round": t, "mask": mask, "phase": phase, "baseline": m.base.counts, "candidate": m.cand.counts,
            "rescued": pr["rescued"], "regressed": pr["regressed"],
            "groupsBase": m.base.groups, "groupsCand": m.cand.groups, "ok": m.base.quality["ok"] and m.cand.quality["ok"],
            "W": W(m.cand), "Wbase": W(m.base), "predictedGain": predicted}


def finish(ctx: Ctx, name: str, tests: list[dict], locked: int, extra: dict | None = None) -> dict:
    """Confirm the locked plan on the last C rounds and apply the product's verdict rule."""
    confirms, rows = [], []
    for t in range(ctx.T - ctx.C + 1, ctx.T + 1):
        m = ctx.query(t, locked)
        ok = m.base.quality["ok"] and m.cand.quality["ok"]
        confirms.append({"base": m.base, "cand": m.cand, "ok": ok})
        rows.append(trial_row(t, locked, "confirm", m))
    v, detail, stats = design.verdict(locked, confirms, ctx.tau, ctx.request["settings"]["target"])
    return {"policy": name, "workload": ctx.w.id, "locked": locked, "cost": cost(locked), "tests": tests, "confirms": rows,
            "verdict": v, "detail": detail, "stats": stats, "queries": ctx.log} | (extra or {})


# ---------------------------------------------------------------- simulation-only

def rank(results: list[dict], budget: int, target: int) -> list[int]:
    """Same ordering as src/engine.ts rank(), applied to the simulator's own outputs."""
    meets = lambda r: _worst_sim(r) * 100 + 1e-9 >= target
    feas = [r for r in results if r["cost"] <= budget]

    def key(r):
        good = meets(r)
        return (0 if good else 1, r["cost"] if good else 0, -_worst_sim(r), -r["onTime"], r["cost"], r["orphanMs"], r["attempts"], r["mask"])

    return [r["mask"] for r in sorted(feas, key=key)]


def ranking(ctx: Ctx) -> list[int]:
    return rank(ctx.proj(1).results, ctx.budget, ctx.request["settings"]["target"])


def sim_rank(ctx: Ctx) -> int:
    return ranking(ctx)[0]


def best_single(ctx: Ctx) -> int:
    return next(m for m in ranking(ctx) if bin(m).count("1") <= 1)


def greedy(ctx: Ctx) -> int:
    p = ctx.proj(1)
    order = ranking(ctx)
    res = p.results
    tau = ctx.request["settings"]["target"]
    meets = lambda m: _worst_sim(res[m]) * 100 + 1e-9 >= tau
    g = 0
    while not meets(g):
        nxt = next((m for m in order if m != g and (m & g) == g and bin(m).count("1") == bin(g).count("1") + 1), None)
        if nxt is None or order.index(nxt) > order.index(g):
            break
        g = nxt
    return g


def _worst_sim(r: dict) -> float:
    rates = [r["onTime"] / r["offered"]] + [w["onTime"] / w["offered"] for w in r["waves"] if w["offered"]]
    return min(rates)


def stress_table(ctx: Ctx) -> dict[int, dict]:
    f = DATA / "stress" / f"{ctx.w.id}-b{ctx.budget}-t{ctx.request['settings']['target']}.json"
    if f.exists():
        return {int(k): v for k, v in json.loads(f.read_text()).items()}
    body = {"input": ctx.request["input"], "settings": ctx.request["settings"]}
    out = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", "backend/bench/stress.mjs"], cwd=ROOT,
                         input=json.dumps(body).encode(), capture_output=True, timeout=1800)
    if out.returncode:
        raise RuntimeError(out.stderr.decode()[-500:])
    s = json.loads(out.stdout)["stress"]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(s))
    return {int(k): v for k, v in s.items()}


def stress_greedy(ctx: Ctx) -> int:
    s = stress_table(ctx)

    def key(r):  # src/robust.ts prefer()
        return (-r["passed"], r["cost"] if r["passed"] >= 7 else 0, -r["tail"], -r["mean"], r["cost"], r["mask"])

    order = sorted(s.values(), key=key)
    g = s[0]
    while g["passed"] < 8:
        nxt = next((r for r in order if r["mask"] != g["mask"] and (r["mask"] & g["mask"]) == g["mask"]
                    and bin(r["mask"]).count("1") == bin(g["mask"]).count("1") + 1), None)
        if nxt is None or key(nxt) >= key(g):
            break
        g = nxt
    return g["mask"]


SIM_ONLY = {
    "unchanged": lambda c: 0,
    "retry1": lambda c: 4 if cost(4) <= c.budget else 0,
    "sim_rank": sim_rank,
    "best_single": best_single,
    "greedy": greedy,
    "stress_greedy": stress_greedy,
}


def run_sim_only(ctx: Ctx, name: str) -> dict:
    return finish(ctx, name, [], SIM_ONLY[name](ctx))


# ---------------------------------------------------------------- trace baselines

NODE_ACTION = {3: 8, 4: 16, 5: 32, 2: 16}


def best_measured(tests: list[dict]) -> int:
    ok = [t for t in tests if t["ok"]] or tests
    return min(ok, key=lambda t: (-t["W"], cost(t["mask"]), t["mask"]))["mask"]


def run_incremental(ctx: Ctx, name: str, score) -> dict:
    """Queue-wait or CRISP-style: add the resource action of the worst node, measured on the latest arm."""
    explore = ctx.T - ctx.C
    tests = []
    m1 = ctx.query(1, ctx.request["mask"])
    tests.append(trial_row(1, ctx.request["mask"], "test", m1))
    current, arm = 0, m1.base
    for t in range(2, explore + 1):
        sc = score(arm.path)
        ranked = sorted(range(6), key=lambda n: -sc[n])
        nxt = current
        for n in ranked:
            a = NODE_ACTION.get(n)
            if a and not current & a and cost(current | a) <= ctx.budget:
                nxt = current | a
                break
        m = ctx.query(t, nxt)
        tests.append(trial_row(t, nxt, "test", m))
        current, arm = nxt, m.cand
    return finish(ctx, name, tests, best_measured(tests))


def run_uniform(ctx: Ctx) -> dict:
    rng = random.Random(f"uniform:{ctx.w.id}:{ctx.budget}:{ctx.T}")
    tests = [trial_row(1, ctx.request["mask"], "test", ctx.query(1, ctx.request["mask"]))]
    for t in range(2, ctx.T - ctx.C + 1):
        left = [m for m in ctx.feasible() if m not in {x["mask"] for x in tests}] or ctx.feasible()
        m = rng.choice(left)
        tests.append(trial_row(t, m, "test", ctx.query(t, m)))
    return finish(ctx, "uniform", tests, best_measured(tests))


# ---------------------------------------------------------------- model baselines

def _phi(masks: list[int]) -> np.ndarray:
    S = np.array([[m >> i & 1 for i in range(6)] for m in masks], float)
    P = np.stack([S[:, i] * S[:, j] for i in range(6) for j in range(i + 1, 6)], 1)
    return np.hstack([np.ones((len(masks), 1)), S, P])


def run_br_ts(ctx: Ctx, alpha: float = 0.5) -> dict:
    """Bayesian ridge on second-order action features per cohort, Thompson sampling; no simulator offset."""
    p1 = ctx.proj(1)
    feas = ctx.feasible()
    tab = posterior.build_table(feas, p1, offset=False)
    groups = tab.groups
    X_all = _phi(feas)
    rows = {g: [] for g in groups}
    tests = []
    rng = np.random.default_rng(zlib.crc32(ctx.w.id.encode()))

    def fit():
        post = {}
        for g in groups:
            if rows[g]:
                X = np.array([r[0] for r in rows[g]])
                y = np.array([r[1] for r in rows[g]])
                v = np.array([r[2] for r in rows[g]])
                A = alpha * np.eye(X.shape[1]) + X.T @ (X / v[:, None])
                cov = np.linalg.inv(A)
                mean = cov @ (X.T @ (y / v))
            else:
                cov = np.eye(X_all.shape[1]) / alpha
                mean = np.zeros(X_all.shape[1])
            post[g] = (mean, cov)
        return post

    def utilities(post, n):
        Z = []
        for g in groups:
            mean, cov = post[g]
            wdraw = rng.multivariate_normal(mean, cov, size=n) if n else mean[None]
            Z.append(X_all @ wdraw.T)  # (M, n)
        Z = np.stack(Z, -1).transpose(1, 0, 2)  # (n, M, G)
        U, _, _ = design.utility(torch.tensor(Z.reshape(Z.shape[0], -1)), tab, torch.zeros_like(tab.z0), design.Goal(ctx.tau))
        return U.numpy()

    def add(m: int, mm: Measured):
        for mask, arm in ((0, mm.base), (m, mm.cand)):
            for g in groups:
                k, n = arm.groups[g]
                rows[g].append((_phi([mask])[0], posterior.logit(k, n), 1 / (k + 0.5) + 1 / (n - k + 0.5)))

    mm = ctx.query(1, ctx.request["mask"])
    tests.append(trial_row(1, ctx.request["mask"], "test", mm))
    add(ctx.request["mask"], mm)
    for t in range(2, ctx.T - ctx.C + 1):
        U = utilities(fit(), 1)[0]
        m = feas[int(np.argmax(U))]
        mm = ctx.query(t, m)
        tests.append(trial_row(t, m, "test", mm))
        add(m, mm)
    U = utilities(fit(), 256).mean(0)
    order = sorted(range(len(feas)), key=lambda i: (-U[i], cost(feas[i]), feas[i]))
    return finish(ctx, "br_ts", tests, feas[order[0]])


def run_gp_ei(ctx: Ctx, hyper: posterior.Hyper) -> dict:
    """Same kernel GP without the simulator offset or simulator features, expected improvement on utility."""
    feas = ctx.feasible()
    opt = posterior.Options(offset=False, features=False)
    tab = posterior.build_table(feas, ctx.proj(1), offset=False)
    goal = design.Goal(ctx.tau)
    obs = posterior.Obs()
    tests = []
    m0 = ctx.request["mask"]
    mm = ctx.query(1, m0)
    tests.append(trial_row(1, m0, "test", mm))
    add_residuals(obs, tab, ctx.proj(1), 1, [(0, mm.base), (m0, mm.cand)], offset=False)
    for t in range(2, ctx.T - ctx.C + 1):
        post = posterior.condition(tab, obs, hyper, opt)
        X = post.draws(256)
        U, _, _ = design.utility(X, tab, tab.z0, goal)
        mean = U.mean(0)
        tested = [feas.index(x["mask"]) for x in tests] + [feas.index(0)]
        inc = float(mean[tested].max())
        ei = torch.relu(U - inc).mean(0)
        m = feas[min(range(len(feas)), key=lambda i: (-float(ei[i]), cost(feas[i]), feas[i]))]
        mm = ctx.query(t, m)
        tests.append(trial_row(t, m, "test", mm))
        add_residuals(obs, tab, ctx.proj(t), t, [(0, mm.base), (m, mm.cand)], offset=False)
    post = posterior.condition(tab, obs, hyper, opt)
    return finish(ctx, "gp_ei", tests, design.lock(design.summarize(post, goal))["mask"])


def run_surrogate(ctx: Ctx, model) -> dict:
    """Best validation surrogate (point predictions of residuals + simulator offset), exploit."""
    feas = ctx.feasible()
    p1 = ctx.proj(1)
    tab = posterior.build_table(feas, p1)
    goal = design.Goal(ctx.tau)
    tests, rows = [], []
    m0 = ctx.request["mask"]

    def add(t, m, mm):
        obs = posterior.Obs()
        add_residuals(obs, tab, ctx.proj(t), t, [(0, mm.base), (m, mm.cand)])
        rows.extend(zip(obs.cells, obs.y))

    def predict():
        y = model.predict(tab, rows)
        U, _, _ = design.utility(torch.tensor(y)[None], tab, tab.z0, goal)
        return U[0].numpy()

    mm = ctx.query(1, m0)
    tests.append(trial_row(1, m0, "test", mm))
    add(1, m0, mm)
    for t in range(2, ctx.T - ctx.C + 1):
        U = predict()
        tested = {x["mask"] for x in tests}
        cand = [i for i, m in enumerate(feas) if m not in tested] or list(range(len(feas)))
        i = min(cand, key=lambda i: (-U[i], cost(feas[i]), feas[i]))
        mm = ctx.query(t, feas[i])
        tests.append(trial_row(t, feas[i], "test", mm))
        add(t, feas[i], mm)
    U = predict()
    i = min(range(len(feas)), key=lambda i: (-U[i], cost(feas[i]), feas[i]))
    return finish(ctx, "surrogate", tests, feas[i], {"surrogate": model.name})


# ---------------------------------------------------------------- Reflow and ablations

ABLATIONS = {
    "reflow": {},
    # Historical name: residuals against the first round's projection. Both arms still share every exogenous draw,
    # so this is not an unpaired-seed ablation (see AUDIT.md section 2).
    "abl_unpaired": {"same_round_offset": False},
    "abl_nopairwise": {"options": {"pairwise": False}},
    "abl_noprojection": {"options": {"offset": False, "features": False}},
    "abl_nofeatures": {"options": {"features": False}},
    "abl_nogroups": {"groups": False},
    "abl_exploit": {"kg": False},
    "abl_untrained": {"untrained": True},
    "abl_noshared": {"options": {"shared_noise": False}},
}


def run_reflow(ctx: Ctx, name: str, hyper: posterior.Hyper) -> dict:
    cfg = copy.deepcopy(ABLATIONS[name])
    opts = posterior.Options(**cfg.pop("options", {}))
    h = posterior.Hyper() if cfg.pop("untrained", False) else hyper
    settings = Settings(hyper=h, options=opts, risk=False, **cfg)  # this harness reproduces the v1 planner (PROTOCOL.md)
    job = {"version": "reflow.v1", "id": f"bench-{name}-{ctx.w.id}", "request": ctx.request, "status": "queued", "message": "",
           "trials": [], "decision": None}
    root = DATA / "runs" / f"T{ctx.T}-b{ctx.budget}-t{ctx.request['settings']['target']}" / name / ctx.w.id
    measure_log = []

    def measure(t, mask, order, proj):
        fresh = not (ctx.store.has(ctx.w, t, "b", 0) and ctx.store.has(ctx.w, t, "c", mask))
        ctx.log.append({"round": t, "mask": mask, "fresh": fresh})
        return ctx.store.pair(ctx.w, t, mask, order, proj)

    exp = Experiment(job, root, measure=measure, settings=settings, projector=ctx.proj, light=True)
    exp.run()
    tests, confirms = [], []
    for r in exp.rounds:
        if not r.get("measured"):
            continue
        m, ok = r["measured"]
        row = trial_row(r["round"], r["mask"], r["phase"], m)
        (tests if r["phase"] == "test" else confirms).append(row)
    preds = {t["index"]: t["predictedGain"] for t in job["trials"]}
    for i, row in enumerate(tests + confirms, start=1):
        row["predictedGain"] = preds.get(i)
    locked = job["decision"]["mask"]
    lock_round = min(r["round"] for r in exp.rounds if r["phase"] == "confirm")
    dec = json.loads((root / "rounds" / str(lock_round) / "decision.json").read_text())
    p_pass = next(x["pPass"] for x in dec["posterior"]["rows"] if x["mask"] == locked)
    d = job["decision"]
    stats = json.loads((root / "decision.json").read_text())["stats"]
    return {"policy": name, "workload": ctx.w.id, "locked": locked, "cost": cost(locked), "tests": tests, "confirms": confirms,
            "verdict": d["verdict"], "detail": d["detail"], "stats": stats, "queries": ctx.log, "pPass": p_pass,
            "trials": job["trials"]}


BASELINES = ["unchanged", "retry1", "sim_rank", "best_single", "greedy", "stress_greedy", "queue_wait", "crisp", "uniform", "br_ts",
             "gp_ei", "surrogate"]


def run(name: str, ctx: Ctx, hyper: posterior.Hyper, surrogate=None) -> dict:
    if name in SIM_ONLY:
        return run_sim_only(ctx, name)
    if name == "queue_wait":
        return run_incremental(ctx, name, aggregate.queue_wait_by_node)
    if name == "crisp":
        return run_incremental(ctx, name, aggregate.exclusive_time_by_node)
    if name == "uniform":
        return run_uniform(ctx)
    if name == "br_ts":
        return run_br_ts(ctx)
    if name == "gp_ei":
        return run_gp_ei(ctx, hyper)
    if name == "surrogate":
        return run_surrogate(ctx, surrogate)
    if name in ABLATIONS:
        return run_reflow(ctx, name, hyper)
    raise KeyError(name)
