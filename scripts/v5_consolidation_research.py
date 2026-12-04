"""Research-only consolidation of five pre-existing candidate blocks.
All 32 subsets, with frozen individual coefficients and no refitting on checks.
"""
import gc
import math
from itertools import combinations
from statistics import mean
import numpy as np
from turf_lab.pilot import active
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.stage_ranking import strengths
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read,softmax
from scripts.analyze_v4_errors_phase2 import joint_best
from scripts.analyze_v4_opposition import paired_interval
import scripts.v4_competitive_interaction_field as cif
import scripts.v4_contextual_elo as ce
import scripts.v4_q4_historical_control as q4
import scripts.v4_interactions_lot1 as l1
import scripts.v4_dynamics_genesis_lot2 as l2
import scripts.v4_synergy_superposition_lot3 as l3
import scripts.v4_transfer_metabolism_wasserstein_lot5 as l5

DEST=OUT/"v5_consolidation"
BLOCKS=("cif","neptune","genesis","synergy_rank","temporal")
SUBSETS=[tuple(c) for n in range(6) for c in combinations(BLOCKS,n)]
def label(s):return "+".join(s) if s else "baseline"
NAMES=[label(s) for s in SUBSETS]
CORE=("cif","neptune","genesis","synergy_rank")
PROTOCOL={"version":"v5_consolidation_1_1","blocks":BLOCKS,"subsets":NAMES,
 "check_periods":[["2026-07-01","2026-09-30"],["2026-10-01","2026-11-21"]],
 "combination":"Add original fixed log-score corrections, always computed relative to frozen V4. No sequential rescaling or refitting; DQ and context modules unchanged.",
 "cif_neptune":"direct observed edges and rank-at-most-2 latent missing edges, same fit/seed/100 iteration cap as lot1; no overlap",
 "genesis":"lot2 genesis_sparse, at most five prior classified days",
 "synergy_rank":"frozen lot3 synergy64 rank head only; winner head unchanged",
 "temporal":"frozen lot5 temporal_combined, both heads; secondary candidate",
 "primary":"core four blocks versus V4, plus versus full five blocks; leave-one-out ablations and all subsets exploratory",
 "reference_reproduction":"Absolute tolerance 1e-8 for deterministic references, 1e-6 only for iteratively reconstructed NEPTUNE aggregate losses; record actual differences and fail beyond tolerance.",
 "validation":"No candidate selection or automatic promotion. Nominal paired day-bootstrap 95% intervals; all checks previously inspected.",
 "limitations":["Archive reconstruction with final declarations, not original prestart captures.",
 "NEPTUNE optimizer may stop at iteration cap; no convergence claim.",
 "Lots 3 and 5 trained on H1; checks reused across experiments, not independent holdout.",
 "Fixed additive composition may double-count signals; ablations explicitly test this.",
 "SYNERGY restricted to ranking because winner improvement was inconclusive.",
 "No odds, stakes, profitability or production changes."],"research_only":True}

def aligned(r,row,s):
    hs=active(row);nums=r["numbers"]
    if set(nums)!=set(s["numbers"]):raise ValueError("Field mismatch")
    idx=[s["numbers"].index(n) for n in nums]
    if any(h["horse_id"]!=s["identities"][i] for h,i in zip(hs,idx)):
        raise ValueError("Identity mismatch")
    if not np.allclose([h["features"][5] for h in hs],np.asarray(s["elo"])[idx],rtol=0,atol=1e-8):
        raise ValueError("Elo mismatch")
    return idx

def corrections(r,row,a,b,c,synergy,temporal):
    ia=aligned(r,row,a);ib=aligned(r,row,b);ic=aligned(r,row,c)
    n=len(ia);direct=np.asarray(a["edges"])[np.ix_(ia,ia)]
    latent=np.asarray(a["rank2"])[np.ix_(ia,ia)]
    count=np.asarray(a["counts"])[np.ix_(ia,ia)]
    if not np.allclose(latent[count>0],0) or not np.allclose(latent,-latent.T):
        raise ValueError("Latent overlap/asymmetry")
    d=direct.sum(axis=1)/max(1,n-1);h=latent.sum(axis=1)/max(1,n-1)
    g=ce.center(np.asarray(b["signals"]["genesis_sparse"])[ib])
    base=r["stage"];w=r["win"]
    x=l3.normalize(l3.design(r["raw"]),np.asarray(synergy["mean"]),np.asarray(synergy["scale"]))
    rank=l3.adjust(base,x,synergy["models"]["rank"]["synergy64"])-base
    tx=(np.asarray(c["x"])[ic]-np.asarray(temporal["mean"]))/np.asarray(temporal["scale"])
    def delta(kind,base):
        m=temporal["models"][kind]["temporal_combined"]
        beta=np.asarray(m["beta"]);return beta[0]*base+tx[:,m["columns"]]@beta[1:]
    return {"cif":(d,d),"neptune":(h,h),"genesis":(g,g),
            "synergy_rank":(np.zeros(n),rank),"temporal":(delta("winner",w),delta("rank",base))}

def score_subsets(r,adjustments,bundle):
    nums=r["numbers"];out={}
    # SYNERGY has no winner correction. Cache identical winner/ordering subsets if possible.
    for s in SUBSETS:
        w=r["win"].copy();stage=r["stage"].copy()
        for name in s:
            dw,dr=adjustments[name];w+=dw;stage+=dr
        p=r["base"] if not s or s==("synergy_rank",) else softmax(w)
        if not np.isclose(p.sum(),1.) or not np.isfinite(stage).all():raise ValueError("Invalid prediction")
        best,_=joint_best(strengths(stage,[1]*5),bundle["quinte"]["shortlist_limit"])
        out[label(s)]={"p":p.tolist(),"stage":stage.tolist(),"top5":[nums[i] for i in best]}
    return {"numbers":nums,"predictions":out}

def compare(rows,name,ref):
    m=[r["metrics"][name] for r in rows]
    result={k:mean(x[k] for x in m) for k in ("winner_logloss","winner_brier","ordered_logloss","top5_overlap")}
    for k in ("winner_top1","top5_exact"):result[k]=sum(x[k] for x in m)
    for k in ("winner_logloss","ordered_logloss"):
        pairs=[{"race_id":r["race_id"],"baseline":{"winner_logloss":r["metrics"][ref][k]},
               "candidate":{"winner_logloss":r["metrics"][name][k]}} for r in rows]
        result[k+"_delta"]=mean(p["candidate"]["winner_logloss"]-p["baseline"]["winner_logloss"] for p in pairs)
        result[k+"_ci95"]=paired_interval(pairs)
    return result

def report(rows):
    full=label(BLOCKS);core=label(CORE)
    return {"races":len(rows),"metrics":{n:compare(rows,n,"baseline") for n in NAMES},
       "incremental_temporal":compare(rows,full,core),
       "ablation_core":{b:compare(rows,core,label(tuple(k for k in CORE if k!=b))) for b in CORE},
       "ablation_full":{b:compare(rows,full,label(tuple(k for k in BLOCKS if k!=b))) for b in BLOCKS}}

def verify_references(rs,key):
    refs=[("interactions_lot1","baseline","baseline",("winner_logloss","ordered_logloss")),
          ("interactions_lot1","cif","linear_pair",("winner_logloss","ordered_logloss")),
          ("interactions_lot1","cif+neptune","rank2",("winner_logloss","ordered_logloss")),
          ("dynamics_genesis_lot2","genesis","genesis_sparse",("winner_logloss","ordered_logloss")),
          ("synergy_superposition_lot3","synergy_rank","synergy64",("ordered_logloss",)),
          ("transfer_metabolism_wasserstein_lot5","temporal","temporal_combined",("winner_logloss","ordered_logloss"))]
    audit=[]
    for folder,name,ref,ks in refs:
        old=read(OUT/folder/"summary.json")[key]["metrics"][ref]
        for k in ks:
            value=mean(r["metrics"][name][k] for r in rs)
            tol=1e-6 if name=="cif+neptune" else 1e-8
            audit.append({"module":name,"metric":k,"observed":value,"reference":old[k],"difference":value-old[k],"tolerance":tol,"passed":math.isclose(value,old[k],rel_tol=0,abs_tol=tol)})
    return audit

def run():
    if (DEST/"summary.json").exists():return
    q4.DEST=DEST/"reconstruction";records,targets=q4.load();q4_ids=set(targets)
    for r in records:
        if cif.START<=r["date"]<cif.SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    check={k:v for k,v in targets.items() if k[:10]>=cif.SPLIT}
    synergy=read(OUT/"synergy_superposition_lot3"/"fit_lock.json")
    temporal=read(OUT/"transfer_metabolism_wasserstein_lot5"/"fit_lock.json")
    train_ids={k for k in targets if k[:10]<cif.SPLIT}
    objects,lock=frozen();activation,bundle,_=activated()
    for model in (synergy,temporal):
        if set(model["train_ids"])!=train_ids or model["v4_model_hashes"]!=lock["three_new_models_sha256"]:
            raise ValueError("Frozen fit provenance mismatch")
        if not model["fit_before_check_scoring"]:raise ValueError("Fit chronology")
    dump(DEST/"protocol_lock.json",{"protocol":PROTOCOL,"train_ids":sorted(train_ids),"check_ids":sorted(check),
          "v4_model_hashes":lock["three_new_models_sha256"]})
    a,fits=l1.snapshots(records,check,fit_specs={"rank2":l1.FITS["rank2"]},boundaries=(cif.SPLIT,cif.SECOND))
    dump(DEST/"neptune_fit_audit.json",fits)
    # Discard unused matrices to reduce peak memory.
    for s in a.values():
        for k in ("recent","distance","venue","support"):s.pop(k,None)
    gc.collect()
    b,audit=l2.snapshots(records,check)
    for s in b.values():
        s["signals"]={"genesis_sparse":s["signals"]["genesis_sparse"]}
        for k in ("edges","counts","support"):s.pop(k,None)
    gc.collect()
    c,audit5=l5.snapshot(records,check)
    q4.START=cif.START
    rows=q4.frames(records,check);del records;gc.collect()
    scored=[]
    for i,row in enumerate(rows):
        rid=row["race_id"];r=l3.pack(row,check[rid],objects,activation,bundle)
        adj=corrections(r,row,a.pop(rid),b.pop(rid),c.pop(rid),synergy,temporal)
        pred=score_subsets(r,adj,bundle)
        scored.append({"race_id":rid,"metrics":ce.metrics(pred,check[rid])})
        if (i+1)%100==0:print("Consolidation evaluated",i+1,flush=True)
    third=[r for r in scored if r["race_id"][:10]<cif.SECOND];fourth=[r for r in scored if r["race_id"] in q4_ids]
    dump(DEST/"rows.json",scored)
    checks={k:verify_references(rs,k) for rs,k in [(third,"third_quarter"),(fourth,"october_november")]}
    dump(DEST/"reference_audit.json",checks)
    if not all(x["passed"] for group in checks.values() for x in group):
        raise ValueError("Reference reproduction failed: "+str([x for group in checks.values() for x in group if not x["passed"]]))
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"evaluated":len(scored),"configurations":len(NAMES),
         "neptune_fits":fits,"lineage_audit":audit,"temporal_audit":audit5,
         "third_quarter":report(third),"october_november":report(fourth),
         "model_modified":False,"promotion_allowed":False})

if __name__=="__main__":run()
