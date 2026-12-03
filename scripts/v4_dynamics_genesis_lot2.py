"""Lot 2: chronological residual state-space, change detection and lineage effects.
Fixed exploratory parameters. No production, cohort or odds changes.
"""
import gc
import math
from collections import defaultdict,Counter
from datetime import date
from itertools import groupby
from statistics import mean
import numpy as np
from turf_lab.month_history import identity
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.stage_ranking import strengths
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read,softmax
from scripts.analyze_v4_errors_phase2 import joint_best
from scripts.v4_elo_chronology_audit import classified
import scripts.v4_competitive_interaction_field as cif
import scripts.v4_contextual_elo as ce
import scripts.v4_q4_historical_control as q4

DEST=OUT/"dynamics_genesis_lot2"
NAMES=("baseline","ewma_control","kalman","regime","sire","dam","genesis","genesis_sparse","kalman_regime","combined")
SIGNALS=("ewma_control","kalman","regime","sire","dam","genesis","genesis_sparse","kalman_regime","combined")
PROTOCOL={"version":"dynamics_genesis_lot2_1",
 "periods":[[cif.START,"2026-06-30"],[cif.SPLIT,"2026-09-30"],[cif.SECOND,"2026-11-21"]],
 "observation":"four times mean classified pairwise residual relative to pre-day global Elo; daily mean if multiple starts; no unclassified observations",
 "kalman":{"half_life_days":90,"stationary_variance":.25,"observation_variance":1.,"initial_mean":0.},
 "ewma_control":{"half_life_days":90,"gain":.2},
 "regime":{"cusum_reference":.2,"threshold":1.5,"cusum_half_life_days":90,"active_window_days":90,"minimum_prior_observations":4,"fast_gain":.5,"slow_gain":.1,"correction":"fast minus slow only after detected change"},
 "genesis":{"parents":"normalized recorded names, separate sire/dam namespaces; no genetic or causal claim","unit":"equal-weight mean historical residual per other offspring, excluding own outcomes","sire_min_other_offspring":5,"dam_min_other_offspring":2,"sire_shrink":10,"dam_shrink":5,"sparse":"at most 5 prior classified days"},
 "correction":"fixed additive centered log-score; individual signals clipped +/-1.5; combined averages available family signals by support, sum dynamic and family with half weights when both supported; DQ and context frozen",
 "primary":"kalman, regime, genesis versus unmodified V4; EWMA comparison and combined secondary",
 "same_day_isolation":True,"no_automatic_promotion":True,"research_only":True,
 "limitations":["Historical archive reconstructs final declarations, not original prestart captures; previously examined dates.",
 "Latent residual form is not physical fitness. Unobserved training, race selection and DQ may confound residuals.",
 "CUSUM flags statistical changes, not established physiological changes.",
 "Parent names may conflate distinct animals; no pedigree registry verification, genetics or heritability inference.",
 "Fixed parameters chosen in advance, not optimized; multiple exploratory comparisons, nominal intervals.",
 "No odds, stakes or profitability inference."]}

def day_number(day):
    return date.fromisoformat(day).toordinal()

def parent(p,field):
    v=p.get(field)
    if not isinstance(v,str):return None
    v=" ".join(v.upper().split())
    return v if v and v not in {"UNKNOWN","INCONNU","NON RENSEIGNE","N/A","NA","-","0"} else None

def state_prior(state,t):
    # state: last day, count, mean, variance, EWMA, fast, slow, CUSUM+/-, last detection
    if state is None:return (t,0,0.,.25,0.,0.,0.,0.,0.,None)
    last,n,m,v,e,f,s,cp,cm,flag=state
    if t<last:raise ValueError("Nonchronological state")
    phi=2.**(-(t-last)/90.)
    return (t,n,phi*m,phi*phi*v+.25*(1.-phi*phi),phi*e,phi*f,phi*s,phi*cp,phi*cm,flag)

def state_update(state,t,y):
    _,n,m,v,e,f,s,cp,cm,flag=state_prior(state,t)
    innovation=y-m
    k=v/(v+1.)
    # Detect persistent shifts relative to slow estimate, before incorporating new observation.
    cp=max(0.,cp+y-s-.2);cm=max(0.,cm+s-y-.2)
    if n>=3 and max(cp,cm)>=1.5:
        flag=t;cp=cm=0.
    return (t,n+1,m+k*innovation,(1.-k)*v,.8*e+.2*y,.5*f+.5*y,.9*s+.1*y,cp,cm,flag)

def state_signals(state,t):
    _,n,m,v,e,f,s,cp,cm,flag=state_prior(state,t)
    active=n>=4 and flag is not None and 0<=t-flag<=90
    return {"ewma_control":e,"kalman":m,"regime":f-s if active else 0.},n,active,v

class Families:
    def __init__(self):
        self.total=defaultdict(float);self.count=Counter();self.children={}
    def update(self,k,h,y):
        if k is None:return
        s,n=self.children.get((k,h),(0.,0))
        prev=s/n if n else 0.
        s+=y;n+=1
        self.children[k,h]=(s,n)
        self.total[k]+=s/n-prev
        if n==1:self.count[k]+=1
    def estimate(self,k,h,minimum,shrink):
        if k is None:return 0.,0
        s,n=self.children.get((k,h),(0.,0))
        c=self.count[k]-int(n>0)
        if c<minimum:return 0.,c
        return (self.total[k]-(s/n if n else 0.))/(c+shrink),c

def signals(state,t,fam,h,p):
    d,n,flag,var=state_signals(state,t)
    sire,dam=parent(p,"nomPere"),parent(p,"nomMere")
    a,na=fam.estimate(("sire",sire) if sire else None,h,5,10)
    b,nb=fam.estimate(("dam",dam) if dam else None,h,2,5)
    available=[v for v,ok in [(a,na>=5),(b,nb>=2)] if ok]
    g=mean(available) if available else 0.
    d.update({"sire":a,"dam":b,"genesis":g,"genesis_sparse":g if n<=5 else 0.})
    d["kalman_regime"]=d["kalman"]+.5*d["regime"]
    d["combined"]=.5*(d["kalman_regime"]+g) if n and available else d["kalman_regime"] if n else g
    d={k:float(np.clip(v,-1.5,1.5)) for k,v in d.items()}
    return d,{"prior_classified_days":n,"kalman_variance":var,"regime_active":int(flag),
              "sire_known":int(sire is not None),"dam_known":int(dam is not None),"sire_other_offspring":na,"dam_other_offspring":nb,
              "sire_supported":int(na>=5),"dam_supported":int(nb>=2),"genesis_supported":int(bool(available))}

def snapshots(records,targets):
    ratings=defaultdict(float);states={};fam=Families();out={}
    parent_conflicts=Counter();known_parents={}
    for day,iterator in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        t=day_number(day);dg=defaultdict(float);obs=defaultdict(list);lineage={}
        for race in iterator:
            rid=race["race_id"];ps=[p for p in race["participants"] if p.get("statut")=="PARTANT"]
            ids=[identity(p) for p in ps];nums=[p["numPmu"] for p in ps]
            if len(set(ids))!=len(ids) or len(set(nums))!=len(nums):raise ValueError("Duplicate horse")
            g=np.array([ratings[h] for h in ids],float)
            if rid in targets:
                pairs=[signals(states.get(h),t,fam,h,p) for h,p in zip(ids,ps)]
                n=len(ids)
                out[rid]={"numbers":nums,"identities":ids,"elo":(ce.center(g)/400.).tolist(),
                          "edges":np.zeros((n,n)).tolist(),"counts":np.zeros((n,n),int).tolist(),
                          "signals":{k:[d[k] for d,_ in pairs] for k in SIGNALS},"support":[s for _,s in pairs]}
            take=[i for i,p in enumerate(ps) if classified(p)]
            if not take:continue
            rank=np.array([ps[i]["ordreArrivee"] for i in take])
            actual=(rank[:,None]<rank[None,:]).astype(float)+.5*(rank[:,None]==rank[None,:])
            residual=actual-ce.expected(g[take]);update=32.*residual.sum(axis=1)/max(1,len(take)-1)
            for i,v in zip(take,update):dg[ids[i]]+=float(v)
            if len(take)<2:continue
            for i,v in zip(take,update):
                h=ids[i];obs[h].append(float(v)/8.)
                keys=tuple((label,parent(ps[i],field)) for label,field in (("sire","nomPere"),("dam","nomMere")))
                for label,name in keys:
                    if name:
                        old=known_parents.setdefault((h,label),name)
                        if old!=name:parent_conflicts[label]+=1
                lineage.setdefault(h,set()).update(k for k in keys if k[1] is not None)
        for h,v in dg.items():ratings[h]+=v
        for h,ys in obs.items():
            y=mean(ys);states[h]=state_update(states.get(h),t,y)
            for label in ("sire","dam"):
                keys=[k for k in lineage[h] if k[0]==label]
                if len(keys)==1:fam.update(keys[0],h,y)
    if set(out)!=set(targets):raise ValueError("Missing targets")
    return out,{"historical_horses_with_state":len(states),"parent_groups":len(fam.count),"offspring_parent_links":len(fam.children),
               "conflicting_parent_names":dict(parent_conflicts)}

def forecast(row,snap,objects,activation,bundle):
    p=cif.forecast(row,snap,objects,activation,bundle);nums=p["numbers"]
    idx=[snap["numbers"].index(n) for n in nums]
    base=p["predictions"]["baseline"];logp=np.log(np.maximum(base["p"],1e-300));stage=np.asarray(base["stage"])
    result={"baseline":base}
    for name in SIGNALS:
        adj=ce.center(np.asarray(snap["signals"][name])[idx])
        s=stage+adj[None,:];winner=softmax(logp+adj)
        best,_=joint_best(strengths(s,[1]*5),bundle["quinte"]["shortlist_limit"])
        result[name]={"p":winner.tolist(),"stage":s.tolist(),"top5":[nums[i] for i in best]}
    return {"numbers":nums,"predictions":result,"graph":p["graph"],"support":[snap["support"][i] for i in idx]}

def report(rows):
    cif.NAMES=NAMES;s=cif.report(rows)
    flat=[x for r in rows for x in r["support"]];n=len(flat)
    s["support"]={"runner_rows":n,**{k:sum(x[k] for x in flat) for k in ("regime_active","sire_known","dam_known","sire_supported","dam_supported","genesis_supported")},
         "with_prior_classified_days":sum(x["prior_classified_days"]>0 for x in flat),
         "sparse_runner_rows":sum(x["prior_classified_days"]<=5 for x in flat),
         "sparse_genesis_supported":sum(x["prior_classified_days"]<=5 and x["genesis_supported"] for x in flat),
         "mean_kalman_variance":mean(x["kalman_variance"] for x in flat)}
    s.pop("graph",None)
    return s

def run():
    if (DEST/"summary.json").exists():return
    q4.DEST=DEST/"reconstruction";records,targets=q4.load();q4_ids=set(targets)
    for r in records:
        if cif.START<=r["date"]<cif.SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    snaps,audit=snapshots(records,targets);dump(DEST/"state_lineage_audit.json",audit)
    print("Lot 2 snapshots",len(snaps),audit,flush=True)
    q4.START=cif.START
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,_=frozen();activation,bundle,_=activated()
    scored=[]
    for i,row in enumerate(rows):
        rid=row["race_id"];p=forecast(row,snaps.pop(rid),objects,activation,bundle)
        scored.append({"race_id":rid,"graph":p["graph"],"support":p["support"],"metrics":ce.metrics(p,targets[rid])})
        if (i+1)%500==0:print("Lot 2 evaluated",i+1,flush=True)
    a=[r for r in scored if r["race_id"][:10]<cif.SPLIT]
    b=[r for r in scored if cif.SPLIT<=r["race_id"][:10]<cif.SECOND]
    c=[r for r in scored if r["race_id"] in q4_ids]
    old=read(OUT/"interactions_lot1"/"summary.json")
    for rs,k in [(a,"first_half"),(b,"third_quarter"),(c,"october_november")]:
        ref=old[k]["metrics"]["baseline"]["winner_logloss"]
        if not math.isclose(mean(r["metrics"]["baseline"]["winner_logloss"] for r in rs),ref,rel_tol=0,abs_tol=1e-8):
            raise ValueError("Baseline mismatch")
    dump(DEST/"rows.json",scored)
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"evaluated":len(scored),"audit":audit,
        "first_half":report(a),"third_quarter":report(b),"october_november":report(c),
        "model_modified":False,"promotion_allowed":False})

if __name__=="__main__":run()
