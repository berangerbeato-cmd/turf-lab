"""PFI prototype: research-only intervention benefit estimation on immutable V4 inputs.
No changes to V4, its captures or existing evaluation protocols. No betting.
"""
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean
import numpy as np
from scripts.analyze_v4_errors import INITIAL_RACES, OUT, SOURCE, read, diagnose
from scripts.analyze_v4_opposition import prepare, summarize
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.history_sync import History
from turf_lab.evidence import dump

DEST=OUT/"pfi"
ACTIONS={"unchanged":{},"no_elo":{5:0.}}
FEATURES=("field_size","elo_sd","mean_log_classified_starts","low_history_share",
          "mean_data_reliability","mean_dq_probability","elo_form_correlation",
          "baseline_entropy_normalized","baseline_margin","intervention_total_variation")
MIN_TRAIN=12
MIN_DAYS=3
RIDGE=10.
K=8
MIN_GAIN=.02
CUTOFF="2026-12-02"
TARGET=151
PROTOCOL={"version":"pfi_prototype_1","actions":ACTIONS,"features":FEATURES,
          "minimum_training_races":MIN_TRAIN,"minimum_training_days":MIN_DAYS,
          "ridge_penalty":RIDGE,"neighbors":K,"minimum_predicted_gain":MIN_GAIN,
          "future_date_from":CUTOFF,"future_target":TARGET,
          "future_training":"fixed initial 49 only","no_future_refitting":True,
          "primary_metric":"final winner logloss on paired races",
          "research_only":True,"model_modified":False}

def fingerprint(horses,p,q):
    # Explicit pre-race allowlist. No ranks, winners, incident labels or postrace gap.
    f=[h["frozen_features"] for h in horses]
    elo=np.array([v[5] for v in f],float); starts=np.array([v[6] for v in f],float)
    known=[(v[5],v[45]) for v in f if v[45] is not None]
    corr=0.
    if len(known)>=3:
        a,b=np.asarray(known,float).T
        if a.std()>1e-12 and b.std()>1e-12:corr=float(np.corrcoef(a,b)[0,1])
    p=np.asarray(p,float);q=np.asarray(q,float); s=np.sort(p)
    ent=-sum(float(v)*math.log(max(1e-300,float(v))) for v in p)/math.log(len(p))
    result=[len(f),float(elo.std()),float(starts.mean()),float(np.mean(starts<=math.log1p(3)+1e-8)),
            mean(v[46] for v in f),mean(h["dq_probability"] for h in horses),corr,
            ent,float(s[-1]-s[-2]),float(np.abs(p-q).sum()/2)]
    if not np.isfinite(result).all():raise ValueError("Nonfinite prestart fingerprint")
    return result

def entry(race,source,objects,activation,bundle):
    ev,baseline,*_=prepare(race,source,objects,activation,bundle)
    _,p,_,_=ev({})
    alt,q,_,_=ev(ACTIONS["no_elo"])
    x=fingerprint(race["horses"],p,q)
    return {"race_id":race["race_id"],"fingerprint":x,"baseline":baseline,"no_elo":alt,
            "observed_gain":baseline["winner_logloss"]-alt["winner_logloss"]}

def fit(memory):
    x=np.array([r["fingerprint"] for r in memory],float)
    y=np.array([r["observed_gain"] for r in memory],float)
    mu=x.mean(axis=0);sd=x.std(axis=0);sd=np.where(sd>1e-8,sd,1.)
    z=(x-mu)/sd
    y0=float(y.mean())
    beta=np.linalg.solve(z.T@z+RIDGE*np.eye(z.shape[1]),z.T@(y-y0))
    return mu,sd,z,y,y0,beta

def decision(memory,f):
    mu,sd,z,y,y0,beta=fit(memory)
    x=(np.array(f,float)-mu)/sd
    linear=float(y0+x@beta)
    d=np.sqrt(np.mean((z-x)**2,axis=1))
    ids=np.argsort(d,kind="stable")[:min(K,len(memory))]
    # A local, regularized correction to the global predictor, not an outcome oracle.
    weights=np.exp(-np.minimum(d[ids],20.))
    residual=y[ids]-(y0+z[ids]@beta)
    local=float(np.dot(weights,residual)/(weights.sum()+2.))
    pfi=linear+local
    # Out-of-support points revert to the unmodified model.
    support=float(d[ids[0]])<=2.
    return {"linear_gain":linear,"pfi_gain":pfi,
            "linear_action":"no_elo" if linear>MIN_GAIN and support else "unchanged",
            "pfi_action":"no_elo" if pfi>MIN_GAIN and support else "unchanged",
            "support":bool(support),"nearest_distance":float(d[ids[0]]),
            "neighbors":[{"race_id":memory[i]["race_id"],"distance":float(d[i]),
                          "historical_gain":float(y[i])} for i in ids]}

def score_rows(rows):
    if not rows:return None
    metrics={}
    for name in ("unchanged","no_elo","linear","pfi","oracle"):
        scores=[]
        for r in rows:
            action=("unchanged" if name=="unchanged" else "no_elo" if name=="no_elo" else
                    ("no_elo" if r["observed_gain"]>0 else "unchanged") if name=="oracle" else r["decision"][name+"_action"])
            scores.append(r["baseline"] if action=="unchanged" else r["no_elo"])
        metrics[name]=summarize(scores)
    for name in ("linear","pfi"):
        metrics[name]["interventions"]=sum(r["decision"][name+"_action"]=="no_elo" for r in rows)
        metrics[name]["correct_intervention_sign"]=sum((r["decision"][name+"_action"]=="no_elo")==(r["observed_gain"]>0) for r in rows)
    return metrics

def evaluate_initial(memory):
    rows=[];skipped=[]
    for row in sorted(memory,key=lambda r:r["race_id"]):
        day=row["race_id"][:10]
        prior=[r for r in memory if r["race_id"][:10]<day]
        if len(prior)<MIN_TRAIN or len({r["race_id"][:10] for r in prior})<MIN_DAYS:
            skipped.append(row["race_id"]);continue
        rows.append({**row,"training_races":len(prior),"decision":decision(prior,row["fingerprint"])})
    return rows,skipped

def initial():
    data=read(OUT/"initial49_races.json")
    if len(data)!=49 or set(r["race_id"] for r in data)!=set(INITIAL_RACES):
        raise ValueError("Invalid initial sample")
    sources={r["race_id"]:r["source"] for r in read(SOURCE)["scored"]}
    objects,_=frozen();activation,bundle,_=activated()
    memory=[entry(r,sources[r["race_id"]],objects,activation,bundle) for r in sorted(data,key=lambda r:r["race_id"])]
    rows,skipped=evaluate_initial(memory)
    summary={"protocol":PROTOCOL,"memory_size":len(memory),"exploratory_races":len(rows),
             "warmup_excluded":len(skipped),"metrics":score_rows(rows),
             "limitations":["All 49 races were previously inspected to choose the action and features; walk-forward scores remain exploratory.",
                            "Oracle uses observed outcomes and is not attainable prediction evidence.",
                            "Only two interventions studied; local memory is a prototype, not proof of novelty.",
                            "Future testing uses fixed initial memory, no adaptive retraining or live candidate capture."]}
    dump(DEST/"memory.json",memory);dump(DEST/"exploratory_rows.json",rows)
    dump(DEST/"summary.json",summary)
    print(summary,flush=True)

def future():
    memory=read(DEST/"memory.json")
    if len(memory)!=49 or set(r["race_id"] for r in memory)!=set(INITIAL_RACES):raise ValueError("Invalid fixed initial memory")
    if read(DEST/"summary.json")["protocol"]!=__import__("json").loads(__import__("json").dumps(PROTOCOL)):
        raise ValueError("Protocol changed")
    scores=read(SOURCE)["scored"];objects,_=frozen();activation,bundle,_=activated()
    hist=History();cache={};rows=[];errors=[]
    for item in sorted(scores,key=lambda r:r["race_id"]):
        rid=item["race_id"];day=rid[:10]
        if day<CUTOFF or rid in INITIAL_RACES:continue
        try:
            path=Path(item["source"]);saved=read(path)
            if datetime.fromisoformat(saved["generated_at"]).date().isoformat()<CUTOFF:raise ValueError("Capture predates cutoff")
            if day not in cache:cache[day]=hist.day(day)
            race=diagnose(path,cache[day],objects)
            row=entry(race,path,objects,activation,bundle)
            rows.append({**row,"decision":decision(memory,row["fingerprint"])})
        except Exception as e:errors.append({"race_id":rid,"error":repr(e)})
    dump(DEST/"future_rows.json",rows)
    dump(DEST/"future_summary.json",{"protocol":PROTOCOL,"evaluated":len(rows),"errors":errors,
                                    "target_reached":len(rows)>=TARGET,"metrics":score_rows(rows),
                                    "promotion_allowed":False,"model_modified":False,
                                    "note":"Deterministic replay, prestart inputs, fixed initial memory; not independently archived live candidate forecasts."})
    if errors:raise SystemExit(1)

if __name__=="__main__":
    import sys
    if "--future" in sys.argv:future()
    else:initial()
