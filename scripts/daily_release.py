"""Pinned daily release, independent of the historical research cohorts."""
from functools import lru_cache
from pathlib import Path
from collections import Counter
import math
from scripts.full50_prospective import FILES,read,sha,stamp,identity,enhanced_frame,full_prob
from scripts.daily_preparation_plan import distance_exclusion
from turf_lab.pilot import probabilities

RELEASE="50849480651"
ROOT=Path("models/equal_"+RELEASE)

@lru_cache(None)
def release():
    if sha(ROOT/"complete.json")!="1144d4e68a894121315ca30c9cf667a13c346abd887da693d958dd32b49b08be":
        raise ValueError("Wrong equal-distance manifest")
    for path,digest in read(ROOT/"complete.json")["hashes"].items():
        if sha(ROOT/path.removeprefix("equal_distance/"))!=digest:
            raise ValueError("Changed weights: "+path)
    models={}
    for name,width in (("v3",42),("v4",47),("full50",50)):
        lock=read(ROOT/name/"frozen.json")
        assert lock["features"]==width
        models[name]={Path(f).stem:read(ROOT/name/f) for f in lock["model_hashes"]}
    assert read(ROOT/"fusion/ranking.json")==models["full50"]["ranking"]
    return models

def calculate(src,extras):
    pred,repair,speed,aux,saved=[read(src.parent/f) for f in FILES]
    target=pred["target_snapshot"]
    reason=distance_exclusion(target["course"],target["participants"])
    if reason:raise ValueError(reason)
    by={p["numPmu"]:p for p in target["participants"]}
    rr,*_=enhanced_frame(pred,repair,speed,aux,src.parent/FILES[0],stamp(saved["generated_at"]))
    old=dict(target,runners=rr)
    new=dict(old,runners=[])
    coverage=Counter()
    for h in rr:
        p=by[h["number"]]
        vals=extras[str(h["number"])]
        assert len(vals)==3 and identity(p)==h["horse_id"] and len(h["features"])==47
        if not h["non_runner"]:
            coverage["active"]+=1
            for i,v in enumerate(vals):coverage[str(i)]+=v is not None
        new["runners"].append(dict(h,features=list(h["features"])+vals))
    third=dict(target,runners=pred["models"]["available_history_v3"]["runners"])
    assert all(len(h["features"])==42 and identity(by[h["number"]])==h["horse_id"] for h in third["runners"])
    models=release()
    v3=models["v3"]["winner"]
    raw=probabilities(third,v3["model"])
    q={k:v**(1/v3["temperature"]) for k,v in raw.items()}
    out={"V3":{k:v/sum(q.values()) for k,v in q.items()},
         "V4":full_prob(old,models["v4"]),"FULL50":full_prob(new,models["full50"])}
    for probs in out.values():
        assert set(probs)==set(by) and abs(sum(probs.values())-1)<1e-8
        assert all(math.isfinite(v) and 0<=v<=1 and (v>0)==(by[k]["statut"]=="PARTANT") for k,v in probs.items())
    return out,old,new,dict(coverage)
