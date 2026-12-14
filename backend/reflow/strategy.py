"""Measured evidence per plan, plan-selection strategies, and the lock record shown to the user.

Every function here is pure: it reads posterior summary rows and measured rounds, never labels, the
knowledge graph or predictions of a verdict. jobs.Experiment calls it at every decision point, so the
early stop, the leader check and the verdict all read the same evidence.

Strategies (Settings.strategy):
  v2      the blind2 planner: KG exploration, early stop among measured plans, leader check on the last round
  fast    the planning ensemble's leader before any measurement, two confirmations on the last two rounds
  guided  measure the leader first, drop plans with a valid counterexample, stop once the leader is also the
          best plan that passed its tests, otherwise KG restricted to the remaining plans (offline evaluation only)
"""

from __future__ import annotations

from . import aggregate, design
from .config import cost, plan_name

STRATEGIES = ("v2", "fast", "guided")

# One English sentence per lock branch; Trial.reason is built from these and nothing else.
BRANCH_TEXT = {
    "paired": "Testing the selected plan once against the incident.",
    "early_stop": "This plan ranked first among the plans that passed every valid test and met the probability threshold.",
    "unexplored_after_update": "The final update changed the leading plan. These confirmations are its first direct tests.",
    "highest_utility": "This plan had the highest estimated utility after exploration.",
    "ensemble_rank": "This plan ranked first across the planning seeds before any measurement.",
    "no_plan_passed": "Every plan within budget had a valid test below target, so the plan with the highest estimated utility is confirmed.",
}


# ---------------------------------------------------------------- evidence

def exploration_evidence(rounds: list[dict], mask: int) -> list[dict]:
    """Every exploration arm that measured `mask`: {"cand": Arm | None, "ok": bool, "role", "round"}.

    A pair contributes its candidate arm when the round tested `mask`, and its incident arm when `mask` is
    no change, so an A/A pair counts both arms once each. Invalid rounds (no arms) and poor-quality pairs
    stay in the list with ok=False; they are never a pass, a counterexample or a prior valid test.
    """
    out = []
    for r in rounds:
        if r["phase"] != "test":
            continue
        if "measured" not in r:
            if r["mask"] == mask or mask == 0:
                out.append({"cand": None, "ok": False, "role": "invalid", "round": r["round"]})
            continue
        m, ok = r["measured"]
        if r["mask"] == mask:
            out.append({"cand": m.cand, "ok": bool(ok), "role": "candidate", "round": r["round"]})
        if mask == 0:
            out.append({"cand": m.base, "ok": bool(ok), "role": "baseline", "round": r["round"]})
    return out


def valid_rates(ev: list[dict]) -> list[float]:
    return [aggregate.worst(e["cand"].groups) for e in ev if e["ok"] and e["cand"] is not None]


def has_counterexample(ev: list[dict], tau: float) -> bool:
    return any(w + 1e-9 < tau for w in valid_rates(ev))


def passed_all(ev: list[dict], tau: float) -> bool:
    rates = valid_rates(ev)
    return bool(rates) and min(rates) + 1e-9 >= tau


def for_verdict(ev: list[dict]) -> list[dict]:
    """design.verdict's tests argument: measured arms only, with their quality flag."""
    return [{"cand": e["cand"], "ok": e["ok"]} for e in ev if e["cand"] is not None]


# ---------------------------------------------------------------- selection

def prior_summary(tab, ens, hyper, goal, sigma_e: float, options=None) -> dict:
    """Cross-seed summary before any measurement: the empty-observation GP over the planning ensemble.

    The fast strategy locks design.lock() of this summary; bench/run2.py's ens_rank calls the same function.
    """
    from . import ensemble, posterior

    post = posterior.condition(tab, posterior.Obs(), hyper, options or posterior.Options())
    return ensemble.summarize(post, ens, goal, sigma_e)


def ranked(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: design.order_key(r, "utility"))


def safe_rows(rows: list[dict], evidence, tau: float, stop_p: float) -> list[dict]:
    """Plans that passed every valid test (at least one) and reach the pass-probability threshold, best first."""
    return ranked([r for r in rows if r["pPass"] >= stop_p and passed_all(evidence(r["mask"]), tau)])


def guided_step(rows: list[dict], evidence, tau: float, stop_p: float, budget_left: int) -> dict:
    """Next action of the guided strategy from the current posterior rows.

    Returns {"action": "measure" | "kg" | "lock", "mask", "eligible", "leader", "safe", "why"}.
    "kg" means: run the knowledge gradient restricted to `eligible`, then measure its argmax unless it is
    below KG_MIN, in which case lock `mask` (the leader).
    """
    eligible = ranked([r for r in rows if not has_counterexample(evidence(r["mask"]), tau)])
    if not eligible:
        top = ranked(rows)[0]
        return {"action": "lock", "mask": top["mask"], "eligible": [], "leader": top["mask"], "safe": None, "why": "no_plan_passed"}
    lead = eligible[0]
    safe = next((r for r in eligible if r["pPass"] >= stop_p and passed_all(evidence(r["mask"]), tau)), None)
    base = {"eligible": [r["mask"] for r in eligible], "leader": lead["mask"], "safe": safe["mask"] if safe else None}
    if budget_left <= 0:
        return base | {"action": "lock", "mask": lead["mask"], "why": "budget"}
    if not valid_rates(evidence(lead["mask"])):
        return base | {"action": "measure", "mask": lead["mask"], "why": "leader_untested"}
    if safe is not None and safe["mask"] == lead["mask"]:
        return base | {"action": "lock", "mask": lead["mask"], "why": "early_stop"}
    return base | {"action": "kg", "mask": lead["mask"], "why": "kg"}


# ---------------------------------------------------------------- lock record

def lock_branch(explored: bool, leader_before_last_test: int | None, locked: int, tested_locked: bool) -> str:
    """Branch of a lock that is neither paired, fast, an early stop nor a no-pass fallback."""
    changed = leader_before_last_test is not None and leader_before_last_test != locked
    return "unexplored_after_update" if explored and changed and not tested_locked else "highest_utility"


def _brief(row: dict | None) -> dict | None:
    return None if row is None else {"mask": row["mask"], "utility": row["utility"], "pPass": row["pPass"]}


def lock_context(*, requested: int, locked: int, branch: str, start_rows: list[dict], rows: list[dict],
                 leader_before_last_test: int | None, eligible: list[int], evidence, tau: float) -> dict:
    """The fixed record of why the plan was locked, written once when confirmation starts."""
    by = {r["mask"]: r for r in rows}
    start = {r["mask"]: r for r in start_rows}
    glob = ranked(rows)[0]
    valid_rounds = sorted({e["round"] for e in evidence(locked) if e["ok"] and e["cand"] is not None})
    return {
        "requestedMask": requested,
        "initialLeader": ranked(start_rows)[0]["mask"] if start_rows else None,
        "leaderBeforeLastTest": leader_before_last_test,
        "globalLeader": _brief(glob),
        "eligibleMasks": eligible,
        "lockedMask": locked,
        "lockReason": branch,
        "testedBeforeLock": bool(valid_rounds),
        "validTestRounds": valid_rounds,
        "pPassAtStart": start[locked]["pPass"] if locked in start else None,
        "pPassAtLock": by[locked]["pPass"] if locked in by else None,
        "utilityGap": glob["utility"] - by[locked]["utility"] if locked in by else None,
    }


def why_not(row: dict, evidence, tau: float, stop_p: float) -> str:
    """What the higher-utility plan lacked at an early stop."""
    ev = evidence(row["mask"])
    if has_counterexample(ev, tau):
        return f"a valid test of it reached only {100 * min(valid_rates(ev)):.1f}%"
    if not valid_rates(ev):
        return "it had no valid test"
    return f"its estimated single-round pass rate was {100 * row['pPass']:.0f}%, below {100 * stop_p:.0f}%"


def confirm_reason(ctx: dict, rows: list[dict], k: int, C: int, evidence, tau: float, stop_p: float, seeds: int | None,
                   note: str = "") -> str:
    """Trial.reason of confirmation k of C, from the lock record only (the posterior is frozen at the lock)."""
    locked = ctx["lockedMask"]
    by = {r["mask"]: r for r in rows}
    head = f"{note}Confirmation {k} of {C} for {plan_name(locked)} (cost {cost(locked)}). "
    if ctx["lockReason"] == "paired":
        return head + BRANCH_TEXT["paired"]
    text = BRANCH_TEXT[ctx["lockReason"]]
    g = ctx["globalLeader"]
    if ctx["lockReason"] == "early_stop" and g and g["mask"] != locked:
        text += (f" {plan_name(g['mask'])} had a higher estimated utility ({g['utility']:.3f} vs {by[locked]['utility']:.3f}), "
                 f"but {why_not(by[g['mask']], evidence, tau, stop_p)}.")
    p = ctx["pPassAtLock"]
    risk = f" across {seeds} planning seeds" if seeds else ""
    tested = (f"{len(ctx['validTestRounds'])} valid exploration round{'s' if len(ctx['validTestRounds']) != 1 else ''}"
              if ctx["testedBeforeLock"] else "no valid exploration round")
    return (head + text + f" Estimated single-round pass rate {100 * p:.0f}%{risk}; {tested} before the lock. "
            "The plan is fixed and confirmations never update the model; the verdict comes from the confirmations.")
