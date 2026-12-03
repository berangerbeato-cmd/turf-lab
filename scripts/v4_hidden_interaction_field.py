"""Research-only NEPTUNE: infer unobserved residual relations, not physical causes.
Observed pair graph from CIF; common-opponent paths and regularized antisymmetric
latent factors are evaluated separately. No production or cohort edits.
"""
import gc
import math
from collections import defaultdict,Counter
from itertools import groupby
from statistics import mean
import numpy as np
from scipy.optimize import minimize
from turf_lab.month_history import identity
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read,softmax
from scripts.analyze_v4_errors_phase2 import joint_best
from scripts.v4_elo_chronology_audit import classified
from turf_lab.stage_ranking import strengths
import scripts.v4_competitive_interaction_field as cif
import scripts.v4_contextual_elo as ce
import scripts.v4_q4_historical_control as q4

DEST=OUT/"hidden_interaction_field"
NAMES=("baseline","linear_pair","indirect_paths","latent_only","direct_plus_paths","direct_plus_latent")
BOUNDARIES=(cif.START,cif.SPLIT,cif.SECOND)
PROTOCOL={"version":"neptune_hidden_interaction_1","primary":"direct_plus_latent",
 "periods":[[cif.START,"2026-06-30"],[cif.SPLIT,"2026-09-30"],[cif.SECOND,"2026-11-21"]],
 "graph":"CIF pairwise classified result residual relative to contemporaneous global Elo; prior days only",
 "common_opponents":"unobserved pair i,j: weighted mean of observed residual edges i,k plus k,j; weight min edge support, shrink by total weight plus 10, fixed half scale",
 "latent":"masked weighted least squares on observed antisymmetric residual edges, rank at most 6 (3 factor pairs); ridge penalty 1, fixed seed, up to 30 optimizer iterations; no fitting to current or future days",
 "latent_schedule":"refit at first archive day on or after each period boundary, using all earlier days only",
 "latent_min_degree":5,"latent_min_observations":1,"latent_scale":0.5,
 "missing_policy":"only infer absent pairs with common-opponent evidence or both supported latent nodes; otherwise zero incremental correction",
 "controls":"same frozen V4 and same direct linear pair adjustment as CIF; missing-edge-only and combined variants",
 "primary_endpoint":"paired winner logloss; ordered logloss secondary",
 "research_only":True,"no_automatic_promotion":True,
 "limitations":["Previously inspected historical periods; exploratory only.",
 "Latent axes are nonidentifiable up to transformations; they are not established physical forces or causal influences.",
 "Missing pairs are not missing at random. Race selection, age, changing form and incomplete history may confound residual patterns.",
 "Fixed rank, regularization, scale and refit boundaries are investigator choices.",
 "Factor fit uses historical pair residuals, not time-series tracking of actual positions during races.",
 "No odds, stakes, profitability or production modification."]}

def observed(adj,a,b):
    s,n=adj.get(a,{}).get(b,(0.,0))
    return 4.*s/(n+5.),n

def path_estimate(adj,a,b):
    aa=adj.get(a,{});bb=adj.get(b,{})
    small,large=(aa,bb) if len(aa)<=len(bb) else (bb,aa)
    s=w=0.;k=0
    for node in small:
        if node==a or node==b or node not in large:continue
        av,an=observed(adj,a,node);bv,bn=observed(adj,node,b)
        weight=min(an,bn)
        if weight<=0:continue
        s+=weight*(av+bv);w+=weight;k+=1
    return .5*s/(w+10.),k

def latent_fit(adj,rank=3,maxiter=30):
    nodes=sorted(h for h,nb in adj.items() if len(nb)>=5)
    ix={h:i for i,h in enumerate(nodes)}
    ii=[];jj=[];yy=[];ww=[]
    for a in nodes:
        for b,(s,n) in adj[a].items():
            if b not in ix or a>=b:continue
            ii.append(ix[a]);jj.append(ix[b]);yy.append(4.*s/(n+5.));ww.append(min(5.,float(n)))
    if not ii:return {},None,{"nodes":0,"edges":0,"status":"NO_EVIDENCE"}
    i=np.asarray(ii,int);j=np.asarray(jj,int);y=np.asarray(yy);w=np.asarray(ww)
    del ii,jj,yy,ww
    n=len(nodes);rng=np.random.default_rng(20261203)
    # Learned only on observed entries. The objective uses antisymmetric bilinear factors.
    def objective(flat):
        z=flat.reshape(2,n,rank);u,v=z
        pred=np.sum(u[i]*v[j]-v[i]*u[j],axis=1)
        err=pred-y;g=w*err
        loss=.5*np.dot(w,err*err)+.5*np.dot(flat,flat)
        gu=u.copy();gv=v.copy()
        for d in range(rank):
            gu[:,d]+=np.bincount(i,g*v[j,d],minlength=n)-np.bincount(j,g*v[i,d],minlength=n)
            gv[:,d]+=np.bincount(j,g*u[i,d],minlength=n)-np.bincount(i,g*u[j,d],minlength=n)
        return float(loss),np.stack((gu,gv)).ravel()
    initial=rng.normal(0,.1,size=(2,n,rank)).ravel()
    base=.5*float(np.dot(w,y*y))
    fit=minimize(objective,initial,jac=True,method="L-BFGS-B",options={"maxiter":maxiter,"maxcor":5,"ftol":1e-7})
    if not np.isfinite(fit.x).all() or not math.isfinite(fit.fun):raise ValueError("Nonfinite latent fit")
    if fit.fun>=base:
        return {},None,{"nodes":n,"edges":len(i),"status":"ZERO_FALLBACK","loss":float(fit.fun),"zero_loss":base}
    z=fit.x.reshape(2,n,rank)
    return ix,z,{"nodes":n,"edges":len(i),"status":"CONVERGED" if fit.success else "ITERATION_LIMIT_OR_STOP",
         "iterations":int(fit.nit),"loss":float(fit.fun),"zero_loss":base,"message":str(fit.message)}

def latent_estimate(index,z,a,b):
    if z is None or a not in index or b not in index:return 0.,False
    i,j=index[a],index[b];u,v=z
    return .5*float(np.clip(u[i]@v[j]-v[i]@u[j],-2.,2.)),True

def snapshot(records,targets):
    ratings=defaultdict(float);adj=defaultdict(dict);out={};fits=[];index={};z=None;bound=0
    for day,iterator in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        while bound<len(BOUNDARIES) and day>=BOUNDARIES[bound]:
            index,z,diag=latent_fit(adj);fits.append({"cutoff":BOUNDARIES[bound],"fitted_before":day,**diag})
            print("Hidden factors fit",fits[-1],flush=True);bound+=1
        dg=defaultdict(float);ds=defaultdict(float);dn=Counter()
        for race in iterator:
            rid=race["race_id"];ps=[p for p in race["participants"] if p.get("statut")=="PARTANT"]
            ids=[identity(p) for p in ps];nums=[p["numPmu"] for p in ps]
            if len(set(ids))!=len(ids) or len(set(nums))!=len(nums):raise ValueError("Duplicate horse")
            g=np.array([ratings[h] for h in ids],float)
            if rid in targets:
                n=len(ids);direct=np.zeros((n,n));count=np.zeros((n,n),int)
                paths=np.zeros((n,n));latent=np.zeros((n,n));p_support=l_support=0
                for i in range(n):
                    for j in range(i+1,n):
                        a,b=ids[i],ids[j];v,k=observed(adj,a,b)
                        direct[i,j]=v;direct[j,i]=-v;count[i,j]=count[j,i]=k
                        if k:continue
                        v,k=path_estimate(adj,a,b)
                        paths[i,j]=v;paths[j,i]=-v;p_support+=int(k>0)
                        v,ok=latent_estimate(index,z,a,b)
                        latent[i,j]=v;latent[j,i]=-v;l_support+=int(ok)
                out[rid]={"numbers":nums,"identities":ids,"elo":(ce.center(g)/400.).tolist(),
                          "edges":direct.tolist(),"counts":count.tolist(),
                          "paths":paths.tolist(),"latent":latent.tolist(),
                          "path_support":p_support,"latent_support":l_support}
            take=[i for i,p in enumerate(ps) if classified(p)]
            if not take:continue
            rank=np.array([ps[i]["ordreArrivee"] for i in take])
            actual=(rank[:,None]<rank[None,:]).astype(float)+.5*(rank[:,None]==rank[None,:])
            residual=actual-ce.expected(g[take]);update=32.*residual.sum(axis=1)/max(1,len(take)-1)
            for i,v in zip(take,update):dg[ids[i]]+=float(v)
            for i in range(len(take)):
                for j in range(i+1,len(take)):
                    a,b=ids[take[i]],ids[take[j]]
                    key=(a,b) if a<b else (b,a)
                    ds[key]+=float(residual[i,j])*(1. if a<b else -1.);dn[key]+=1
        for h,v in dg.items():ratings[h]+=v
        for (a,b),v in ds.items():
            s,n=adj[a].get(b,(0.,0));s+=v;n+=dn[(a,b)]
            adj[a][b]=(s,n);adj[b][a]=(-s,n)
    if set(out)!=set(targets):raise ValueError("Missing snapshots")
    return out,fits

def forecast(row,snap,objects,activation,bundle):
    p=cif.forecast(row,snap,objects,activation,bundle)
    nums=p["numbers"];idx=[snap["numbers"].index(n) for n in nums]
    base=p["predictions"]["baseline"];logp=np.log(np.maximum(base["p"],1e-300))
    stage=np.asarray(base["stage"]);direct=np.asarray(snap["edges"])[np.ix_(idx,idx)]
    paths=np.asarray(snap["paths"])[np.ix_(idx,idx)];latent=np.asarray(snap["latent"])[np.ix_(idx,idx)]
    count=np.asarray(snap["counts"])[np.ix_(idx,idx)]
    for e in (paths,latent):
        if not np.allclose(e,-e.T) or not np.allclose(e[count>0],0):raise ValueError("Inferred edge overlap or asymmetry")
    result={k:p["predictions"][k] for k in ("baseline","linear_pair")}
    for name,e in [("indirect_paths",paths),("latent_only",latent),("direct_plus_paths",direct+paths),("direct_plus_latent",direct+latent)]:
        adj=e.sum(axis=1)/max(1,len(nums)-1)
        s=stage+adj[None,:];winner=softmax(logp+adj)
        best,_=joint_best(strengths(s,[1]*5),bundle["quinte"]["shortlist_limit"])
        result[name]={"p":winner.tolist(),"stage":s.tolist(),"top5":[nums[i] for i in best]}
    return {"numbers":nums,"predictions":result,"graph":p["graph"],
            "path_support":snap["path_support"],"latent_support":snap["latent_support"]}

def report(rows):
    if not rows:return None
    cif.NAMES=NAMES
    s=cif.report(rows)
    unknown=sum(r["graph"]["pairs"]-r["graph"]["observed"] for r in rows)
    s["missing_edges"]={"potential":unknown,"path_supported":sum(r["path_support"] for r in rows),
                         "latent_supported":sum(r["latent_support"] for r in rows)}
    return s

def run():
    if (DEST/"summary.json").exists():return
    q4.DEST=DEST/"reconstruction"
    records,targets=q4.load();q4_ids=set(targets)
    for r in records:
        if cif.START<=r["date"]<cif.SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    snaps,fits=snapshot(records,targets)
    dump(DEST/"latent_fit_audit.json",fits)
    q4.START=cif.START
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,_=frozen();activation,bundle,_=activated()
    scored=[]
    for i,row in enumerate(rows):
        rid=row["race_id"];p=forecast(row,snaps[rid],objects,activation,bundle)
        scored.append({"race_id":rid,"graph":p["graph"],"path_support":p["path_support"],
                       "latent_support":p["latent_support"],"metrics":ce.metrics(p,targets[rid])})
        if (i+1)%500==0:print("Hidden relations evaluated",i+1,flush=True)
    a=[r for r in scored if r["race_id"][:10]<cif.SPLIT]
    b=[r for r in scored if cif.SPLIT<=r["race_id"][:10]<cif.SECOND]
    c=[r for r in scored if r["race_id"] in q4_ids]
    old=read(OUT/"competitive_interaction_field"/"summary.json")
    for rs,key in [(a,"first_half"),(b,"third_quarter"),(c,"october_november")]:
        for name in ("baseline","linear_pair"):
            ref=old[key]["metrics"][name]["winner_logloss"]
            if not math.isclose(mean(r["metrics"][name]["winner_logloss"] for r in rs),ref,abs_tol=1e-8):
                raise ValueError("CIF reference mismatch "+name)
    dump(DEST/"rows.json",scored)
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"evaluated":len(scored),"fits":fits,
         "first_half":report(a),"third_quarter":report(b),"october_november":report(c),
         "model_modified":False,"promotion_allowed":False})

if __name__=="__main__":run()
