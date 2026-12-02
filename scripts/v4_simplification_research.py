"""Research-only V4 simplification, reliability-weighted Elo and contradiction tests.
No active model changes, original forecasts or scoring rules changed.
All candidates fixed before the eligible date. Research replay only.
"""
import json
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean
from zoneinfo import ZoneInfo
import numpy as np
from scripts.analyze_v4_errors import INITIAL_RACES, OUT, SOURCE, read, diagnose, softmax
from scripts.analyze_v4_opposition import prepare, summarize, ranking_metrics, paired_interval
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated, residual_dq
from turf_lab.history_sync import History
from turf_lab.evidence import dump

DEST=OUT/"simplification"
CUTOFF="2026-12-04"
TARGET=151
STATIC={"baseline":{},"no_elo":{5:0.},
        "no_elo_form":{5:0.,45:0.},
        "simplified_seven":{5:0.,45:0.,10:0.,43:0.,32:0.,46:0.,44:0.}}
DYNAMIC=("elo_history_shrink","elo_history_recency","elo_contradiction","elo_shrink_contradiction")
# Separate, pre-declared test; preserve earlier fixed PFI/phase3 protocols.
PROTOCOL={"version":"simplification_research_1","cutoff_paris":CUTOFF,"target_new_verified":TARGET,
          "fixed_static":STATIC,"fixed_dynamic":DYNAMIC,
          "primary":"no_elo","primary_endpoint":"paired final winner logloss",
          "secondary":["Brier","top1","unordered top5 overlap","exact top5","ordered conditional logloss"],
          "elo_history_prior_classified_starts":10,
          "rest_half_life_days":180,"missing_rest_multiplier":.5,
          "contradiction_threshold_standard_deviations":.5,"contradiction_multiplier":.25,
          "contradiction_reference_indices":[0,1,9,13,42,45],
          "no_future_refitting":True,"no_automatic_promotion":True,"research_only":True,
          "capture":"deterministic counterfactual on originally captured prestart features, not independent live candidate forecasts",
          "dq_context":"frozen residual DQ and context temperature unchanged in every candidate",
          "limitations":["Individual ablations were selected using the same initial49, so all initial comparisons are exploratory.",
                         "Reliability-weighted Elo uses original relative Elo and counts, not a fully refitted chronological Elo rating.",
                         "Rest is days since last available historical start, not days since latest Elo update.",
                         "Relative Elo shrinkage is toward the race-relative mean (zero), not an absolute rating prior.",
                         "Only winner/rank logits are intervened on; DQ module remains frozen.",
                         "151 new verified races may not be reached within the original 200; no extension of cohort authorized here."]}

def recentered(v):
    return v-v.mean()

def history_weights(horses):
    f=[h["frozen_features"] for h in horses]
    n=np.asarray([max(0.,math.expm1(v[6])) for v in f],float)
    rest=np.asarray([.5 if v[3] is None else 2**(-max(0.,math.expm1(v[3]))/180.) for v in f])
    return n/(n+10.),rest

def standard(v):
    v=recentered(v);sd=float(v.std())
    return v/sd if sd>1e-12 else np.zeros_like(v)

def contradiction(x,ww):
    # Uses only original prestart values and locked coefficient contributions.
    cols=[0,1,9,13,42,45]; cols=cols+[i+47 for i in cols]
    a=standard(x[:,[5,52]]@ww[[5,52]])
    b=standard(x[:,cols]@ww[cols])
    conflict=(a*b<0)&(np.abs(a)>=.5)&(np.abs(b)>=.5)
    return np.where(conflict,.25,1.), conflict

def changed_elo(race,x,ww):
    hs=race["horses"]
    raw=np.array([h["frozen_features"][5] for h in hs],float)
    if not np.isfinite(raw).all():raise ValueError("Missing or invalid original Elo")
    h,rec=history_weights(hs);c,conflict=contradiction(x,ww)
    values={"elo_history_shrink":recentered(raw*h),
            "elo_history_recency":recentered(raw*h*rec),
            "elo_contradiction":recentered(raw*c),
            "elo_shrink_contradiction":recentered(raw*h*c)}
    return values,{"average_history_factor":float(h.mean()),"average_rest_factor":float(rec.mean()),
                   "conflicted_horses":int(conflict.sum()),"active_horses":len(hs)}

def apply_value(matrix,raw,mu,scale):
    out=matrix.copy()
    out[:,5]=(raw-mu[5])/scale[5]
    out[:,52]=0.
    return out

def entry(race,source,objects,activation,bundle):
    ev,base,x,ww,rx,rw,nums,truth=prepare(race,source,objects,activation,bundle)
    result={name:ev(m)[0] for name,m in STATIC.items()}
    new,diag=changed_elo(race,x,ww)
    saved=read(source);key=saved["research_improvements"]["race_context"]["selected_group"]
    temp=bundle["race_context"]["groups"][key]["temperature"] if key is not None else 1.
    dq={h["number"]:h["dq_probability"] for h in race["horses"]}
    coef=activation["coefficient"];limit=bundle["quinte"]["shortlist_limit"]
    win=objects["winner"]["model"]["transform"];rank=objects["ranking"]
    for name,value in new.items():
        xx=apply_value(x,value,win["mean"],win["scale"])
        rr=apply_value(rx,value,rank["mean"],rank["scale"])
        p=residual_dq(dict(zip(nums,softmax(xx@ww/temp).tolist())),dq,coef)
        pp=np.array([p[n] for n in nums]); i=truth[0]
        m={"winner_logloss":-math.log(max(1e-300,pp[i])),
           "winner_brier":float(sum((v-int(j==i))**2 for j,v in enumerate(pp))),
           "winner_top1":int(np.argmax(pp)==i)}
        rank_metrics,_=ranking_metrics(rw@rr.T,truth,limit)
        result[name]={**m,**rank_metrics}
    return {"race_id":race["race_id"],"metrics":result,"diagnostics":diag}

def aggregate(rows):
    if not rows:return None
    names=list(STATIC)+list(DYNAMIC);out={}
    for name in names:
        pair=[{"race_id":r["race_id"],"baseline":r["metrics"]["baseline"],"candidate":r["metrics"][name]} for r in rows]
        m=summarize([r["candidate"] for r in pair])
        m.update(winner_delta=mean(r["candidate"]["winner_logloss"]-r["baseline"]["winner_logloss"] for r in pair),
                 day_bootstrap_95=paired_interval(pair),
                 improved_races=sum(r["candidate"]["winner_logloss"]<r["baseline"]["winner_logloss"]-1e-10 for r in pair),
                 degraded_races=sum(r["candidate"]["winner_logloss"]>r["baseline"]["winner_logloss"]+1e-10 for r in pair))
        out[name]=m
    return {"races":len(rows),"days":len({r["race_id"][:10] for r in rows}),"metrics":out,
            "diagnostics":{"conflicted_horses":sum(r["diagnostics"]["conflicted_horses"] for r in rows),
                           "active_horses":sum(r["diagnostics"]["active_horses"] for r in rows),
                           "mean_history_factor":mean(r["diagnostics"]["average_history_factor"] for r in rows),
                           "mean_rest_factor":mean(r["diagnostics"]["average_rest_factor"] for r in rows)}}

def run(future=False):
    items=read(SOURCE)["scored"]
    sources={r["race_id"]:r["source"] for r in items}
    objects,_=frozen();activation,bundle,_=activated()
    rows=[];errors=[]
    if not future:
        data=read(OUT/"initial49_races.json")
        if len(data)!=49 or set(r["race_id"] for r in data)!=set(INITIAL_RACES):raise ValueError("Invalid exploratory sample")
        rows=[entry(r,sources[r["race_id"]],objects,activation,bundle) for r in data]
    else:
        if read(DEST/"exploratory_summary.json")["protocol"]!=json.loads(json.dumps(PROTOCOL)):raise ValueError("Protocol changed")
        hist=History();cache={}
        eligible=[]
        for item in items:
            rid=item["race_id"];day=rid[:10]
            if day<CUTOFF or rid in INITIAL_RACES:continue
            path=Path(item["source"]);saved=read(path)
            stamp=datetime.fromisoformat(saved["generated_at"])
            if stamp.tzinfo is None or stamp.astimezone(ZoneInfo("Europe/Paris")).date().isoformat()<CUTOFF:
                errors.append({"race_id":rid,"error":"Capture predates frozen cutoff"});continue
            eligible.append((stamp,rid,path))
        for _,rid,path in sorted(eligible)[:TARGET]:
            try:
                day=rid[:10]
                if day not in cache:cache[day]=hist.day(day)
                rows.append(entry(diagnose(path,cache[day],objects),path,objects,activation,bundle))
            except Exception as e:errors.append({"race_id":rid,"error":repr(e)})
    tag="future" if future else "exploratory"
    result={"protocol":PROTOCOL,"evaluated":len(rows),"errors":errors,"results":aggregate(rows),
            "target_reached":future and len(rows)>=TARGET,"promotion_allowed":False,"model_modified":False}
    dump(DEST/(tag+"_rows.json"),rows);dump(DEST/(tag+"_summary.json"),result)
    print(tag,"evaluated",len(rows),"errors",len(errors),flush=True)
    if errors:raise SystemExit(1)

if __name__=="__main__":
    import sys
    run("--future" in sys.argv)
