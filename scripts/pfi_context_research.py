"""Research-only conservative probability mixing and stage-specific interventions.
No modification of active models or earlier locked experiments.
"""
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mean
import numpy as np
from scripts.analyze_v4_errors import OUT, SOURCE, INITIAL_RACES, read, diagnose
from scripts.analyze_v4_opposition import prepare, ranking_metrics
from scripts.audit_v4_individual47 import LABELS, stage_losses, score_p, aggregate
from scripts.pfi_prototype import decision, MIN_TRAIN, MIN_DAYS, fingerprint
from scripts.pfi_multi_research import ACTIONS
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.stage_ranking import greedy, strengths
from turf_lab.history_sync import History
from turf_lab.evidence import dump

DEST=OUT/"pfi_context"
CUTOFF="2026-12-03"
PROTOCOL={"cutoff":CUTOFF,"research_only":True,"model_modified":False,
          "training":"fixed initial49 only for future replay; prior days only in exploratory evaluation",
          "winner":"uniform mixture, ridge-weighted mixture and local-residual-weighted mixture; 50% baseline mass minimum",
          "rank":"one individual ablation per stage, selected from prior mean conditional loss gains",
          "threshold_winner":.02,"threshold_rank":.01,
          "no_automatic_promotion":True,"no_future_refitting":True}

def mixed(p,alts,gains=None):
    if gains is None:weights={n:1. for n in alts}
    else:weights={n:max(0.,gains[n]-.02) for n in alts}
    z=sum(weights.values())
    if not z:return p.copy(),{}
    q=.5*p+.5*sum((weights[n]/z)*alts[n] for n in alts)
    if not np.isclose(q.sum(),1.) or np.any(q<0):raise ValueError("Invalid mixture")
    return q,{n:float(.5*v/z) for n,v in weights.items() if v>0}

def pick_stages(prior):
    # Optimize each conditional stage only on prior outcomes; fixed candidate grid.
    choices=[]
    for j in range(5):
        candidates=[]
        for i,name in enumerate(LABELS):
            for level in (0.,.25,.5,.75):
                gain=-mean(r["variables"][name][str(level)]["conditional_position_deltas"][j] for r in prior)
                candidates.append((gain,i,level))
        gain,i,level=max(candidates)
        choices.append({"index":i,"feature":LABELS[i],"factor":level,"prior_gain":gain} if gain>.01 else None)
    return choices

def evaluate(race,source,objects,activation,bundle,prior_multi,prior_ind):
    ev,base,x,ww,rx,rw,nums,truth=prepare(race,source,objects,activation,bundle)
    _,p,_,_=ev({})
    alts={}; linear={};local={}
    for name,mapping in ACTIONS.items():
        if name=="unchanged":continue
        _,q,_,_=ev(mapping);alts[name]=q
        f=fingerprint(race["horses"],p,q)
        memory=[{"race_id":r["race_id"],"fingerprint":r["fingerprints"][name],
                 "observed_gain":r["metrics"]["unchanged"]["winner_logloss"]-r["metrics"][name]["winner_logloss"]} for r in prior_multi]
        d=decision(memory,f)
        linear[name]=d["linear_gain"] if d["support"] else 0.
        local[name]=d["pfi_gain"] if d["support"] else 0.
    scores={"baseline":score_p(p,truth[0]),"no_elo":score_p(alts["no_elo"],truth[0])}
    weights={}
    for name,g in (("uniform",None),("linear_blend",linear),("pfi_blend",local)):
        q,w=mixed(p,alts,g);scores[name]=score_p(q,truth[0]);weights[name]=w
    choices=pick_stages(prior_ind)
    stage=rw@rx.T;altered=stage.copy()
    for j,c in enumerate(choices):
        if c is None:continue
        i=c["index"]
        altered[j]+=(c["factor"]-1)*(rw[j,[i,i+47]]@rx[:,[i,i+47]].T)
    limit=bundle["quinte"]["shortlist_limit"]
    ranks={}
    for name,s in (("baseline",stage),("stage_specific",altered)):
        m,_=ranking_metrics(s,truth,limit);order=greedy(strengths(s,[1]*5),5)
        m["greedy_position_hits"]=[int(a==b) for a,b in zip(order,truth)]
        ranks[name]=m
    if not np.isclose(ranks["baseline"]["ordered_logloss"],base["ordered_logloss"]):raise ValueError("Baseline mismatch")
    return {"race_id":race["race_id"],"training_races":len(prior_multi),"winner":scores,
            "mixture_weights":weights,"rank":ranks,"stage_choices":choices}

def result(rows):
    if not rows:return None
    rank={}
    for name in rows[0]["rank"]:
        m=[r["rank"][name] for r in rows]
        rank[name]={k:mean(x[k] for x in m) for k in ("top5_overlap","top5_exact","ordered_logloss")}
        rank[name]["position_losses"]=np.mean([x["position_conditional_losses"] for x in m],axis=0).tolist()
        rank[name]["greedy_position_hits"]=np.sum([x["greedy_position_hits"] for x in m],axis=0).tolist()
    return {"races":len(rows),"winner":{n:aggregate([r["winner"][n] for r in rows]) for n in rows[0]["winner"]},
            "rank":rank,"stage_choices":[dict(Counter((r["stage_choices"][j] or {}).get("feature","unchanged") for r in rows)) for j in range(5)]}

def run(future=False):
    multi=read(OUT/"pfi_multi/memory.json");individual=read(OUT/"individual47/races.json")
    for data in (multi,individual):
        if len(data)!=49 or set(r["race_id"] for r in data)!=set(INITIAL_RACES):raise ValueError("Invalid initial memory")
    sources={r["race_id"]:r["source"] for r in read(SOURCE)["scored"]}
    objects,_=frozen();activation,bundle,_=activated()
    rows=[]; errors=[];cache={}
    if future:
        hist=History();data=[]
        for rid,path in sorted(sources.items()):
            if rid[:10]<CUTOFF:continue
            try:
                saved=read(path)
                if datetime.fromisoformat(saved["generated_at"]).date().isoformat()<CUTOFF:raise ValueError("Capture predates cutoff")
                day=rid[:10]
                if day not in cache:cache[day]=hist.day(day)
                data.append(diagnose(Path(path),cache[day],objects))
            except Exception as e:errors.append({"race_id":rid,"error":repr(e)})
    else:data=read(OUT/"initial49_races.json")
    for race in sorted(data,key=lambda r:r["race_id"]):
        day=race["race_id"][:10]
        pm=multi if future else [r for r in multi if r["race_id"][:10]<day]
        pi=individual if future else [r for r in individual if r["race_id"][:10]<day]
        if len(pm)<MIN_TRAIN or len({r["race_id"][:10] for r in pm})<MIN_DAYS:continue
        rows.append(evaluate(race,sources[race["race_id"]],objects,activation,bundle,pm,pi))
    tag="future" if future else "exploratory"
    dump(DEST/(tag+"_rows.json"),rows)
    dump(DEST/(tag+"_summary.json"),{"protocol":PROTOCOL,"results":result(rows),"errors":errors,
        "limitations":["Initial 49 previously inspected; all initial results exploratory.",
                       "Position-specific true-prefix loss uses outcomes only for evaluation. Choices use previous races only.",
                       "Feature grid selection is high multiplicity and potentially overfit.",
                       "Fixed future counterfactual replay, not separately archived live predictions."]})
    if errors:raise SystemExit(1)

if __name__=="__main__":
    import sys
    run("--future" in sys.argv)
