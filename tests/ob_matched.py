"""Separate four-arm audit of a known case. No tuning, selection or pooled scoring.
Use --run once to start native services. Without it, read the packaged, filtered order records only.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / ".work" / "matched-ob-944271"
DOC = ROOT / "docs/evidence"
NAME = "payment-email"
SEED = 944271
ARMS = [("original",16,False), ("stress",16,True), ("repair",25,True), ("without-retry",17,True)]
FIELDS = ["i","at","start","items","qty","currency","code","ms","setup_ms"]

def run():
    sys.path.insert(0,str(ROOT/"backend/ob"))
    import measure, scenarios, spec, stack
    from zipfile import ZipFile
    with ZipFile(DOC/"ob-checkout.zip") as z:
        plan_bytes=z.read(NAME+"/plan.json")
    plan=json.loads(plan_bytes)
    sc=scenarios.SCENARIOS[NAME]
    x=plan["boundary"]["counterexample"]["x"]
    assert x[0]==0 and plan["plan"]==16 and plan["repair"]==25
    actions=[spec.Action(**a) for a in plan["actions"]]
    assert actions[3].method=="Charge" and actions[3].kind=="retry"
    HERE.mkdir(parents=True,exist_ok=False)
    for label,mask,stressed in ARMS:
        d=HERE/label
        d.mkdir()
        stack.STATE=d
        stack.LOGS=d/"logs"
        stack.PIDS=d/"stack.json"
        rate,faults=spec.shift(sc["rate"],{r:{"scale":1.,**v} for r,v in sc["faults"].items()},x if stressed else [0]*5)
        print("Start",label,mask,rate,flush=True)
        stack.start()
        try:
            time.sleep(2)
            m=measure.run(d,faults=faults,policy=spec.policy(actions,mask),rate=rate,seed=SEED,
                          seconds=40,deadline=500,meta={"mask":mask,"source_plan":hashlib.sha256(plan_bytes).hexdigest()})
            print(label,m["load"],m["mesh"],flush=True)
        finally:
            stack.stop()
            time.sleep(1)
    with ZipFile(HERE/"ob-matched.zip","w",zipfile.ZIP_DEFLATED) as z:
        for label,_,_ in ARMS:
            z.write(HERE/label/"meta.json",label+"/meta.json")
            with (HERE/label/"orders.jsonl").open(encoding="utf8") as f, z.open(label+"/orders.jsonl","w") as out:
                for line in f:
                    r=json.loads(line)
                    out.write((json.dumps({k:r[k] for k in FIELDS},separators=(",",":"))+"\n").encode())

def report(path):
    with zipfile.ZipFile(path) as z:
        schedule=None
        results={}
        table=[]
        frozen=json.loads((DOC/"ob-counts.json").read_bytes())["plans"][NAME]
        for label,mask,stressed in ARMS:
            meta=json.loads(z.read(label+"/meta.json"))
            assert meta["mask"]==mask and meta["seed"]==SEED and meta["rate"]==20
            assert meta["source_plan"]==frozen and meta["deadline"]==500 and meta["seconds"]==40
            assert bool(meta["hidden"]["payment"]["policy"].get("retry"))==(label=="repair")
            if stressed:
                assert meta["hidden"]["payment"]["fault"]["delay_p"]>.08
            rows=[json.loads(l) for l in z.read(label+"/orders.jsonl").splitlines()]
            proposed=[[o[k] for k in FIELDS[:2]+FIELDS[3:6]] for o in rows]
            if schedule is None:
                schedule=proposed
            assert proposed==schedule
            if not table:
                table=[{"i":o["i"],"at":o["at"],"items":len(o["items"]),"runs":[]} for o in rows]
            for row,o in zip(table,rows):
                row["runs"].append([o["code"],o["ms"]])
            ok=[o["code"]=="OK" and o["ms"]<=500 for o in rows]
            results[label]=ok
            pairs=[]
            for i in range(3):
                vals=[v for r,v in zip(rows,ok) if (len(r["items"])-1)//3 == i]
                pairs.append((sum(vals),len(vals)))
            print(label, "cohorts",pairs,"worst",min(x/y for x,y in pairs),"setup failures",sum(o["code"].startswith("SETUP") for o in rows))
        for arm in ["repair","without-retry"]:
            pairs=list(zip(results["stress"],results[arm]))
            print(arm,"vs stress, missed to on-time",pairs.count((False,True)), "on-time to missed",pairs.count((True,False)))
        summary={"source":frozen,"seed":SEED,"deadline":500,"rows":table}
        ui=path.with_suffix(".json")
        if args.export:
            ui.write_text(json.dumps(summary,separators=(",",":"))+"\n",encoding="utf8")
        else:
            assert summary==json.loads(ui.read_bytes())

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--run",action="store_true")
    parser.add_argument("--export",action="store_true")
    args=parser.parse_args()
    if args.run:
        run()
    if args.run:
        args.export=True
    report((HERE if args.run else DOC)/"ob-matched.zip")
