"""WIENER 2: fixed uncertainty-only diffusion, high precision, temperature and homogeneous controls."""
import gc
import hashlib
from pathlib import Path
from functools import lru_cache
from statistics import mean
import numpy as np
from scipy.special import ndtri,softmax
from scipy.stats import qmc
from turf_lab.pilot import active
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read
from scripts.analyze_v4_opposition import paired_interval
from scripts.v4_synergy_superposition_lot3 import pack,Likelihood
from scripts.v4_transfer_metabolism_wasserstein_lot5 import fit_temporal
from scripts.v4_wiener_research import KINDS,timeline,forecast_states,conditional_weights
import scripts.v4_competitive_interaction_field as cif
import scripts.v4_q4_historical_control as q4
from scripts.v5_consolidation_research import aligned
DEST=OUT/"wiener_precision"
DRAWS=1024
NAMES=("baseline","temperature")+tuple(k+"_"+m for k in KINDS for m in ("uncertainty","homogeneous"))
PROTOCOL={"version":"wiener_precision_1","status":"research_only",
 "models":"Freeze original 63-grid selection from WIENER 1. No latent mean correction.",
 "draws":1024,"sensitivity":"First 100 races each period: 2048 independent scrambled antithetic Sobol draws; record mean absolute and signed loss differences.",
 "controls":"H1-fitted separate winner and rank temperature, and within-race constant variance equal to mean individual variance.",
 "endpoints":"Winner logloss, Brier, top1 and ordered top5 likelihood. Unordered full-field subset marginal not computed here to limit computational cost.",
 "limits":["Historical checks reused.","No physiology measured; independent Gaussian perturbations.","High-precision check estimates numerical sensitivity, not formal error bound.","No V5 combination or automatic promotion."]}
@lru_cache(maxsize=128)
def normals(n,power,seed):
    u=qmc.Sobol(d=n,scramble=True,seed=seed+n).random_base2(power-1)
    z=ndtri(np.clip(u,1e-12,1-1e-12))
    return np.stack((z,-z),axis=1).reshape(2**power,n)
def probabilities(r,v,draws=DRAWS,seed=20261204,tw=1.,tr=1.):
    v=np.asarray(v,float);n=len(v)
    if np.any(v<0) or not np.isfinite(v).all():raise ValueError("Invalid variance")
    z=normals(n,int(np.log2(draws)),seed)*np.sqrt(v)[None,:] if np.any(v) else np.zeros((1,n))
    p=softmax(r["win"][None,:]*tw+z,axis=1).mean(axis=0)
    stage=r["stage"][None,:,:]*tr+z[:,None,:];w=conditional_weights(stage)
    keep=list(range(n));o=np.ones(len(w))
    for j,k in enumerate(r["truth"]):
        o*=w[:,j,k]/w[:,j,keep].sum(axis=1);keep.remove(k)
    if not np.isclose(p.sum(),1.) or not 0<o.mean()<=1.000000001:raise ValueError("Invalid probabilities")
    return p,float(o.mean())
def score(r,p,o):
    i=r["truth"][0]
    return {"winner_logloss":float(-np.log(max(p[i],1e-300))),"winner_brier":float(np.sum((p-(np.arange(len(p))==i))**2)),
      "winner_top1":int(np.argmax(p)==i),"ordered_logloss":float(-np.log(max(o,1e-300)))}
def report(rows):
    out={}
    for name in NAMES:
        ms=[r["metrics"][name] for r in rows];m={k:mean(x[k] for x in ms) for k in ms[0]};m["winner_top1"]=sum(x["winner_top1"] for x in ms)
        refs=["baseline"]
        if name.endswith("_uncertainty"):refs.extend(("temperature",name.replace("_uncertainty","_homogeneous")))
        for ref in refs:
            for k in ("winner_logloss","ordered_logloss"):
                pairs=[{"race_id":r["race_id"],"baseline":{"winner_logloss":r["metrics"][ref][k]},"candidate":{"winner_logloss":r["metrics"][name][k]}} for r in rows]
                m[k+"_vs_"+ref]={"delta":mean(x["candidate"]["winner_logloss"]-x["baseline"]["winner_logloss"] for x in pairs),"nominal_day_bootstrap_95":paired_interval(pairs)}
        out[name]=m
    sens=[r["sensitivity"] for r in rows if r["sensitivity"]]
    return {"races":len(rows),"metrics":out,"sensitivity_races":len(sens),"sensitivity":{name:{k:{"mean_abs":mean(abs(s[name][k]) for s in sens),"mean_signed":mean(s[name][k] for s in sens)} for k in sens[0][name]} for name in sens[0]} if sens else {}}
def run():
    if (DEST/"summary.json").exists():return
    p=OUT/"wiener"/"fit_lock.json";raw=p.read_bytes()
    if hashlib.sha1(("blob "+str(len(raw))+"\0").encode()+raw).hexdigest()!="e60bbe3b2a5b6f496a65bba66c89ca202ad25402":raise ValueError("WIENER fit lock changed")
    selected=read(p)["selected"];q4.DEST=DEST/"reconstruction";records,targets=q4.load();q4_ids=set(targets)
    for r in records:
        if cif.START<=r["date"]<cif.SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    check={k:v for k,v in targets.items() if k[:10]>=cif.SPLIT}
    days,snaps,n,audit=timeline(records,check);snaps=forecast_states(days,snaps,n,selected);del days;gc.collect()
    q4.START=cif.START
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,lock=frozen();activation,bundle,_=activated()
    train=[];test=[]
    for row in rows:
        rid=row["race_id"];r=pack(row,targets[rid],objects,activation,bundle)
        if rid[:10]<cif.SPLIT:train.append(r)
        else:
            s=snaps.pop(rid);ix=aligned(r,row,s)
            r["var"]={k:np.asarray(s[k]["variance"])[ix] for k in KINDS};test.append(r)
    x=np.zeros((sum(len(r["numbers"]) for r in train),1))
    models={k:fit_temporal(Likelihood(train,x,k),[],False) for k in ("winner","rank")}
    tw=1.+models["winner"]["beta"][0];tr=1.+models["rank"]["beta"][0]
    dump(DEST/"fit_lock.json",{"protocol":PROTOCOL,"selected":selected,"temperature":models,"train_races":len(train),"v4_model_hashes":lock["three_new_models_sha256"]})
    scored=[];counts={"q3":0,"q4":0}
    for i,r in enumerate(sorted(test,key=lambda r:r["race_id"])):
        n=len(r["numbers"]);zeros=np.zeros(n);p,o=probabilities(r,zeros)
        m={"baseline":score(r,r["base"],o)};p,o=probabilities(r,zeros,tw=tw,tr=tr);m["temperature"]=score(r,p,o)
        period="q3" if r["race_id"][:10]<cif.SECOND else "q4";sensitivity=counts[period]<100;counts[period]+=1;diag={}
        for k in KINDS:
            v=r["var"][k]
            for mode,var in (("uncertainty",v),("homogeneous",np.full(n,v.mean()))):
                name=k+"_"+mode;p,o=probabilities(r,var);m[name]=score(r,p,o)
                if sensitivity:
                    pp,oo=probabilities(r,var,2048,seed=20261205);ss=score(r,pp,oo)
                    diag[name]={key:ss[key]-m[name][key] for key in ("winner_logloss","ordered_logloss")}
        scored.append({"race_id":r["race_id"],"metrics":m,"sensitivity":diag})
        if (i+1)%500==0:print("WIENER 2 evaluated",i+1,flush=True)
    third=[r for r in scored if r["race_id"][:10]<cif.SECOND];fourth=[r for r in scored if r["race_id"] in q4_ids]
    old=read(OUT/"wiener"/"summary.json");results={}
    for key,rs in (("third_quarter",third),("october_november",fourth)):
        for endpoint in ("winner_logloss","ordered_logloss"):
            if abs(mean(r["metrics"]["baseline"][endpoint] for r in rs)-old[key]["metrics"]["baseline"][endpoint])>1e-8:raise ValueError("Base mismatch")
        results[key]=report(rs)
    dump(DEST/"rows.json",scored);dump(DEST/"summary.json",{"protocol":PROTOCOL,"evaluated":len(scored),"configurations":len(NAMES),"selected":selected,"temperature":models,"audit":audit,**results,"model_modified":False})
if __name__=="__main__":run()
