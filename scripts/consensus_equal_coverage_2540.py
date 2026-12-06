"""Research-only historical replication of the frozen prospective A/B/C protocol."""
import gc
import math
from statistics import mean
from scripts.v5_prospective import *
from scripts.v4_consensus_prospective import compose_pilot, analyze, summary, self_test, PROTOCOL
from scripts.analyze_v4_errors import OUT
from scripts.analyze_v4_opposition import paired_interval
import scripts.v4_competitive_interaction_field as cif
import scripts.v4_q4_historical_control as q4

DEST=OUT/"consensus_equal_coverage_2540"

def evaluate(rows):
    out=summary(rows)
    for k in ("3","4","5"):
        for category,group in (("all",rows),("one_slot",[r for r in rows if r["coverage"][k]["one_slot"]])):
            if not group:continue
            res=out["coverage"][k][category]
            res["paired_coverage_differences"]={}
            for candidate,baseline in (("C","A"),("B","A"),("C","B")):
                results=[(r["coverage"][k][candidate+"_coverage"],r["coverage"][k][baseline+"_coverage"]) for r in group]
                pairs=[{"race_id":r["race_id"],"candidate":{"winner_logloss":a},"baseline":{"winner_logloss":b}} for r,(a,b) in zip(group,results)]
                res["paired_coverage_differences"][candidate+"_minus_"+baseline]={
                    "delta_rate":mean(a-b for a,b in results),"candidate_only":sum(a>b for a,b in results),
                    "baseline_only":sum(a<b for a,b in results),"day_cluster_ci95":paired_interval(pairs)}
    return out

def run():
    if (DEST/"summary.json").exists():raise ValueError("Existing immutable study report")
    self_test()
    q4.DEST=DEST/"reconstruction"
    records,targets=q4.load();q4_ids=set(targets)
    for row in records:
        if cif.SPLIT<=row["date"]<cif.SECOND and sum(p.get("statut")=="PARTANT" for p in row["participants"])>=6:
            t=q4.truth(row)
            if t is not None:targets[row["race_id"]]=t
    if len(targets)!=2540 or len(q4_ids)!=1000:raise ValueError("Historical cohort count differs from reference")
    objects,lock=frozen();activation,bundle,_=activated()
    _,synergy=load_synergy(lock);equipment=load_equipment(lock)
    a,fits=l1.snapshots(records,targets,fit_specs={"neptune":(1,1000,False)},boundaries=(cif.SPLIT,cif.SECOND))
    if len(fits)!=2 or any(f["status"]!="CONVERGED" for f in fits):raise ValueError("NEPTUNE convergence failed")
    dump(DEST/"fit_audit.json",fits)
    for v in a.values():
        v["latent"]=v.pop("neptune")
        for k in ("recent","distance","venue","edges","support"):v.pop(k,None)
    gc.collect()
    b,lineage=l2.snapshots(records,targets)
    for v in b.values():
        v["signals"]={"genesis_sparse":v["signals"]["genesis_sparse"]}
        for k in ("edges","counts","support"):v.pop(k,None)
    gc.collect()
    e,equipment_audit=eq.snapshots(records,targets)
    q4.START=cif.START
    rows=q4.frames(records,targets);del records;gc.collect()
    scored=[]
    for i,row in enumerate(rows):
        rid=row["race_id"];truth=targets[rid]
        r=l3.pack(row,truth,objects,activation,bundle)
        ix,_=joint_best(strengths(r["stage"],[1]*5),bundle["quinte"]["shortlist_limit"])
        baseline={"top5":{"numbers":[r["numbers"][j] for j in ix]}}
        pred=compose_pilot(r,row,a.pop(rid),b.pop(rid),e.pop(rid),synergy,equipment,bundle,baseline)
        scored.append({"race_id":rid,**analyze(pred,truth)})
        if (i+1)%100==0:print("Equal coverage evaluated",i+1,flush=True)
    if {r["race_id"] for r in scored}!=set(targets) or len(scored)!=len(targets):raise ValueError("Missing or duplicate targets")
    third=[r for r in scored if r["race_id"][:10]<cif.SECOND]
    fourth=[r for r in scored if r["race_id"] in q4_ids]
    old=read(OUT/"v5_equipment_neptune_final"/"summary.json")
    audit=[]
    for label,rs in (("third_quarter",third),("october_november",fourth)):
        if len(rs)!=old[label]["races"]:raise ValueError("Reference cohort size mismatch")
        for model,reference_model,keys in (("baseline","baseline",("winner_logloss","ordered_logloss")),("v5","v5_1000_all",("winner_logloss",))):
            for key in keys:
                val=mean(r["metrics"][model][key] for r in rs)
                ref=old[label]["metrics"][reference_model][key]
                audit.append({"period":label,"model":model,"metric":key,"delta":val-ref,"passed":abs(val-ref)<=1e-6})
    dump(DEST/"reference_audit.json",audit)
    if not all(x["passed"] for x in audit):raise ValueError("Historical reference parity failure")
    dump(DEST/"rows.json",scored)
    dump(DEST/"summary.json",{"status":"HISTORICAL_RESEARCH_ONLY","protocol":PROTOCOL,
       "historical_period":"2026-07-01 to 2026-11-21","evaluated":len(scored),
       "limitations":["Both historical periods previously examined; no prospective claims",
           "Historical NEPTUNE cutoff July 1 and October 1; current V5 formula, not retrospective live forecasts",
           "Equal counts are not proof of equivalent payouts or profitability",
           "Intervals descriptive; no automatic promotion"],
       "reference_audit":audit,"overall":evaluate(scored),"third_quarter":evaluate(third),
       "october_november":evaluate(fourth),"recommendations_allowed":False,"model_modified":False})
    print("Completed equal coverage",len(scored),flush=True)

if __name__=="__main__":run()
