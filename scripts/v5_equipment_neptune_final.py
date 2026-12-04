"""Research only: cross frozen V5 architecture with equipment blocks and NEPTUNE iteration budgets."""
import gc
import hashlib
from pathlib import Path
from statistics import mean
import numpy as np
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.stage_ranking import strengths
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read,softmax
from scripts.analyze_v4_errors_phase2 import joint_best
from scripts.v5_consolidation_research import aligned,compare
from scripts.v5_experimental_validation import load_synergy
import scripts.v4_competitive_interaction_field as cif
import scripts.v4_contextual_elo as ce
import scripts.v4_q4_historical_control as q4
import scripts.v4_interactions_lot1 as l1
import scripts.v4_dynamics_genesis_lot2 as l2
import scripts.v4_synergy_superposition_lot3 as l3
import scripts.v4_equipment_research as eq

DEST=OUT/"v5_equipment_neptune_final"
BUDGETS={"rank2_100":(1,100,False),"rank2_1000":(1,1000,False)}
EQUIP=("none","career","all")
NAMES=("baseline","v4_career","v4_all")+tuple("v5_"+str(b)+"_"+e for b in (100,1000) for e in EQUIP)
PROTOCOL={"version":"v5_equipment_neptune_final_1","status":"research_only",
 "neptune":"Same rank-two skew bilinear objective, seed, regularization, solver and tolerance; compare original 100 iterations to max 1000. Solver termination is not proof of global optimum.",
 "equipment":"Original frozen H1 fits for career and full career+transition block. Apply each correction relative to V4, never rescale the V5 correction. UNKNOWN remains UNKNOWN.",
 "architecture":"Winner GENESIS sparse + NEPTUNE; rank NEPTUNE + SYNERGY64. Frozen V4 and Synergy coefficients.",
 "checks":[["2026-07-01","2026-09-30"],["2026-10-01","2026-11-21"]],
 "primary":"Compare 1000 vs 100 without equipment and each equipment block vs corresponding V5 without equipment; separate winner and rank endpoints. Nine configurations, nominal paired day-bootstrap intervals.",
 "selection":"No automatic selection or deployment. All periods reused; prospective lock must be chosen before first new forecast.",
 "limits":["Archive-only declarations; source availability at original prestart not proven.",
 "Same-day outcomes isolated; cutoff graph fit prior days only.",
 "No proof absent equipment means fully shod. No actual lifetime guarantee.",
 "Optimization remains nonconvex; no odds, stakes or profitability inference."]}

def blob_sha(path):
    raw=Path(path).read_bytes()
    return hashlib.sha1(("blob "+str(len(raw))+"\0").encode()+raw).hexdigest()

def load_equipment(lock):
    path=OUT/"equipment_career"/"fit_lock.json"
    if blob_sha(path)!="260b44cec3c9cef0df43e8514c968375ffc45237":raise ValueError("Equipment fit lock changed")
    m=read(path)
    if m["v4_model_hashes"]!=lock["three_new_models_sha256"]:raise ValueError("V4 lock changed")
    return m

def equipment_delta(r,x,models,name):
    def delta(kind,base):
        m=models["models"][kind][name];beta=np.asarray(m["beta"]);cols=m["columns"]
        return beta[0]*base+x[:,cols]@beta[1:]
    return delta("winner",r["win"]),delta("rank",r["stage"])

def corrections(r,row,a,b,e,synergy,equipment):
    ia=aligned(r,row,a);ib=aligned(r,row,b);ie=aligned(r,row,e);n=len(ia)
    counts=np.asarray(a["counts"])[np.ix_(ia,ia)]
    latent={}
    for budget in (100,1000):
        mat=np.asarray(a["rank2_"+str(budget)])[np.ix_(ia,ia)]
        if not np.allclose(mat[counts>0],0) or not np.allclose(mat,-mat.T):raise ValueError("Latent overlap/asymmetry")
        latent[budget]=mat.sum(axis=1)/max(1,n-1)
    g=ce.center(np.asarray(b["signals"]["genesis_sparse"])[ib])
    x=l3.normalize(l3.design(r["raw"]),np.asarray(synergy["mean"]),np.asarray(synergy["scale"]))
    rank=l3.adjust(r["stage"],x,synergy["models"]["rank"]["synergy64"])-r["stage"]
    ex=(np.asarray(e["x"])[ie]-np.asarray(equipment["mean"]))/np.asarray(equipment["scale"])
    ds={"none":(np.zeros(n),np.zeros_like(r["stage"]))}
    for name in ("career","all"):ds[name]=equipment_delta(r,ex,equipment,name)
    return latent,g,rank,ds

def predict(r,latent,g,rank,ds,bundle):
    nums=r["numbers"];out={}
    def add(name,w,stage,p=None):
        if p is None:p=softmax(w)
        if not np.isclose(p.sum(),1.) or not np.isfinite(stage).all():raise ValueError("Invalid prediction")
        best,_=joint_best(strengths(stage,[1]*5),bundle["quinte"]["shortlist_limit"])
        out[name]={"p":p.tolist(),"stage":stage.tolist(),"top5":[nums[i] for i in best]}
    add("baseline",r["win"],r["stage"],r["base"])
    for name in ("career","all"):
        dw,dr=ds[name];add("v4_"+name,r["win"]+dw,r["stage"]+dr)
    for budget,h in latent.items():
        for name,(dw,dr) in ds.items():
            add("v5_"+str(budget)+"_"+name,r["win"]+h+g+dw,r["stage"]+h+rank+dr)
    if set(out)!=set(NAMES):raise ValueError("Missing configuration")
    return {"numbers":nums,"predictions":out}

def report(rs):
    return {"races":len(rs),"metrics":{n:compare(rs,n,"baseline") for n in NAMES},
       "incremental_equipment":{n:compare(rs,n,n.rsplit("_",1)[0]+"_none") for n in NAMES if n.startswith("v5_") and not n.endswith("_none")},
       "incremental_iterations":{e:compare(rs,"v5_1000_"+e,"v5_100_"+e) for e in EQUIP}}

def verify(results):
    v5=read(OUT/"v5_experimental_validation"/"summary.json")
    eq0=read(OUT/"equipment_career"/"summary.json");checks=[]
    for period,p in results.items():
        for name,old in (("baseline",v5[period]["baseline"]),("v5_100_none",v5[period]["v5"]),
                         ("v4_career",eq0[period]["metrics"]["career"]),("v4_all",eq0[period]["metrics"]["all"])):
            for k in ("winner_logloss","ordered_logloss"):
                v=p["metrics"][name][k];tol=1e-6 if name=="v5_100_none" else 1e-8
                checks.append({"period":period,"name":name,"metric":k,"delta":v-old[k],"tolerance":tol,"passed":abs(v-old[k])<=tol})
    dump(DEST/"reference_audit.json",checks)
    if not all(c["passed"] for c in checks):raise ValueError("Reference reproduction mismatch")

def run():
    if (DEST/"summary.json").exists():return
    q4.DEST=DEST/"reconstruction";records,targets=q4.load();q4_ids=set(targets)
    for r in records:
        if cif.SPLIT<=r["date"]<cif.SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    objects,lock=frozen();activation,bundle,_=activated()
    config,synergy=load_synergy(lock);equipment=load_equipment(lock)
    dump(DEST/"protocol_lock.json",{"protocol":PROTOCOL,"architecture":config,"v4_model_hashes":lock["three_new_models_sha256"],
        "equipment_fit_blob":blob_sha(OUT/"equipment_career"/"fit_lock.json"),"check_ids":sorted(targets)})
    a,fits=l1.snapshots(records,targets,fit_specs=BUDGETS,boundaries=(cif.SPLIT,cif.SECOND))
    dump(DEST/"neptune_fit_audit.json",fits)
    for s in a.values():
        for k in ("recent","distance","venue","edges","support"):s.pop(k,None)
    gc.collect()
    b,lineage=l2.snapshots(records,targets)
    for s in b.values():
        s["signals"]={"genesis_sparse":s["signals"]["genesis_sparse"]}
        for k in ("edges","counts","support"):s.pop(k,None)
    gc.collect()
    e,ea=eq.snapshots(records,targets)
    q4.START=cif.START
    rows=q4.frames(records,targets);del records;gc.collect()
    scored=[]
    for i,row in enumerate(rows):
        rid=row["race_id"];r=l3.pack(row,targets[rid],objects,activation,bundle)
        adj=corrections(r,row,a.pop(rid),b.pop(rid),e.pop(rid),synergy,equipment)
        pred=predict(r,*adj,bundle)
        scored.append({"race_id":rid,"metrics":ce.metrics(pred,targets[rid])})
        if (i+1)%250==0:print("V5 equipment/neptune evaluated",i+1,flush=True)
    dump(DEST/"rows.json",scored)
    third=[r for r in scored if r["race_id"][:10]<cif.SECOND];fourth=[r for r in scored if r["race_id"] in q4_ids]
    results={"third_quarter":report(third),"october_november":report(fourth)}
    verify(results)
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"evaluated":len(scored),"configurations":len(NAMES),"fits":fits,
      "lineage":lineage,"equipment_audit":ea,**results,"prospective_enabled":False,"model_modified":False})
if __name__=="__main__":run()
