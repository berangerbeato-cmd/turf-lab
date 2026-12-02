"""Research-only Elo reconstruction and matched archive/capture diagnostic.
Never writes original forecasts, production models or the scientific cohort.
The previously inspected samples are diagnostic, NOT new independent validation.
"""
import gc
import json
import math
from collections import defaultdict, Counter
from datetime import date,timedelta
from itertools import groupby
from statistics import mean
import numpy as np
from turf_lab.history_sync import History
from turf_lab.month_history import identity
from turf_lab.full_history_features import is_dq
from turf_lab.pilot import vector,active
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated,residual_dq
from turf_lab.v4_next_research import predict_dq,apply_context
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,INITIAL_RACES,read,softmax
from scripts.analyze_v4_opposition import ranking_metrics,summarize,paired_interval
from scripts.v4_simplification_research import apply_value
import scripts.v4_q4_historical_control as q4

DEST=OUT/"elo_chronology"
ORIGINAL=q4.DEST
HALF_LIVES={"original":None,"decay_180":180,"decay_365":365}
PROTOCOL={"version":"elo_chronology_diagnostic_1",
 "samples":["previously inspected Q4 1000","matched reconstructed initial 49","original captured initial 49"],
 "half_lives_days":HALF_LIVES,"k":32,"scale":400,
 "update":"pairwise classified finishes; tied ranks count half; exclude DQ; accumulate all same-day deltas after emitting all target features",
 "decay":"absolute rating decays toward zero from last classified update, before computing every expected pairwise outcome",
 "no_fit_no_tuning":True,"research_only":True,"model_modified":False,"no_automatic_promotion":True,
 "limitations":["Both samples already inspected; descriptive diagnostic, not validation.",
 "Target field, equipment and archive publication dates are retrospective. Archive-only History Repair differs from original live capture.",
 "Only Elo input to winner and rank scores changes; dependent driver/trainer residual and DQ coefficients stay frozen.",
 "Existing coefficient scale retained; no retraining or selected half-life for production.",
 "No retrospective forecast counts toward prospective cohort."]}

def classified(p):
    rank=p.get("ordreArrivee")
    return p.get("statut")=="PARTANT" and not is_dq(p) and isinstance(rank,int) and not isinstance(rank,bool) and rank>0

def chronological(records,target_ids,half_life):
    rating=defaultdict(float);last={};counts=Counter();out={}
    for day,group in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        batch=list(group);today=date.fromisoformat(day)
        def value(h):
            if half_life is None or h not in last:return rating[h]
            elapsed=(today-last[h]).days
            if elapsed<0:raise ValueError("Nonchronological rating")
            return rating[h]*2**(-elapsed/half_life)
        delta=defaultdict(float);updated=set();increments=Counter()
        for race in batch:
            eligible=[p for p in race["participants"] if p.get("statut")=="PARTANT"]
            ids={p["numPmu"]:identity(p) for p in eligible}
            if len(set(ids.values()))!=len(ids):raise ValueError("Duplicate horse")
            v={n:value(h) for n,h in ids.items()}
            if race["race_id"] in target_ids:
                avg=mean(v.values())
                out[race["race_id"]]={n:{"elo":(v[n]-avg)/400.,
                    "classified_starts":counts[h],
                    "days_since_update":(today-last[h]).days if h in last else None}
                    for n,h in ids.items()}
            ordered=[p for p in eligible if classified(p)]
            for p in ordered:
                n=p["numPmu"];h=ids[n];updated.add(h);increments[h]+=1
                for other in ordered:
                    m=other["numPmu"]
                    if n==m:continue
                    a=p["ordreArrivee"];b=other["ordreArrivee"]
                    observed=1. if a<b else .5 if a==b else 0.
                    expected=1/(1+10**((v[m]-v[n])/400.))
                    delta[h]+=32*(observed-expected)/max(1,len(ordered)-1)
        counts.update(increments)
        for h in updated:
            rating[h]=value(h)+delta[h];last[h]=today
    if set(out)!=set(target_ids):raise ValueError("Missing Elo target")
    return out

def load():
    # Reuse the fixed Q4 source loader but redirect all generated files.
    q4.DEST=DEST/"reconstruction"
    records,targets=q4.load()
    old=read(ORIGINAL/"source_manifest.json")
    now=read(q4.DEST/"source_manifest.json")
    if old["source_digest"]!=now["source_digest"] or set(old["target_ids"])!=set(targets):
        raise ValueError("Q4 historical inputs changed")
    q4_ids=set(targets)
    hist=History();day=date.fromisoformat(q4.END)+timedelta(days=1)
    initial=set(INITIAL_RACES)
    while day<=date.fromisoformat(max(INITIAL_RACES)[:10]):
        state=hist.day(day.isoformat())
        for record in state["records"]:
            if sum(p.get("ordreArrivee")==1 for p in record["participants"])!=1:continue
            r=q4.compact(record);records.append(r)
            if r["race_id"] in initial:
                t=q4.truth(r)
                if t is None:raise ValueError("Initial matched result no longer unique")
                targets[r["race_id"]]=t
        day+=timedelta(days=1)
    if set(targets)!=q4_ids|initial or len({r["race_id"] for r in records})!=len(records):
        raise ValueError("Matched source mismatch")
    return records,targets,q4_ids

def summary(rows,names):
    result={}
    for name in names:
        pair=[{"race_id":r["race_id"],"baseline":r["metrics"]["original"],"candidate":r["metrics"][name]} for r in rows]
        m=summarize([r["candidate"] for r in pair])
        m.update(delta=mean(r["candidate"]["winner_logloss"]-r["baseline"]["winner_logloss"] for r in pair),
                 day_bootstrap_95=paired_interval(pair))
        result[name]=m
    return result

def compare(row,truth,elo,objects,activation,bundle):
    hs=active(row);nums=[h["number"] for h in hs];idx=[nums.index(n) for n in truth]
    win=objects["winner"];rank=objects["ranking"];tr=win["model"]["transform"]
    x=np.asarray([vector(h["features"],tr) for h in hs])
    rx=np.asarray([vector(h["features"],{"mean":rank["mean"],"scale":rank["scale"]}) for h in hs])
    ww=np.asarray(win["model"]["weights"])/win["temperature"]
    rw=np.asarray(rank["coefficients"])/np.asarray(rank["temperatures"])[:,None]
    dq=predict_dq([row],bundle["disqualification"])[row["race_id"]]
    original=np.array([h["features"][5] for h in hs])
    ref=np.array([elo["original"][n]["elo"] for n in nums])
    if not np.allclose(original,ref,rtol=0,atol=1e-9):raise ValueError("Original Elo chronological replay mismatch "+row["race_id"])
    def evaluate(xx,rr,w,rw):
        base=dict(zip(nums,softmax(xx@w).tolist()))
        p,_=apply_context(base,row["venue"],row["start_type"],row["distance_m"],bundle["race_context"])
        p=residual_dq(p,dq,activation["coefficient"]);pp=np.array([p[n] for n in nums]);i=idx[0]
        m={"winner_logloss":-math.log(max(1e-300,pp[i])),"winner_brier":float(sum((v-int(j==i))**2 for j,v in enumerate(pp))),"winner_top1":int(np.argmax(pp)==i)}
        rm,_=ranking_metrics(rw@rr.T,idx,bundle["quinte"]["shortlist_limit"])
        return {**m,**rm}
    metrics={"original":evaluate(x,rx,ww,rw)}
    w=ww.copy();r=rw.copy();w[[5,52]]=0;r[:,[5,52]]=0
    metrics["no_elo"]=evaluate(x,rx,w,r)
    for name in HALF_LIVES:
        if name=="original":continue
        v=np.array([elo[name][n]["elo"] for n in nums])
        metrics[name]=evaluate(apply_value(x,v,tr["mean"],tr["scale"]),apply_value(rx,v,rank["mean"],rank["scale"]),ww,rw)
    return {"race_id":row["race_id"],"metrics":metrics,"context":{"field_size":len(nums),
           "venue":row["venue"],"start_type":row["start_type"],"distance_m":row["distance_m"],
           "elo_sd":float(original.std()),"mean_log_classified":mean(h["features"][6] for h in hs),
           "mean_reliability":mean(h["features"][46] for h in hs)}}

def run():
    if (DEST/"summary.json").exists():raise ValueError("Diagnostic already archived")
    records,targets,q4_ids=load()
    print("Matched targets",len(targets),flush=True)
    elos={n:chronological(records,targets,h) for n,h in HALF_LIVES.items()}
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,_=frozen();activation,bundle,_=activated()
    original_rows=read(OUT/"initial49_races.json")
    captured={r["race_id"]:r for r in original_rows}
    initial_metrics={r["race_id"]:r["metrics"] for r in read(OUT/"simplification/exploratory_rows.json")}
    controls=[];matched=[]
    for row in sorted(rows,key=lambda r:r["race_id"]):
        rid=row["race_id"];r=compare(row,targets[rid],{k:v[rid] for k,v in elos.items()},objects,activation,bundle)
        if rid in q4_ids:controls.append(r);continue
        prev=captured[rid];by={h["number"]:h for h in prev["horses"]}
        hs=active(row)
        if set(by)!={h["number"] for h in hs} or prev["real_top5"]!=targets[rid]:raise ValueError("Original matched field mismatch")
        if any(by[h["number"]]["name"]!=h["name"] for h in hs):raise ValueError("Matched names differ")
        changes=[]
        for i in range(47):
            n=0
            for h in hs:
                a=by[h["number"]]["frozen_features"][i];b=h["features"][i]
                n+=int((a is None)!=(b is None) or (a is not None and b is not None and abs(a-b)>1e-8))
            changes.append(n)
        r["capture_feature_changes"]=changes
        r["capture_no_elo_delta"]=initial_metrics[rid]["no_elo"]["winner_logloss"]-initial_metrics[rid]["baseline"]["winner_logloss"]
        r["archive_no_elo_delta"]=r["metrics"]["no_elo"]["winner_logloss"]-r["metrics"]["original"]["winner_logloss"]
        matched.append(r)
    old=read(ORIGINAL/"summary.json")["results"]["metrics"]
    q=summary(controls,["original","no_elo","decay_180","decay_365"])
    if not math.isclose(q["original"]["winner_logloss"],old["baseline"]["winner_logloss"],abs_tol=1e-9):raise ValueError("Historical reference failed reproduction")
    if not math.isclose(q["no_elo"]["winner_logloss"],old["no_elo"]["winner_logloss"],abs_tol=1e-9):raise ValueError("Historical ablation failed reproduction")
    report={"protocol":PROTOCOL,"historical":q,"matched_reconstructed":summary(matched,["original","no_elo","decay_180","decay_365"]),
       "matched_original_vs_archive":{"races":len(matched),
       "original_mean_no_elo_delta":mean(r["capture_no_elo_delta"] for r in matched),
       "archive_mean_no_elo_delta":mean(r["archive_no_elo_delta"] for r in matched),
       "changed_horse_features_by_index":np.sum([r["capture_feature_changes"] for r in matched],axis=0).tolist(),
       "matched_active_horses":sum(r["context"]["field_size"] for r in matched)},
       "context_means":{name:{k:mean(r["context"][k] for r in group) for k in ("field_size","elo_sd","mean_log_classified","mean_reliability")} for name,group in (("q4",controls),("matched",matched))},
       "model_modified":False,"promotion_allowed":False}
    dump(DEST/"rows.json",controls+matched);dump(DEST/"summary.json",report)
    print("Elo chronological diagnostic completed",len(controls),len(matched),flush=True)

if __name__=="__main__":run()
