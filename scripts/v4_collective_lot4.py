"""Research-only Lot 4: exact Gibbs set tilt and latent race-level mixtures.
No production or prospective cohort modifications; no odds or wagering.
"""
import gc
import math
from functools import lru_cache
from itertools import combinations
from statistics import mean
import numpy as np
from scipy.optimize import minimize
from scipy.special import logsumexp
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.stage_ranking import strengths,ordered
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read,softmax
from scripts.analyze_v4_opposition import paired_interval
from scripts.v4_synergy_superposition_lot3 import pack
import scripts.v4_competitive_interaction_field as cif
import scripts.v4_q4_historical_control as q4

DEST=OUT/"collective_lot4"
NAMES=("baseline","gibbs_additive","boltzmann","phase1","phase2","phase3")
AXES=(5,45,46)
CROSS=tuple((a,b) for a in range(3) for b in range(a,3))
PROTOCOL={"version":"collective_lot4_1","fit":["2026-01-01","2026-06-30"],
 "checks":[["2026-07-01","2026-09-30"],["2026-10-01","2026-11-21"]],
 "set_distribution":"exact full-field subset dynamic programming on frozen five-stage ranker; no shortlist in any set metric",
 "boltzmann":"P(S) proportional to frozen unordered P0(S) times exp(beta dot features(S)); same tilt for every order of S, normalized over all sets",
 "gibbs_features":"three frozen standardized features (Elo, weighted form, reliability), centered within field and bounded; additive means and within-horse products (9 terms); six between-horse products",
 "gibbs_controls":"unmodified baseline; additive Gibbs with identical ridge; winner head unchanged for both Gibbs variants",
 "phase":"1,2,3 experts each with positive scale of frozen logits and three horse-feature shifts; gate uses field size and frozen winner entropy; fixed latent regime for entire ranking; separate winner and rank heads",
 "phase_training":"maximize mixture likelihood of winner or full observed ordered five, never switch regime per rank; gate and experts learned on H1 only",
 "ridge":.05,"optimizer_maxiter":120,"primary":"paired ordered and unordered top5 logloss versus baseline and matching simpler controls; winner logloss for PHASE",
 "limitations":["Retrospective archives with final declarations and previously inspected 2026 periods.",
 "No evidence that fitted regimes correspond to actual tactics or physical phases.",
 "Exact finite-set probabilities are mathematical model outputs, not proven real probabilities.",
 "Fixed features, regularization, initializations and model families chosen in advance; nominal intervals, no multiplicity correction.",
 "Full-field set selection differs from operational shortlist; baseline uses identical full-field rule here.",
 "No odds, stakes, profitability or automatic promotion."],"research_only":True}

def horse_features(r):
    z=np.clip(np.asarray(r["raw"])[:,AXES],-3.,3.)
    z=np.where(np.asarray(r["raw"])[:,np.array(AXES)+47]>0,0.,z)
    return np.clip(z-z.mean(axis=0),-3.,3.)/2.

def gate_features(r):
    p=np.asarray(r["base"]);n=len(p)
    h=-np.dot(p,np.log(np.maximum(p,1e-300)))/math.log(n)
    return np.array([1.,(n-13.)/5.,(h-.8)*5.])

@lru_cache(maxsize=32)
def layout(n):
    sets=[tuple(combinations(range(n),k)) for k in range(6)]
    links=[]
    for k in range(1,6):
        prev={s:i for i,s in enumerate(sets[k-1])}
        parent=np.array([[prev[s[:j]+s[j+1:]] for j in range(k)] for s in sets[k]],int)
        chosen=np.array(sets[k],int)
        remain=np.array([[i for i in range(n) if i not in s] for s in sets[k-1]],int)
        links.append((parent,chosen,remain))
    return np.array(sets[5],int),links

def set_probs(stage):
    n=stage.shape[1];sets,links=layout(n);w=strengths(stage,[1]*5)
    dp=np.ones(1)
    for k,(parent,chosen,remain) in enumerate(links):
        den=w[k,remain].sum(axis=1)
        dp=np.sum((dp/den)[parent]*w[k,chosen],axis=1)
    if not np.isfinite(dp).all() or not np.isclose(dp.sum(),1.,atol=1e-9,rtol=0):
        raise ValueError("Invalid exact set distribution")
    return dp

def set_design(r):
    z=horse_features(r);sets,_=layout(len(z));v=z[sets];s=v.sum(axis=1)
    within=np.column_stack([(v[:,:,a]*v[:,:,b]).sum(axis=1) for a,b in CROSS])
    between=np.column_stack([s[:,a]*s[:,b]-within[:,j] for j,(a,b) in enumerate(CROSS)])
    return np.column_stack((s/5.,within/5.,between/20.))

def truth_set_index(r):
    sets,_=layout(len(r["numbers"]));t=np.sort(r["truth"])
    hits=np.flatnonzero(np.all(sets==t,axis=1))
    if len(hits)!=1:raise ValueError("Truth set missing")
    return int(hits[0])

def gibbs_data(races):
    sizes=[math.comb(len(r["numbers"]),5) for r in races]
    starts=np.r_[0,np.cumsum(sizes)[:-1]];total=sum(sizes)
    x=np.empty((total,15),float);off=np.empty(total);truth=[]
    for r,start,n in zip(races,starts,sizes):
        x[start:start+n]=set_design(r)
        off[start:start+n]=np.log(np.maximum(set_probs(r["stage"]),1e-300))
        truth.append(start+truth_set_index(r))
    return x,off,starts,np.array(sizes),np.array(truth)

def gibbs_fit(data,full):
    x,off,starts,sizes,truth=data;n=len(starts)
    def objective(b):
        s=off+x@b
        mx=np.maximum.reduceat(s,starts)
        e=np.exp(s-np.repeat(mx,sizes));den=np.add.reduceat(e,starts)
        loss=np.mean(np.log(den)+mx-s[truth])+.025*np.dot(b,b)
        err=e/np.repeat(den,sizes);err[truth]-=1
        return float(loss),x.T@err/n+.05*b
    bounds=[(-5.,5.)]*9+([(-5.,5.)]*6 if full else [(0.,0.)]*6)
    res=minimize(objective,np.zeros(15),jac=True,method="L-BFGS-B",bounds=bounds,
        options={"maxiter":120,"ftol":1e-10,"gtol":1e-6})
    return fitted(res)

def fitted(res):
    if not np.isfinite(res.x).all() or not math.isfinite(res.fun):raise ValueError("Nonfinite fit")
    return {"beta":res.x.tolist(),"status":"CONVERGED" if res.success else "NOT_CONVERGED",
        "iterations":int(res.nit),"objective":float(res.fun),"message":str(res.message)}

def phase_data(races,kind):
    R=len(races);K=1 if kind=="winner" else 5;N=max(len(r["numbers"]) for r in races)
    base=np.zeros((R,K,N));z=np.zeros((R,N,3));mask=np.zeros((R,K,N),bool);target=np.zeros((R,K),int)
    gate=np.array([gate_features(r) for r in races])
    for i,r in enumerate(races):
        n=len(r["numbers"]);z[i,:n]=horse_features(r)
        base[i,:,:n]=r["win"][None,:] if K==1 else r["stage"]
        keep=np.arange(N)<n
        for k in range(K):
            mask[i,k]=keep;target[i,k]=r["truth"][k];keep[target[i,k]]=False
    return base,z,mask,target,gate

def unpack(beta,m):
    b=np.asarray(beta);expert=b[:4*m].reshape(m,4)
    gates=np.zeros((m,3))
    if m>1:gates[1:]=b[4*m:].reshape(m-1,3)
    return expert,gates

def phase_objective(beta,data,m):
    base,z,mask,target,gate=data;R,K,N=base.shape;ex,g=unpack(beta,m)
    logpi=gate@g.T;logpi-=logsumexp(logpi,axis=1)[:,None]
    ll=np.empty((R,m));derivatives=[]
    ii=np.arange(R)[:,None];kk=np.arange(K)[None,:]
    for j in range(m):
        score=(1.+ex[j,0])*base+(z@ex[j,1:])[:,None,:]
        score=np.where(mask,score,-np.inf)
        norm=logsumexp(score,axis=2)
        ll[:,j]=(score[ii,kk,target]-norm).sum(axis=1)
        err=np.exp(score-norm[:,:,None]);err[ii,kk,target]-=1.
        derivatives.append((np.sum(err*base,axis=(1,2)),np.einsum("rkn,rnf->rf",err,z)))
    joint=logpi+ll;norm=logsumexp(joint,axis=1);resp=np.exp(joint-norm[:,None])
    loss=-mean(norm)/K+.025*np.dot(beta,beta)
    grad=np.empty((m,4))
    for j,(g0,gz) in enumerate(derivatives):
        grad[j,0]=np.dot(resp[:,j],g0)/(R*K)
        grad[j,1:]=resp[:,j]@gz/(R*K)
    gg=(np.exp(logpi)-resp).T@gate/(R*K)
    return float(loss),np.r_[grad.ravel(),gg[1:].ravel()]+.05*beta

def phase_fit(data,m):
    initial=np.zeros(4*m+3*(m-1))
    if m>1:initial[:4*m:4]=np.linspace(-.35,.35,m)
    bounds=([(-.75,2.)]+[(-3.,3.)]*3)*m+[(-4.,4.)]*(3*(m-1))
    res=minimize(lambda b:phase_objective(b,data,m),initial,jac=True,method="L-BFGS-B",bounds=bounds,
                 options={"maxiter":120,"ftol":1e-10,"gtol":1e-6})
    result=fitted(res);result["regimes"]=m
    ex,g=unpack(res.x,m);result["expert_scales"]=(1.+ex[:,0]).tolist()
    result["mean_gate_weights"]=np.mean(np.exp(data[4]@g.T-logsumexp(data[4]@g.T,axis=1)[:,None]),axis=0).tolist()
    return result

def experts(r,model,kind):
    m=model["regimes"];ex,g=unpack(model["beta"],m);z=horse_features(r)
    pi=softmax(g@gate_features(r));base=r["win"] if kind=="winner" else r["stage"]
    scores=[(1.+e[0])*base+z@e[1:] for e in ex]
    return pi,scores

def metrics(r,p,sets_p,order_p):
    t=r["truth"];i=t[0];idx=truth_set_index(r);sets,_=layout(len(p));best=sets[int(np.argmax(sets_p))]
    if not np.isclose(np.sum(p),1.) or not np.isclose(np.sum(sets_p),1.) or not 0<order_p<=1.000000001:
        raise ValueError("Probability invariants")
    return {"winner_logloss":-math.log(max(1e-300,p[i])),"winner_brier":float(np.sum((p-(np.arange(len(p))==i))**2)),
      "winner_top1":int(np.argmax(p)==i),"ordered_logloss":-math.log(max(1e-300,order_p)),
      "unordered_logloss":-math.log(max(1e-300,sets_p[idx])),"top5_overlap":len(set(best)&set(t)),
      "top5_exact":int(set(best)==set(t))}

def score(r,models):
    base=r["base"];stage=r["stage"];t=r["truth"];idx=truth_set_index(r)
    ps=set_probs(stage);po=ordered(strengths(stage,[1]*5),t)
    out={"baseline":metrics(r,base,ps,po)};x=set_design(r)
    for name in ("gibbs_additive","boltzmann"):
        tilt=x@np.array(models[name]["beta"]);logw=np.log(np.maximum(ps,1e-300))+tilt
        logz=logsumexp(logw);q=np.exp(logw-logz)
        out[name]=metrics(r,base,q,po*math.exp(tilt[idx]-logz))
    for m in (1,2,3):
        name="phase"+str(m)
        pi,s=experts(r,models[name]["winner"],"winner")
        p=sum(w*softmax(a) for w,a in zip(pi,s))
        pi,s=experts(r,models[name]["rank"],"rank")
        q=sum(w*set_probs(a) for w,a in zip(pi,s))
        o=sum(w*ordered(strengths(a,[1]*5),t) for w,a in zip(pi,s))
        out[name]=metrics(r,p,q,o)
    return out

def report(rows):
    result={}
    for name in NAMES:
        ms=[r["metrics"][name] for r in rows]
        m={k:mean(x[k] for x in ms) for k in ms[0]}
        for k in ("winner_top1","top5_exact"):m[k]=sum(x[k] for x in ms)
        for ref in ("baseline","gibbs_additive" if name=="boltzmann" else "phase1" if name in ("phase2","phase3") else "baseline"):
            for endpoint in ("winner_logloss","ordered_logloss","unordered_logloss"):
                pairs=[{"race_id":r["race_id"],"baseline":{"winner_logloss":r["metrics"][ref][endpoint]},
                    "candidate":{"winner_logloss":r["metrics"][name][endpoint]}} for r in rows]
                m[endpoint+"_vs_"+ref]={"delta":mean(p["candidate"]["winner_logloss"]-p["baseline"]["winner_logloss"] for p in pairs),
                     "nominal_day_bootstrap_95":paired_interval(pairs)}
        result[name]=m
    return {"races":len(rows),"metrics":result}

def run():
    if (DEST/"summary.json").exists():return
    q4.DEST=DEST/"reconstruction";records,targets=q4.load();q4_ids=set(targets)
    for r in records:
        if cif.START<=r["date"]<cif.SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    q4.START=cif.START
    rows=q4.frames(records,targets);del records;gc.collect()
    objects,lock=frozen();activation,bundle,_=activated()
    races=[pack(row,targets[row["race_id"]],objects,activation,bundle) for row in rows];del rows;gc.collect()
    train=[r for r in races if r["race_id"][:10]<cif.SPLIT];check=[r for r in races if r["race_id"][:10]>=cif.SPLIT]
    if not train or not check or max(r["race_id"][:10] for r in train)>=min(r["race_id"][:10] for r in check):
        raise ValueError("Chronological split failed")
    models={};data=gibbs_data(train)
    for name,full in (("gibbs_additive",False),("boltzmann",True)):
        models[name]=gibbs_fit(data,full);print(name,models[name],flush=True)
    del data;gc.collect()
    for kind in ("winner","rank"):
        data=phase_data(train,kind)
        for m in (1,2,3):
            name="phase"+str(m);models.setdefault(name,{})[kind]=phase_fit(data,m)
            print(name,kind,models[name][kind],flush=True)
        del data;gc.collect()
    dump(DEST/"fit_lock.json",{"protocol":PROTOCOL,"train_races":len(train),"train_ids":[r["race_id"] for r in train],
        "models":models,"v4_model_hashes":lock["three_new_models_sha256"],"fit_before_check_scoring":True})
    scored=[]
    for i,r in enumerate(check):
        scored.append({"race_id":r["race_id"],"metrics":score(r,models)})
        if (i+1)%500==0:print("Lot 4 evaluated",i+1,flush=True)
    a=[r for r in scored if r["race_id"][:10]<cif.SECOND];b=[r for r in scored if r["race_id"] in q4_ids]
    old=read(OUT/"interactions_lot1"/"summary.json")
    for rs,k in [(a,"third_quarter"),(b,"october_november")]:
        for endpoint in ("winner_logloss","ordered_logloss"):
            if not math.isclose(mean(r["metrics"]["baseline"][endpoint] for r in rs),old[k]["metrics"]["baseline"][endpoint],rel_tol=0,abs_tol=1e-8):
                raise ValueError("Frozen baseline mismatch "+endpoint)
    dump(DEST/"rows.json",scored)
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"train_races":len(train),"evaluated":len(scored),
        "third_quarter":report(a),"october_november":report(b),"fits":models,
        "model_modified":False,"promotion_allowed":False})

if __name__=="__main__":run()
