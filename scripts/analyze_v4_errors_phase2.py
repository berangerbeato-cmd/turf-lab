"""Second-stage V4 research: DQ calibration, fixed sensitivity grid and ordered ranks.
No changes to production, no optimization on the future cohort, no betting.
"""
import json
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
import numpy as np
from scripts.analyze_v4_errors import (GROUPS, INITIAL_RACES, OUT, SOURCE, read,
    softmax, diagnose)
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.pilot import vector
from turf_lab.stage_ranking import greedy, strengths
from turf_lab.history_sync import History
from turf_lab.evidence import dump

LEVELS=(0.,.25,.5,.75,1.)
DQ_LEVELS=(0.,.25,.5,1.,2.)
SUSPECTS=("opposition","weighted_form","prior_gains","relative_class","data_reliability")
PAIRS=(("opposition","weighted_form"),("weighted_form","relative_class"),
       ("prior_gains","relative_class"),("recent_history","weighted_form"),
       ("opposition","relative_class"),("data_reliability","weighted_form"))

def rate(rows):
    known=[h for h in rows if h["dq_label"] is not None]
    return {"n":len(rows),"known":len(known),"unknown":len(rows)-len(known),
            "observed_dq":sum(h["dq_label"] for h in known),
            "observed_rate":mean(h["dq_label"] for h in known) if known else None,
            "expected_rate":mean(h["dq_probability"] for h in known) if known else None,
            "brier":mean((h["dq_probability"]-h["dq_label"])**2 for h in known) if known else None}

def dq_audit(races):
    horses=[h for r in races for h in r["horses"]]
    groups={"all":horses,"selected":[h for h in horses if h["unordered_top5_selected"]],
            "not_selected":[h for h in horses if not h["unordered_top5_selected"]],
            "favorite":[h for r in races for h in r["horses"] if h["number"]==r["v4_favorite"]]}
    bins=[{"range":[lo,hi],**rate([h for h in horses if lo<=h["dq_probability"]<hi])}
          for lo,hi in zip((0,.1,.2,.3,.4,.5),(.1,.2,.3,.4,.5,1.00001))]
    known=[h for h in horses if h["dq_label"] is not None]
    positive=[h["dq_probability"] for h in known if h["dq_label"]==1]
    negative=[h["dq_probability"] for h in known if h["dq_label"]==0]
    auc=(sum((a>b)+.5*(a==b) for a in positive for b in negative)/(len(positive)*len(negative))
         if positive and negative else None)
    return {"groups":{k:rate(v) for k,v in groups.items()},"calibration_bins":bins,
            "auc":auc,"note":"Known labels only; unknown outcomes separately counted."}

def columns(group):
    ix=GROUPS[group]
    return ix+[i+47 for i in ix]

def joint_best(w, limit):
    """Exact probabilities for each unordered set by full-field subset DP.
    Restrict comparison to the same shortlist rule as the frozen ranker.
    """
    n=w.shape[1]; g=greedy(w,5)
    aggregate=sorted(range(n),key=lambda j:(-sum(w[k,j]/w[k].sum() for k in range(5)),j))
    shortlist=set(aggregate[:limit])|set(g)
    states={0:1.}
    for stage in range(5):
        nxt=defaultdict(float)
        for mask,mass in states.items():
            remaining=[j for j in range(n) if not mask>>j&1]
            den=sum(w[stage,j] for j in remaining)
            for j in remaining:
                if j in shortlist:
                    nxt[mask|(1<<j)]+=mass*w[stage,j]/den
        states=nxt
    selection=lambda mask:tuple(j for j in range(n) if mask>>j&1)
    best=min(states,key=lambda m:(-states[m],selection(m)))
    return selection(best),float(states[best])

def rank_metrics(stage, truth, dq, exact=False, limit=12):
    w=strengths(stage,[1]*5)
    order=greedy(w,5)
    losses=[]
    remaining=list(range(w.shape[1]))
    for j,i in enumerate(truth):
        p=w[j,i]/sum(w[j,k] for k in remaining)
        losses.append(-math.log(max(1e-300,p)));remaining.remove(i)
    result={"ordered_logloss":sum(losses),"greedy_overlap":len(set(order)&set(truth)),
            "greedy_exact":int(set(order)==set(truth)),
            "position_logloss":losses,"position_hits":[int(a==b) for a,b in zip(order,truth)]}
    if exact:
        best,p=joint_best(w,limit)
        result.update(joint_overlap=len(set(best)&set(truth)),
                      joint_exact=int(set(best)==set(truth)),
                      joint_selected_dq=sum(dq[i]==1 for i in best),
                      joint_selected_unknown_dq=sum(dq[i] is None for i in best),
                      joint_selection=list(best),joint_probability=p)
    return result

def win_metrics(s,i):
    p=softmax(s)
    return {"logloss":-math.log(max(1e-300,p[i])),
            "brier":float(sum((v-int(j==i))**2 for j,v in enumerate(p))),
            "top1":int(np.argmax(p)==i)}

def aggregate(rows):
    keys=[k for k,v in rows[0].items() if isinstance(v,(int,float))]
    out={k:mean(r[k] for r in rows) for k in keys}
    for k in ("position_logloss","position_hits"):
        if k in rows[0]:out[k]=[mean(r[k][j] for r in rows) for j in range(5)]
    out["races"]=len(rows)
    return out

def run_grid(races):
    objects,_=frozen(); _,bundle,_=activated()
    win=objects["winner"]; rank=objects["ranking"]
    ww=np.asarray(win["model"]["weights"])/win["temperature"]
    rw=np.asarray(rank["coefficients"])/np.asarray(rank["temperatures"])[:,None]
    rt={"mean":rank["mean"],"scale":rank["scale"]}
    limit=bundle["quinte"]["shortlist_limit"]
    wres=defaultdict(list); rres=defaultdict(list); dqres=defaultdict(list)
    pairres=defaultdict(list); per_race=[]
    for race in races:
        hs=race["horses"]; nums=[h["number"] for h in hs]
        truth=[nums.index(n) for n in race["real_top5"]]
        values=[h["frozen_features"] for h in hs]
        x=np.asarray([vector(v,win["model"]["transform"]) for v in values])
        rx=np.asarray([vector(v,rt) for v in values])
        raw=x@ww; stage=rw@rx.T
        dq=[h["dq_label"] for h in hs]
        log_survival=np.log1p(-np.asarray([h["dq_probability"] for h in hs]))
        original=rank_metrics(stage,truth,dq,True,limit)
        if sorted(nums[i] for i in original["joint_selection"])!=sorted(race["unordered_top5"]):
            raise ValueError("Frozen rank selection mismatch "+race["race_id"])
        if not np.allclose(softmax(raw)[truth[0]],race["winner_pipeline"]["raw_47"]["actual_winner_probability"]):
            raise ValueError("Frozen winner mismatch")
        wbase=win_metrics(raw,truth[0])
        rec={"race_id":race["race_id"],"winner_baseline":wbase,"ranking_baseline":original,
             "winner_sensitivity":{},"ranking_sensitivity":{},"dq_sensitivity":{}}
        wres["baseline"].append(wbase);rres["baseline"].append(original)
        for group in SUSPECTS:
            ix=columns(group); wd=x[:,ix]@ww[ix]; rd=rw[:,ix]@rx[:,ix].T
            for scale in LEVELS:
                name=f"{group}:{scale:g}"
                wm=win_metrics(raw+(scale-1)*wd,truth[0])
                rm=rank_metrics(stage+(scale-1)*rd,truth,dq)
                wres[name].append(wm);rres[name].append(rm)
                rec["winner_sensitivity"][name]=wm;rec["ranking_sensitivity"][name]=rm
        for a,b in PAIRS:
            ix=columns(a);jx=columns(b)
            aw=x[:,ix]@ww[ix];bw=x[:,jx]@ww[jx]
            ar=rw[:,ix]@rx[:,ix].T;br=rw[:,jx]@rx[:,jx].T
            for scale in (.25,.5,.75):
                key=f"{a}+{b}:{scale:g}"
                wm=win_metrics(raw+(scale-1)*(aw+bw),truth[0])
                rm=rank_metrics(stage+(scale-1)*(ar+br),truth,dq)
                wa=win_metrics(raw+(scale-1)*aw,truth[0])
                wb=win_metrics(raw+(scale-1)*bw,truth[0])
                pairres[key].append({"winner_logloss":wm["logloss"],
                    "winner_nonadditivity":wm["logloss"]-wa["logloss"]-wb["logloss"]+wbase["logloss"],
                    "rank_ordered_logloss":rm["ordered_logloss"],"rank_greedy_overlap":rm["greedy_overlap"]})
        for scale in DQ_LEVELS:
            key=f"{scale:g}"
            rm=original if scale==0 else rank_metrics(stage+scale*log_survival[None,:],truth,dq,True,limit)
            dqres[key].append(rm);rec["dq_sensitivity"][key]=rm
        per_race.append(rec)
    return {"winner_base_sensitivity":{k:aggregate(v) for k,v in wres.items()},
            "rank_sensitivity":{k:aggregate(v) for k,v in rres.items()},
            "paired_group_sensitivity":{k:aggregate(v) for k,v in pairres.items()},
            "rank_dq_survival_sensitivity":{k:aggregate(v) for k,v in dqres.items()},
            "per_race":per_race}

def rolling():
    """Only descriptive original-model diagnosis of newly verified races."""
    by_id={r["race_id"]:r for r in read(SOURCE)["scored"]}
    objects,_=frozen(); history=History(); cache={}
    target=OUT/"rolling_original"; target.mkdir(parents=True,exist_ok=True)
    errors=[]; total=[]
    for rid,item in sorted(by_id.items()):
        if rid in INITIAL_RACES:continue
        output=target/(rid+".json")
        try:
            if output.exists():
                result=read(output)
                if result.get("race_id")!=rid or result.get("replayed_original") is not True:
                    raise ValueError("Invalid cached diagnostic")
            else:
                day=rid[:10]
                if day not in cache:cache[day]=history.day(day)
                result=diagnose(Path(item["source"]),cache[day],objects)
                dump(output,result)
            total.append(result)
        except Exception as e:errors.append({"race_id":rid,"error":repr(e)})
    dump(OUT/"rolling_summary.json",{"research_only":True,"model_modified":False,
         "additional_verified":len(by_id.keys()-set(INITIAL_RACES)),"diagnosed":len(total),
         "errors":errors,"dq":dq_audit(total) if total else None,
         "winner_hits":sum(r["actual_winner"]==r["v4_favorite"] for r in total),
         "position_hits":[sum(r["positions"][j]["exact_match"] for r in total) for j in range(5)],
         "candidate_validation":False})
    if errors:raise SystemExit(1)

def run():
    races=read(OUT/"initial49_races.json")
    if len(races)!=49 or set(r["race_id"] for r in races)!=set(INITIAL_RACES):
        raise ValueError("Initial 49 frozen sample mismatch")
    if any(not r["replayed_original"] for r in races):raise ValueError("Unverified input")
    audit=dq_audit(races)
    dump(OUT/"phase2_dq.json",audit)
    result=run_grid(races); details=result.pop("per_race")
    result.update(version="v4_error_phase2_initial49_v1",races=49,research_only=True,model_modified=False,
                  candidate_promotion=False,levels=list(LEVELS),dq_levels=list(DQ_LEVELS),
                  limitations=["Exploratory same 49 races. No independent improvement established.",
                  "Winner sensitivity concerns calibrated base logits, not entire final pipeline.",
                  "Rank sensitivity reports conditional ordered loss and reconstructed greedy accuracy.",
                  "DQ sensitivity uses same unordered joint search as active ranker, plus hypothetical survival tilt.",
                  "Pair nonadditivity is score-loss sensitivity, not a learned causal interaction.",
                  "No parameter selected or deployed; new independent evaluation required."])
    dump(OUT/"phase2_summary.json",result)
    dump(OUT/"phase2_races.json",details)
    print(json.dumps({"dq":audit,"baseline_winner":result["winner_base_sensitivity"]["baseline"],
         "baseline_rank":result["rank_sensitivity"]["baseline"],
         "dq_grid":result["rank_dq_survival_sensitivity"]},indent=2),flush=True)

if __name__=="__main__":
    import sys
    if "--rolling" in sys.argv:rolling()
    else:run()
