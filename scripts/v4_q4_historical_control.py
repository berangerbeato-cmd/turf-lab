"""Separate Q4 historical control: locked models and interventions, no new fitting.
Historical results are not original prestart captures. Never add to prospective cohort.
"""
import gc
import hashlib
import json
import math
from collections import Counter
from datetime import date,timedelta
from statistics import mean
from pathlib import Path
import numpy as np
from turf_lab.history_sync import History,read_gzip
from turf_lab.month_history import build_history,identity
from turf_lab.full_history_features import augment_continuous
from turf_lab.connections import augment_connections
from turf_lab.demographics_tandem import augment as demographics,candidate
from turf_lab.available_history_research import available_features
from turf_lab.v4_retrain_data import v4_rows
from turf_lab.v4_speed_data import dated_speed_features,append_speed
from turf_lab.v4_multi_features import derive,attach
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated,residual_dq
from turf_lab.v4_next_research import predict_dq,apply_context
from turf_lab.pilot import vector,active
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,INITIAL_RACES,read,softmax
from scripts.analyze_v4_opposition import scales,ranking_metrics,summarize,paired_interval
from scripts.v4_simplification_research import STATIC,DYNAMIC,changed_elo,apply_value,aggregate

DEST=OUT/"q4_historical_control"
START="2026-10-01"
END="2026-11-21"
PROTOCOL={"version":"q4_historical_control_1","date_from":START,"date_through":END,
          "training_through":"2025-12-31","previous_standard_test_through":"2026-09-30",
          "primary":"no_elo","primary_metric":"paired winner logloss",
          "candidates":STATIC,"dynamic":DYNAMIC,"selection":"all verified French harness races with single winner and unique official active top five",
          "no_fit_no_tuning":True,"no_automatic_promotion":True,"research_only":True,
          "prospective_cohort_unchanged":True,
          "limitations":["Historical control, not an independent original prestart forecast sample.",
                         "Outside original V4 training and standard test dates, but prior inspection by other analyses cannot be ruled out.",
                         "Features reconstructed from archives using past dates for outcome-derived signals; target field and declarations are final official records.",
                         "Original individual History Repair evidence is not available for this entire interval; all candidates use same archive-only 47-feature reconstruction.",
                         "Archive publication time and lagged gain availability at historical prediction time not proved.",
                         "No betting or profitability inference; only predictive statistical performance."]}

FIELDS=("numPmu","nom","nomMere","nomPere","idCheval","statut","ordreArrivee","incident","driver","entraineur","deferre","age","sexe","reductionKilometrique","tempsObtenu","handicapDistance","gainsParticipant")
def compact(r):
    return {**{k:r[k] for k in ("date","race_id","venue","country","start_type","distance_m","scheduled_start_ms")},
            "course":{"conditions":r.get("course",{}).get("conditions")},
            "participants":[{k:p.get(k) for k in FIELDS} for p in r["participants"]]}

def truth(r):
    slots={}
    for p in r["participants"]:
        rank=p.get("ordreArrivee")
        if p.get("statut")!="PARTANT" or not isinstance(rank,int) or isinstance(rank,bool) or not 1<=rank<=5:continue
        if str(p.get("incident") or "").startswith("DISQUALIFIE") or p.get("incident")=="DISTANCE":return None
        if rank in slots:return None
        slots[rank]=p["numPmu"]
    return [slots[i] for i in range(1,6)] if set(slots)==set(range(1,6)) and len(set(slots.values()))==5 else None

def load():
    hist=History();policy=read("config/full_history_protocol.json")
    records=[];coverage=[];targets={};excluded=Counter();hashes={}
    for rid,meta in sorted(hist.entries.items()):
        day=rid[:10]
        if day>=START or day[:7] in policy["excluded_months"] or rid in policy["excluded_races"]:continue
        r=read_gzip(meta["file"],meta["sha256"])
        if r["race_id"]!=rid or r["date"]!=day:raise ValueError("Archived race mismatch")
        if sum(p.get("ordreArrivee")==1 for p in r["participants"])!=1:continue
        records.append(compact(r))
    day=date.fromisoformat(START)
    while day<=date.fromisoformat(END):
        s=hist.day(day.isoformat())
        coverage.append({"date":day.isoformat(),"status":s["status"],"expected":s["expected"],"verified":len(s["records"]),"pending":len(s["pending"])})
        for r in s["records"]:
            rid=r["race_id"]
            if rid in INITIAL_RACES or rid in policy["excluded_races"]:raise ValueError("Unexpected overlap or excluded race")
            if sum(p.get("ordreArrivee")==1 for p in r["participants"])!=1:
                excluded["not_single_winner"]+=1;continue
            rec=compact(r);records.append(rec)
            t=truth(rec)
            if t is None:excluded["no_unique_active_top5"]+=1;continue
            if len({p["numPmu"] for p in rec["participants"]})!=len(rec["participants"]):
                raise ValueError("Duplicate runner number")
            targets[rid]=t
            hashes[rid]=hashlib.sha256(json.dumps(rec,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        day+=timedelta(days=1)
    if len({r["race_id"] for r in records})!=len(records):raise ValueError("Duplicate historical source")
    if not targets:raise ValueError("No verified new historical control races")
    dump(DEST/"source_manifest.json",{"protocol":PROTOCOL,"coverage":coverage,"excluded":dict(excluded),
        "history_records":len(records),"target_ids":sorted(targets),"target_sha256":hashes,
        "source_digest":hashlib.sha256(json.dumps(records,sort_keys=True,ensure_ascii=False).encode()).hexdigest()})
    return records,targets

def frames(records,targets):
    rows=build_history(records,lookback_days=60)
    for row in rows:
        for h in row["runners"]:h.pop("history",None)
    rows=augment_continuous(rows)
    cutoff=(date.fromisoformat(START)-timedelta(days=60)).isoformat()
    rows=[r for r in rows if r["date"]>=cutoff]
    rows=augment_connections(rows,records,window=30,strength=20,equipment_days=60)
    rows=candidate(demographics(rows,records,window=60,strength=20),"combined")
    rows=[r for r in rows if r["race_id"] in targets];gc.collect()
    if set(r["race_id"] for r in rows)!=set(targets):raise ValueError("Missing target")
    print("Archive-only base frames",len(rows),flush=True)
    rows,audit=available_features(records,rows,read("config/v4_full_training.json")["dq_prior_strength"])
    rows=v4_rows(rows)
    speed,sa=dated_speed_features([r for r in records if r["date"][:4]=="2026"],read("config/speed_v7_protocol.json"))
    rows,sc=append_speed(rows,speed)
    del speed;gc.collect()
    aux,aa=derive(rows,records);rows,ac=attach(rows,aux)
    if any(len(h["features"])!=47 for r in rows for h in r["runners"]):raise ValueError("Feature width")
    dump(DEST/"feature_audit.json",{"history":audit,"speed":sc,"auxiliary":aa,"attach":ac})
    return rows

def compare(row,truth_numbers,objects,activation,bundle):
    hs=active(row);nums=[h["number"] for h in hs];truthidx=[nums.index(n) for n in truth_numbers]
    win=objects["winner"];rank=objects["ranking"]
    x=np.asarray([vector(h["features"],win["model"]["transform"]) for h in hs])
    rx=np.asarray([vector(h["features"],{"mean":rank["mean"],"scale":rank["scale"]}) for h in hs])
    ww=np.asarray(win["model"]["weights"])/win["temperature"]
    rw=np.asarray(rank["coefficients"])/np.asarray(rank["temperatures"])[:,None]
    dq=predict_dq([row],bundle["disqualification"])[row["race_id"]]
    coef=activation["coefficient"];limit=bundle["quinte"]["shortlist_limit"]
    def evaluate(xx,rr,w,rw):
        base=dict(zip(nums,softmax(xx@w).tolist()))
        p,_=apply_context(base,row["venue"],row["start_type"],row["distance_m"],bundle["race_context"])
        p=residual_dq(p,dq,coef)
        pp=np.array([p[n] for n in nums]);i=truthidx[0]
        if not np.isclose(pp.sum(),1):raise ValueError("Probability normalization")
        m={"winner_logloss":-math.log(max(1e-300,pp[i])),"winner_brier":float(sum((v-int(j==i))**2 for j,v in enumerate(pp))),
           "winner_top1":int(np.argmax(pp)==i)}
        rankmetrics,_=ranking_metrics(rw@rr.T,truthidx,limit)
        return {**m,**rankmetrics}
    metrics={name:evaluate(x,rx,ww*scales(mask),rw*scales(mask)) for name,mask in STATIC.items()}
    new,diag=changed_elo({"horses":[{"frozen_features":h["features"]} for h in hs]},x,ww)
    transform=win["model"]["transform"]
    for name,value in new.items():
        metrics[name]=evaluate(apply_value(x,value,transform["mean"],transform["scale"]),
                                apply_value(rx,value,rank["mean"],rank["scale"]),ww,rw)
    return {"race_id":row["race_id"],"metrics":metrics,"diagnostics":diag}

def run():
    if (DEST/"summary.json").exists():raise ValueError("Control already evaluated; no repeated selection")
    records,targets=load()
    print("Historical records",len(records),"new target races",len(targets),flush=True)
    rows=frames(records,targets)
    del records;gc.collect()
    objects,_=frozen();activation,bundle,_=activated()
    results=[]
    for row in sorted(rows,key=lambda r:r["race_id"]):
        results.append(compare(row,targets[row["race_id"]],objects,activation,bundle))
        if len(results)%100==0:print("Completed",len(results),flush=True)
    summary={"protocol":PROTOCOL,"evaluated":len(results),"results":aggregate(results),
             "model_modified":False,"promotion_allowed":False}
    dump(DEST/"races.json",results);dump(DEST/"summary.json",summary)
    print("Q4 historical control complete",len(results),flush=True)

if __name__=="__main__":run()
