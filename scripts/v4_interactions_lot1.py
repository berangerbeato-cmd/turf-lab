"""Lot 1: chronological CIF ageing/context and NEPTUNE rank/convergence/ageing.
Historical development only. No alteration to V4, its captures or cohort.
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
import scripts.v4_hidden_interaction_field as nep
import scripts.v4_contextual_elo as ce
import scripts.v4_q4_historical_control as q4

DEST=OUT/"interactions_lot1"
HALF_LIFE=180.
ORIGIN=date(2022,1,1)
BOUNDARIES=(cif.START,cif.SPLIT,cif.SECOND)
FITS={"original":(3,30,False),"rank2":(1,100,False),"rank6":(3,100,False),
      "rank12":(6,100,False),"recent_rank6":(3,100,True)}
NAMES=("baseline","linear_pair","cif_recent","cif_distance","cif_venue",
       "original_combined","rank2","rank6","rank12","recent_rank6","recent_both")
PROTOCOL={"version":"interactions_lot1_1","periods":[[cif.START,"2026-06-30"],[cif.SPLIT,"2026-09-30"],[cif.SECOND,"2026-11-21"]],
 "fits":FITS,"latent_dimension":"twice factor-pair rank, maximum antisymmetric matrix rank",
 "half_life_days":HALF_LIFE,"recent_min_effective_count":.25,
 "context":"distance buckets as prior CIF research and exact known venue; local residual shrunk toward overall by count/(count+5)",
 "cif_ageing":"exponential decay of both residual sum and count; old observations lose evidence strength",
 "latent_ageing":"same exponential decay in the fitted graph, refit only at predeclared period boundaries",
 "latent_policy":"infer only never-observed target pairs, fixed existing half scale; no imputation of unsupported nodes",
 "primary":"rank6 versus original_combined and V4, winner logloss; ordered loss secondary",
 "selection":"no automatic selection or promotion; all 2026 periods previously studied",
 "limitations":["Archive reconstruction is not original prestart evidence.","Parameters and context bins chosen by investigator, not tuned here.",
 "100 iterations is a budget, not proof of convergence.","Historical pair residuals are not causal influences.",
 "Recent graph has effective fractional observation counts, not literal counts.",
 "Pair-level auxiliary diagnostic uses classified horses only and is descriptive; pairs within races are dependent.",
 "No odds, stakes or profitability inference."]}

def clock(day):
    return 2.**((date.fromisoformat(day)-ORIGIN).days/HALF_LIFE)

def key(a,b):
    return (a,b) if a<b else (b,a)

def orient(a,b):
    return 1. if a<b else -1.

def context_keys(r):
    c=ce.contexts(r)
    venue=c["venue"]
    if venue in ("UNKNOWN","INCONNU","NON_PRECISE",""):venue=None
    return (("distance",c["distance"]),("venue",venue))

def estimate(s,n):
    return 4.*s/(n+5.)

def contextual(global_edge,s,n):
    return (4.*s+5.*global_edge)/(n+5.)

def build_adj(edges,t,recent):
    adj=defaultdict(dict)
    for (a,b),(s,n,ws,wn) in edges.items():
        if recent:
            s,n=ws/t,wn/t
            if n<.25:continue
        adj[a][b]=(s,n);adj[b][a]=(-s,n)
    return adj

def snapshots(records,targets,fit_specs=FITS,boundaries=BOUNDARIES):
    ratings=defaultdict(float);edges={};local={};out={};fits=[];models={};bound=0
    # Retain only context keys needed for target fields; all historical encounters
    # still contribute to global/latent graphs. No target outcomes used in this filter.
    needed=set()
    for r in records:
        if r["race_id"] not in targets:continue
        ids=[identity(p) for p in r["participants"] if p.get("statut")=="PARTANT"]
        for i,a in enumerate(ids):
            for b in ids[i+1:]:
                k=key(a,b)
                for axis,ctx in context_keys(r):
                    if ctx is not None:needed.add((k,axis,ctx))
    for day,iterator in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        t=clock(day)
        while bound<len(boundaries) and day>=boundaries[bound]:
            models={}
            for recent in (False,True):
                specs=[(name,rank,iterations) for name,(rank,iterations,is_recent) in fit_specs.items() if recent==is_recent]
                if not specs:continue
                adj=build_adj(edges,t,recent)
                for name,rank,iterations in specs:
                    ix,z,d=nep.latent_fit(adj,rank=rank,maxiter=iterations)
                    models[name]=(ix,z)
                    fits.append({"name":name,"cutoff":boundaries[bound],"fitted_before":day,"rank_pairs":rank,"recent":recent,**d})
                    print("Lot 1 fit",fits[-1],flush=True)
                del adj;gc.collect()
            bound+=1
        dg=defaultdict(float);ds=defaultdict(float);dn=Counter();ls=defaultdict(float);ln=Counter()
        for race in iterator:
            rid=race["race_id"];ps=[p for p in race["participants"] if p.get("statut")=="PARTANT"]
            ids=[identity(p) for p in ps];nums=[p["numPmu"] for p in ps];ctx=context_keys(race)
            if len(set(ids))!=len(ids) or len(set(nums))!=len(nums):raise ValueError("Duplicate horse")
            g=np.array([ratings[h] for h in ids],float)
            if rid in targets:
                n=len(ids);mat={name:np.zeros((n,n)) for name in ("edges","recent","distance","venue",*fit_specs)}
                count=np.zeros((n,n),int)
                support=Counter()
                for i,a in enumerate(ids):
                    for j in range(i+1,n):
                        b=ids[j];k=key(a,b);sign=orient(a,b)
                        s,num,ws,wn=edges.get(k,(0.,0,0.,0.))
                        v=sign*estimate(s,num);mat["edges"][i,j]=v
                        mat["recent"][i,j]=sign*estimate(ws/t,wn/t)
                        count[i,j]=count[j,i]=num
                        for axis,c in ctx:
                            x,m=local.get((k,axis,c),(0.,0)) if c is not None else (0.,0)
                            mat[axis][i,j]=sign*contextual(estimate(s,num),x,m)
                            support[axis]+=int(m>0)
                        if num==0:
                            for name,(ix,z) in models.items():
                                v,ok=nep.latent_estimate(ix,z,a,b)
                                mat[name][i,j]=v;support[name]+=int(ok)
                for name,m in mat.items():mat[name]=m-m.T
                out[rid]={"numbers":nums,"identities":ids,"elo":(ce.center(g)/400.).tolist(),
                          "counts":count.tolist(),"support":dict(support),**{k:v.tolist() for k,v in mat.items()}}
            take=[i for i,p in enumerate(ps) if classified(p)]
            if not take:continue
            rank=np.array([ps[i]["ordreArrivee"] for i in take])
            actual=(rank[:,None]<rank[None,:]).astype(float)+.5*(rank[:,None]==rank[None,:])
            residual=actual-ce.expected(g[take]);update=32.*residual.sum(axis=1)/max(1,len(take)-1)
            for i,v in zip(take,update):dg[ids[i]]+=float(v)
            for i in range(len(take)):
                for j in range(i+1,len(take)):
                    a,b=ids[take[i]],ids[take[j]];k=key(a,b)
                    v=float(residual[i,j])*orient(a,b);ds[k]+=v;dn[k]+=1
                    for axis,c in ctx:
                        lk=(k,axis,c)
                        if lk in needed:ls[lk]+=v;ln[lk]+=1
        for h,v in dg.items():ratings[h]+=v
        for k,v in ds.items():
            s,n,ws,wn=edges.get(k,(0.,0,0.,0.))
            edges[k]=(s+v,n+dn[k],ws+t*v,wn+t*dn[k])
        for k,v in ls.items():
            s,n=local.get(k,(0.,0));local[k]=(s+v,n+ln[k])
    if set(out)!=set(targets):raise ValueError("Missing target snapshots")
    return out,fits

def forecast(row,snap,objects,activation,bundle):
    p=cif.forecast(row,snap,objects,activation,bundle)
    nums=p["numbers"];idx=[snap["numbers"].index(n) for n in nums]
    base=p["predictions"]["baseline"];logp=np.log(np.maximum(base["p"],1e-300));stage=np.asarray(base["stage"])
    mat=lambda k:np.asarray(snap[k])[np.ix_(idx,idx)]
    direct=mat("edges");recent=mat("recent");counts=mat("counts")
    for name in FITS:
        if not np.allclose(mat(name)[counts>0],0):raise ValueError("Latent overlap")
    edges={"cif_recent":recent,"cif_distance":mat("distance"),"cif_venue":mat("venue"),
           "original_combined":direct+mat("original"),"rank2":direct+mat("rank2"),
           "rank6":direct+mat("rank6"),"rank12":direct+mat("rank12"),
           "recent_rank6":direct+mat("recent_rank6"),"recent_both":recent+mat("recent_rank6")}
    result={k:p["predictions"][k] for k in ("baseline","linear_pair")}
    for name,e in edges.items():
        adj=e.sum(axis=1)/max(1,len(nums)-1)
        s=stage+adj[None,:];winner=softmax(logp+adj)
        best,_=joint_best(strengths(s,[1]*5),bundle["quinte"]["shortlist_limit"])
        result[name]={"p":winner.tolist(),"stage":s.tolist(),"top5":[nums[i] for i in best]}
    return {"numbers":nums,"predictions":result,"graph":p["graph"],"support":snap["support"]}

def pair_check(r,snap):
    """Truly previously unseen, currently classified pairs; descriptive logloss."""
    ps={p["numPmu"]:p for p in r["participants"] if classified(p)}
    nums=snap["numbers"];g=np.asarray(snap["elo"])*math.log(10.)
    count=np.asarray(snap["counts"]);loss=defaultdict(float);n=0
    matrices={k:np.asarray(snap[k]) for k in FITS}
    for i,a in enumerate(nums):
        for j in range(i+1,len(nums)):
            b=nums[j]
            if count[i,j] or a not in ps or b not in ps:continue
            y=float(ps[a]["ordreArrivee"]<ps[b]["ordreArrivee"])+.5*float(ps[a]["ordreArrivee"]==ps[b]["ordreArrivee"])
            x=g[i]-g[j];n+=1
            loss["baseline"]+=float(np.logaddexp(0.,x)-y*x)
            for name,m in matrices.items():
                z=x+m[i,j];loss[name]+=float(np.logaddexp(0.,z)-y*z)
    return {"pairs":n,"loss_sums":dict(loss)}

def report(rows):
    cif.NAMES=NAMES
    s=cif.report(rows)
    n=sum(r["pair_check"]["pairs"] for r in rows)
    s["unseen_pair_diagnostic"]={"pairs":n,"logloss":{k:sum(r["pair_check"]["loss_sums"].get(k,0.) for r in rows)/n for k in ("baseline",*FITS)} if n else {}}
    s["support"]={k:sum(r["support"].get(k,0) for r in rows) for k in ("distance","venue",*FITS)}
    return s

def run():
    if (DEST/"summary.json").exists():return
    q4.DEST=DEST/"reconstruction"
    records,targets=q4.load();q4_ids=set(targets)
    for r in records:
        if cif.START<=r["date"]<cif.SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    snaps,fits=snapshots(records,targets)
    dump(DEST/"fit_audit.json",fits)
    pair_checks={r["race_id"]:pair_check(r,snaps[r["race_id"]]) for r in records if r["race_id"] in targets}
    q4.START=cif.START
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,_=frozen();activation,bundle,_=activated()
    scored=[]
    for i,row in enumerate(rows):
        rid=row["race_id"];p=forecast(row,snaps.pop(rid),objects,activation,bundle)
        scored.append({"race_id":rid,"graph":p["graph"],"support":p["support"],"metrics":ce.metrics(p,targets[rid]),"pair_check":pair_checks[rid]})
        if (i+1)%500==0:print("Lot 1 evaluated",i+1,flush=True)
    a=[r for r in scored if r["race_id"][:10]<cif.SPLIT]
    b=[r for r in scored if cif.SPLIT<=r["race_id"][:10]<cif.SECOND]
    c=[r for r in scored if r["race_id"] in q4_ids]
    old=read(OUT/"hidden_interaction_field"/"summary.json")
    for rs,k in [(a,"first_half"),(b,"third_quarter"),(c,"october_november")]:
        for name,refname in [("baseline","baseline"),("linear_pair","linear_pair"),("original_combined","direct_plus_latent")]:
            ref=old[k]["metrics"][refname]["winner_logloss"]
            value=mean(r["metrics"][name]["winner_logloss"] for r in rs)
            # Original factor fit can differ numerically by graph insertion ordering.
            tolerance=1e-8 if name!="original_combined" else 1e-5
            if not math.isclose(value,ref,abs_tol=tolerance):raise ValueError("Original reference mismatch "+name+" "+str((value,ref)))
    dump(DEST/"rows.json",scored)
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"evaluated":len(scored),"fits":fits,
         "first_half":report(a),"third_quarter":report(b),"october_november":report(c),
         "model_modified":False,"promotion_allowed":False})

if __name__=="__main__":run()
