"""Read-only replay of training and the primary policy from frozen observations."""
import json
from collections import Counter
from datetime import datetime
import torch

from cache import ArmStore, ProjStore
from manifest import DATA, split
from reflow import posterior, design, jobs
from reflow.config import CHECKPOINT, cost
from train import fit, load


class FrozenProjections(ProjStore):
    def get(self, w, t, request=None):
        if not (self.root / w.id / f"r{t}.json").is_file():
            raise FileNotFoundError(f"missing projection {w.id} r{t}")
        return super().get(w, t, request)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    torch.set_num_threads(6)
    projs, store = FrozenProjections(), ArmStore(allow_measure=False)
    dev, val = (load(split_name, projs, store) for split_name in ("dev", "val"))
    trained = fit(dev, val)
    hyper = posterior.Hyper.from_tensors(trained["params"], "trained")
    frozen = read(CHECKPOINT)
    assert trained["bestStep"] == frozen["bestStep"]
    assert abs(trained["bestVal"] - frozen["val"]["nllTuned"]) < 1e-10
    for k, t in posterior.load_hyper().tensors().items():
        torch.testing.assert_close(hyper.tensors()[k], t, rtol=1e-9, atol=1e-10)
    print("Dev/val observations", *(sum(len(o) for w, tab, o in rows) for rows in (dev, val)))
    print("dev-shift-1", next(Counter(o.trial) for w, tab, o in dev if w.id == "dev-shift-1"))
    print("Reproduced prior", trained["bestStep"], trained["bestVal"])
    masks = [m for m in range(64) if cost(m) <= 5]
    tag = "T5-b5-t95"
    checks = Counter()
    for w in split("test"):
        record = read(DATA / "results" / tag / "reflow" / (w.id + ".json"))
        tab = posterior.build_table(masks, projs.get(w, 1))
        obs = posterior.Obs()
        goal = design.Goal(.95)
        for x in record["tests"] + record["confirms"]:
            t, mask = x["round"], x["mask"]
            pre = read(DATA / "runs" / tag / "reflow" / w.id / "rounds" / str(t) / "decision.json")
            assert pre["residuals"] == vars(obs), (w.id, t)
            post = posterior.condition(tab, obs, hyper, posterior.Options())
            summary = design.summarize(post, goal)
            for a, b in zip(summary["rows"], pre["posterior"]["rows"], strict=True):
                assert a["mask"] == b["mask"] and abs(a["utility"] - b["utility"]) < 1e-8
            if t == 1:
                chosen = record["request"]["mask"]
            elif t <= 3:
                kg = design.knowledge_gradient(post, goal, masks, device="cpu")
                chosen = design.choose(kg, summary)
                assert max(abs(kg["kg"][m] - pre["kg"][str(m)]) for m in masks) < 1e-7
                checks["kg"] += 1
            else:
                chosen = design.lock(summary)["mask"]
                assert chosen == record["locked"]
            assert chosen == mask == pre["mask"], (w.id, t)
            proj = projs.get(w, t)
            z = torch.tensor([[posterior.logit(*proj.group_counts(m)[g]) for g in tab.groups] for m in masks], dtype=torch.float64)
            prediction = design.predicted_gain(post, z, chosen, goal)
            assert abs(prediction - x["predictedGain"]) < 1e-8
            arms = [store.arm(w, t, proj, role, m) for role, m in [("b", 0), ("c", mask)]]
            assert all(datetime.fromisoformat(pre["fittedAt"]).timestamp() <= read(a.path / "summary.json")["at"] for a in arms)
            if t <= 3 and all(a.quality["ok"] for a in arms):
                jobs.add_residuals(obs, tab, proj, t, [(0, arms[0]), (mask, arms[1])])
            checks["rounds"] += 1
        checks["jobs"] += 1
    print("Primary replay", checks)


if __name__ == "__main__":
    main()
