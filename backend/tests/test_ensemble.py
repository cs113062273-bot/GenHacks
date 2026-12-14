"""Cross-seed risk (reflow/ensemble.py): the v1 failure mode it fixes, determinism and KG sanity."""

import torch

from reflow import design, ensemble, posterior
from reflow.posterior import DT, Hyper, Obs, Options

from test_model import tiny_table


def fragile_case():
    """Plan 1 passes on the first-round template but collapses in wave 1 on a quarter of the seeds; plan 3 is robust."""
    tab = tiny_table()
    tab.z0[:] = torch.tensor([[-3.0, -3.0], [6.0, 6.0], [-3.0, -3.0], [6.0, 6.0]], dtype=DT)
    seeds = []
    for s in range(8):
        z = tab.z0.clone()
        if s % 4 == 0:
            z[1, 1] = -0.2  # wave-1 collapse of plan 1 on this seed
        seeds.append(z)
    return tab, ensemble.Ensemble(torch.stack(seeds), list(ensemble.PLAN_ROUNDS[:8]), 0.0)


def test_template_misses_seed_collapse_but_the_ensemble_sees_it():
    tab, ens = fragile_case()
    post = posterior.condition(tab, Obs(), Hyper(log_sigma=-1.5), Options())
    goal = design.Goal(0.95)
    v1 = {r["mask"]: r["pPass"] for r in design.summarize(post, goal)["rows"]}
    v2 = {r["mask"]: r for r in ensemble.summarize(post, ens, goal, sigma_e=0.0)["rows"]}
    assert v1[1] > 0.95  # the fixed template says plan 1 is safe
    assert abs(v2[1]["pPass"] - 0.75) < 0.05 and v2[1]["seedsFailing"] == 2
    assert v2[3]["pPass"] > 0.95
    # with plan 3 costing one point more, the ensemble's lock moves to the robust plan
    assert design.lock(ensemble.summarize(post, ens, goal, 0.0))["mask"] == 3


def test_round_discrepancy_widens_risk_and_summaries_are_deterministic():
    tab, ens = fragile_case()
    post = posterior.condition(tab, Obs(), Hyper(log_sigma=-1.5), Options())
    goal = design.Goal(0.95)
    a = ensemble.summarize(post, ens, goal, sigma_e=0.0)
    b = ensemble.summarize(post, ens, goal, sigma_e=1.0)
    assert ensemble.summarize(post, ens, goal, sigma_e=1.0) == b
    pa = {r["mask"]: r["pPass"] for r in a["rows"]}
    pb = {r["mask"]: r["pPass"] for r in b["rows"]}
    assert pb[3] <= pa[3] + 1e-12


def test_ensemble_kg_is_nonnegative_and_deterministic():
    tab, ens = fragile_case()
    obs = Obs()
    obs.add(tab.cell(1, "wave1"), -0.5, 0.2, 1)
    post = posterior.condition(tab, obs, Hyper(), Options())
    goal = design.Goal(0.95)
    k1 = ensemble.knowledge_gradient(post, ens, goal, tab.masks, 0.5, nf=16, ni=16, k_seeds=4)
    k2 = ensemble.knowledge_gradient(post, ens, goal, tab.masks, 0.5, nf=16, ni=16, k_seeds=4)
    assert k1["kg"] == k2["kg"]
    assert all(v >= -1e-12 for v in k1["kg"].values())
