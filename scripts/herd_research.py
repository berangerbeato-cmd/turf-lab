"""HERD: offline aggregate-only temporal research. Read-only Full50 reference."""
import argparse,gc,hashlib,json,math
from collections import defaultdict,Counter
from datetime import date
from itertools import groupby
from pathlib import Path
import numpy as np
from scripts.janus_model_evaluation import rebuild
from scripts.v4_enriched_research import read_raw
from scripts.v4_full50_research import (scalar_features,dq_fit,dq_new,context,tilt,fit_tilt,ranking_metrics)
from scripts.train_v4_full import fit_ranker,add_truth,rank_top5
from turf_lab.fast_logit import fit as fit_sport
from turf_lab.available_history_research import calibrate_temperature
from turf_lab.full_history_evaluation import temper,score,paired,chronological
from turf_lab.pilot import active,probabilities
from turf_lab.ranking_research import finish
from turf_lab.v4_next_research import dq_label,fit_context_temperatures
from turf_lab.month_history import identity

OUT=Path("reports/herd")
REF=Path("models/v4_full50_research")
CUTS=("2022-09-01","2023-01-01","2024-01-01","2025-01-01")
RIDGE=10.0
MIN_PRIOR=3
def read(p):return json.loads(Path(p).read_text())
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,obj):
    p=OUT/p;p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(obj,indent=2,allow_nan=False)+"\n")
def reference():
    lock=read(REF/"frozen.json")
    if lock["version"]!="V4_50_FULL_SPORT_RESEARCH" or lock["features"]!=50 or lock["production_changed"] is not False:
        raise ValueError("Invalid frozen Full50 reference")
    for f,h in lock["source_hashes"].items():
        if sha(f)!=h:raise ValueError("Reference source changed: "+f)
    models={}
    for f,h in lock["model_hashes"].items():
        if sha(REF/f)!=h:raise ValueError("Frozen component changed: "+f)
        models[f[:-5]]=read(REF/f)
    return lock,models
def levels(p):
    p=np.asarray(p,dtype=float);n=len(p)
    if n<2 or not np.isfinite(p).all() or np.any(p<=0):raise ValueError("Invalid level distribution")
    z=np.log(p)
    d=np.array([np.std(np.delete(z,i)) for i in range(n)])
    expected=(np.sum(p[:,None]/(p[:,None]+p[None,:]),axis=1)-.5)/(n-1)
    return d,expected,float(np.std(z))
def sensitivity(state,d):
    n,sx,sy,sxx,sxy=state
    if n<MIN_PRIOR:return None,None
    beta=(sxy-sx*sy/n)/(max(0.,sxx-sx*sx/n)+RIDGE)
    return beta*(d-sx/n),beta
def add(state,x,y):
    state[0]+=1;state[1]+=x;state[2]+=y;state[3]+=x*x;state[4]+=x*y
def fit_winner(rows,p):
    return fit_sport(rows,p["winner_l2"],p["winner_iterations"],p["winner_learning_rate"])
def features(order,official,ref,policy):
    train=order["train"]
    bases={}
    for start in CUTS[:-1]:
        subset=[r for r in train if r["date"]<start]
        if not subset or max(r["date"] for r in subset)>=start:raise ValueError("Bad temporal fold")
        bases[start]=fit_winner(subset,policy)
        print("HERD_OOF_LEVEL_MODEL",start,len(subset),flush=True)
    bases[CUTS[-1]]=ref["winner"]["model"]
    allrows=sorted([r for rows in order.values() for r in rows],key=lambda r:(r["date"],r["race_id"]))
    state=defaultdict(lambda:[0.,0.,0.,0.,0.])
    extra={};coverage=defaultdict(Counter);eligible=defaultdict(set);beta_stats=defaultdict(list)
    disp=defaultdict(list)
    for day,iterator in groupby(allrows,key=lambda r:r["date"]):
        batch=list(iterator);update=[];year=day[:4]
        block=next((x for x in reversed(CUTS) if x<=day),None)
        for r in batch:
            rid=r["race_id"];hs=active(r);c=coverage[year]
            c["races"]+=1;c["runners"]+=len(hs)
            for h in r["runners"]:extra[(rid,h["number"])]=(None,None)
            if block is None:continue
            pp=probabilities(r,bases[block])
            ds,expected,field=levels([pp[h["number"]] for h in hs])
            disp[year].append(field)
            by={p["numPmu"]:p for p in official[rid]["participants"]}
            if set(by)!={h["number"] for h in r["runners"]}:raise ValueError("Official field mismatch")
            for h,d,e in zip(hs,ds,expected):
                n=h["number"];horse=h["horse_id"];p=by[n]
                if identity(p)!=horse:raise ValueError("Identity mismatch")
                d=float(d);corr,beta=sensitivity(state[horse],d)
                extra[(rid,n)]=(d,corr)
                c["dispersion_known"]+=1
                if beta is not None:
                    c["sensitivity_known"]+=1;eligible[year].add(horse);beta_stats[year].append(beta)
                label=dq_label(p);rank=p.get("ordreArrivee")
                obs=0. if label==1 else (len(hs)-rank)/(len(hs)-1) if label==0 and 1<=rank<=len(hs) else None
                if obs is not None:
                    update.append((horse,d,float(obs-e)));c["residual_known"]+=1
        # Freeze prior state throughout the entire day.
        for h,x,y in update:add(state[h],x,y)
    audit={}
    for year,c in coverage.items():
        b=beta_stats[year];d=disp[year]
        audit[year]={**c,"horses_with_sensitivity":len(eligible[year]),"field_dispersion_mean":float(np.mean(d)) if d else None,
            "slope_quantiles_10_50_90":[float(x) for x in np.quantile(b,[.1,.5,.9])] if b else None}
    return extra,audit
def rows_with(rows,extra,width):
    result=[]
    for r in rows:
        rr=[dict(h,features=list(h["features"])+list(extra[(r["race_id"],h["number"])])[:width-50]) for h in r["runners"]]
        result.append(dict(r,runners=rr))
    return result
def redundancy(train,late,extra):
    def matrix(rows):
        return np.asarray([[np.nan if v is None else v for v in h["features"]+list(extra[(r["race_id"],h["number"])])]
                           for r in rows for h in active(r)],float)
    a=matrix(train);b=matrix(late)
    mu=np.nanmean(a[:,:50],axis=0);sd=np.maximum(.01,np.nanstd(a[:,:50],axis=0))
    def design(x):
        z=x[:,:50];missing=~np.isfinite(z)
        return np.c_[np.ones(len(z)),np.where(missing,0.,(z-mu)/sd),missing.astype(float)]
    A=design(a);B=design(b);result={}
    for j in (50,51):
        y=a[:,j];known=np.isfinite(y);t=b[:,j];test=np.isfinite(t)
        if known.sum()<100 or test.sum()<100:raise ValueError("Not enough overlap for redundancy")
        coef=np.linalg.lstsq(A[known],y[known],rcond=1e-8)[0];pred=B[test]@coef
        den=float(np.sum((t[test]-np.mean(t[test]))**2))
        r2=None if den==0 else 1-float(np.sum((t[test]-pred)**2))/den
        cor=[]
        for i in range(50):
            mask=known&np.isfinite(a[:,i]);x=a[mask,i];v=y[mask]
            if len(x)>100 and np.std(x)>1e-12 and np.std(v)>1e-12:
                cor.append({"feature_1_based":i+1,"pearson":float(np.corrcoef(x,v)[0,1]),"n":int(len(x))})
        result[str(j+1)]={"train_n":int(known.sum()),"2025_H2_n":int(test.sum()),"heldout_linear_r2":r2,
            "strongest_training_correlations":sorted(cor,key=lambda x:-abs(x["pearson"]))[:5]}
    both=np.isfinite(a[:,50])&np.isfinite(a[:,51])
    result["mutual_pearson"]=float(np.corrcoef(a[both,50],a[both,51])[0,1]) if both.sum()>100 else None
    return result
def fit_variant(train,early,official,truth,policy,width):
    w=fit_winner(train,policy)
    t=calibrate_temperature(early,[probabilities(r,w) for r in early])
    print("HERD_WINNER_FIT",width,len(train),t,flush=True)
    rank=fit_ranker(add_truth(train,truth),add_truth(early,truth),policy)
    print("HERD_RANKING_FIT",width,flush=True)
    dq=dq_fit(train,official,w["transform"]);dq["features"]=width
    pp=temper(early,[probabilities(r,w) for r in early],t)
    ctx=fit_context_temperatures(early,pp)
    c=fit_tilt(early,context(early,pp,ctx),dq_new(early,dq))
    print("HERD_CALIBRATED",width,flush=True)
    return {"winner":{"model":w,"temperature":t,"features":width},"ranking":rank,
            "dq":dq,"context":{"context":ctx,"dq_tilt":c}}
def prediction(rows,m):
    w=m["winner"];ctx=m["context"]
    p=temper(rows,[probabilities(r,w["model"]) for r in rows],w["temperature"])
    return tilt(rows,context(rows,p,ctx["context"]),dq_new(rows,m["dq"]),ctx["dq_tilt"])
def metrics(rows,p,m,truth):
    s=score(rows,p)
    t=add_truth(rows,truth)
    return {"overall":s["overall"],"monthly":{k:{j:v[j] for j in ("races","log_loss","brier_multiclass","top1_accuracy")} for k,v in s["by_month"].items()},
            "ranking":ranking_metrics(t,[rank_top5(r,m["ranking"]) for r in t])}
def sign_test(rows,a,b):
    weeks=defaultdict(float)
    for r,x,y in zip(rows,a,b):
        w=next(h["number"] for h in active(r) if h["won"])
        key=date.fromisoformat(r["date"]).isocalendar()[:2]
        weeks[key]+=math.log(max(1e-15,x[w]))-math.log(max(1e-15,y[w]))
    z=np.asarray(list(weeks.values()));rng=np.random.default_rng(20261215)
    sims=rng.choice([-1.,1.],size=(20000,len(z)))@z
    return float((1+np.sum(np.abs(sims)>=abs(z.sum())))/(len(sims)+1))
def report(result):
    e=result["evaluation"];lines=["# HERD — résultats scientifiques","",
        "Même corpus, Full50 gelé face à deux réentraînements complets. Résultats agrégés, non opérationnels.",""]
    for period,v in e.items():
        lines.extend(["## "+period,"","| Modèle | Courses | Log loss | Brier | ECE | Top 1 |","|---|---:|---:|---:|---:|---:|"])
        for name,x in v["models"].items():
            o=x["overall"];lines.append(f"| {name} | {o['races']} | {o['log_loss']:.6f} | {o['brier_multiclass']:.6f} | {o['runner_ece']:.6f} | {o['top1_accuracy']:.4%} |")
        lines.extend(["","Écarts appariés (challenger − référence) :"])
        for name,x in v["comparisons"].items():
            q=x["paired"]["metrics"]["log_loss"];lines.append(f"- {name} : {q['challenger_minus_classic']:+.6f} ; IC95 {q['interval_95']} ; p permutation {x['p_week_signflip']:.5f}.")
        lines.append("")
    lines.extend(["## Décision",json.dumps(result["decision"],ensure_ascii=False),"","## Limites"]+["- "+x for x in result["limitations"]]+["","Détails, couverture, redondance, stabilité mensuelle, coefficients et preuves : RESULTS.json et PROTOCOL.md."])
    (OUT/"RESULTS.md").write_text("\n".join(lines)+"\n")
def main():
    if (OUT/"RESULTS.json").exists():raise ValueError("Completed experiment; no overwrite")
    lock,ref=reference();policy=read("config/v4_multifeature_training.json")
    order,records,manifest=rebuild()
    if {k:v["sha256"] for k,v in manifest["splits"].items()}!=lock["dataset_hashes"]:raise ValueError("Frozen dataset mismatch")
    chronological(order["train"],order["validation"],order["test"])
    raw=read_raw(records);counts=scalar_features(order,raw);del raw;gc.collect()
    official={r["race_id"]:r for r in records};truth={r["race_id"]:finish(r["participants"]) for r in records}
    train=order["train"];early=[r for r in order["validation"] if r["date"]<"2025-07-01"]
    periods={"2025_H2":[r for r in order["validation"] if r["date"]>="2025-07-01"],"2026_Jan_Sep":order["test"]}
    previous=read("reports/dormant_data/FULL50_results.json")
    evaluations={};basepred={}
    for k,rows in periods.items():
        p=prediction(rows,ref);basepred[k]=p
        o=metrics(rows,p,ref,truth);old=previous["evaluation"][k]["winner_50_integrated"]
        for key in ("log_loss","brier_multiclass","runner_ece","top1_accuracy"):
            if not math.isclose(o["overall"][key],old[key],abs_tol=1e-10):raise ValueError("Frozen Full50 reproduction mismatch: "+k+" "+key)
        evaluations[k]={"models":{"Full50":o},"comparisons":{}}
    print("FULL50_REFERENCE_REPRODUCED",flush=True)
    extra,coverage=features(order,official,ref,policy)
    red=redundancy(train,periods["2025_H2"],extra)
    save("feature_audit.json",{"coverage":coverage,"redundancy":red})
    print("HERD_FEATURE_AUDIT",json.dumps(coverage),flush=True)
    predictions={};model_hashes={}
    for width in (51,52):
        name="HERD"+str(width)
        tr=rows_with(train,extra,width);cal=rows_with(early,extra,width)
        m=fit_variant(tr,cal,official,truth,policy,width)
        for component,v in m.items():
            dest=Path("models")/name/(component+".json");save(dest,v)
            model_hashes[str(dest)]=sha(OUT/dest)
        del tr,cal;gc.collect()
        predictions[name]={}
        for period,rows in periods.items():
            rr=rows_with(rows,extra,width);p=prediction(rr,m);predictions[name][period]=p
            o=metrics(rr,p,m,truth);ev=evaluations[period];ev["models"][name]=o
            ev["comparisons"][name+"_vs_Full50"]={"paired":paired(rows,basepred[period],p,repetitions=2000),
                "p_week_signflip":sign_test(rows,basepred[period],p)}
            print("HERD_EVAL",period,name,json.dumps(o["overall"]),flush=True)
        del m;gc.collect()
    for period,rows in periods.items():
        a=predictions["HERD51"][period];b=predictions["HERD52"][period]
        evaluations[period]["comparisons"]["HERD52_vs_HERD51"]={"paired":paired(rows,a,b,repetitions=2000),"p_week_signflip":sign_test(rows,a,b)}
    ev=evaluations["2026_Jan_Sep"];pvalues=sorted((ev["comparisons"][n+"_vs_Full50"]["p_week_signflip"],n) for n in ("HERD51","HERD52"))
    adj={pvalues[0][1]:min(1,2*pvalues[0][0]),pvalues[1][1]:min(1,max(2*pvalues[0][0],pvalues[1][0]))}
    gates={}
    for n in ("HERD51","HERD52"):
        def delta(e):return e["models"][n]["overall"]["log_loss"]-e["models"]["Full50"]["overall"]["log_loss"]
        a=evaluations["2025_H2"];b=ev["models"]["Full50"];x=ev["models"][n]
        good=sum(v["log_loss"]<b["monthly"][k]["log_loss"] for k,v in x["monthly"].items())
        months=len(x["monthly"]);ece=x["overall"]["runner_ece"]-b["overall"]["runner_ece"]
        gates[n]={"delta_2025_H2":delta(a),"delta_2026":delta(ev),"holm_p_2026":adj[n],"improved_months":good,
                  "months":months,"delta_ece":ece,"passes":bool(delta(a)<0 and delta(ev)<0 and adj[n]<.05 and ece<=.001 and good/months>=2/3)}
    eligible=[n for n,g in gates.items() if g["passes"]]
    coherent=[n for n,g in gates.items() if g["delta_2025_H2"]<0 and g["delta_2026"]<0 and g["improved_months"]/g["months"]>=2/3]
    decision={"status":"APPROFONDIR" if eligible or coherent else "ABANDONNER_AJOUT_IMMEDIAT",
        "eligible":eligible,"coherent_nonconclusive":[n for n in coherent if n not in eligible],
        "gates":gates,"activation":False}
    result={"status":"HERD_COMPLETE","reference_lock_sha256":sha(REF/"frozen.json"),"reference_reproduced":True,
        "dataset_hashes":lock["dataset_hashes"],"train_races":len(train),"calibration_races":len(early),
        "coverage":coverage,"redundancy":red,"model_hashes":model_hashes,"evaluation":evaluations,"decision":decision,
        "limitations":["Historical declarations and gains are retrospectively archived; original prestart publication not independently proven.",
        "Temporal feature computation and daily prior residual updates use no target-day result; early warmup is missing for both variants.",
        "Rank expectation is a pairwise approximation from raw winner levels, not observed physical trajectories.",
        "Reused historical 2026 sample; weekly bootstrap/sign flip is exploratory and repeated horses may induce cross-week dependence.",
        "No biological proof of herd behaviour, no prospective validation, no operational activation."]}
    save("RESULTS.json",result);report(result)
    print("HERD_COMPLETE",json.dumps(decision),flush=True)
def selftest():
    from math import isclose
    d,e,f=levels([.6,.3,.1]);assert isclose(e[0],(.6/.9+.6/.7)/2)
    assert isclose(d[0],abs(math.log(.3)-math.log(.1))/2)
    assert isclose(sum(e),1.5)
    assert sensitivity([0,0,0,0,0],1)==(None,None)
    a=[0.,0.,0.,0.,0.]
    for x in (0.,1.,2.):add(a,x,x)
    v,b=sensitivity(a,2.);assert isclose(b,2/12) and isclose(v,b)
    lock,m=reference();assert len(m["winner"]["model"]["transform"]["mean"])==50
    print("HERD_SELFTEST_OK",flush=True)
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--self-test",action="store_true")
    if p.parse_args().self_test:selftest()
    else:main()
