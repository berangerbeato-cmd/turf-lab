"""Research-only Lot 5: temporal response kernels, racing-load proxy, sliced transport.
Separate chronological fitting; no changes to operational V4 or cohort.
"""
import gc
import math
from collections import defaultdict,Counter
from datetime import date
from itertools import groupby
from statistics import mean
import numpy as np
from scipy.optimize import minimize
from scipy.special import logsumexp
from turf_lab.month_history import identity
from turf_lab.pilot import active
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.stage_ranking import strengths
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read,softmax
from scripts.analyze_v4_errors_phase2 import joint_best
from scripts.v4_elo_chronology_audit import classified
from scripts.v4_synergy_superposition_lot3 import pack,Likelihood
import scripts.v4_competitive_interaction_field as cif
import scripts.v4_contextual_elo as ce
import scripts.v4_q4_historical_control as q4

DEST=OUT/"transfer_metabolism_wasserstein_lot5"
NAMES=("baseline","temperature","transfer","metabolism","temporal_combined",
       "global_context","context_neighbors","wasserstein")
HALVES=(14.,60.,180.)
LOAD_HALVES=(7.,45.)
AXES=np.array([5,45,46])
DIRECTIONS=np.array([[1.,0,0],[0,1.,0],[0,0,1.],[1,1,0],[1,0,1],[0,1,1],[1,-1,0],[1,0,-1],[0,1,-1]])
DIRECTIONS/=np.linalg.norm(DIRECTIONS,axis=1)[:,None]
QUANTILES=np.linspace(.05,.95,10)
KNN=128
PROTOCOL={"version":"transfer_metabolism_wasserstein_lot5_1",
 "fit_period":["2026-01-01","2026-06-30"],"checks":[["2026-07-01","2026-09-30"],["2026-10-01","2026-11-21"]],
 "transfer":"three exponentially decayed signed classified performance residual kernels (14,60,180 days); prior-day global Elo expectation; plus distance-dependent prior residual response using exponential 60-day memory and centered distance; shrink by support+2; fitted linear correction",
 "metabolism":"scheduled race distance in km per active start, including DQ; fast 7-day and slow 45-day decay; coefficients constrained fast<=0 and slow>=0 in raw units; not measured training load or physiology",
 "wasserstein":"approximate sliced W2 via nine fixed unit projections and ten equally spaced interior quantiles of three frozen horse features (Elo, form, reliability); no imputed physical observations; zero standardized value for missing",
 "neighbor_controls":"global four-parameter correction; 128 nearest H1 races by field size and distance; same neighbor count using context plus sliced W2; one regularized local Newton update from global model; all ranks share correction; no later outcomes enter memory",
 "neighbor_weights":"exp(-distance/median selected distance), normalized; local ridge .10; Euclidean step norm clipped at .5; no search on checks",
 "fit":"separate winner and pooled five-stage ranking likelihood; temperature factor bounded .2 to 3; ridge .05; all standardization fitted only on H1; fixed frozen baseline",
 "primary":"transfer and metabolism vs temperature, combined vs individual; wasserstein vs context_neighbors and global_context; winner and ordered logloss",
 "limitations":["Archive-only retrospective final declarations, no proof of original publication time. All periods previously examined.",
 "Temporal kernels are statistical response proxies, not identified physical transfer functions; no training or physiological measurements.",
 "Distance scheduled, not distance actually completed; unknown distance skipped rather than imputed.",
 "Sliced distance is approximate and depends on fixed axes and projections; only H1 reference library.",
 "Local correction is a single damped Newton step, not a fully refitted local model.",
 "Fixed half-lives, signs, regularization and neighborhood size; exploratory nominal intervals.",
 "No odds, stakes, profitability or automatic promotion."],"research_only":True}

def positive_distance(v):
    return float(v)/1000. if isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and v>0 else None

def state_prior(state,t):
    if state is None:return np.zeros(3),np.zeros(3),np.zeros(5),np.zeros(2)
    last,s,c,d,l=state
    if t<last:raise ValueError("Nonchronological history")
    a=2.**(-(t-last)/np.array(HALVES))
    return s*a,c*a,d*a[1],l*2.**(-(t-last)/np.array(LOAD_HALVES))

def signals(state,t,dist):
    s,c,d,l=state_prior(state,t)
    n,sx,sy,sxx,sxy=d
    effect=0.
    if n>0 and dist is not None:
        slope=(sxy-sx*sy/n)/(1.+max(0.,sxx-sx*sx/n))
        effect=float(np.clip(slope*(dist-2.5-sx/n),-1.5,1.5))*n/(n+2.)
    return np.r_[s/(c+2.),effect,l],float(c[1])

def update_state(state,t,observations,loads):
    s,c,d,l=state_prior(state,t)
    if observations:
        s+=mean(y for y,_ in observations);c+=1.
        valid=[(y,x-2.5) for y,x in observations if x is not None]
        if valid:
            d+=np.mean([[1.,x,y,x*x,x*y] for y,x in valid],axis=0)
    if loads:l+=sum(loads)
    return t,s,c,d,l

def snapshot(records,targets):
    ratings=defaultdict(float);states={};out={};audit=Counter()
    for day,iterator in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        t=date.fromisoformat(day).toordinal();dg=defaultdict(float);obs=defaultdict(list);loads=defaultdict(list)
        for race in iterator:
            rid=race["race_id"];ps=[p for p in race["participants"] if p.get("statut")=="PARTANT"]
            ids=[identity(p) for p in ps];nums=[p["numPmu"] for p in ps];dist=positive_distance(race.get("distance_m"))
            if len(set(ids))!=len(ids) or len(set(nums))!=len(nums):raise ValueError("Duplicate horse")
            g=np.array([ratings[h] for h in ids],float)
            if rid in targets:
                values=[signals(states.get(h),t,dist) for h in ids]
                out[rid]={"numbers":nums,"identities":ids,"elo":(ce.center(g)/400.).tolist(),
                          "x":[v[0].tolist() for v in values],"support":[v[1] for v in values],"distance":dist}
            for h in ids:
                audit["active_starts"]+=1
                if dist is not None:loads[h].append(dist);audit["known_distance_starts"]+=1
            take=[i for i,p in enumerate(ps) if classified(p)]
            if not take:continue
            rank=np.array([ps[i]["ordreArrivee"] for i in take])
            actual=(rank[:,None]<rank[None,:]).astype(float)+.5*(rank[:,None]==rank[None,:])
            residual=actual-ce.expected(g[take]);delta=32.*residual.sum(axis=1)/max(1,len(take)-1)
            for i,v in zip(take,delta):
                dg[ids[i]]+=float(v)
                if len(take)>=2:obs[ids[i]].append((float(v)/8.,dist))
        for h,v in dg.items():ratings[h]+=v
        for h in set(obs)|set(loads):states[h]=update_state(states.get(h),t,obs[h],loads[h])
    if set(out)!=set(targets):raise ValueError("Missing snapshots")
    return out,dict(audit,historical_horses=len(states))

def context(r):
    n=len(r["numbers"]);d=r["distance"]
    return np.array([(n-13.)/5.,(d-2.5) if d is not None else 0.,float(d is None)])

def horse_features(r):
    raw=r["raw"];z=np.clip(raw[:,AXES],-3.,3.)
    z=np.where(raw[:,AXES+47]>0,0.,z)
    return z/2.

def profile(r):
    z=horse_features(r)@DIRECTIONS.T
    return np.quantile(z,QUANTILES,axis=0).ravel()/math.sqrt(len(DIRECTIONS)*len(QUANTILES))

def fit_temporal(lik,cols,constrained=False):
    cols=np.asarray(cols,int);pen=np.full(len(cols)+1,.05)
    bounds=[(-.8,2.)]+[(None,0.) if constrained and c==4 else (0.,None) if constrained and c==5 else (None,None) for c in cols]
    res=minimize(lambda b:lik.gradient(b,cols,pen),np.zeros(len(cols)+1),jac=True,method="L-BFGS-B",bounds=bounds,
        options={"maxiter":120,"ftol":1e-10,"gtol":1e-6})
    if not np.isfinite(res.x).all() or not math.isfinite(res.fun):raise ValueError("Nonfinite fit")
    return {"columns":cols.tolist(),"beta":res.x.tolist(),"status":"CONVERGED" if res.success else "NOT_CONVERGED",
            "iterations":int(res.nit),"objective":float(res.fun),"message":str(res.message)}

def local_arrays(r,beta,kind):
    z=horse_features(r);n=len(z);keep=np.ones(n,bool);g=np.zeros(4);h=np.zeros((4,4))
    bases=[r["win"]] if kind=="winner" else r["stage"]
    for k,b in enumerate(bases):
        j=r["truth"][k];x=np.column_stack((b,z));a=x[keep];p=softmax(b[keep]+a@beta)
        m=p@a;g+=m-x[j];v=a-m;h+=(v*p[:,None]).T@v;keep[j]=False
    return g/len(bases),h/len(bases)

def neighbor_step(beta,grad,hess,dist):
    n=min(KNN,len(dist));ids=np.argsort(dist,kind="stable")[:n]
    scale=max(float(np.median(dist[ids])),1e-6)
    w=np.exp(-dist[ids]/scale);w/=w.sum()
    g=w@grad[ids];h=np.einsum("r,rij->ij",w,hess[ids])
    delta=-np.linalg.solve(h+.10*np.eye(4),g)
    norm=np.linalg.norm(delta)
    if norm>.5:delta*=.5/norm
    result=beta+delta;result[0]=np.clip(result[0],-.8,2.)
    return result

def fit_all(train,mu,sd):
    x=np.concatenate([(r["temporal"]-mu)/sd for r in train])
    z=np.concatenate([horse_features(r) for r in train])
    models={};local={}
    for kind in ("winner","rank"):
        lik=Likelihood(train,x,kind)
        models[kind]={name:fit_temporal(lik,cols,constrained) for name,cols,constrained in
          (("temperature",[],False),("transfer",range(4),False),("metabolism",[4,5],True),
           ("temporal_combined",range(6),True))}
        m=fit_temporal(Likelihood(train,z,kind),range(3))
        models[kind]["global_context"]=m
        beta=np.array(m["beta"]);arrays=[local_arrays(r,beta,kind) for r in train]
        local[kind]=(beta,np.array([a[0] for a in arrays]),np.array([a[1] for a in arrays]))
        for name,v in models[kind].items():print("Lot 5 fit",kind,name,v["status"],v["objective"],flush=True)
    return models,local

def predict_scores(r,kind,models,local,dist_context,dist_transport,mu,sd):
    b=r["win"] if kind=="winner" else r["stage"];x=(r["temporal"]-mu)/sd
    out={"baseline":b}
    for name in ("temperature","transfer","metabolism","temporal_combined"):
        m=models[kind][name];beta=np.array(m["beta"]);cols=m["columns"]
        out[name]=(1.+beta[0])*b+(x[:,cols]@beta[1:] if cols else 0.)
    beta,g,h=local[kind];z=horse_features(r)
    for name,v in (("global_context",beta),("context_neighbors",neighbor_step(beta,g,h,dist_context)),
                   ("wasserstein",neighbor_step(beta,g,h,dist_transport))):
        out[name]=(1.+v[0])*b+z@v[1:]
    return out

def forecast(r,models,local,ctx,profiles,mu,sd,bundle):
    dc=np.sum((ctx-context(r))**2,axis=1)
    dw=dc+np.sum((profiles-profile(r))**2,axis=1)*4.
    win=predict_scores(r,"winner",models,local,dc,dw,mu,sd)
    rank=predict_scores(r,"rank",models,local,dc,dw,mu,sd)
    nums=r["numbers"];out={}
    for name in NAMES:
        p=r["base"] if name=="baseline" else softmax(win[name]);s=rank[name]
        best,_=joint_best(strengths(s,[1]*5),bundle["quinte"]["shortlist_limit"])
        out[name]={"p":p.tolist(),"stage":s.tolist(),"top5":[nums[i] for i in best]}
    return {"numbers":nums,"predictions":out}

def report(rows):
    from scripts.analyze_v4_opposition import paired_interval
    result={}
    for name in NAMES:
        ms=[r["metrics"][name] for r in rows]
        m={k:mean(x[k] for x in ms) for k in ("winner_logloss","winner_brier","ordered_logloss","top5_overlap")}
        for k in ("winner_top1","top5_exact"):m[k]=sum(x[k] for x in ms)
        refs={"baseline"}
        if name in ("transfer","metabolism","temporal_combined"):refs.add("temperature")
        if name=="temporal_combined":refs.update(("transfer","metabolism"))
        if name=="wasserstein":refs.update(("context_neighbors","global_context"))
        for ref in sorted(refs):
            for k in ("winner_logloss","ordered_logloss"):
                pairs=[{"race_id":r["race_id"],"baseline":{"winner_logloss":r["metrics"][ref][k]},
                    "candidate":{"winner_logloss":r["metrics"][name][k]}} for r in rows]
                m[k+"_vs_"+ref]={"delta":mean(p["candidate"]["winner_logloss"]-p["baseline"]["winner_logloss"] for p in pairs),
                    "nominal_day_bootstrap_95":paired_interval(pairs)}
        result[name]=m
    return {"races":len(rows),"metrics":result,"runner_rows":sum(r["runner_rows"] for r in rows),
            "prior_temporal_support":sum(r["prior_temporal_support"] for r in rows)}

def run():
    if (DEST/"summary.json").exists():return
    q4.DEST=DEST/"reconstruction";records,targets=q4.load();q4_ids=set(targets)
    for r in records:
        if cif.START<=r["date"]<cif.SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    snaps,audit=snapshot(records,targets);dump(DEST/"temporal_audit.json",audit)
    q4.START=cif.START
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,lock=frozen();activation,bundle,_=activated()
    races=[]
    for row in rows:
        rid=row["race_id"];r=pack(row,targets[rid],objects,activation,bundle);s=snaps.pop(rid)
        hs=active(row);idx=[s["numbers"].index(n) for n in r["numbers"]]
        if set(r["numbers"])!=set(s["numbers"]) or any(h["horse_id"]!=s["identities"][i] for h,i in zip(hs,idx)):
            raise ValueError("Runner identity mismatch")
        if not np.allclose([h["features"][5] for h in hs],np.asarray(s["elo"])[idx],rtol=0,atol=1e-8):
            raise ValueError("Elo baseline mismatch")
        r.update(temporal=np.asarray(s["x"])[idx],support=np.asarray(s["support"])[idx],distance=s["distance"]);races.append(r)
    del rows;gc.collect()
    train=[r for r in races if r["race_id"][:10]<cif.SPLIT];check=[r for r in races if r["race_id"][:10]>=cif.SPLIT]
    if not train or not check or max(r["race_id"][:10] for r in train)>=min(r["race_id"][:10] for r in check):
        raise ValueError("Chronological split failed")
    raw=np.concatenate([r["temporal"] for r in train]);mu=raw.mean(axis=0);sd=np.maximum(raw.std(axis=0),.1)
    models,local=fit_all(train,mu,sd)
    ctx=np.array([context(r) for r in train]);profiles=np.array([profile(r) for r in train])
    dump(DEST/"fit_lock.json",{"protocol":PROTOCOL,"train_races":len(train),"train_ids":[r["race_id"] for r in train],
        "mean":mu.tolist(),"scale":sd.tolist(),"models":models,"v4_model_hashes":lock["three_new_models_sha256"],
        "neighbor_library":{"context":ctx.tolist(),"profiles":profiles.tolist(),
         "grad_hessian":{k:{"beta":v[0].tolist(),"gradient":v[1].tolist(),"hessian":v[2].tolist()} for k,v in local.items()}},
        "fit_before_check_scoring":True})
    scored=[]
    for i,r in enumerate(check):
        rid=r["race_id"];p=forecast(r,models,local,ctx,profiles,mu,sd,bundle)
        scored.append({"race_id":rid,"runner_rows":len(r["numbers"]),"prior_temporal_support":int(np.sum(r["support"]>0)),
                      "metrics":ce.metrics(p,targets[rid])})
        if (i+1)%500==0:print("Lot 5 evaluated",i+1,flush=True)
    a=[r for r in scored if r["race_id"][:10]<cif.SECOND];b=[r for r in scored if r["race_id"] in q4_ids]
    old=read(OUT/"interactions_lot1"/"summary.json")
    for rs,k in [(a,"third_quarter"),(b,"october_november")]:
        for endpoint in ("winner_logloss","ordered_logloss"):
            if not math.isclose(mean(r["metrics"]["baseline"][endpoint] for r in rs),old[k]["metrics"]["baseline"][endpoint],rel_tol=0,abs_tol=1e-8):
                raise ValueError("Frozen baseline mismatch "+endpoint)
    dump(DEST/"rows.json",scored)
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"train_races":len(train),"evaluated":len(scored),"audit":audit,
        "third_quarter":report(a),"october_november":report(b),"fits":models,
        "model_modified":False,"promotion_allowed":False})

if __name__=="__main__":run()
