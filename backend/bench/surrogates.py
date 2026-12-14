"""Validation comparison of residual surrogates: GP (untuned, tuned), RF, second-order Bayesian ridge, TabICLv2, and the
simulator alone (zero residual).

Protocol: for each validation job and each of its rounds, train on all development observations plus the job's other
rounds (never the held-out round), predict the held-out round's cohort residuals, and score MAE of residual logits,
MAE of the predicted overall on-time rate, and pairwise ordering of the job's masks by measured q_all.

    python backend/bench/surrogates.py [--tabicl]
"""

from __future__ import annotations

import json
import sys
import time

import numpy as np
import torch
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import BayesianRidge

from cache import ArmStore, ProjStore
from manifest import DATA, split
from reflow import posterior
from reflow.config import CHECKPOINT
from train import job_data

GROUP_IDX = {"offpeak": 0, "wave1": 1, "wave2": 2}


def features(tab: posterior.Table, cells: list[int]) -> np.ndarray:
    rows = []
    for c in cells:
        m, g = divmod(c, tab.G)
        oh = [0.0, 0.0, 0.0]
        oh[GROUP_IDX[tab.groups[g]]] = 1.0
        rows.append(np.concatenate([tab.S[m].numpy(), tab.P[m].numpy(), tab.F[m].numpy(), oh, [float(tab.z0[m, g])]]))
    return np.array(rows)


class Pointwise:
    """Wraps a sklearn-style regressor trained on dev rows plus the current job's observed rows."""

    def __init__(self, name: str, make, dev_X: np.ndarray, dev_y: np.ndarray):
        self.name, self.make, self.dev_X, self.dev_y = name, make, dev_X, dev_y

    def predict(self, tab: posterior.Table, rows: list[tuple[int, float]]) -> np.ndarray:
        X, y = self.dev_X, self.dev_y
        if rows:
            X = np.vstack([X, features(tab, [c for c, _ in rows])])
            y = np.concatenate([y, [v for _, v in rows]])
        model = self.make()
        model.fit(X, y)
        return model.predict(features(tab, list(range(tab.M * tab.G))))


def dev_rows(dev):
    X, y = [], []
    for _, tab, obs in dev:
        X.append(features(tab, obs.cells))
        y.append(np.array(obs.y))
    return np.vstack(X), np.concatenate(y)


def make_models(dev, use_tabicl: bool):
    X, y = dev_rows(dev)
    models = {
        "rf": Pointwise("rf", lambda: RandomForestRegressor(n_estimators=300, min_samples_leaf=3, random_state=0, n_jobs=6), X, y),
        "bayes_ridge2": Pointwise("bayes_ridge2", lambda: BayesianRidge(), X, y),
    }
    if use_tabicl:
        from tabicl import TabICLRegressor

        models["tabicl_v2"] = Pointwise("tabicl_v2", lambda: TabICLRegressor(checkpoint_version="tabicl-regressor-v2-20260212.ckpt",
                                                                           random_state=0), X, y)
    return models


def gp_predict(tab, obs_train, hyper):
    post = posterior.condition(tab, obs_train, hyper, posterior.Options())
    return post.mu.numpy()


def qall(tab, z, mi):
    w = np.array([tab.n[g] for g in tab.groups], float)
    q = 1 / (1 + np.exp(-(tab.z0.numpy()[mi] + z[mi * tab.G:(mi + 1) * tab.G])))
    return float((q * w).sum() / w.sum())


def evaluate(use_tabicl: bool = False) -> dict:
    torch.set_num_threads(6)
    projs, store = ProjStore(), ArmStore(allow_measure=False)
    design = json.loads((DATA / "devval.json").read_text())
    dev = []
    for w in split("dev"):
        tab, obs, _ = job_data(w, design[w.id]["masks"], projs, store)
        if len(obs):
            dev.append((w, tab, obs))
    models = make_models(dev, use_tabicl)
    trained = posterior.load_hyper()
    methods = ["simulator", "gp_untuned", "gp_tuned", *models]
    err = {m: [] for m in methods}
    rate_err = {m: [] for m in methods}
    order = {m: [0, 0] for m in methods}
    secs = {m: 0.0 for m in methods}
    for w in split("val"):
        masks = design[w.id]["masks"]
        tab, obs_all, meta = job_data(w, masks, projs, store)
        rounds = [x["round"] for x in meta if x["ok"]]
        measured_q, pred_q = {}, {m: {} for m in methods}
        for r in rounds:
            others = [x for x in rounds if x != r]
            _, obs_tr, _ = job_data(w, masks, projs, store, rounds=others)
            _, obs_te, _ = job_data(w, masks, projs, store, rounds=[r])
            rows = list(zip(obs_tr.cells, obs_tr.y))
            mask = masks[r - 1]
            preds = {}
            for m in methods:
                t0 = time.perf_counter()
                if m == "simulator":
                    preds[m] = np.zeros(tab.M * tab.G)
                elif m == "gp_untuned":
                    preds[m] = gp_predict(tab, obs_tr, posterior.Hyper())
                elif m == "gp_tuned":
                    preds[m] = gp_predict(tab, obs_tr, trained)
                else:
                    preds[m] = models[m].predict(tab, rows)
                secs[m] += time.perf_counter() - t0
                yt = np.array(obs_te.y)
                err[m] += list(np.abs(preds[m][obs_te.cells] - yt))
            # Measured candidate q_all at this round's design (simulation of that round + measured residual).
            mi = tab.masks.index(mask)
            ys = dict(zip(obs_te.cells, obs_te.y))
            cand_cells = [mi * tab.G + g for g in range(tab.G)]
            if all(c in ys for c in cand_cells):
                z = np.zeros(tab.M * tab.G)
                for c in cand_cells:
                    z[c] = ys[c]
                measured_q[mask] = qall(tab, z, mi)
                for m in methods:
                    pred_q[m][mask] = qall(tab, preds[m], mi)
                    rate_err[m].append(abs(pred_q[m][mask] - measured_q[mask]))
        ks = list(measured_q)
        for m in methods:
            for i in range(len(ks)):
                for j in range(i + 1, len(ks)):
                    a, b = ks[i], ks[j]
                    if measured_q[a] == measured_q[b]:
                        continue
                    order[m][1] += 1
                    order[m][0] += (pred_q[m][a] - pred_q[m][b]) * (measured_q[a] - measured_q[b]) > 0
    out = {m: {"residualMAE": float(np.mean(err[m])), "rateMAE": float(np.mean(rate_err[m])),
               "pairOrder": order[m][0] / max(1, order[m][1]), "pairs": order[m][1], "seconds": secs[m], "n": len(err[m])}
           for m in methods}
    best = min((m for m in methods if m != "simulator"), key=lambda m: (out[m]["residualMAE"], -out[m]["pairOrder"]))
    res = {"methods": out, "best": best, "prior": json.loads(CHECKPOINT.read_text())["version"] if CHECKPOINT.exists() else "prior"}
    (DATA / "surrogates.json").write_text(json.dumps(res, indent=1))
    return res


if __name__ == "__main__":
    print(json.dumps(evaluate("--tabicl" in sys.argv), indent=1))
