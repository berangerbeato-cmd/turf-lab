"""Locked two-head V5 candidate, not operational. Historical parity check."""
import hashlib
import gc
import math
from pathlib import Path
from statistics import mean
import numpy as np
from turf_lab.pilot import active
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.stage_ranking import strengths
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read,softmax
from scripts.analyze_v4_errors_phase2 import joint_best
import scripts.v4_competitive_interaction_field as cif
import scripts.v4_contextual_elo as ce
import scripts.v4_q4_historical_control as q4
import scripts.v4_interactions_lot1 as l1
import scripts.v4_dynamics_genesis_lot2 as l2
import scripts.v4_synergy_superposition_lot3 as l3
from scripts.v5_consolidation_research import aligned,compare
DEST=OUT/"v5_experimental_validation"
CONFIG="config/v5_experimental_architecture.json"

def load_synergy(lock):
    cfg=read(CONFIG);p=Path(cfg["synergy"]["path"]);raw=p.read_bytes()
    blob=hashlib.sha1(("blob "+str(len(raw))+"\0").encode()+raw).hexdigest()
    if blob!=cfg["synergy"]["git_blob_sha"]:raise ValueError("Synergy lock changed")
    m=read(p)
    if m["v4_model_hashes"]!=lock["three_new_models_sha256"]:raise ValueError("Base model changed")
    return cfg,m

def candidate(r,row,a,b,synergy,bundle):
    ia=aligned(r,row,a);ib=aligned(r,row,b);n=len(ia)
    mat=np.asarray(a["rank2"])[np.ix_(ia,ia)]
    counts=np.asarray(a["counts"])[np.ix_(ia,ia)]
    if not np.allclose(mat[counts>0],0) or not np.allclose(mat,-mat.T):raise ValueError("Latent overlap")
    h=mat.sum(axis=1)/max(1,n-1)
    g=ce.center(np.asarray(b["signals"]["genesis_sparse"])[ib])
    x=l3.normalize(l3.design(r["raw"]),np.asarray(synergy["mean"]),np.asarray(synergy["scale"]))
    stage=l3.adjust(r["stage"],x,synergy["models"]["rank"]["synergy64"])+h
    p=softmax(r["win"]+h+g)
    best,_=joint_best(strengths(stage,[1]*5),bundle["quinte"]["shortlist_limit"])
    if not np.isclose(p.sum(),1.) or not np.isfinite(stage).all():raise ValueError("Invalid prediction")
    return {"p":p.tolist(),"stage":stage.tolist(),"top5":[r["numbers"][i] for i in best]}

def run():
    if (DEST/"summary.json").exists():return
    q4.DEST=DEST/"reconstruction";records,targets=q4.load();q4_ids=set(targets)
    for r in records:
        if cif.SPLIT<=r["date"]<cif.SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    objects,lock=frozen();activation,bundle,_=activated();cfg,synergy=load_synergy(lock)
    a,fits=l1.snapshots(records,targets,fit_specs={"rank2":l1.FITS["rank2"]},boundaries=(cif.SPLIT,cif.SECOND))
    for s in a.values():
        for k in ("recent","distance","venue","edges","support"):s.pop(k,None)
    gc.collect()
    b,audit=l2.snapshots(records,targets)
    for s in b.values():
        s["signals"]={"genesis_sparse":s["signals"]["genesis_sparse"]}
        for k in ("edges","counts","support"):s.pop(k,None)
    q4.START=cif.START
    rows=q4.frames(records,targets);del records;gc.collect()
    scored=[]
    for i,row in enumerate(rows):
        rid=row["race_id"];r=l3.pack(row,targets[rid],objects,activation,bundle)
        best,_=joint_best(strengths(r["stage"],[1]*5),bundle["quinte"]["shortlist_limit"])
        base={"p":r["base"].tolist(),"stage":r["stage"].tolist(),"top5":[r["numbers"][i] for i in best]}
        cand=candidate(r,row,a.pop(rid),b.pop(rid),synergy,bundle)
        scored.append({"race_id":rid,"metrics":ce.metrics({"numbers":r["numbers"],"predictions":{"baseline":base,"v5":cand}},targets[rid])})
        if (i+1)%500==0:print("V5 validated",i+1,flush=True)
    ref=read(OUT/"v5_consolidation"/"summary.json");results={};reproduction=[]
    for key,rs in (("third_quarter",[r for r in scored if r["race_id"][:10]<cif.SECOND]),("october_november",[r for r in scored if r["race_id"] in q4_ids])):
        b0=compare(rs,"baseline","baseline");v=compare(rs,"v5","baseline")
        for metric,model in (("winner_logloss","neptune+genesis"),("ordered_logloss","neptune+synergy_rank")):
            old=ref[key]["metrics"][model][metric];diff=v[metric]-old
            reproduction.append({"period":key,"metric":metric,"difference":diff,"tolerance":1e-6})
            if abs(diff)>1e-6:raise ValueError("Candidate reproduction mismatch")
        results[key]={"races":len(rs),"baseline":b0,"v5":v}
    dump(DEST/"rows.json",scored)
    dump(DEST/"summary.json",{"config":cfg,"evaluated":len(scored),"fits":fits,"lineage":audit,
      "reproduction":reproduction,"v4_model_hashes":lock["three_new_models_sha256"],**results,
      "prospective_enabled":False,"model_modified":False})
if __name__=="__main__":run()
