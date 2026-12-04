"""Research-only Top3/4 derived from archived stage scores; frozen Top5 unchanged."""
import argparse
import hashlib
import itertools
import json
import math
import unittest
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


def weights(stage):
    if len(stage)!=5 or not stage[0] or any(len(row)!=len(stage[0]) for row in stage):
        raise ValueError("Invalid stage dimensions")
    if any(not math.isfinite(x) for row in stage for x in row):
        raise ValueError("Non-finite stage score")
    return [[math.exp(max(x-max(row),-700)) for x in row] for row in stage]


def best_set(w,k):
    """Sum every ordering for each subset; denominators use all remaining runners."""
    n=len(w[0])
    if not 1<=k<=min(n,len(w)): raise ValueError("Invalid k")
    states={0:1.0}
    for t in range(k):
        nxt=defaultdict(float)
        for mask,mass in states.items():
            remaining=[j for j in range(n) if not mask>>j&1]
            den=sum(w[t][j] for j in remaining)
            for j in remaining:
                nxt[mask|1<<j]+=mass*w[t][j]/den
        states=nxt
    if not math.isclose(sum(states.values()),1.,rel_tol=0,abs_tol=1e-10):
        raise ValueError("Subset probabilities not normalized")
    selection=lambda m:tuple(j for j in range(n) if m>>j&1)
    best=min(states,key=lambda m:(-states[m],selection(m)))
    return selection(best),states[best]


def set_probability(w,selected):
    result=0.
    n=len(w[0])
    for order in itertools.permutations(selected):
        remaining=list(range(n)); mass=1.
        for t,j in enumerate(order):
            mass*=w[t][j]/sum(w[t][i] for i in remaining)
            remaining.remove(j)
        result+=mass
    return result


def derive(source):
    source=Path(source); raw=source.read_bytes(); report=json.loads(raw)
    if report.get("status")!="PRESTART_RESEARCH_OUTSIDE_COHORT" or report.get("recommendations_allowed") is not False:
        raise ValueError("Not an approved operational archive")
    nums=report["numbers"]
    if len(nums)<5 or len(nums)!=len(set(nums)): raise ValueError("Invalid field")
    result={"race_id":report["race_id"],"request_id":report["request_id"],"source":source.as_posix(),"source_sha256":hashlib.sha256(raw).hexdigest(),"source_generated_at":report["generated_at"],"scheduled_start":report["scheduled_start"],"derived_at":datetime.now(timezone.utc).isoformat(),"research_only":True,"recommendations_allowed":False,"method":"EXACT_FULL_FIELD_UNORDERED_DP_TOP3_TOP4; FROZEN_TOP5_PRESERVED","models":{}}
    for model in ("baseline","v5"):
        pred=report["predictions"][model]; w=weights(pred["stage"])
        if len(w[0])!=len(nums): raise ValueError("Stage/field mismatch")
        combos={}
        for k in (3,4):
            sel,p=best_set(w,k)
            combos[f"top{k}"]={"numbers":sorted(nums[i] for i in sel),"joint_probability":p,"search":"FULL_FIELD"}
        top5=pred["top5"]
        if len(top5)!=5 or len(set(top5))!=5 or not set(top5)<=set(nums): raise ValueError("Invalid archived Top5")
        combos["top5"]={"numbers":sorted(top5),"joint_probability":set_probability(w,[nums.index(j) for j in top5]),"search":"FROZEN_ARCHIVED_SELECTION"}
        result["models"]["v4" if model=="baseline" else "v5"]=combos
    return result


def archive(source):
    r=derive(source); day,race=r["race_id"].split("_")
    out=Path("reports/operational_topk")/day/race/(r["request_id"]+".json")
    out.parent.mkdir(parents=True,exist_ok=True)
    if out.exists():
        previous=json.loads(out.read_text())
        if previous["source_sha256"]!=r["source_sha256"]: raise ValueError("Existing source changed")
        if previous["models"]!=r["models"]: raise ValueError("Derived result changed")
    else:
        out.write_text(json.dumps(r,indent=2,ensure_ascii=False,allow_nan=False)+"\n")
    return out,r


class Regression(unittest.TestCase):
    def test_exact_vs_permutations(self):
        w=weights([[2,1,-1,0,3,4],[1,4,0,3,-2,2],[0,3,4,2,1,-2],[3,1,2,0,4,-1],[0,1,3,2,-1,4]])
        for k in (3,4):
            candidates=list(itertools.combinations(range(6),k))
            p={x:set_probability(w,x) for x in candidates}
            sel,mass=best_set(w,k)
            self.assertAlmostEqual(mass,max(p.values()),places=12)
            self.assertAlmostEqual(mass,p[sel],places=12)
    def test_uniform(self):
        w=weights([[0]*6]*5)
        for k in (3,4):
            _,p=best_set(w,k)
            self.assertAlmostEqual(p,1/math.comb(6,k))
    def test_non_nested(self):
        w=weights([[2,1,-1,0,3,4],[1,4,0,3,-2,2],[0,3,4,2,1,-2],[3,1,2,0,4,-1],[0,1,3,2,-1,4]])
        for k in (3,4):
            self.assertEqual(len(best_set(w,k)[0]),k)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--self-test",action="store_true")
    p.add_argument("--source")
    p.add_argument("--date")
    a=p.parse_args()
    if a.self_test: unittest.main(argv=["operational_topk"],exit=True)
    if bool(a.source)==bool(a.date): p.error("Specify source or date")
    files=[Path(a.source)] if a.source else sorted((Path("reports/v5_on_demand")/a.date).glob("*.json"))
    if not files: raise ValueError("No archives")
    for path in files:
        out,r=archive(path)
        print(json.dumps({"path":str(out),"race_id":r["race_id"],"models":r["models"]},ensure_ascii=False))


if __name__=="__main__": main()
