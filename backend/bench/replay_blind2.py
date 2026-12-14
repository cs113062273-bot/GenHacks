"""Check frozen planner reproducibility using observed pairs, with no model tuning or new measurements."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from copy import deepcopy

import torch
from check_blind2 import R, D, read
from manifest import split, check_seeds
from run2 import Ctx, P, POLICIES, PairStore, ProjStore, posterior, run_policy, ensemble


class ReadOnly(ProjStore):
    def get(self, w, t, request=None):
        if t not in range(1, 6) or not (self.root / w.id / f"r{t}.json").is_file():
            raise ValueError(f"Unexpected round or missing projection {w.id}/{t}")
        return super().get(w, t, request)


class Replay(Ctx):
    def ensemble(self, tab):
        obj = read(D / "ensemble" / (self.w.id + ".json"))
        assert obj["seed"] == self.request["input"]["seed"]
        assert obj["planRounds"] == list(range(201, 225))
        return ensemble.from_counts(tab, obj["rounds"], obj["planRounds"])


def main():
    if not __debug__:
        raise RuntimeError("Assertions required")
    check_seeds()
    torch.set_num_threads(6)
    hyper = posterior.load_hyper()
    store = PairStore(allow_measure=False)
    n = Counter()
    for w in split("blind2"):
        projs = ReadOnly()
        req = deepcopy(w.request)
        req["mask"] = P.rank(projs.get(w, 1).results, 5, 95)[0]
        with TemporaryDirectory() as tmp:
            for name in POLICIES:
                ctx = Replay(w, req, store, projs)
                got = run_policy(name, ctx, hyper, Path(tmp))
                saved = read(R / "results" / name / (w.id + ".json"))
                assert saved["request"] == req
                for key in ("locked", "verdict", "cost", "pPass", "stoppedEarly", "stats", "tests", "confirms"):
                    assert got.get(key) == saved.get(key), (w.id, name, key)
                if name in ("reflow", "reflow_v1"):
                    for q in got["queries"]:
                        p = Path("runs") / name / w.id / "rounds" / str(q["round"]) / "decision.json"
                        actual, old = read(Path(tmp)/p), read(R/p)
                        for key in ("residuals","posterior","mask","phase","predictedGain"):
                            assert actual[key] == old[key], (w.id, name, q["round"], key)
                        if "kg" in old:
                            assert actual["kg"].keys() == old["kg"].keys()
                            assert max(abs(v-actual["kg"][k]) for k,v in old["kg"].items()) < 1e-7
                            n["kg"] += 1
                        n["plannerRounds"] += 1
                n["jobs"] += 1
        print(w.id, n, flush=True)
    assert store.measured == 0


if __name__ == "__main__":
    main()
