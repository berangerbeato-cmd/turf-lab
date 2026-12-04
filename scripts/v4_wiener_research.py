"""WIENER: Brownian / OU latent residual diffusion and uncertainty integration.
Research only. No odds, betting, changes to V4 or prospective cohort.
"""
import gc
import math
from collections import defaultdict,Counter
from datetime import date
from functools import lru_cache
from itertools import groupby,product
from statistics import mean
import numpy as np
from scipy.special import ndtri,softmax as scipy_softmax
from scipy.stats import qmc
from turf_lab.month_history import identity
from turf_lab.pilot import active
from turf_lab.v4_multifeature_inference import frozen
from turf_lab.v4_active_final import activated
from turf_lab.evidence import dump
from scripts.analyze_v4_errors import OUT,read
from scripts.analyze_v4_opposition import paired_interval
from scripts.v4_elo_chronology_audit import classified
from scripts.v4_synergy_superposition_lot3 import pack
from scripts.v4_collective_lot4 import layout,metrics,set_probs
import scripts.v4_competitive_interaction_field as cif
import scripts.v4_contextual_elo as ce
import scripts.v4_q4_historical_control as q4

DEST=OUT/"wiener"
KINDS=("brownian","ou","adaptive_ou")
MODES=("mean","uncertainty","joint","homogeneous")
NAMES=("baseline",)+tuple(k+"_"+m for k in KINDS for m in MODES)
Q=(.003,.03,.15);R=(.25,.75,1.5);HALF=(30.,90.,180.)
DRAW=32
PROTOCOL={"version":"wiener_diffusion_1",
 "observation":"four times prior-day Elo pairwise residual, daily averaged, classified runs only; identical historical residual to lot2",
 "brownian":"zero-drift Gaussian random walk, process variance q per 30 days; cold prior mean 0 variance .25",
 "ou":"zero-centered mean-reverting diffusion, exact irregular-day transition; cold variance q/(2*theta), theta per 30 days",
 "adaptive_ou":"OU process variance multiplied by shrinkage-adjusted past squared normalized innovations, clipped [.25,4]; proxy for individual volatility, not identifiable physiological volatility",
 "parameter_grid":{"q_per_30_days":Q,"measurement_variance":R,"ou_half_life_days":HALF},
 "fit":"minimize Gaussian one-step observation negative log likelihood in H1 2026, states initialized from earlier archived days; one frozen setting per family; all 63 fits evaluated before checks",
 "checks":[["2026-07-01","2026-09-30"],["2026-10-01","2026-11-21"]],
 "forecast":"add latent mean or integrate Gaussian latent log-score noise, unit gain fixed; independent horse perturbations, same draw shared across five ranking positions; average joint probabilities, not conditional rank products after marginalization",
 "controls":"mean only, uncertainty only, joint mean and uncertainty, mean with common within-field variance; baseline V4",
 "integration":"32 antithetic scrambled Sobol normal draws, fixed seed by field size; compare nested 64 draws for winner and ordered loss on first 100 races of each check",
 "top5":"full-field exact subset probability conditional on each draw, then average across draws; identical full-field baseline",
 "primary":"joint versus mean-only and V4, also joint versus homogeneous to isolate individual heterogeneity; two check periods; nominal intervals",
 "limitations":["Archive-only retrospective final declarations, no proof of original publication time. Check periods previously examined.",
 "Latent residual is not measured physical performance. Gaussian assumptions are proxies; observations bounded and dependent across horses.",
 "No independent training, health or physiological measurements. Adaptive innovation scale mixes process and observation noise.",
 "No Brownian drift fitted; OU mean fixed zero; grid, unit gain and independent horse shocks chosen by investigator.",
 "Quasi-Monte Carlo approximates the marginal distribution; 64-draw diagnostic does not establish exact integration accuracy.",
 "Same-day outcomes isolated; uncertainty and corrections applied to frozen V4 only, not consolidated V5.",
 "No odds, stakes, profitability or automatic promotion."],"research_only":True}

def timeline(records,targets):
    ratings=defaultdict(float);index={};days=[];snaps={};audit=Counter()
    def idx(h):
        if h not in index:index[h]=len(index)
        return index[h]
    for day,iterator in groupby(sorted(records,key=lambda r:(r["date"],r["race_id"])),key=lambda r:r["date"]):
        t=date.fromisoformat(day).toordinal();dg=defaultdict(float);obs=defaultdict(list);today=[]
        for race in iterator:
            rid=race["race_id"];ps=[p for p in race["participants"] if p.get("statut")=="PARTANT"]
            ids=[identity(p) for p in ps];nums=[p["numPmu"] for p in ps]
            if len(set(ids))!=len(ids) or len(set(nums))!=len(nums):raise ValueError("Duplicate horse")
            ix=[idx(h) for h in ids];g=np.array([ratings[h] for h in ids],float)
            if rid in targets:
                snaps[rid]={"numbers":nums,"identities":ids,"indices":ix,"elo":(ce.center(g)/400.).tolist()}
                today.append(rid)
            take=[i for i,p in enumerate(ps) if classified(p)]
            audit["active_starts"]+=len(ps);audit["classified_starts"]+=len(take)
            if not take:continue
            rank=np.array([ps[i]["ordreArrivee"] for i in take])
            actual=(rank[:,None]<rank[None,:]).astype(float)+.5*(rank[:,None]==rank[None,:])
            residual=actual-ce.expected(g[take]);delta=32.*residual.sum(axis=1)/max(1,len(take)-1)
            for i,v in zip(take,delta):
                dg[ids[i]]+=float(v)
                if len(take)>=2:obs[ix[i]].append(float(v)/8.)
        for h,v in dg.items():ratings[h]+=v
        keys=sorted(obs);y=np.array([mean(obs[i]) for i in keys],float)
        days.append((day,t,np.array(keys,int),y,today));audit["classified_horse_days"]+=len(keys)
    if set(snaps)!=set(targets):raise ValueError("Missing target snapshots")
    return days,snaps,len(index),dict(audit,historical_horses=len(index))

class Filter:
    def __init__(self,n,kind,q,r,half=None):
        self.kind=kind;self.q=float(q);self.r=float(r);self.half=half
        self.last=np.full(n,-1,int);self.m=np.zeros(n);self.v=np.zeros(n)
        self.n=np.zeros(n,int);self.innov=np.zeros(n)
        self.theta=math.log(2)*30./half if half is not None else None
        self.initial=.25 if kind=="brownian" else q/(2.*self.theta)
    def predict(self,ix,t):
        old=self.last[ix];known=old>=0
        if np.any(known&(old>t)):raise ValueError("Nonchronological filter")
        dt=np.where(known,(t-old)/30.,0.)
        scale=np.clip((20.+self.innov[ix])/(20.+self.n[ix]),.25,4.) if self.kind=="adaptive_ou" else np.ones(len(ix))
        if self.kind=="brownian":
            m=self.m[ix];v=self.v[ix]+self.q*dt
        else:
            phi=np.exp(-self.theta*dt)
            m=phi*self.m[ix]
            v=phi**2*self.v[ix]+self.q*scale*(-np.expm1(-2.*self.theta*dt))/(2.*self.theta)
        m=np.where(known,m,0.);v=np.where(known,v,self.initial)
        return m,v,scale
    def update(self,ix,t,y):
        m,v,_=self.predict(ix,t)
        e=y-m;s=v+self.r;k=v/s
        self.m[ix]=m+k*e;self.v[ix]=v*(1.-k);self.last[ix]=t
        self.innov[ix]+=np.clip(e*e/s,0.,16.);self.n[ix]+=1
        return .5*(np.log(2.*np.pi*s)+e*e/s)

def fit_grid(days,n):
    results=[];selected={}
    for kind in KINDS:
        candidates=[]
        for q,r,half in product(Q,R,(None,) if kind=="brownian" else HALF):
            f=Filter(n,kind,q,r,half);total=0.;count=0
            for day,t,ix,y,_ in days:
                if day>=cif.SPLIT:break
                loss=f.update(ix,t,y)
                if day>=cif.START:total+=float(loss.sum());count+=len(loss)
            if count==0:raise ValueError("Empty fit observations")
            rec={"kind":kind,"q":q,"r":r,"half":half,"fit_observations":count,"innovation_nll":total/count}
            candidates.append(rec);results.append(rec)
        selected[kind]=min(candidates,key=lambda x:x["innovation_nll"])
        print("WIENER selected",selected[kind],flush=True)
    return selected,results

def forecast_states(days,snaps,n,selected):
    filters={k:Filter(n,k,v["q"],v["r"],v["half"]) for k,v in selected.items()}
    for day,t,ix,y,today in days:
        for rid in today:
            s=snaps[rid];indices=np.array(s["indices"],int)
            for k,f in filters.items():
                m,v,scale=f.predict(indices,t)
                s[k]={"mean":m.tolist(),"variance":v.tolist(),"scale":scale.tolist(),
                      "prior_days":f.n[indices].tolist()}
        for f in filters.values():f.update(ix,t,y)
    return snaps

@lru_cache(maxsize=32)
def normal_draws(n):
    u=qmc.Sobol(d=n,scramble=True,seed=20261204+n).random_base2(5)
    z=ndtri(np.clip(u,1e-12,1.-1e-12))
    return np.stack((z,-z),axis=1).reshape(64,n)

def conditional_weights(stage):
    return np.exp(np.maximum(stage-stage.max(axis=-1,keepdims=True),-700.))

def joint_set_average(stage):
    # stage shape draw x five x runners. Conditional DP exact, QMC marginal.
    draws,k,n=stage.shape;_,links=layout(n);total=None
    for start in range(0,draws,8):
        w=conditional_weights(stage[start:start+8]);d=len(w)
        dp=np.ones((d,1))
        for j,(parent,chosen,remain) in enumerate(links):
            den=w[:,j,remain].sum(axis=-1)
            dp=np.sum((dp/den)[:,parent]*w[:,j,chosen],axis=-1)
        if not np.allclose(dp.sum(axis=1),1.,atol=1e-9,rtol=0):raise ValueError("Set normalization")
        summed=dp.sum(axis=0);total=summed if total is None else total+summed
    return total/draws

def integrate(r,mu,var,draws=DRAW,sets=True):
    n=len(r["numbers"]);mu=np.asarray(mu,float);var=np.asarray(var,float)
    if np.any(var<0) or not np.isfinite(mu).all() or not np.isfinite(var).all():raise ValueError("Invalid latent state")
    perturb=mu[None,:] if not np.any(var) else mu[None,:]+normal_draws(n)[:draws]*np.sqrt(var)[None,:]
    win=r["win"][None,:]+perturb;stage=r["stage"][None,:,:]+perturb[:,None,:]
    p=scipy_softmax(win,axis=1).mean(axis=0)
    w=conditional_weights(stage);keep=list(range(n));o=np.ones(len(w))
    for j,k in enumerate(r["truth"]):
        o*=w[:,j,k]/w[:,j,keep].sum(axis=1);keep.remove(k)
    q=joint_set_average(stage) if sets else None
    return p,q,float(o.mean())

def evaluate(r,s,sensitivity=False):
    n=len(r["numbers"]);ix=[s["numbers"].index(v) for v in r["numbers"]]
    zeros=np.zeros(n);p,q,o=integrate(r,zeros,zeros)
    out={"baseline":metrics(r,r["base"],q,o)};diag={};audit={}
    for kind in KINDS:
        m=np.asarray(s[kind]["mean"])[ix];v=np.asarray(s[kind]["variance"])[ix]
        audit[kind]={"variance_mean":float(v.mean()),"variance_max":float(v.max()),
             "prior_supported":sum(s[kind]["prior_days"][i]>0 for i in ix),
             "mean_abs":float(np.mean(np.abs(m))),"volatility_scale_mean":mean(s[kind]["scale"])}
        for mode,mu,var in (("mean",m,zeros),("uncertainty",zeros,v),("joint",m,v),("homogeneous",m,np.full(n,v.mean()))):
            p,q,o=integrate(r,mu,var)
            name=kind+"_"+mode;out[name]=metrics(r,p,q,o)
            if sensitivity and mode=="joint":
                pp,_,oo=integrate(r,mu,var,64,False)
                diag[kind]={"winner_abs_probability_difference":float(np.max(np.abs(p-pp))),
                     "winner_loss_difference":float(-math.log(max(pp[r["truth"][0]],1e-300))-out[name]["winner_logloss"]),
                     "ordered_loss_difference":float(-math.log(max(oo,1e-300))-out[name]["ordered_logloss"])}
    return out,diag,audit

def report(rows):
    results={}
    for name in NAMES:
        ms=[r["metrics"][name] for r in rows];m={k:mean(x[k] for x in ms) for k in ms[0]}
        for k in ("winner_top1","top5_exact"):m[k]=sum(x[k] for x in ms)
        refs=["baseline"]
        if name.endswith("_joint"):
            kind=name[:-6];refs.extend((kind+"_mean",kind+"_homogeneous",kind+"_uncertainty"))
        for ref in refs:
            for endpoint in ("winner_logloss","ordered_logloss","unordered_logloss"):
                pairs=[{"race_id":r["race_id"],"baseline":{"winner_logloss":r["metrics"][ref][endpoint]},
                    "candidate":{"winner_logloss":r["metrics"][name][endpoint]}} for r in rows]
                m[endpoint+"_vs_"+ref]={"delta":mean(p["candidate"]["winner_logloss"]-p["baseline"]["winner_logloss"] for p in pairs),
                    "nominal_day_bootstrap_95":paired_interval(pairs)}
        results[name]=m
    sens=[r["sensitivity"] for r in rows if r["sensitivity"]]
    return {"races":len(rows),"metrics":results,"sensitivity_races":len(sens),
      "integration_diagnostic":{k:{m:mean(abs(s[k][m]) for s in sens) for m in sens[0][k]} for k in KINDS} if sens else {},
      "state_diagnostic":{k:{m:mean(r["state_audit"][k][m] for r in rows) for m in rows[0]["state_audit"][k]} for k in KINDS}}

def run():
    if (DEST/"summary.json").exists():return
    q4.DEST=DEST/"reconstruction";records,targets=q4.load();q4_ids=set(targets)
    for r in records:
        if cif.START<=r["date"]<cif.SECOND and sum(p.get("statut")=="PARTANT" for p in r["participants"])>=6:
            t=q4.truth(r)
            if t is not None:targets[r["race_id"]]=t
    check={k:v for k,v in targets.items() if k[:10]>=cif.SPLIT}
    days,snaps,n,audit=timeline(records,check)
    selected,grid=fit_grid(days,n)
    dump(DEST/"fit_lock.json",{"protocol":PROTOCOL,"selected":selected,"grid":grid,"audit":audit,
       "fit_before_check_scoring":True})
    snaps=forecast_states(days,snaps,n,selected);del days;gc.collect()
    q4.START=cif.START
    rows=q4.frames(records,check);del records;gc.collect()
    objects,lock=frozen();activation,bundle,_=activated()
    scored=[];counts=Counter()
    for i,row in enumerate(sorted(rows,key=lambda x:x["race_id"])):
        rid=row["race_id"];r=pack(row,check[rid],objects,activation,bundle);s=snaps.pop(rid)
        hs=active(row);ix=[s["numbers"].index(v) for v in r["numbers"]]
        if set(r["numbers"])!=set(s["numbers"]) or any(h["horse_id"]!=s["identities"][j] for h,j in zip(hs,ix)):
            raise ValueError("Identity mismatch")
        if not np.allclose([h["features"][5] for h in hs],np.asarray(s["elo"])[ix],rtol=0,atol=1e-8):
            raise ValueError("Elo mismatch")
        period="q3" if rid[:10]<cif.SECOND else "q4";sensitivity=counts[period]<100;counts[period]+=1
        m,d,a=evaluate(r,s,sensitivity)
        scored.append({"race_id":rid,"metrics":m,"sensitivity":d,"state_audit":a})
        if (i+1)%100==0:print("WIENER evaluated",i+1,flush=True)
    third=[r for r in scored if r["race_id"][:10]<cif.SECOND];fourth=[r for r in scored if r["race_id"] in q4_ids]
    dump(DEST/"rows.json",scored)
    old=read(OUT/"collective_lot4"/"summary.json")
    for rs,k in [(third,"third_quarter"),(fourth,"october_november")]:
        for endpoint in ("winner_logloss","ordered_logloss","unordered_logloss"):
            if not math.isclose(mean(r["metrics"]["baseline"][endpoint] for r in rs),old[k]["metrics"]["baseline"][endpoint],rel_tol=0,abs_tol=1e-8):
                raise ValueError("Frozen baseline mismatch "+endpoint)
    dump(DEST/"summary.json",{"protocol":PROTOCOL,"evaluated":len(scored),"configurations":len(NAMES),
      "selected":selected,"grid_count":len(grid),"audit":audit,"v4_model_hashes":lock["three_new_models_sha256"],
      "third_quarter":report(third),"october_november":report(fourth),"model_modified":False,"promotion_allowed":False})

if __name__=="__main__":run()
