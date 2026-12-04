"""Research-only equipment audit and career/transition corrections to frozen V4."""
from collections import defaultdict,Counter
from itertools import groupby
from datetime import date
from statistics import mean
import gc
import numpy as np
from turf_lab.connections import EQUIPMENT
from turf_lab.month_history import identity
from turf_lab.pilot import active
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.stage_ranking import strengths
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,softmax
from scripts.analyze_v4_errors_phase2 import joint_best
from scripts.v4_elo_chronology_audit import classified
from scripts.v4_synergy_superposition_lot3 import pack,Likelihood
from scripts.v4_transfer_metabolism_wasserstein_lot5 import fit_temporal
from scripts.v5_consolidation_research import compare
import scripts.v4_competitive_interaction_field as cif
import scripts.v4_contextual_elo as ce
import scripts.v4_q4_historical_control as q4
DEST=OUT/"equipment_career"
D4="DEFERRE_ANTERIEURS_POSTERIEURS"
KNOWN=tuple(x for x in EQUIPMENT if x!="UNKNOWN")+("FERRE",)
NAMES=("baseline","temperature","explicit_category","career","transition","all")
PROTOCOL={"version":"equipment_career_1","status":"research_only",
 "raw":"Audit actual raw deferre values incl null/absent. No assumption absent means fully shod.",
 "explicit_shod":"Only literal FERRE or FERRE_ANTERIEURS_POSTERIEURS after normalization; semantics provisional until source documentation confirms. Never impute unknown.",
 "historical":"All available archive before target day, not guaranteed lifetime career. Compare same configuration vs all past classified performances after Elo correction; shrink count+20.",
 "transition":"Last observed day if unambiguous; first OBSERVED D4, not first career D4; prior transition outcomes, known config coverage, shrinkage.",
 "dq":"Prior known disqualifications / known outcomes, regularized; separate from actual ability; no change to frozen DQ head.",
 "fit":"Separate ridge logistic corrections to frozen winner and ranking logits, H1 only; Q3 and Q4 checks.",
 "limits":["Missing historical declarations remain unknown.","Association not causal.","Reused historical checks; no automatic promotion."]}
def cfg(v):
    if not isinstance(v,str):return "UNKNOWN"
    v=v.strip().upper()
    if v in ("FERRE","FERRE_ANTERIEURS_POSTERIEURS"):return "FERRE"
    if v=="PROTEGE_ANTERIEURS_DEFERRE_POSTERIEURS":v="PROTEGE_ANTERIEURS_DEFERRRE_POSTERIEURS"
    return v if v in KNOWN else "UNKNOWN"
def rawkey(p):
    return repr(p["deferre"]) if "deferre" in p else "<ABSENT>"
def summarize(events):
    n=len(events);res=[x[2] for x in events if x[2] is not None];dq=[x[3] for x in events if x[3] is not None]
    return np.array([sum(res)/(len(res)+20.),(sum(dq)+4.)/(len(dq)+20.),np.log1p(n)])
def feature(hist,c,day):
    # category indicators, full-history same minus overall, DQ delta, support,
    # first observed D4, switch, pair-transition residual/DQ/support, coverage.
    known=[e for e in hist if e[1]!="UNKNOWN"];last=[e for e in hist if e[0]==hist[-1][0]] if hist else []
    prev=last[0][1] if len(last)==1 else "UNKNOWN"
    same=[e for e in hist if c!="UNKNOWN" and e[1]==c]
    matched=[e for e in hist if c!="UNKNOWN" and prev!="UNKNOWN" and e[1]==c and e[4]==prev]
    base=summarize(hist);s=summarize(same);t=summarize(matched)
    career=np.r_[s[0]-base[0],s[1]-base[1],s[2],base[2],len(known)/max(1,len(hist))] if c!="UNKNOWN" else np.zeros(5)
    trans=np.r_[float(c==D4 and len(known)>0 and not any(e[1]==D4 for e in known)),
                float(c!="UNKNOWN" and prev!="UNKNOWN" and c!=prev),
                float(c!="UNKNOWN" and prev!="UNKNOWN"),t[0],t[1]-.2,t[2]]
    return np.r_[[float(c==k) for k in KNOWN+("UNKNOWN",)],career,trans],prev
def snapshots(records,targets):
    ratings=defaultdict(float);hist=defaultdict(list);out={};raw=Counter();targetraw=Counter();coverage=Counter()
    for day,iterator in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        dg=defaultdict(float);pending=defaultdict(list)
        for race in iterator:
            rid=race["race_id"];ps=[p for p in race["participants"] if p.get("statut")=="PARTANT"]
            ids=[identity(p) for p in ps];nums=[p["numPmu"] for p in ps];g=np.array([ratings[h] for h in ids],float)
            if len(set(ids))!=len(ids) or len(set(nums))!=len(nums):raise ValueError("Duplicate horse")
            cats=[cfg(p.get("deferre")) for p in ps]
            for p,c in zip(ps,cats):raw[rawkey(p)]+=1;coverage[c]+=1
            prev=[]
            for h,c in zip(ids,cats):
                last=[e for e in hist[h] if e[0]==hist[h][-1][0]] if hist[h] else []
                prev.append(last[0][1] if len(last)==1 else "UNKNOWN")
            if rid in targets:
                xs=[feature(hist[h],c,day)[0].tolist() for h,c in zip(ids,cats)]
                out[rid]={"numbers":nums,"identities":ids,"elo":(ce.center(g)/400.).tolist(),"x":xs}
                for p in ps:targetraw[rawkey(p)]+=1
            take=[i for i,p in enumerate(ps) if classified(p)];res={}
            if take:
                rank=np.array([ps[i]["ordreArrivee"] for i in take])
                a=(rank[:,None]<rank[None,:]).astype(float)+.5*(rank[:,None]==rank[None,:])
                delta=(a-ce.expected(g[take])).sum(axis=1)/max(1,len(take)-1)
                for i,v in zip(take,delta):
                    dg[ids[i]]+=32.*float(v)
                    if len(take)>=2:res[i]=float(v)
            for i,(h,p,c) in enumerate(zip(ids,ps,cats)):
                incident=str(p.get("incident") or "")
                dq=1 if incident.startswith("DISQUALIFIE") or incident=="DISTANCE" else 0 if i in take else None
                pending[h].append((day,c,res.get(i),dq,prev[i]))
        for h,v in dg.items():ratings[h]+=v
        for h,events in pending.items():hist[h].extend(events)
    if set(out)!=set(targets):raise ValueError("Missing snapshots")
    return out,{"raw_counts":dict(raw),"target_raw_counts":dict(targetraw),"normalized_counts":dict(coverage),"horses":len(hist)}
def run():
    if (DEST/"summary.json").exists():return
    # The standard compact archive representation collapses absent keys to null.
    # Preserve that distinction for this audit only, leaving the V4 encoder unchanged.
    compact=q4.compact
    def equipment_compact(record):
        result=compact(record)
        for original,p in zip(record["participants"],result["participants"]):
            if "deferre" not in original:p.pop("deferre",None)
        return result
    q4.compact=equipment_compact
    try:
        q4.DEST=DEST/"reconstruction";records,targets=q4.load();q4_ids=set(targets)
    finally:q4.compact=compact
    for r in records:
        if cif.START<=r["date"]<cif.SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    snaps,audit=snapshots(records,targets);dump(DEST/"raw_equipment_audit.json",audit)
    q4.START=cif.START
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,lock=frozen();activation,bundle,_=activated();races=[]
    from scripts.v5_consolidation_research import aligned
    for row in rows:
        rid=row["race_id"];r=pack(row,targets[rid],objects,activation,bundle);s=snaps.pop(rid)
        r["x"]=np.asarray(s["x"])[aligned(r,row,s)];races.append(r)
    train=[r for r in races if r["race_id"][:10]<cif.SPLIT];check=[r for r in races if r["race_id"][:10]>=cif.SPLIT]
    x=np.concatenate([r["x"] for r in train]);mu=x.mean(axis=0);sd=np.maximum(x.std(axis=0),.1)
    x=(x-mu)/sd;w=len(KNOWN)+1
    cols={"temperature":[],"explicit_category":range(w),"career":range(w+5),"transition":list(range(w))+list(range(w+5,w+11)),"all":range(w+11)}
    models={}
    for kind in ("winner","rank"):
        lik=Likelihood(train,x,kind);models[kind]={n:fit_temporal(lik,c,False) for n,c in cols.items()}
    dump(DEST/"fit_lock.json",{"protocol":PROTOCOL,"train_races":len(train),"models":models,"mean":mu.tolist(),"scale":sd.tolist(),"v4_model_hashes":lock["three_new_models_sha256"]})
    scored=[]
    for i,r in enumerate(check):
        x=(r["x"]-mu)/sd;pred={}
        for name in NAMES:
            if name=="baseline":p=r["base"];stage=r["stage"]
            else:
                def adj(kind,b):
                    m=models[kind][name];beta=np.asarray(m["beta"]);return (1.+beta[0])*b+x[:,m["columns"]]@beta[1:]
                p=softmax(adj("winner",r["win"]));stage=adj("rank",r["stage"])
            best,_=joint_best(strengths(stage,[1]*5),bundle["quinte"]["shortlist_limit"])
            pred[name]={"p":p.tolist(),"stage":stage.tolist(),"top5":[r["numbers"][j] for j in best]}
        scored.append({"race_id":r["race_id"],"metrics":ce.metrics({"numbers":r["numbers"],"predictions":pred},targets[r["race_id"]])})
        if (i+1)%500==0:print("Equipment evaluated",i+1,flush=True)
    results={}
    for k,rs in (("third_quarter",[r for r in scored if r["race_id"][:10]<cif.SECOND]),("october_november",[r for r in scored if r["race_id"] in q4_ids])):
        results[k]={"races":len(rs),"metrics":{n:compare(rs,n,"baseline") for n in NAMES},"incremental":{n:compare(rs,n,"explicit_category") for n in ("career","transition","all")}}
    dump(DEST/"rows.json",scored);dump(DEST/"summary.json",{"protocol":PROTOCOL,"audit":audit,"fits":models,"evaluated":len(scored),**results,"model_modified":False})
if __name__=="__main__":run()
