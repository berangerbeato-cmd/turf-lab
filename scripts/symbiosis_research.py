"""SYMBIOSIS: historical aggregate-only Full50 interaction pilot, not production."""
import argparse,gc,hashlib,json,math
from collections import defaultdict,Counter,deque
from datetime import date
from itertools import groupby
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
from scripts.janus_model_evaluation import rebuild
from scripts.v4_enriched_research import read_raw
from scripts.v4_full50_research import scalar_features,dq_new,context,tilt
from turf_lab.fast_logit import fit as fit_sport
from turf_lab.full_history_evaluation import temper,score,paired,chronological
from turf_lab.pilot import active,probabilities
from turf_lab.connections import entity
from turf_lab.month_history import identity
from turf_lab.v4_next_research import dq_label
ROOT=Path("reports/symbiosis")
REF=Path("models/v4_full50_research")
CUTS=("2022-09-01","2023-01-01","2024-01-01","2025-01-01")
def read(p):return json.loads(Path(p).read_text())
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,x):(ROOT/p).write_text(json.dumps(x,indent=2,allow_nan=False)+"\n")
def reference():
    l=read(REF/"frozen.json")
    assert l["features"]==50 and l["production_changed"] is False
    for p,h in l["source_hashes"].items():
        if sha(p)!=h:raise ValueError("Source changed: "+p)
    m={}
    for p,h in l["model_hashes"].items():
        if sha(REF/p)!=h:raise ValueError("Model changed: "+p)
        m[p[:-5]]=read(REF/p)
    return l,m
def pred(rows,m):
    w=m["winner"];ctx=m["context"]
    p=temper(rows,[probabilities(r,w["model"]) for r in rows],w["temperature"])
    return tilt(rows,context(rows,p,ctx["context"]),dq_new(rows,m["dq"]),ctx["dq_tilt"])
class Stats:
    def __init__(self):
        self.n=0.;self.x=np.zeros(4);self.y=0.;self.xx=np.zeros((4,4));self.xy=np.zeros(4);self.day=None
    def advance(self,day):
        if self.day is not None:
            factor=2**(-(day-self.day).days/180)
            self.n*=factor;self.x*=factor;self.y*=factor;self.xx*=factor;self.xy*=factor
        self.day=day
    def add(self,x,y):
        self.n+=1;self.x+=x;self.y+=y;self.xx+=np.outer(x,x);self.xy+=x*y
    def interaction(self,x,minn):
        if self.n<minn:return 0.,False
        center=self.x/self.n
        mat=self.xx-np.outer(self.x,self.x)/self.n+20*np.eye(4)
        rhs=self.xy-self.x*self.y/self.n
        return float(np.linalg.solve(mat,rhs)@(x-center)),True
def profile(h,prior,novel):
    f=h["features"];risk=f[2];rest=f[3]
    # fixed centers and scales, no fitted global future statistics
    dq=0 if risk is None else (risk-.2)
    gap=0 if rest is None else np.clip((rest-math.log(15))/2,-2,2)
    spread=0 if len(prior)<3 else float(np.std(prior))-.25
    return np.array([dq,gap,spread,float(novel)-.5]),len(prior)>=3
def observations(order,records,ref,policy):
    train=order["train"];bases={}
    for start in CUTS[:-1]:
        subset=[r for r in train if r["date"]<start]
        assert max(r["date"] for r in subset)<start
        bases[start]=fit_sport(subset,policy["winner_l2"],policy["winner_iterations"],policy["winner_learning_rate"])
        print("SYMBIOSIS_OOF",start,len(subset),flush=True)
    bases[CUTS[-1]]=ref["winner"]["model"]
    byid={r["race_id"]:r for r in records}
    full=defaultdict(Stats);recent=defaultdict(Stats);pairs=Counter();prior=defaultdict(lambda:deque(maxlen=5))
    features={};coverage=defaultdict(Counter);drivers=defaultdict(set);horses=defaultdict(set);seenpairs=defaultdict(set)
    rows=sorted([r for a in order.values() for r in a],key=lambda r:(r["date"],r["race_id"]))
    for day,iterator in groupby(rows,key=lambda r:r["date"]):
        batch=list(iterator);updates=[];dayobj=date.fromisoformat(day);year=day[:4]
        block=next((x for x in reversed(CUTS) if x<=day),None)
        for r in batch:
            rid=r["race_id"];hs=active(r);c=coverage[year];n=len(hs)
            c["races"]+=1;c["runners"]+=n
            p=probabilities(r,bases[block]) if block else None
            if p is not None:
                a=np.array([p[h["number"]] for h in hs])
                expected=(np.sum(a[:,None]/(a[:,None]+a[None,:]),axis=1)-.5)/(n-1)
            raw={v["numPmu"]:v for v in byid[rid]["participants"]}
            for i,h in enumerate(hs):
                num=h["number"];horse=h["horse_id"];v=raw[num]
                if identity(v)!=horse:raise ValueError("Identity mismatch")
                driver=entity(v.get("driver"));pair=(horse,driver);novel=pairs[pair]==0
                x,vol=profile(h,prior[horse],novel)
                c["volatility_known"]+=vol
                a=b=g=0.
                if driver:
                    drivers[year].add(driver);horses[year].add(horse);seenpairs[year].add(pair)
                    c["driver_known"]+=1;c["new_observed_pair"]+=novel;c["repeat_pair"]+=not novel
                    if p is not None:
                        long=full[driver];short=recent[driver];short.advance(dayobj)
                        g=long.y/(long.n+20)
                        a,known=long.interaction(x,30);b,known2=short.interaction(x,10)
                        c["long_known"]+=known;c["recent_known"]+=known2
                features[(rid,num)]=(g,a,b,novel if driver else None)
                label=dq_label(v);rank=v.get("ordreArrivee")
                obs=0. if label==1 else (n-rank)/(n-1) if label==0 and 1<=rank<=n else None
                resid=None if p is None or obs is None else float(obs-expected[i])
                updates.append((horse,driver,pair,x,obs,resid))
        for horse,driver,pair,x,obs,resid in updates:
            if obs is not None:prior[horse].append(obs)
            if driver:
                pairs[pair]+=1
                if resid is not None:
                    full[driver].add(x,resid);recent[driver].advance(dayobj);recent[driver].add(x,resid);coverage[year]["residual_known"]+=1
    return features,{y:{**c,"distinct_drivers":len(drivers[y]),"distinct_horses":len(horses[y]),"distinct_pairs":len(seenpairs[y])} for y,c in coverage.items()}
def arrays(rows,p,features,cols):
    x=[];base=[];y=[];sizes=[]
    for r,pr in zip(rows,p):
        hs=active(r);sizes.append(len(hs))
        for h in hs:
            v=features[(r["race_id"],h["number"])]
            x.append([v[j] for j in cols]);base.append(math.log(max(1e-15,pr[h["number"]])));y.append(int(h["won"]))
    return np.array(x),np.array(base),np.array(y),np.array(sizes)
def fit(rows,p,features,cols):
    x,b,y,sizes=arrays(rows,p,features,cols)
    starts=np.r_[0,np.cumsum(sizes)[:-1]];g=np.repeat(np.arange(len(sizes)),sizes)
    def objective(w):
        z=b+x@w;mx=np.maximum.reduceat(z,starts);e=np.exp(z-mx[g]);s=np.add.reduceat(e,starts);q=e/s[g]
        loss=np.mean(np.log(s)+mx-np.add.reduceat(z*y,starts))+.001*np.dot(w,w)
        return loss,x.T@(q-y)/len(sizes)+.002*w
    opt=minimize(objective,np.zeros(len(cols)),jac=True,method="L-BFGS-B",bounds=[(-10,10)]*len(cols))
    if not opt.success:raise ValueError(str(opt.message))
    return opt.x
def correct(rows,p,features,cols,w):
    out=[]
    for r,pr in zip(rows,p):
        v={h["number"]:pr[h["number"]]*math.exp(float(np.dot(w,[features[(r["race_id"],h["number"])][j] for j in cols]))) for h in active(r)}
        z=sum(v.values());out.append({**{n:q/z for n,q in v.items()},**{h["number"]:0. for h in r["runners"] if h["non_runner"]}})
    return out
def comparison(rows,a,b):
    v=paired(rows,a,b,repetitions=2000)
    # Approximate Bonferroni-adjusted intervals for two primary comparisons.
    weeks=defaultdict(list)
    for r,p,q in zip(rows,a,b):
        n=next(h["number"] for h in active(r) if h["won"])
        weeks[date.fromisoformat(r["date"]).isocalendar()[:2]].append(math.log(max(1e-15,p[n]))-math.log(max(1e-15,q[n])))
    totals=np.array([sum(x) for x in weeks.values()]);counts=np.array([len(x) for x in weeks.values()])
    rng=np.random.default_rng(20261216);ix=rng.integers(0,len(counts),(5000,len(counts)))
    z=totals[ix].sum(axis=1)/counts[ix].sum(axis=1)
    v["logloss_ci_97_5"]=[float(x) for x in np.quantile(z,[.0125,.9875])];return v
def subgroup(rows,p,features):
    # winner-loss decomposition conditional on observed novel/repeat winner; descriptive only
    d=defaultdict(list)
    for r,pr in zip(rows,p):
        h=next(h for h in active(r) if h["won"]);key=features[(r["race_id"],h["number"])][3]
        d[str(key)].append(-math.log(max(1e-15,pr[h["number"]])))
    return {k:{"races":len(v),"mean_winner_logloss":float(np.mean(v))} for k,v in d.items()}
def main():
    if (ROOT/"RESULTS.json").exists():raise ValueError("Completed experiment, no overwrite")
    lock,ref=reference();order,records,manifest=rebuild()
    assert {k:v["sha256"] for k,v in manifest["splits"].items()}==lock["dataset_hashes"]
    chronological(order["train"],order["validation"],order["test"])
    raw=read_raw(records);scalar_features(order,raw);del raw;gc.collect()
    cal=[r for r in order["validation"] if r["date"]<"2025-07-01"]
    periods={"2025_H2":[r for r in order["validation"] if r["date"]>="2025-07-01"],"2026_Jan_Sep":order["test"]}
    old=read("reports/dormant_data/FULL50_results.json");base={}
    for k,rows in periods.items():
        p=pred(rows,ref);base[k]=p
        m=score(rows,p)["overall"]
        assert abs(m["log_loss"]-old["evaluation"][k]["winner_50_integrated"]["log_loss"])<1e-10
    print("SYMBIOSIS_FULL50_REPRODUCED",flush=True)
    features,coverage=observations(order,records,ref,read("config/v4_multifeature_training.json"))
    save("coverage.json",coverage);print("SYMBIOSIS_COVERAGE",json.dumps(coverage),flush=True)
    pc=pred(cal,ref);cols={"driver_control":[0],"SYMBIOSIS_long":[0,1],"SYMBIOSIS_recent":[0,2]}
    coeff={k:fit(cal,pc,features,v) for k,v in cols.items()}
    result={}
    for k,rows in periods.items():
        pp={"Full50":base[k],**{m:correct(rows,base[k],features,c,coeff[m]) for m,c in cols.items()}}
        models={}
        for m,p in pp.items():
            s=score(rows,p)
            models[m]={"overall":s["overall"],"monthly":{a:b["log_loss"] for a,b in s["by_month"].items()},"winner_group_descriptive":subgroup(rows,p,features)}
        pairs_={m+"_vs_Full50":comparison(rows,pp["Full50"],pp[m]) for m in cols}
        for m in ("SYMBIOSIS_long","SYMBIOSIS_recent"):pairs_[m+"_vs_control"]=comparison(rows,pp["driver_control"],pp[m])
        result[k]={"models":models,"comparisons":pairs_}
    gates={}
    for m in ("SYMBIOSIS_long","SYMBIOSIS_recent"):
        gains={}
        for k,r in result.items():
            a=r["models"]["Full50"]["overall"]["log_loss"];b=r["models"][m]["overall"]["log_loss"];gains[k]=(a-b)/a
        test=result["2026_Jan_Sep"]
        ci=test["comparisons"][m+"_vs_control"]["logloss_ci_97_5"]
        de=test["models"][m]["overall"]["runner_ece"]-test["models"]["Full50"]["overall"]["runner_ece"]
        gates[m]={"relative_gain":gains,"vs_control_ci97_5":ci,"delta_ece":de,"pass":bool(min(gains.values())>=.001 and ci[1]<0 and de<=.001)}
    decision="RETRAIN_EXPERIMENTAL_CANDIDATE" if any(v["pass"] for v in gates.values()) else "NO_FULL_RETRAIN; KEEP_OR_ABANDON_AFTER_REVIEW"
    out={"status":"COMPLETE","reference_sha":sha(REF/"frozen.json"),"coverage":coverage,"reference_reproduced":True,
        "coefficients":{k:v.tolist() for k,v in coeff.items()},"evaluation":result,"gates":gates,"decision":decision,
        "limits":["Stage-one fixed-offset pilot only, no full retraining or operational activation.","Prior same-day outcomes excluded; historical publication not fully certified.","Assignment of drivers nonrandom; association is not causal. Winner subgroups are retrospective and not a selection mechanism.","Reused historical evaluation; weekly uncertainty may miss cross-week dependence."]}
    save("RESULTS.json",out)
    lines=["# SYMBIOSIS — results","",decision,"","| Period | Model | Log loss | Brier | ECE | Top1 |","|---|---|---:|---:|---:|---:|"]
    for k,r in result.items():
        for m,d in r["models"].items():
            o=d["overall"];lines.append(f"| {k} | {m} | {o['log_loss']:.6f} | {o['brier_multiclass']:.6f} | {o['runner_ece']:.6f} | {o['top1_accuracy']:.4%} |")
    lines+=["","## Decision gates","",json.dumps(gates,indent=2),"","## Limits"]+["- "+x for x in out["limits"]]
    (ROOT/"RESULTS.md").write_text("\n".join(lines)+"\n")
    print("SYMBIOSIS_COMPLETE",json.dumps(gates),flush=True)
def selftest():
    s=Stats()
    for i in range(60):
        x=np.array([float(i%2),0,0,0]);s.add(x,x[0])
    a,k=s.interaction(np.array([1.,0,0,0]),30)
    assert k and a>0
    assert Stats().interaction(np.zeros(4),30)==(0.,False)
    s.advance(date(2024,1,1));s.advance(date(2024,6,29))
    assert abs(s.n-30)<1e-9
    reference();print("SYMBIOSIS_SELFTEST_OK",flush=True)
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--self-test",action="store_true")
    if p.parse_args().self_test:selftest()
    else:main()
