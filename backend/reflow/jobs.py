"""Asynchronous jobs: the adaptive experiment loop, persistence, cancellation, recovery.

One measured job runs at a time on a worker thread, so the API event loop
never waits on Go, Node or torch.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import psutil
import torch

from . import aggregate, design, ensemble, evidence, posterior, runner, strategy
from .config import ARTIFACTS, MAX_ORDERS, TORCH_THREADS, VERSION, cost, plan_name
from .projection import Projection, project
from .wire import validate_job

ID_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789"


def new_id() -> str:
    return datetime.now().strftime("run-%Y%m%d-%H%M%S-") + "".join(secrets.choice(ID_CHARS) for _ in range(4))


def confirm_rounds(trials: int) -> int:
    return 1 if trials <= 4 else 2 if trials <= 8 else 3


@dataclass
class Measured:
    base: aggregate.Arm
    cand: aggregate.Arm
    order: str
    wall: float
    cpu: float
    rss: int


# A measurement provider runs (or reveals) one paired trial: (round, mask, order, projection) -> Measured
Measure = Callable[[int, int, str, Projection], Measured]


def add_residuals(obs: posterior.Obs, tab: posterior.Table, ref: Projection, t: int, mask_arms: list[tuple[int, aggregate.Arm]],
                  offset: bool = True) -> None:
    """One observation per arm and non-empty cohort: z_real - z_sim of the reference round's simulation."""
    for m, arm in mask_arms:
        sim = ref.group_counts(m)
        for g in tab.groups:
            k, n = arm.groups[g]
            zr = posterior.logit(k, n)
            zs = posterior.logit(*sim[g]) if offset else 0.0
            var = max(1 / (k + 0.5) + 1 / (n - k + 0.5), aggregate.z_var(arm, g, seed=t))
            obs.add(tab.cell(m, g), zr - zs, var, t)


def default_device() -> str:
    """CUDA KG was ~7x faster at p95 than CPU (0.09 s vs 0.64 s for 64 plans) with <400 MiB reserved."""
    try:
        if torch.cuda.is_available():
            free, _ = torch.cuda.mem_get_info()
            if free > 2.5 * 2**30:
                return "cuda"
    except RuntimeError:
        pass
    return "cpu"


@dataclass
class Settings:
    """Planner switches. Defaults are the product; benchmarks flip them for ablations."""

    hyper: posterior.Hyper | None = None
    options: posterior.Options = field(default_factory=posterior.Options)
    groups: bool = True
    kg: bool = True  # False: exploit the posterior mean utility instead
    same_round_offset: bool = True  # False: residuals against the first-round template instead of the same round's projection
    device: str = field(default_factory=default_device)
    # v2 cross-seed risk (reflow/ensemble.py). risk=False reproduces the v1 planner exactly.
    risk: bool = True
    sigma_e: float = ensemble.SIGMA_E
    ens_k: int = len(ensemble.PLAN_ROUNDS)
    stop_p: float | None = ensemble.STOP_P  # stop exploring once the measured leader reaches this pass probability
    verify_leader: bool = True  # the last exploration round measures the would-be locked plan if it was never measured
    ensemble_source: Callable | None = None  # benchmarks pass cached planning projections
    strategy: str = "v2"  # reflow/strategy.py: v2 (product default), fast, guided (offline evaluation)


class Experiment:
    """Runs one request end to end and keeps the wire job current through `emit`."""

    def __init__(self, job: dict, root: Path, measure: Measure | None = None, emit: Callable[[dict], None] | None = None,
                 cancel: threading.Event | None = None, settings: Settings | None = None, profile: str = "", tail_seed: int = 0,
                 projector: Callable[[int], Projection] | None = None, light: bool = False, first: Projection | None = None):
        self.job = job
        self.req = job["request"]
        self.root = root
        self.cancel = cancel or threading.Event()
        self.emit = emit or (lambda j: None)
        self.s = settings or Settings()
        self.hyper = self.s.hyper or posterior.load_hyper()
        self.profile, self.tail_seed = profile, tail_seed
        self.measure = measure or self._measure_real
        self.rounds: list[dict] = []
        self.started = time.monotonic()
        self.projections: dict[int, Projection] = {}
        self.first = first  # round-1 projection the API already computed to check the order count
        self.phase = "test"
        self.projector = projector
        self.light = light  # benchmark replays: projections and reports live elsewhere

    # ------------------------------------------------------------- helpers
    def update(self, **kw) -> None:
        if self.cancel.is_set():
            raise runner.Cancelled()
        self.job.update(kw)
        self.emit(self.job)

    def say(self, text: str) -> None:
        self.update(message=text)

    def projection(self, t: int) -> Projection:
        if t not in self.projections:
            sched = self.projections[1].schedule if t > 1 else None
            if t == 1 and self.first is not None:
                p = self.first
            else:
                p = self.projector(t) if self.projector else project(self.req, t, sched, cancel=self.cancel)
            self.projections[t] = p
            if self.light:
                return p
            evidence.write_json(self.root / "projection" / f"round-{t}.json",
                                {"round": t, "seed": p.seed, "seconds": p.seconds, "schedule": p.schedule, "results": p.results,
                                 "ranking": p.ranking, "draws": p.draws}, indent=None)
        return self.projections[t]

    def _measure_real(self, t: int, mask: int, order: str, proj: Projection) -> Measured:
        arms = ["baseline", "candidate"] if order == "AB" else ["candidate", "baseline"]
        wall = cpu = 0.0
        rss = 0
        n_done = len(self.job["trials"])
        for k, arm in enumerate(arms):
            m = 0 if arm == "baseline" else mask
            label = f"{'Incident' if arm == 'baseline' else 'Plan'} arm ({plan_name(m)})"
            t0 = time.monotonic()

            def tick(elapsed, label=label, k=k):
                self.job["message"] = (f"Round {t} of {self.req['trials']} · {self.phase} · measuring {label}, arm {k + 1} of 2 · "
                                       f"{elapsed:.0f} s elapsed · {n_done} trial{'s' if n_done != 1 else ''} complete")
                if self.cancel.is_set():
                    return
                self.emit(self.job)

            spec = proj.arm_spec(f"{self.job['id']}-r{t}", arm, m, self.req["input"])
            if m == 64:
                spec["tuning"] = self.req["tuning"]
            run = runner.run_arm(spec,
                                 self.root / "arms" / f"r{t}-{arm}", self.cancel, self.profile, self.tail_seed, on_tick=tick)
            if m == 64:
                meta = json.loads((self.root / "arms" / f"r{t}-{arm}" / "meta.json").read_text(encoding="utf-8"))
                if meta.get("tuning") != spec["tuning"]:
                    raise aggregate.InvalidArm("The service binary did not confirm the tuning. Rebuild the local testbed.")
            wall += time.monotonic() - t0
            cpu += run.cpu_seconds
            rss = max(rss, run.rss_peak)
        d = self.req["input"]["deadline"]
        base = aggregate.load_arm(self.root / "arms" / f"r{t}-baseline", proj.schedule, d)
        cand = aggregate.load_arm(self.root / "arms" / f"r{t}-candidate", proj.schedule, d)
        return Measured(base, cand, order, wall, cpu, rss)

    def residual_obs(self, obs: posterior.Obs, tab: posterior.Table, t: int, mask_arms: list[tuple[int, aggregate.Arm]]) -> None:
        ref = self.projections[t] if self.s.same_round_offset else self.projections[1]
        add_residuals(obs, tab, ref, t, mask_arms, self.s.options.offset)

    def z_round(self, tab: posterior.Table, t: int) -> torch.Tensor:
        if not self.s.options.offset:
            return torch.zeros_like(tab.z0)
        p = self.projections[t]
        return torch.tensor([[posterior.logit(*p.group_counts(m)[g]) for g in tab.groups] for m in tab.masks], dtype=posterior.DT)

    # ------------------------------------------------------------- main loop
    def _paired_tuning(self, proj: Projection, tau: float) -> dict:
        # No posterior, interactions or ranking over masks for a user-specified policy.
        self.strategy_used = "paired"
        self.phase = "confirm"
        order = "AB" if proj.seed % 2 else "BA"
        self.say("Confirming the exact tuned settings against the incident")
        m = self.measure(1, 64, order, proj)
        if self.cancel.is_set():
            raise runner.Cancelled()
        before, after = proj.results[0], proj.results[64]
        analysis = evidence.round_analysis(m.base, m.cand, 64, before, after)
        trial = {"index": 1, "mask": 64, "phase": "confirm", "baseline": m.base.counts,
                 "candidate": m.cand.counts, "rescued": analysis["rescued"], "regressed": analysis["regressed"],
                 "gainCI": analysis["gainCI"], "predictedGain": (after["onTime"] - before["onTime"]) / before["offered"],
                 "reason": "The selected settings were fixed before this pair. Both arms used the same arrivals and draws."}
        self.rounds.append({"round": 1, "phase": "confirm", "mask": 64, "table": analysis["table"], "quality": analysis["quality"],
                            "regressed": [o for o in analysis["orders"] if o["change"] == "regressed"], "regressedIds": analysis["regressedIds"]})
        quality = m.base.quality["ok"] and m.cand.quality["ok"]
        verdict, detail, stats = design.verdict(64, [{"base": m.base, "cand": m.cand, "ok": quality}],
                                                tau, self.req["settings"]["target"], planned=1)
        decision = {"mask": 64, "verdict": verdict, "detail": detail}
        evidence.write_json(self.root / "rounds" / "1" / "analysis.json", analysis | {"order": order})
        evidence.write_json(self.root / "decision.json", decision | {"stats": stats})
        evidence.write_json(self.root / "lock.json", {"branch": "paired", "tuning": self.req["tuning"]})
        self.update(status="completed", trials=[trial], decision=decision, message=f"Tuned pair complete · {verdict}")
        self.finish_manifest(64)
        return self.job

    def run(self) -> dict:
        torch.set_num_threads(TORCH_THREADS)
        req = self.req
        T = req["trials"]
        tau = req["settings"]["target"] / 100
        goal = design.Goal(tau, self.s.groups)
        if not self.light:
            evidence.write_json(self.root / "request.json", req)
            evidence.write_json(self.root / "environment.json", evidence.environment())
        self.update(status="running", message="Projecting the workload with the simulator")
        p1 = self.projection(1)
        if len(p1.schedule) > MAX_ORDERS:
            raise ValueError(f"The workload has {len(p1.schedule)} orders; the local testbed accepts at most {MAX_ORDERS} per arm.")
        if "tuning" in req:
            return self._paired_tuning(p1, tau)
        cands = [m for m in range(64) if cost(m) <= req["settings"]["budget"]]
        tab = posterior.build_table(cands, p1, self.s.options.offset)
        obs = posterior.Obs()
        paired = req["policy"] == "paired"
        strat = "paired" if paired else "fast" if req["policy"] == "fast" else self.s.strategy
        self.strategy_used = strat
        if strat not in ("paired",) + strategy.STRATEGIES:
            raise ValueError(f"unknown strategy {strat}")
        if strat in ("fast", "guided") and not self.s.risk:
            raise ValueError(f"the {strat} strategy needs the planning ensemble")
        C = 1 if paired else min(2, T) if strat == "fast" else confirm_rounds(T)
        explore = 0 if strat in ("paired", "fast") else T - C
        stop_p = self.s.stop_p if self.s.stop_p is not None else ensemble.STOP_P
        first_order = "AB" if req["input"]["seed"] % 2 else "BA"
        locked = None
        lock_ctx: dict | None = None
        note = ""
        t = 0
        confirms_done = 0
        ens = None
        if self.s.risk and not paired:
            self.say(f"Projecting {len(cands)} plans on {self.s.ens_k} planning seeds to estimate cross-seed risk")
            ens = (self.s.ensemble_source(tab) if self.s.ensemble_source else
                   ensemble.build(req, tab, p1.schedule, self.s.ens_k, cancel=self.cancel))
            if not self.light:
                evidence.write_json(self.root / "ensemble.json", {"rounds": ens.rounds, "seconds": ens.seconds, "sigmaE": self.s.sigma_e,
                                                                 "masks": tab.masks, "groups": tab.groups, "z": ens.Z.tolist()}, indent=None)

        def summarize(post):
            return ensemble.summarize(post, ens, goal, self.s.sigma_e) if ens is not None else design.summarize(post, goal)

        def evidence_of(mask: int) -> list[dict]:
            return strategy.exploration_evidence(self.rounds, mask)

        def tested(mask: int) -> bool:
            return bool(strategy.valid_rates(evidence_of(mask)))

        post = summary = None
        start_rows: list[dict] | None = None
        leader_before_last_test: int | None = None

        while confirms_done < C and t < T:
            t += 1
            record_extra: dict = {}
            if locked is None:
                # The posterior is refitted only until the lock; confirmations never update it.
                exploring = t <= explore
                if exploring and t > 1 and len(cands) == 1:
                    note = "Only no change fits the budget, so the search ran one A/A calibration before confirming. "
                    exploring = False
                post = posterior.condition(tab, obs, self.hyper, self.s.options)
                summary = summarize(post)
                if start_rows is None:
                    start_rows = summary["rows"]
                rows = {r["mask"]: r for r in summary["rows"]}
                lock_mask, branch = None, None
                self.phase = "test" if exploring else "confirm"
                self.say(f"Round {t} of {T} · {self.phase} · updating the model")
                if strat == "guided":
                    step = strategy.guided_step(summary["rows"], evidence_of, tau, stop_p, explore - t + 1 if exploring else 0)
                    record_extra["guided"] = {k: step[k] for k in ("action", "why", "leader", "safe", "eligible")}
                    if step["action"] == "kg":
                        kg = ensemble.knowledge_gradient(post, ens, goal, step["eligible"], self.s.sigma_e, device=self.s.device,
                                                         shared=self.s.options.shared_noise, terminal=step["eligible"])
                        record_extra["kg"] = {str(k): v for k, v in kg["kg"].items()}
                        if max(kg["kg"].values()) < ensemble.KG_MIN:
                            step = step | {"action": "lock", "why": "kg_idle"}
                        else:
                            step = step | {"action": "measure", "mask": design.choose(kg, summary), "why": "kg", "kgValue": kg}
                    if step["action"] == "measure":
                        mask = step["mask"]
                        leader_before_last_test = step["leader"]
                        r = rows[mask]
                        if step["why"] == "leader_untested":
                            reason = (f"{plan_name(mask)} (cost {cost(mask)}) has the highest estimated utility ({r['utility']:.3f}) among "
                                      f"{len(step['eligible'])} plans without a failed valid test and has no valid test yet, so it is "
                                      f"measured first; estimated single-round pass rate {100 * r['pPass']:.0f}%.")
                        else:
                            kgv = step["kgValue"]["kg"][mask]
                            reason = (f"The leading plan, {plan_name(step['leader'])}, has been measured but has not yet met the stopping "
                                      f"rule, so the next test goes to the plan with the highest expected value of information "
                                      f"(knowledge gradient {kgv:.4f}) among {len(step['eligible'])} plans without a failed valid test: "
                                      f"{plan_name(mask)} (cost {cost(mask)}), estimated single-round pass rate {100 * r['pPass']:.0f}%.")
                    else:
                        exploring = False
                        lock_mask = step["mask"]
                        branch = {"early_stop": "early_stop", "no_plan_passed": "no_plan_passed"}.get(step["why"])
                elif strat == "fast":
                    lock_mask, branch = design.lock(summary)["mask"], "ensemble_rank"
                elif strat == "paired":
                    lock_mask, branch = req["mask"], "paired"
                else:
                    # v2: measured evidence first. A plan that passed every valid test and keeps a cross-seed pass
                    # probability of at least STOP_P is locked now, rather than traded for an untested plan.
                    if exploring and t > 1 and ens is not None and self.s.stop_p is not None:
                        safe = strategy.safe_rows(summary["rows"], evidence_of, tau, self.s.stop_p)
                        if safe:
                            exploring = False
                            lock_mask, branch = safe[0]["mask"], "early_stop"
                            note = f"Exploration stopped after {t - 1} round{'s' if t > 2 else ''}; the remaining budget is not spent. "
                    if exploring:
                        leader_before_last_test = design.lock(summary)["mask"]
                        mask, reason = self._v2_explore(t, explore, post, summary, rows, goal, cands, ens, tested, record_extra, p1)
                    elif lock_mask is None:
                        lock_mask = design.lock(summary)["mask"]
                if not exploring:
                    if branch is None:
                        branch = strategy.lock_branch(explore > 0, leader_before_last_test, lock_mask, tested(lock_mask))
                    locked = lock_mask
                    safe_now = strategy.safe_rows(summary["rows"], evidence_of, tau, stop_p)
                    lock_ctx = strategy.lock_context(requested=req["mask"], locked=locked, branch=branch, start_rows=start_rows,
                                                     rows=summary["rows"], leader_before_last_test=leader_before_last_test,
                                                     eligible=[r["mask"] for r in safe_now], evidence=evidence_of, tau=tau)
                    record_extra["locked"] = locked
                    record_extra["lockContext"] = lock_ctx
                    if strat in ("fast", "guided") and t < T - C + 1:
                        t = T - C + 1  # every strategy that stops early confirms on the same last C rounds
            self.phase = "confirm" if locked is not None else "test"
            if locked is not None:
                mask = locked
                reason = strategy.confirm_reason(lock_ctx, summary["rows"], confirms_done + 1, C, evidence_of, tau, stop_p,
                                                 ens.K if ens is not None else None, note)
            record = {"round": t, "phase": self.phase, "posterior": summary, "fitSeconds": post.fit_time, "jitter": post.jitter,
                      "observations": len(obs), "residuals": {"cells": obs.cells, "y": obs.y, "var": obs.var, "trial": obs.trial},
                      "fittedAt": datetime.now(timezone.utc).isoformat()} | record_extra
            proj = self.projection(t)
            pg = design.predicted_gain(post, self.z_round(tab, t), mask, goal)
            record.update({"mask": mask, "reason": reason, "predictedGain": pg})
            evidence.write_json(self.root / "rounds" / f"{t}" / "decision.json", record)
            order = first_order if t % 2 == 1 else first_order[::-1]
            self.say(f"Round {t} of {T} · {self.phase} · starting arms ({order[0] == 'A' and 'incident first' or 'plan first'})")
            try:
                m = self.measure(t, mask, order, proj)
            except aggregate.InvalidArm as e:
                self.rounds.append({"round": t, "phase": self.phase, "mask": mask, "invalid": str(e)})
                evidence.write_json(self.root / "rounds" / f"{t}" / "analysis.json", {"invalid": str(e)})
                if self.phase == "confirm":
                    confirms_done += 1  # a lost confirmation is not replaced; the verdict counts it as missing
                continue
            if self.cancel.is_set():
                raise runner.Cancelled()
            analysis = evidence.round_analysis(m.base, m.cand, mask, proj.results[0], proj.results[mask])
            quality_ok = m.base.quality["ok"] and m.cand.quality["ok"]
            trial = {"index": len(self.job["trials"]) + 1, "mask": mask, "phase": self.phase, "baseline": m.base.counts,
                     "candidate": m.cand.counts, "rescued": analysis["rescued"], "regressed": analysis["regressed"],
                     "gainCI": analysis["gainCI"], "predictedGain": pg, "reason": reason}
            if self.phase == "test" and quality_ok:
                self.residual_obs(obs, tab, t, [(0, m.base), (mask, m.cand)])
            if self.phase == "confirm":
                confirms_done += 1
            resources = {"armWallSeconds": m.wall, "armCpuSeconds": m.cpu, "armRssPeak": m.rss,
                         "backendRss": psutil.Process().memory_info().rss, "gpuUsedMiB": evidence.gpu_used_mib()}
            evidence.write_json(self.root / "rounds" / f"{t}" / "analysis.json", analysis | {"order": order, "resources": resources})
            self.rounds.append({"round": t, "phase": self.phase, "mask": mask, "table": analysis["table"], "quality": analysis["quality"],
                                "top": record.get("top"), "regressed": [o for o in analysis["orders"] if o["change"] == "regressed"],
                                "regressedIds": analysis["regressedIds"], "measured": (m, quality_ok)})
            self.update(trials=self.job["trials"] + [trial])
        # Decision from confirmations of the locked plan; invalid or poor-quality pairs stay in the denominator.
        confirms = [{"base": r["measured"][0].base, "cand": r["measured"][0].cand, "ok": r["measured"][1]}
                    for r in self.rounds if r.get("measured") and r["phase"] == "confirm"]
        if not confirms:
            raise ValueError("No confirmation pair could be measured, so no decision is reported.")
        tests = strategy.for_verdict(evidence_of(locked))
        verdict, detail, stats = design.verdict(locked, confirms, tau, req["settings"]["target"], planned=C, tests=tests)
        evidence.write_json(self.root / "decision.json", {"mask": locked, "verdict": verdict, "detail": detail, "stats": stats})
        evidence.write_json(self.root / "lock.json", lock_ctx)
        self.update(status="completed", decision={"mask": locked, "verdict": verdict, "detail": detail},
                    message=f"Completed {len(self.job['trials'])} trials in {time.monotonic() - self.started:.0f} s · {verdict} · {plan_name(locked)}")
        self.finish_manifest(locked)
        return self.job

    def _v2_explore(self, t, explore, post, summary, rows, goal, cands, ens, tested, record, p1) -> tuple[int, str]:
        """One exploration choice of the blind2 (v2) planner, unchanged apart from the shared evidence."""
        req = self.req
        if t == 1:
            mask = req["mask"]
            return mask, (f"The requested plan, {plan_name(mask)} (cost {cost(mask)} of {req['settings']['budget']}), is tested first "
                          f"against the incident on the same orders; the simulator ranks it "
                          f"#{(p1.ranking.index(mask) + 1) if mask in p1.ranking else '–'} of {len(p1.ranking)}.")
        kg = None
        if self.s.kg:
            if ens is not None:
                kg = ensemble.knowledge_gradient(post, ens, goal, cands, self.s.sigma_e, device=self.s.device,
                                                 shared=self.s.options.shared_noise)
            else:
                kg = design.knowledge_gradient(post, goal, cands, device=self.s.device, shared=self.s.options.shared_noise)
        lead = design.lock(summary)["mask"]
        idle = kg is not None and max(kg["kg"].values()) < ensemble.KG_MIN
        if ens is not None and self.s.verify_leader and not tested(lead) and (t == explore or idle):
            mask = lead
            r = rows[mask]
            why = ("this is the last exploration round" if t == explore else
                   f"no plan has a knowledge gradient above {ensemble.KG_MIN:g}")
            if kg is not None:
                record["kg"] = {str(k): v for k, v in kg["kg"].items()}
            return mask, (f"{plan_name(mask)} (cost {cost(mask)}) leads the model before this round's test, with an estimated "
                          f"single-round pass rate of {100 * r['pPass']:.0f}% and {r['seedsFailing']} of {ens.K} planning seeds "
                          f"failing, but it has no valid test and {why}, so it is tested on fresh draws. The model is updated "
                          f"once more before the lock, so the locked plan can still differ.")
        if kg is not None:
            mask = design.choose(kg, summary)
            record["kg"] = {str(k): v for k, v in kg["kg"].items()}
            record["acquisition"] = {k: kg[k] for k in ("current", "refinedTop2", "seconds", "fantasies", "inner", "device", "seeds") if k in kg}
            record["top"] = [{"mask": m, "kg": kg["kg"][m], "pPass": rows[m]["pPass"]} for m in sorted(kg["kg"], key=lambda a: -kg["kg"][a])[:5]]
            best = kg["current"]
            rel = ("re-measures the current best plan" if mask == best else
                   f"challenges the current best ({plan_name(best)}, cost {cost(best)}) with a cheaper plan" if cost(mask) < cost(best) else
                   f"tests a costlier alternative to the current best ({plan_name(best)})" if cost(mask) > cost(best) else
                   f"tests an equal-cost alternative to {plan_name(best)}")
            n_tested = sum(1 for x in self.job["trials"] if x["mask"] == mask)
            return mask, (f"Highest expected value of information (knowledge gradient {kg['kg'][mask]:.4f}) among {len(cands)} plans within "
                          f"budget; {plan_name(mask)} costs {cost(mask)} and {rel}; estimated single-round pass rate "
                          f"{100 * rows[mask]['pPass']:.0f}%" + (f"; repeat measurement #{n_tested + 1}" if n_tested else "") + ".")
        mask = design.lock(summary)["mask"]
        return mask, f"Exploit ablation: highest posterior mean utility ({rows[mask]['utility']:.3f}), cost {cost(mask)}."

    def finish_manifest(self, locked: int | None) -> dict:
        man = {"environment": evidence.environment(), "hyper": self.hyper.readable(), "options": self.s.options.__dict__,
               "strategy": getattr(self, "strategy_used", self.s.strategy),
               "groups": self.s.groups, "kg": self.s.kg, "device": self.s.device,
               "risk": {"ensemble": self.s.risk, "seeds": self.s.ens_k, "sigmaE": self.s.sigma_e, "stopP": self.s.stop_p,
                        "verifyLeader": self.s.verify_leader, "planRounds": list(ensemble.PLAN_ROUNDS[:self.s.ens_k])},
               "interaction": evidence.interaction(locked, self.projections[1]) if locked is not None and locked != 64 and 1 in self.projections else None}
        evidence.write_json(self.root / "manifest.json", man)
        if self.light:
            return man
        rounds = [{k: v for k, v in r.items() if k != "measured"} for r in self.rounds]
        (self.root / "report.md").write_text(evidence.report(self.job, rounds, man), encoding="utf-8")
        return man


class Manager:
    """Owns the single worker slot and the job files under artifacts/.

    Each job directory carries owner.json naming the process and Manager that run it, so a second
    Manager over the same artifacts only fails jobs whose owner is gone.
    """

    def __init__(self, root: Path = ARTIFACTS):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.jobs: dict[str, dict] = {}
        self.cancels: dict[str, threading.Event] = {}
        self.active: str | None = None
        self.token = secrets.token_hex(8)
        self.recover()

    def _owner(self) -> dict:
        proc = psutil.Process()
        return {"pid": proc.pid, "created": proc.create_time(), "manager": self.token}

    @staticmethod
    def owner_alive(owner: dict | None) -> bool:
        """True when the recorded owner process still runs and has not released the job."""
        if not owner or owner.get("released"):
            return False
        try:
            proc = psutil.Process(int(owner["pid"]))
            return abs(proc.create_time() - float(owner["created"])) < 1e-3
        except (psutil.Error, KeyError, ValueError, TypeError):
            return False

    def recover(self) -> None:
        """A job left queued or running by a process that no longer runs is failed, never continued."""
        for f in self.root.glob("*/job.json"):
            try:
                job = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if job.get("status") not in ("queued", "running"):
                continue
            try:
                owner = json.loads((f.parent / "owner.json").read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                owner = None
            if self.owner_alive(owner):
                continue  # another live Manager (or process) is running it
            job["status"] = "failed"
            job["decision"] = None
            job["message"] = (f"Interrupted: the backend stopped during this run after {len(job.get('trials', []))} trials. "
                              "Completed trials are kept; no result was inferred.")
            evidence.write_json(f, job)

    def path(self, jid: str) -> Path:
        return self.root / jid / "job.json"

    def get(self, jid: str) -> dict | None:
        with self.lock:
            if jid in self.jobs:
                return json.loads(json.dumps(self.jobs[jid]))
        p = self.path(jid)
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        return None

    def busy(self) -> str | None:
        with self.lock:
            return self.active

    def submit(self, request: dict, first: Projection | None = None) -> dict:
        with self.lock:
            if self.active:
                raise RuntimeError(self.active)
            jid = new_id()
            while (self.root / jid).exists():
                jid = new_id()
            job = {"version": VERSION, "id": jid, "request": request, "status": "queued",
                   "message": "Queued · waiting for the worker", "trials": [], "decision": None}
            self.jobs[jid] = job
            self.cancels[jid] = threading.Event()
            self.active = jid
            root = self.root / jid
            root.mkdir(parents=True)
            evidence.write_json(root / "owner.json", self._owner())
            evidence.write_json(root / "request.json", request)
            evidence.write_json(root / "job.json", job)
        threading.Thread(target=self._work, args=(jid, first), daemon=True, name=f"job-{jid}").start()
        return json.loads(json.dumps(job))

    def _persist(self, jid: str, job: dict) -> None:
        validate_job(job)
        evidence.write_json(self.path(jid), job)

    def _emit(self, jid: str):
        last = [0.0]

        def emit(job: dict) -> None:
            with self.lock:
                if self.jobs[jid]["status"] in ("cancelled", "failed"):
                    return
                prev = self.jobs[jid]
                self.jobs[jid] = json.loads(json.dumps(job))
                now = time.monotonic()
                if now - last[0] > 2 or job["status"] != prev["status"] or len(job["trials"]) != len(prev["trials"]):
                    last[0] = now
                    self._persist(jid, self.jobs[jid])
        return emit

    def _work(self, jid: str, first: Projection | None = None) -> None:
        cancel = self.cancels[jid]
        job = self.get(jid)
        root = self.root / jid
        try:
            evidence.write_json(root / "environment.json", evidence.environment())
            exp = Experiment(job, root, emit=self._emit(jid), cancel=cancel, first=first)
            exp.run()
        except runner.Cancelled:
            pass
        except Exception as e:  # worker failure goes to job.status=failed
            (root / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            with self.lock:
                j = self.jobs[jid]
                if j["status"] not in ("cancelled", "completed"):
                    j.update(status="failed", decision=None, message=f"Failed: {e}")
                    self._persist(jid, j)
        finally:
            runner.kill_owned(cancel)  # nothing of this job may outlive it
            with self.lock:
                if self.active == jid:
                    self.active = None
            evidence.write_json(root / "owner.json", self._owner() | {"released": True})

    def cancel(self, jid: str) -> dict | None:
        """Cancel one job. Only the transition to cancelled stops processes, and only that job's own."""
        stop = None
        with self.lock:
            job = self.jobs.get(jid)
            if job is not None and job["status"] in ("queued", "running"):
                self.cancels[jid].set()
                job["status"] = "cancelled"
                job["decision"] = None
                job["message"] = f"Cancelled by request after {len(job['trials'])} completed trials. No further trials will run."
                self._persist(jid, job)
                stop = self.cancels[jid]
        if stop is not None:
            runner.kill_owned(stop)
        return self.get(jid)
