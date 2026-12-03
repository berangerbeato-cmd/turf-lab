"""Lot 3: regularized, conditional feature interactions with chronological fit lock.
Statistical analogues only: no quantum advantage or formal PID claim.
"""
import gc
import math
from statistics import mean
import numpy as np
from scipy.optimize import minimize
from scipy.special import logsumexp
from turf_lab.pilot import active,vector
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated,residual_dq
from turf_lab.v4_next_research import predict_dq,apply_context
from turf_lab.stage_ranking import strengths
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read,softmax
from scripts.analyze_v4_errors_phase2 import joint_best
from scripts.analyze_v4_opposition import paired_interval
import scripts.v4_competitive_interaction_field as cif
import scripts.v4_contextual_elo as ce
import scripts.v4_q4_historical_control as q4

DEST=OUT/"synergy_superposition_lot3"
PAIRS=np.array([(i,j) for i in range(47) for j in range(i+1,47)],int)
MAIN=94;CURVE=141;WIDTH=CURVE+len(PAIRS)
NAMES=("baseline","temperature","additive","curvature","synergy64","superposition1081")
PROTOCOL={"version":"synergy_superposition_lot3_1",
 "fit_period":["2026-01-01","2026-06-30"],"checks":[["2026-07-01","2026-09-30"],["2026-10-01","2026-11-21"]],
 "features":"47 frozen winner-standardized values clipped +/-3; original 47 missing indicators; 47 squares; all 1081 distinct pair products; missing value products zero before centering",
 "scale":"training-only column mean and std with floor .25; no target-period fitting",
 "offset":"frozen V4 winner probabilities and stage logits, centered per race; temperature adjustment coefficient shared across rank stages",
 "controls":"unmodified V4, temperature only, 94 additive terms, additive plus 47 squared terms",
 "synergy":"64 pairs with largest absolute conditional likelihood gradient at fitted curvature model, selected using H1 only, separately for winner and rank",
 "superposition":"all 1081 products, classical quadratic feature interaction, ridge regularized",
 "fit":"separate winner and pooled five-stage conditional rank likelihood; rank stages share correction; true prefix used only in likelihood training and evaluation, never forecast",
 "ridge":{"temperature":.05,"main_and_square":.05,"pair":.20},"optimizer":{"maxiter":150,"ftol":1e-10,"gtol":1e-6},
 "primary":"synergy64 and superposition1081 versus curvature control, on both later periods; V4 comparison secondary",
 "research_only":True,"no_automatic_promotion":True,
 "limitations":["All 2026 periods previously inspected by other research; not independent prospective validation.",
 "Archive-only reconstructed features, final starter declarations, no proof of original publication time.",
 "The frozen V4 uses separate winner and rank heads; this correction preserves that architecture.",
 "Pair interaction terms are not partial information decomposition, proof of causality or quantum mechanics.",
 "Fixed clipping, ridge, screening size and pooled rank correction are investigator choices; no search on checks.",
 "Missingness indicators are additive only, not included in the 1081 interaction terms.",
 "No odds, stakes or profitability inference."]}

def design(raw):
    a=np.asarray(raw,float)
    if a.ndim!=2 or a.shape[1]!=94 or not np.isfinite(a).all():raise ValueError("Invalid feature vector")
    z=np.clip(a[:,:47],-3.,3.)
    if np.any((a[:,47:]!=0)&(a[:,47:]!=1)):raise ValueError("Invalid missing flags")
    z=np.where(a[:,47:]>0,0.,z)
    return np.concatenate((z,a[:,47:],z*z,z[:,PAIRS[:,0]]*z[:,PAIRS[:,1]]),axis=1)

def pack(row,truth,objects,activation,bundle):
    hs=active(row);nums=[h["number"] for h in hs]
    win=objects["winner"];rank=objects["ranking"]
    x=np.asarray([vector(h["features"],win["model"]["transform"]) for h in hs])
    rx=np.asarray([vector(h["features"],{"mean":rank["mean"],"scale":rank["scale"]}) for h in hs])
    ww=np.asarray(win["model"]["weights"])/win["temperature"]
    rw=np.asarray(rank["coefficients"])/np.asarray(rank["temperatures"])[:,None]
    p0=dict(zip(nums,softmax(x@ww).tolist()))
    p,_=apply_context(p0,row["venue"],row["start_type"],row["distance_m"],bundle["race_context"])
    dq=predict_dq([row],bundle["disqualification"])[row["race_id"]]
    p=residual_dq(p,dq,activation["coefficient"])
    base=np.array([p[n] for n in nums]);w=np.log(np.maximum(base,1e-300));w-=w.mean()
    stage=rw@rx.T;stage-=stage.mean(axis=1,keepdims=True)
    return {"race_id":row["race_id"],"numbers":nums,"truth":[nums.index(n) for n in truth],
            "raw":x,"win":w,"stage":stage,"base":base}

def normalize(x,mu,sd):
    return (x-mu)/sd

class Likelihood:
    """Padded groups, flattened runner matrix; all rank positions pooled."""
    def __init__(self,races,x,kind):
        self.x=x;self.kind=kind
        width=max(len(r["numbers"]) for r in races)
        ids=[];masks=[];bases=[];targets=[];offset=0
        for r in races:
            n=len(r["numbers"])
            keep=np.arange(width)<n
            inds=np.zeros(width,int);inds[:n]=np.arange(offset,offset+n)
            for k in range(1 if kind=="winner" else 5):
                base=np.zeros(width)
                base[:n]=r["win"] if kind=="winner" else r["stage"][k]
                ids.append(inds.copy());masks.append(keep.copy());bases.append(base)
                j=r["truth"][k];targets.append(j);keep[j]=False
            offset+=n
        self.ids=np.asarray(ids);self.mask=np.asarray(masks);self.base=np.asarray(bases)
        self.truth=np.asarray(targets);self.group=np.arange(len(ids));self.n=len(ids)
        if offset!=len(x) or not np.all(self.mask[self.group,self.truth]):raise ValueError("Likelihood indexing")
    def gradient(self,beta,cols,penalty,full_gradient=False):
        if len(beta)!=len(cols)+1:raise ValueError("Coefficient count")
        delta=self.x[:,cols]@beta[1:] if len(cols) else np.zeros(len(self.x))
        score=(1.+beta[0])*self.base+delta[self.ids]
        score=np.where(self.mask,score,-np.inf)
        z=logsumexp(score,axis=1)
        loss=mean(z-score[self.group,self.truth])+.5*np.dot(penalty,beta*beta)
        err=np.exp(score-z[:,None]);err[self.group,self.truth]-=1.
        err/=self.n
        e=np.bincount(self.ids.ravel(),weights=err.ravel(),minlength=len(self.x))
        g0=float(np.sum(err*self.base))
        if full_gradient:return float(loss),g0,self.x.T@e
        gx=self.x[:,cols].T@e if len(cols) else np.empty(0)
        return float(loss),np.r_[g0,gx]+penalty*beta

def train_one(lik,cols,initial=None):
    cols=np.asarray(cols,int)
    pen=np.r_[.05,np.where(cols<CURVE,.05,.20)]
    start=np.zeros(len(cols)+1) if initial is None else np.asarray(initial,float)
    bounds=[(-.8,2.)]+[(None,None)]*len(cols)
    opt=minimize(lambda b:lik.gradient(b,cols,pen),start,jac=True,method="L-BFGS-B",
                 bounds=bounds,options={"maxiter":150,"ftol":1e-10,"gtol":1e-6,"maxcor":10})
    if not np.isfinite(opt.x).all() or not math.isfinite(opt.fun):raise ValueError("Invalid fit")
    if opt.fun>lik.gradient(start,cols,pen)[0]+1e-8:raise ValueError("Objective worsened")
    return {"columns":cols.tolist(),"beta":opt.x.tolist(),"status":"CONVERGED" if opt.success else "NOT_CONVERGED",
            "message":str(opt.message),"iterations":int(opt.nit),"objective":float(opt.fun)}

def fit(races,x,kind):
    lik=Likelihood(races,x,kind);models={}
    for name,cols in (("temperature",[]),("additive",np.arange(MAIN)),("curvature",np.arange(CURVE))):
        models[name]=train_one(lik,cols)
    control=models["curvature"]
    _,_,grad=lik.gradient(np.asarray(control["beta"]),np.asarray(control["columns"]),np.r_[.05,np.full(CURVE,.05)],True)
    selected=np.argsort(-np.abs(grad[CURVE:]),kind="stable")[:64]+CURVE
    for name,cols in (("synergy64",np.r_[np.arange(CURVE),selected]),("superposition1081",np.arange(WIDTH))):
        initial=np.r_[control["beta"],np.zeros(len(cols)-CURVE)]
        models[name]=train_one(lik,cols,initial)
    for name,m in models.items():
        m["largest_pair_coefficients"]=[{"indices":PAIRS[c-CURVE].tolist(),"coefficient":v}
            for c,v in sorted(zip(m["columns"],m["beta"][1:]),key=lambda cv:-abs(cv[1])) if c>=CURVE][:20]
        print("Lot 3 fit",kind,name,m["status"],m["iterations"],m["objective"],flush=True)
    return models

def adjust(base,x,model):
    b=np.asarray(model["beta"]);cols=model["columns"]
    return (1.+b[0])*base+(x[:,cols]@b[1:] if cols else np.zeros(len(x)))

def forecast(r,x,models,bundle):
    nums=r["numbers"];limit=bundle["quinte"]["shortlist_limit"]
    predictions={}
    for name in NAMES:
        if name=="baseline":p=r["base"];stage=r["stage"]
        else:
            p=softmax(adjust(r["win"],x,models["winner"][name]))
            stage=adjust(r["stage"],x,models["rank"][name])
        if not np.isclose(p.sum(),1.) or not np.isfinite(stage).all():raise ValueError("Invalid forecast")
        best,_=joint_best(strengths(stage,[1]*5),limit)
        predictions[name]={"p":p.tolist(),"stage":stage.tolist(),"top5":[nums[i] for i in best]}
    return {"numbers":nums,"predictions":predictions}

def report(rows):
    results={}
    for name in NAMES:
        m=[r["metrics"][name] for r in rows]
        result={"winner_logloss":mean(x["winner_logloss"] for x in m),"winner_brier":mean(x["winner_brier"] for x in m),
                "winner_top1":sum(x["winner_top1"] for x in m),"ordered_logloss":mean(x["ordered_logloss"] for x in m),
                "top5_overlap":mean(x["top5_overlap"] for x in m),"top5_exact":sum(x["top5_exact"] for x in m)}
        for ref in ("baseline","curvature"):
            for endpoint in ("winner_logloss","ordered_logloss"):
                pairs=[{"race_id":r["race_id"],"baseline":{"winner_logloss":r["metrics"][ref][endpoint]},
                        "candidate":{"winner_logloss":r["metrics"][name][endpoint]}} for r in rows]
                result[endpoint+"_vs_"+ref]={"delta":mean(p["candidate"]["winner_logloss"]-p["baseline"]["winner_logloss"] for p in pairs),
                                            "nominal_day_bootstrap_95":paired_interval(pairs)}
        results[name]=result
    return {"races":len(rows),"metrics":results}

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
    races=[pack(row,targets[row["race_id"]],objects,activation,bundle) for row in rows]
    del rows;gc.collect()
    train=[r for r in races if r["race_id"][:10]<cif.SPLIT]
    check=[r for r in races if r["race_id"][:10]>=cif.SPLIT]
    if not train or not check or max(r["race_id"][:10] for r in train)>=min(r["race_id"][:10] for r in check):
        raise ValueError("Chronological split failed")
    raw=design(np.concatenate([r["raw"] for r in train]))
    mu=raw.mean(axis=0);sd=np.maximum(raw.std(axis=0),.25)
    raw-=mu;raw/=sd
    models={kind:fit(train,raw,kind) for kind in ("winner","rank")}
    dump(DEST/"fit_lock.json",{"protocol":PROTOCOL,"train_races":len(train),"train_ids":[r["race_id"] for r in train],
        "mean":mu.tolist(),"scale":sd.tolist(),"models":models,"v4_model_hashes":lock["three_new_models_sha256"],
        "fit_before_check_scoring":True})
    del raw,train;gc.collect()
    scored=[]
    for i,r in enumerate(check):
        x=normalize(design(r["raw"]),mu,sd)
        p=forecast(r,x,models,bundle);rid=r["race_id"]
        scored.append({"race_id":rid,"metrics":ce.metrics(p,targets[rid])})
        if (i+1)%500==0:print("Lot 3 evaluated",i+1,flush=True)
    a=[r for r in scored if r["race_id"][:10]<cif.SECOND];b=[r for r in scored if r["race_id"] in q4_ids]
    old=read(OUT/"interactions_lot1"/"summary.json")
    for rs,k in [(a,"third_quarter"),(b,"october_november")]:
        ref=old[k]["metrics"]["baseline"]
        for metric in ("winner_logloss","ordered_logloss"):
            if not math.isclose(mean(r["metrics"]["baseline"][metric] for r in rs),ref[metric],rel_tol=0,abs_tol=1e-8):
                raise ValueError("Frozen baseline mismatch "+metric)
    dump(DEST/"rows.json",scored)
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"train_races":len(races)-len(check),"evaluated":len(scored),
        "third_quarter":report(a),"october_november":report(b),"fit_diagnostics":{k:{n:{q:m[q] for q in ("status","iterations","objective","largest_pair_coefficients")} for n,m in v.items()} for k,v in models.items()},
        "model_modified":False,"promotion_allowed":False})

if __name__=="__main__":run()
